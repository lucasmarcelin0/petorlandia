"""Agendador dos jobs periódicos: roda no dyno `scheduler` ou, com SCHEDULER_IN_WEB=1, dentro do web."""

from __future__ import annotations

import ctypes
import functools
from datetime import datetime, timezone as dt_timezone
import gc
import os
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from flask import current_app

from app import (
    app,
    _run_financial_snapshot_job,
    _run_mercadopago_oauth_renewal_job,
    _run_veterinarian_billing_reconciliation_job,
    enviar_fechamentos_contador,
    enviar_lembretes_ativacao,
    enviar_lembretes_carrinho_abandonado,
    enviar_lembretes_fim_trial,
    enviar_lembretes_recebimento,
    enviar_lembretes_tratamento,
    enviar_resumo_aquisicao,
    enviar_winback_pos_trial,
    verificar_datas_proximas,
)
from scripts.sync_pmo_full_status import run_pmo_full_sync
from services.finance import run_transactions_history_backfill


DEFAULT_DAY = 2
DEFAULT_HOUR = 4
DEFAULT_MINUTE = 30
DEFAULT_MONTHS = 6
DEFAULT_PMO_SYNC_MINUTES = 10


def _release_job_memory() -> None:
    """Devolve ao sistema memória retida por jobs pesados e bibliotecas C."""

    gc.collect()
    if os.name != "posix":
        return
    try:
        # CPython/glibc pode manter arenas grandes após o sincronismo do PMO.
        # malloc_trim reduz o RSS do dyno sem alterar dados ou estado dos jobs.
        libc = ctypes.CDLL(None)
        malloc_trim = getattr(libc, "malloc_trim", None)
        if malloc_trim is not None:
            malloc_trim(0)
    except (AttributeError, OSError):
        # A otimização é opcional em plataformas sem glibc.
        pass


def _current_rss_mb() -> float | None:
    """RSS atual do processo em MB (Linux); ``None`` onde não dá para medir."""

    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


# Crescimento de memória a partir do qual o job é registrado no log: o dyno web
# tem 512 MB e um job que sobe centenas de MB derruba o site (R14/R15).
JOB_MEMORY_LOG_THRESHOLD_MB = 50


def _log_job_memory(name: str, before: float | None, peak_after: float | None, after: float | None) -> None:
    if before is None or peak_after is None:
        return
    growth = peak_after - before
    if growth < JOB_MEMORY_LOG_THRESHOLD_MB:
        return
    try:
        current_app.logger.warning(
            "[Scheduler] Job %s elevou a memória de %.0f MB para %.0f MB (após liberar: %s MB).",
            name,
            before,
            peak_after,
            f"{after:.0f}" if after is not None else "?",
        )
    except RuntimeError:
        # Fora de app_context: usa o logger do app diretamente.
        app.logger.warning(
            "[Scheduler] Job %s elevou a memória de %.0f MB para %.0f MB.", name, before, peak_after
        )


def _memory_bounded_job(func):
    @functools.wraps(func)
    def wrapped(*args, **kwargs):
        before = _current_rss_mb()
        try:
            return func(*args, **kwargs)
        finally:
            peak_after = _current_rss_mb()
            _release_job_memory()
            _log_job_memory(getattr(func, "__name__", "job"), before, peak_after, _current_rss_mb())

    return wrapped


def _parse_clinic_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    values = []
    for item in raw.split(','):
        item = item.strip()
        if not item:
            continue
        try:
            values.append(int(item))
        except ValueError:
            current_app.logger.warning("Ignorando clinic_id inválido no agendador: %s", item)
    return values


def _env_int(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    if parsed < minimum:
        return minimum
    if maximum is not None and parsed > maximum:
        return maximum
    return parsed


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "sim", "on"}


@_memory_bounded_job
def _run_backfill() -> None:
    with app.app_context():
        months = _env_int('ACCOUNTING_BACKFILL_MONTHS', DEFAULT_MONTHS, 1)
        reference = os.getenv('ACCOUNTING_BACKFILL_REFERENCE')
        clinic_ids = _parse_clinic_ids(os.getenv('ACCOUNTING_BACKFILL_CLINICS'))
        result = run_transactions_history_backfill(
            months=months,
            reference_month=reference,
            clinic_ids=clinic_ids or None,
        )
        current_app.logger.info(
            '[Scheduler] Backfill executado para %s combinações (%s clínicas, %s meses).',
            result.processed,
            len(result.clinics),
            len(result.months),
        )
        if not result.failures:
            return
        for failure in result.failures:
            current_app.logger.error(
                '[Scheduler] Falha na clínica %s mês %s: %s',
                failure.clinic_id,
                f'{failure.month:%Y-%m}',
                failure.error,
            )


@_memory_bounded_job
def _run_pmo_sync() -> None:
    with app.app_context():
        if not _env_bool("PMO_SYNC_ENABLED", True):
            current_app.logger.info("[Scheduler] Sincronizacao PMO desativada por PMO_SYNC_ENABLED.")
            return
        try:
            result = run_pmo_full_sync(apply=True, skip_sheet_sync=False)
        except Exception:
            current_app.logger.exception("[Scheduler] Falha na sincronizacao PMO.")
            return
        current_app.logger.info("[Scheduler] Sincronizacao PMO concluida: %s", result)


@_memory_bounded_job
def _run_pmo_doses_compile() -> None:
    with app.app_context():
        if not _env_bool("PMO_DOSES_COMPILE_ENABLED", True):
            current_app.logger.info(
                "[Scheduler] Compilacao do Controle de doses desativada por PMO_DOSES_COMPILE_ENABLED."
            )
            return
        from services.vacina_pmo_service import compile_controle_de_doses

        try:
            result = compile_controle_de_doses()
        except Exception:
            current_app.logger.exception("[Scheduler] Falha na compilacao do Controle de doses.")
            return
        current_app.logger.info("[Scheduler] Controle de doses compilado: %s", result)
        for item in result.get("skipped", []):
            current_app.logger.warning(
                "[Scheduler] Controle de doses pulou %s: %s", item.get("title"), item.get("reason")
            )


def _run_dengue_auto() -> None:
    """Refaz a camada Dengue Automatizados quando a planilha ou os endereços do atlas mudam (barato quando nada mudou)."""
    if not _env_bool("ATLAS_DENGUE_AUTO_ENABLED", True):
        return
    from services import entomologia_dengue_auto

    try:
        resumo = entomologia_dengue_auto.sync_if_changed(
            'Agendador · atualização automática',
            _env_int("ATLAS_DENGUE_AUTO_INTERVAL_MINUTES", 15, 1, 1440) * 60,
        )
    except Exception:
        current_app.logger.exception("[Scheduler] Falha ao atualizar a camada Dengue Automatizados.")
        return
    if resumo:
        current_app.logger.info(
            "[Scheduler] Dengue Automatizados atualizada: %s registros, %s no mapa.", resumo['rows'], resumo['located']
        )
        # A atualização montou todas as camadas; devolve a memória antes de os artefatos montarem de novo.
        _release_job_memory()


@_memory_bounded_job
def _run_atlas_artefatos() -> None:
    """Pré-calcula o índice de busca do atlas quando os dados mudam (barato quando nada mudou)."""
    with app.app_context():
        # Antes dos artefatos, no mesmo job: as duas montagens pesadas nunca rodam ao mesmo tempo, e a
        # camada nova já entra no índice montado em seguida.
        _run_dengue_auto()
        if not _env_bool("ATLAS_ARTEFATOS_ENABLED", True):
            return
        from services import entomologia_atlas_artefatos

        try:
            # Aqui não há requisição esperando: vale a compressão máxima (índice ~45% menor que em gzip).
            versao = entomologia_atlas_artefatos.construir(brotli_qualidade=11)
        except Exception:
            current_app.logger.exception("[Scheduler] Falha ao pré-calcular os artefatos do atlas.")
            return
        if versao:
            current_app.logger.info("[Scheduler] Artefatos do atlas prontos (versão %s).", versao[:8])


def _run_laudo_reminders():
    from services.fluxo_laudos import lembrar_nao_lidos
    with app.app_context():
        lembrar_nao_lidos()


def _run_adoption_reminders() -> None:
    with app.app_context():
        if not _env_bool("ADOPTION_REMINDERS_ENABLED", True):
            current_app.logger.info(
                "[Scheduler] Lembretes de adocao desativados por ADOPTION_REMINDERS_ENABLED."
            )
            return
        from services.adocao_lembretes import enviar_lembretes_adocao

        try:
            enviar_lembretes_adocao()
        except Exception:
            current_app.logger.exception("[Scheduler] Falha nos lembretes de adocao.")


def _run_vaccine_overdue_reminders() -> None:
    """Lembretes de vacina vencida/próxima das clínicas que ligaram a opção."""
    with app.app_context():
        if not _env_bool("VACCINE_OVERDUE_REMINDERS_ENABLED", True):
            current_app.logger.info(
                "[Scheduler] Lembretes de vacinas atrasadas desativados por VACCINE_OVERDUE_REMINDERS_ENABLED."
            )
            return
        from services.vacinas_atrasadas import enviar_lembretes_automaticos

        try:
            resumo = enviar_lembretes_automaticos()
        except Exception:
            current_app.logger.exception("[Scheduler] Falha nos lembretes de vacinas atrasadas.")
            return
        current_app.logger.info("[Scheduler] Lembretes de vacinas atrasadas: %s", resumo)


def _run_loja_dfe() -> None:
    """Notas de compra emitidas contra as lojas (SEFAZ, 1 consulta por hora)."""
    with app.app_context():
        if not _env_bool("LOJA_DFE_ENABLED", True):
            return
        from services.loja_caixa.dfe import rotina_horaria

        try:
            resumo = rotina_horaria()
        except Exception:
            current_app.logger.exception("[Scheduler] Falha ao buscar notas de compra das lojas na SEFAZ.")
            return
        if resumo.get("lojas"):
            current_app.logger.info("[Scheduler] DF-e das lojas: %s", resumo)


def _run_loja_nfce_contingencia() -> None:
    """Envia as NFC-e emitidas em contingência off-line quando a SEFAZ volta."""
    with app.app_context():
        from services.loja_fiscal.nfce_service import rotina_contingencia

        try:
            resumo = rotina_contingencia()
        except Exception:
            current_app.logger.exception("[Scheduler] Falha ao enviar NFC-e em contingência.")
            return
        if resumo.get("enviadas") or resumo.get("resolvidas") or resumo.get("erros"):
            current_app.logger.info("[Scheduler] NFC-e em contingência: %s", resumo)


def _scheduler_timezone() -> str:
    return os.getenv('SCHEDULER_TZ') or os.getenv('ACCOUNTING_BACKFILL_TZ', 'UTC')


# Âncora fixa dos jobs de intervalo: as execuções caem sempre nos mesmos
# horários de relógio (ex.: :00, :10, :20...), não contados a partir do boot.
# Assim um reinício do processo (deploy, ciclo diário do dyno ou reciclagem do
# worker do gunicorn por --max-requests) não empurra a próxima execução.
INTERVAL_ANCHOR = datetime(2020, 1, 1, tzinfo=dt_timezone.utc)


def _interval(minutes: int) -> IntervalTrigger:
    return IntervalTrigger(minutes=minutes, start_date=INTERVAL_ANCHOR)


def _allowed_job_ids() -> set[str] | None:
    """Jobs liberados por ``SCHEDULER_JOBS`` (ids separados por vírgula).

    Sem a variável (padrão) todos os jobs rodam, como sempre. Com ela, só os
    listados: permite ligar o agendador para um job novo sem acordar de uma
    vez todos os outros.
    """
    raw = (os.getenv("SCHEDULER_JOBS") or "").strip()
    if not raw:
        return None
    return {item.strip() for item in raw.split(",") if item.strip()}


# Jobs que carregam a planilha inteira do PMO (Google Sheets com cores e
# notas de cada célula) e todas as visitas do banco: no dyno web, de 512 MB,
# o sync de 10 em 10 minutos levava o processo a 1,2 GB e o Heroku matava o
# site (R15). Com SCHEDULER_IN_WEB=1 eles ficam de fora por padrão -- como
# estavam antes de o agendador ser religado no web -- e continuam rodando
# normalmente no dyno ``scheduler``. Para forçar no web: PMO_JOBS_IN_WEB=1 ou
# listar o id em SCHEDULER_JOBS.
WEB_HEAVY_JOB_IDS = frozenset({"pmo-sheet-sync", "pmo-doses-compile"})


class _OnlyAllowedJobs:
    """Repassa ao agendador só os ``add_job`` cujo id está liberado."""

    def __init__(self, scheduler, allowed: set[str] | None = None, blocked: frozenset[str] | set[str] = frozenset()):
        self._scheduler = scheduler
        self._allowed = allowed
        self._blocked = blocked
        self.skipped: list[str] = []

    def add_job(self, *args, **kwargs):
        job_id = kwargs.get("id")
        if (self._allowed is not None and job_id not in self._allowed) or job_id in self._blocked:
            self.skipped.append(job_id)
            return None
        return self._scheduler.add_job(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._scheduler, name)


def _web_blocked_job_ids(allowed: set[str] | None) -> frozenset[str]:
    """Jobs pesados que não rodam dentro do web (ver ``WEB_HEAVY_JOB_IDS``)."""

    if _env_bool("PMO_JOBS_IN_WEB", False):
        return frozenset()
    if allowed is not None:
        # Listar o id em SCHEDULER_JOBS é uma escolha explícita: respeita.
        return frozenset(WEB_HEAVY_JOB_IDS - allowed)
    return WEB_HEAVY_JOB_IDS


def register_jobs(scheduler, *, in_web: bool = False, web_complement: bool = False) -> None:
    """Registra os jobs no agendador recebido.

    Usado pelo dyno dedicado (``main``) e pelo modo dentro do web
    (``start_in_web``). O dyno dedicado roda todos os jobs; o web deixa de
    fora os jobs pesados de ``WEB_HEAVY_JOB_IDS``.
    ``web_complement``: o dyno dedicado com SCHEDULER_IN_WEB=1 roda só o que
    o web deixou de fora -- nenhum job roda duas vezes.
    ``SCHEDULER_JOBS`` restringe o conjunto (ver ``_allowed_job_ids``).
    """

    allowed = _allowed_job_ids()
    blocked = _web_blocked_job_ids(allowed) if in_web else frozenset()
    if web_complement:
        allowed = set(_web_blocked_job_ids(allowed))
        blocked = frozenset()
    if allowed is not None or blocked:
        scheduler = _OnlyAllowedJobs(scheduler, allowed, blocked)

    trigger = CronTrigger(
        day=_env_int('ACCOUNTING_BACKFILL_DAY', DEFAULT_DAY, 1, 28),
        hour=_env_int('ACCOUNTING_BACKFILL_HOUR', DEFAULT_HOUR, 0, 23),
        minute=_env_int('ACCOUNTING_BACKFILL_MINUTE', DEFAULT_MINUTE, 0, 59),
    )
    scheduler.add_job(
        _run_backfill,
        trigger,
        id='monthly-accounting-backfill',
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(_memory_bounded_job(_run_laudo_reminders), _interval(15), id='lembretes-laudos',
                      replace_existing=True, max_instances=1, coalesce=True)
    pmo_interval = _env_int("PMO_SYNC_INTERVAL_MINUTES", DEFAULT_PMO_SYNC_MINUTES, 1, 1440)
    scheduler.add_job(
        _run_pmo_sync,
        _interval(pmo_interval),
        id='pmo-sheet-sync',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    doses_trigger = CronTrigger(
        hour=_env_int('PMO_DOSES_COMPILE_HOUR', 19, 0, 23),
        minute=_env_int('PMO_DOSES_COMPILE_MINUTE', 30, 0, 59),
        timezone='America/Sao_Paulo',
    )
    scheduler.add_job(
        _run_pmo_doses_compile,
        doses_trigger,
        id='pmo-doses-compile',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    billing_interval = _env_int(
        "VETERINARIAN_BILLING_RECONCILIATION_MINUTES", 30, 5, 1440
    )
    scheduler.add_job(
        _memory_bounded_job(_run_veterinarian_billing_reconciliation_job),
        _interval(billing_interval),
        id="mercadopago-membership-reconciliation",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # Índice de busca do atlas: logo ao subir (depois de um deploy) e, depois, a cada poucos minutos.
    scheduler.add_job(
        _run_atlas_artefatos,
        _interval(_env_int("ATLAS_ARTEFATOS_INTERVAL_MINUTES", 5, 1, 1440)),
        id='atlas-artefatos',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=datetime.now(dt_timezone.utc),
    )
    # Notas de compra das lojas na SEFAZ (DF-e): a SEFAZ aceita uma consulta
    # por hora por CNPJ; o serviço respeita a espera de cada loja.
    scheduler.add_job(
        _memory_bounded_job(_run_loja_dfe),
        _interval(60),
        id='loja-dfe-sefaz',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _memory_bounded_job(_run_loja_nfce_contingencia),
        _interval(10),
        id='loja-nfce-contingencia',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # Jobs diários que antes rodavam no dyno web (BackgroundScheduler no
    # app.py). Centralizados aqui: uma única execução, independente do nº de
    # workers web. Cada job gerencia o próprio app_context.
    br_tz = 'America/Sao_Paulo'
    daily_jobs = [
        ('lembretes-consultas-exames-vacinas', verificar_datas_proximas, 8, 0),
        # Vacinas vencidas/próximas: só clínicas com a opção ligada.
        ('lembretes-vacinas-atrasadas', _run_vaccine_overdue_reminders, 8, 30),
        ('lembretes-tratamento', enviar_lembretes_tratamento, 9, 0),
        ('lembretes-recebimento', enviar_lembretes_recebimento, 10, 0),
        # Anúncios de adoção: pedido de foto/telefone e a pergunta mensal
        # "ainda está disponível?".
        ('lembretes-adocao', _run_adoption_reminders, 10, 30),
        ('lembretes-fim-trial', enviar_lembretes_fim_trial, 11, 0),
        # Aquisição: resumo do dia para o dono antes do expediente e lembrete
        # de configuração para quem está em avaliação e travou.
        ('resumo-aquisicao', enviar_resumo_aquisicao, 7, 40),
        ('lembretes-ativacao', enviar_lembretes_ativacao, 9, 30),
        # Contabilidade embutida: no dia 5 o fechamento do mês anterior vai ao
        # contador de quem pediu envio automático (o job confere o dia).
        ('fechamento-contador', enviar_fechamentos_contador, 8, 20),
        # Recuperação de receita: quem terminou a avaliação sem assinar e quem
        # montou carrinho e não pagou.
        ('winback-pos-trial', enviar_winback_pos_trial, 11, 30),
        ('carrinho-abandonado', enviar_lembretes_carrinho_abandonado, 15, 0),
        ('snapshot-financeiro', _run_financial_snapshot_job, 2, 30),
        ('mercadopago-oauth-renewal', _run_mercadopago_oauth_renewal_job, 3, 15),
    ]
    for job_id, func, hour, minute in daily_jobs:
        scheduler.add_job(
            _memory_bounded_job(func),
            CronTrigger(hour=hour, minute=minute, timezone=br_tz),
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    with app.app_context():
        if allowed is not None and not web_complement:
            current_app.logger.info(
                '[Scheduler] SCHEDULER_JOBS ativo: %s job(s) liberado(s), %s desligado(s): %s',
                len(allowed),
                len(scheduler.skipped),
                ', '.join(sorted(filter(None, scheduler.skipped))),
            )
        if blocked:
            current_app.logger.warning(
                '[Scheduler] No processo web os jobs pesados ficam de fora (memória do dyno): %s. '
                'Eles rodam no dyno scheduler (escale scheduler=1); para forçar no web use PMO_JOBS_IN_WEB=1.',
                ', '.join(sorted(blocked)),
            )
        current_app.logger.info(
            'Agendador iniciado. Backfill mensal em %s. PMO %s. '
            'Controle de doses em %s. Reconciliação de assinaturas a cada %s minuto(s).',
            trigger,
            'fora deste processo' if 'pmo-sheet-sync' in blocked else f'a cada {pmo_interval} minuto(s)',
            doses_trigger,
            billing_interval,
        )


# --- Modo "dentro do web" -------------------------------------------------
# Com SCHEDULER_IN_WEB=1 os mesmos jobs rodam numa thread do worker do
# gunicorn (gunicorn.conf.py chama start_in_web), e o dyno `scheduler` pode
# ficar em 0 -- economiza um dyno. Desligado (padrão), nada muda: os jobs
# rodam só no dyno dedicado. Com as duas coisas ligadas (SCHEDULER_IN_WEB=1 e
# o dyno scheduler em 1), o dyno roda só os jobs pesados que o web deixa de
# fora (WEB_HEAVY_JOB_IDS): nada roda duas vezes.

_web_scheduler = None


def web_mode_enabled() -> bool:
    return _env_bool("SCHEDULER_IN_WEB", False)


def start_in_web():
    """Inicia os jobs numa thread deste processo, uma única vez.

    Retorna o agendador iniciado, ou ``None`` quando o modo está desligado.
    """

    global _web_scheduler
    if _web_scheduler is not None:
        return _web_scheduler
    if not web_mode_enabled() or app.config.get("TESTING"):
        return None
    if os.getenv("ENABLE_WEB_SCHEDULER") == "1":
        # O modo antigo do app.py já está rodando jobs diários neste processo.
        with app.app_context():
            current_app.logger.warning(
                "[Scheduler] SCHEDULER_IN_WEB ignorado: ENABLE_WEB_SCHEDULER=1 já agenda jobs no web."
            )
        return None

    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler(
        timezone=_scheduler_timezone(),
        # No web a thread disputa CPU com as requisições: um atraso de alguns
        # segundos não pode fazer um lembrete diário ser pulado.
        job_defaults={"misfire_grace_time": _env_int("SCHEDULER_MISFIRE_GRACE_SECONDS", 300, 1)},
    )
    register_jobs(scheduler, in_web=True)
    scheduler.start()
    _web_scheduler = scheduler
    with app.app_context():
        current_app.logger.info("[Scheduler] Rodando dentro do processo web (SCHEDULER_IN_WEB=1).")
    return scheduler


def stop_in_web() -> None:
    global _web_scheduler
    scheduler, _web_scheduler = _web_scheduler, None
    if scheduler is not None:
        scheduler.shutdown(wait=False)


def main() -> None:
    scheduler = BlockingScheduler(timezone=_scheduler_timezone())
    if web_mode_enabled():
        # O web já roda os demais jobs (config vars valem para todos os dynos).
        register_jobs(scheduler, web_complement=True)
        with app.app_context():
            current_app.logger.info(
                '[Scheduler] Dyno dedicado com SCHEDULER_IN_WEB=1: roda só %s.',
                ', '.join(sorted(job.id for job in scheduler.get_jobs())) or 'nenhum job',
            )
    else:
        register_jobs(scheduler)
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        with app.app_context():
            current_app.logger.info('Encerrando agendador de backfill contábil.')


if __name__ == '__main__':
    main()
