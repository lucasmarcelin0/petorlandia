"""Modo SCHEDULER_IN_WEB: os jobs do dyno scheduler rodando dentro do web."""

import importlib.util
import pathlib
from types import SimpleNamespace

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

import scheduler


EXPECTED_JOB_IDS = {
    'lembretes-laudos',
    'monthly-accounting-backfill',
    'pmo-sheet-sync',
    'pmo-doses-compile',
    'mercadopago-membership-reconciliation',
    'atlas-artefatos',
    'lembretes-consultas-exames-vacinas',
    'lembretes-vacinas-atrasadas',
    'lembretes-tratamento',
    'lembretes-recebimento',
    'lembretes-adocao',
    'lembretes-fim-trial',
    'resumo-aquisicao',
    'lembretes-ativacao',
    'fechamento-contador',
    'winback-pos-trial',
    'carrinho-abandonado',
    'snapshot-financeiro',
    'mercadopago-oauth-renewal',
    'loja-dfe-sefaz',
    'loja-nfce-contingencia',
}


_real_stop_in_web = scheduler.stop_in_web


@pytest.fixture(autouse=True)
def _clean_web_scheduler(monkeypatch):
    monkeypatch.delenv('SCHEDULER_IN_WEB', raising=False)
    monkeypatch.delenv('ENABLE_WEB_SCHEDULER', raising=False)
    monkeypatch.delenv('SCHEDULER_JOBS', raising=False)
    monkeypatch.delenv('PMO_JOBS_IN_WEB', raising=False)
    _real_stop_in_web()
    yield
    _real_stop_in_web()


def _load_gunicorn_conf():
    path = pathlib.Path(__file__).resolve().parents[1] / 'gunicorn.conf.py'
    spec = importlib.util.spec_from_file_location('gunicorn_conf_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_register_jobs_registra_todos_os_jobs_do_dyno():
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched)
    assert {job.id for job in sched.get_jobs()} == EXPECTED_JOB_IDS


def test_scheduler_jobs_liga_so_os_jobs_listados(monkeypatch):
    monkeypatch.setenv('SCHEDULER_JOBS', 'lembretes-vacinas-atrasadas, inexistente')
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched)
    assert {job.id for job in sched.get_jobs()} == {'lembretes-vacinas-atrasadas'}


def test_main_usa_o_mesmo_conjunto_de_jobs(monkeypatch):
    captured = {}

    class FakeBlocking(BackgroundScheduler):
        def start(self, *args, **kwargs):
            captured['ids'] = {job.id for job in self.get_jobs()}

    monkeypatch.setattr(scheduler, 'BlockingScheduler', FakeBlocking)
    scheduler.main()
    assert captured['ids'] == EXPECTED_JOB_IDS


def test_desligado_por_padrao_nao_inicia_nada():
    assert scheduler.start_in_web() is None


def test_ligado_inicia_uma_vez_e_para(monkeypatch):
    monkeypatch.setenv('SCHEDULER_IN_WEB', '1')
    monkeypatch.setitem(scheduler.app.config, 'TESTING', False)
    registered = []

    def fake_register(sched, **kwargs):
        registered.append(sched)
        assert kwargs == {'in_web': True}
        sched.add_job(lambda: None, 'interval', hours=24, id='dummy')

    monkeypatch.setattr(scheduler, 'register_jobs', fake_register)

    first = scheduler.start_in_web()
    assert first is not None and first.running
    assert scheduler.start_in_web() is first
    assert len(registered) == 1
    assert first.get_job('dummy').misfire_grace_time == 300

    scheduler.stop_in_web()
    assert scheduler._web_scheduler is None


def test_nao_duplica_com_o_modo_antigo(monkeypatch):
    monkeypatch.setenv('SCHEDULER_IN_WEB', '1')
    monkeypatch.setenv('ENABLE_WEB_SCHEDULER', '1')
    monkeypatch.setitem(scheduler.app.config, 'TESTING', False)
    monkeypatch.setattr(scheduler, 'register_jobs', lambda s, **kw: pytest.fail('não deveria registrar'))
    assert scheduler.start_in_web() is None


def test_gancho_do_gunicorn_nao_inicia_scheduler_com_a_chave_desligada(monkeypatch):
    conf = _load_gunicorn_conf()
    monkeypatch.setattr(scheduler, 'start_in_web', lambda: pytest.fail('chave desligada'))
    monkeypatch.setattr(scheduler, 'stop_in_web', lambda: pytest.fail('chave desligada'))
    conf.post_worker_init(SimpleNamespace(wsgi=None, cfg=SimpleNamespace(threads=16)))
    conf.worker_exit(server=None, worker=None)


def test_gancho_do_gunicorn_inicia_e_nunca_derruba_o_worker(monkeypatch):
    conf = _load_gunicorn_conf()
    monkeypatch.setenv('SCHEDULER_IN_WEB', '1')
    calls = []

    class Log:
        def exception(self, msg):
            calls.append(('log', msg))

    class Worker:
        log = Log()
        cfg = SimpleNamespace(threads=16)
        wsgi = None

    monkeypatch.setattr(scheduler, 'start_in_web', lambda: calls.append('start'))
    conf.post_worker_init(Worker())
    assert calls == ['start']

    def boom():
        raise RuntimeError('falhou')

    monkeypatch.setattr(scheduler, 'start_in_web', boom)
    conf.post_worker_init(Worker())  # não propaga a exceção
    assert calls[-1][0] == 'log'


def test_jobs_de_intervalo_caem_em_horarios_fixos_apos_reinicio():
    """Reiniciar o processo não adia os jobs de intervalo (worker reciclado)."""
    from datetime import datetime, timezone

    fire_times = []
    for _ in range(2):  # dois "boots" seguidos
        sched = BackgroundScheduler(timezone='UTC')
        scheduler.register_jobs(sched)
        for job_id in ('pmo-sheet-sync', 'mercadopago-membership-reconciliation'):
            trigger = sched.get_job(job_id).trigger
            now = datetime(2026, 10, 20, 22, 7, 31, tzinfo=timezone.utc)
            fire_times.append((job_id, trigger.get_next_fire_time(None, now)))
    assert fire_times[0] == fire_times[2] and fire_times[1] == fire_times[3]
    assert fire_times[0][1].minute == 10 and fire_times[0][1].second == 0
    assert fire_times[1][1].minute == 30 and fire_times[1][1].second == 0


def test_no_web_jobs_pesados_do_pmo_ficam_de_fora():
    """O sync do PMO estourava os 512 MB do dyno web (R15) a cada 10 minutos."""
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched, in_web=True)
    ids = {job.id for job in sched.get_jobs()}
    assert ids == EXPECTED_JOB_IDS - scheduler.WEB_HEAVY_JOB_IDS
    assert 'pmo-sheet-sync' not in ids


def test_dyno_dedicado_continua_com_o_pmo():
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched)
    assert scheduler.WEB_HEAVY_JOB_IDS <= {job.id for job in sched.get_jobs()}


def test_pmo_jobs_in_web_forca_os_jobs_pesados_no_web(monkeypatch):
    monkeypatch.setenv('PMO_JOBS_IN_WEB', '1')
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched, in_web=True)
    assert {job.id for job in sched.get_jobs()} == EXPECTED_JOB_IDS


def test_scheduler_jobs_explicito_libera_o_pmo_no_web(monkeypatch):
    monkeypatch.setenv('SCHEDULER_JOBS', 'pmo-sheet-sync,atlas-artefatos')
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched, in_web=True)
    assert {job.id for job in sched.get_jobs()} == {'pmo-sheet-sync', 'atlas-artefatos'}


def _spy_warnings(monkeypatch):
    mensagens = []
    monkeypatch.setattr(
        scheduler.app.logger, 'warning', lambda msg, *args, **kw: mensagens.append(msg % args)
    )
    return mensagens


def test_job_que_cresce_memoria_fica_registrado_no_log(monkeypatch):
    leituras = iter([300.0, 900.0, 320.0])
    monkeypatch.setattr(scheduler, '_current_rss_mb', lambda: next(leituras))
    monkeypatch.setattr(scheduler, '_release_job_memory', lambda: None)
    mensagens = _spy_warnings(monkeypatch)

    def job_pesado():
        return 'ok'

    with scheduler.app.app_context():
        assert scheduler._memory_bounded_job(job_pesado)() == 'ok'
    assert any('job_pesado' in m and '900' in m and '320' in m for m in mensagens)


def test_job_leve_nao_polui_o_log(monkeypatch):
    leituras = iter([300.0, 310.0, 300.0])
    monkeypatch.setattr(scheduler, '_current_rss_mb', lambda: next(leituras))
    monkeypatch.setattr(scheduler, '_release_job_memory', lambda: None)
    mensagens = _spy_warnings(monkeypatch)
    with scheduler.app.app_context():
        scheduler._memory_bounded_job(lambda: None)()
    assert not any('elevou a memória' in m for m in mensagens)


def test_medicao_de_memoria_funciona_no_linux():
    rss = scheduler._current_rss_mb()
    assert rss is None or rss > 0


def test_todo_job_mede_e_libera_memoria():
    """Job novo sem _memory_bounded_job não aparece no log de memória e retém RSS."""
    sched = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(sched)
    sem_medicao = [job.id for job in sched.get_jobs() if not hasattr(job.func, '__wrapped__')]
    assert sem_medicao == []


def _ids_do_main(monkeypatch):
    captured = {}

    class FakeBlocking(BackgroundScheduler):
        def start(self, *args, **kwargs):
            captured['ids'] = {job.id for job in self.get_jobs()}

    monkeypatch.setattr(scheduler, 'BlockingScheduler', FakeBlocking)
    scheduler.main()
    return captured['ids']


def test_dyno_dedicado_com_web_ligado_roda_so_o_complemento(monkeypatch):
    """Escalar scheduler=1 com SCHEDULER_IN_WEB=1 não duplica lembretes/e-mails."""
    monkeypatch.setenv('SCHEDULER_IN_WEB', '1')
    ids_dyno = _ids_do_main(monkeypatch)
    assert ids_dyno == set(scheduler.WEB_HEAVY_JOB_IDS)

    web = BackgroundScheduler(timezone='UTC')
    scheduler.register_jobs(web, in_web=True)
    ids_web = {job.id for job in web.get_jobs()}
    assert ids_web.isdisjoint(ids_dyno)
    assert ids_web | ids_dyno == EXPECTED_JOB_IDS


def test_dyno_dedicado_nao_repete_o_que_foi_forcado_no_web(monkeypatch):
    monkeypatch.setenv('SCHEDULER_IN_WEB', '1')
    monkeypatch.setenv('PMO_JOBS_IN_WEB', '1')
    assert _ids_do_main(monkeypatch) == set()


def test_socketio_preserva_http_e_libera_vaga_apos_erro():
    conf = _load_gunicorn_conf()
    get = {"REQUEST_METHOD": "GET", "PATH_INFO": "/socket.io/"}
    respostas = []

    def responder(status, headers):
        respostas.append(status)

    def app(environ, start_response):
        if environ == get:
            # Com cinco threads só uma pode ficar em espera no Socket.IO.
            assert worker.wsgi(get, responder) == [b""]
            assert worker.wsgi(dict(get, PATH_INFO="/live"), responder) == [b"ok"]
            assert worker.wsgi(dict(get, REQUEST_METHOD="POST"), responder) == [b"ok"]
            raise StopIteration  # fim do WebSocket no Gunicorn
        return [b"ok"]

    worker = SimpleNamespace(wsgi=app, cfg=SimpleNamespace(threads=5))
    conf.post_worker_init(worker)
    for _ in range(2):
        with pytest.raises(StopIteration):
            worker.wsgi(get, responder)
    assert respostas == ["429 Too Many Requests"] * 2
