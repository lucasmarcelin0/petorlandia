"""Reserva capacidade para HTTP e inicia o scheduler opcional no worker web."""

import os
from threading import BoundedSemaphore


def _reservar_http(app, threads):
    # No gthread cada WebSocket ou GET de long polling ocupa uma thread
    # até o retorno do Engine.IO. POSTs precisam passar para o jogo avançar.
    vagas = BoundedSemaphore(max(1, threads - 4))

    def atender(environ, start_response):
        if environ["REQUEST_METHOD"] != "GET" or not environ["PATH_INFO"].startswith("/socket.io/"):
            return app(environ, start_response)
        if not vagas.acquire(blocking=False):
            start_response("429 Too Many Requests", [("Retry-After", "3"), ("Content-Length", "0")])
            return [b""]
        try:
            return app(environ, start_response)
        finally:
            vagas.release()

    return atender


def _web_mode_enabled() -> bool:
    value = os.getenv("SCHEDULER_IN_WEB", "")
    return value.strip().lower() in {"1", "true", "yes", "sim", "on"}


def post_worker_init(worker):
    worker.wsgi = _reservar_http(worker.wsgi, worker.cfg.threads)
    if not _web_mode_enabled():
        return
    try:
        import scheduler

        scheduler.start_in_web()
    except Exception:  # noqa: BLE001 - o site nunca pode cair por causa dos jobs
        worker.log.exception("[Scheduler] Falha ao iniciar os jobs dentro do web.")


def worker_exit(server, worker):
    if not _web_mode_enabled():
        return
    try:
        import scheduler

        scheduler.stop_in_web()
    except Exception:  # noqa: BLE001
        server.log.exception("[Scheduler] Falha ao parar os jobs dentro do web.")
