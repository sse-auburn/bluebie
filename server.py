"""
Production entry point:  streamlit run server.py

Wraps the Streamlit app (app.py) in st.App to add:
  POST /session/start   exchange a one-time sign-in code for an HttpOnly cookie
  POST /session/end     revoke the session and clear the cookie
  GET  /healthz         database + model check, for uptime monitors
and to load the model / prepare the database at server start.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import streamlit as st
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

import bluebie  # noqa: F401  (loads .env for local runs)
from bluebie import monitoring, sessions
from bluebie.db import get_engine, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bluebie.server")

monitoring.init_sentry()


def _is_https(request: Request) -> bool:
    return (request.headers.get("x-forwarded-proto", request.url.scheme) or "").lower() == "https"


def _same_origin(request: Request) -> bool:
    """Reject cross-site POSTs (browsers always send Origin on fetch POSTs)."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    return urlsplit(origin).netloc == request.headers.get("host")


async def session_start(request: Request) -> Response:
    if not _same_origin(request):
        return Response(status_code=403)
    try:
        code = str((await request.json()).get("code", ""))
    except Exception:
        return Response(status_code=400)

    result = await run_in_threadpool(sessions.redeem_handoff, code)
    if result is None:
        return Response(status_code=400)

    token, max_age = result
    resp = Response(status_code=204)
    resp.set_cookie(
        sessions.COOKIE_NAME, token,
        max_age=max_age,            # None -> cookie ends when the browser closes
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        path="/",
    )
    return resp


async def session_end(request: Request) -> Response:
    if not _same_origin(request):
        return Response(status_code=403)
    token = request.cookies.get(sessions.COOKIE_NAME)
    if token:
        await run_in_threadpool(sessions.revoke, token)
    resp = Response(status_code=204)
    resp.delete_cookie(sessions.COOKIE_NAME, path="/", httponly=True,
                       secure=_is_https(request), samesite="lax")
    return resp


def _db_ok() -> bool:
    from sqlalchemy import text
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        log.exception("Health check: database unreachable")
        return False


async def healthz(request: Request) -> Response:
    from bluebie.detection import model_backend, model_ready

    db_ok = await run_in_threadpool(_db_ok)
    body = {
        "status": "ok" if db_ok and model_ready() else "degraded",
        "database": "ok" if db_ok else "error",
        "model": model_backend(),
        "version": os.environ.get("APP_VERSION", "dev"),
        "environment": os.environ.get("APP_ENV", "local"),
    }
    return JSONResponse(body, status_code=200 if body["status"] == "ok" else 503,
                        headers={"Cache-Control": "no-store"})


@asynccontextmanager
async def lifespan(app):
    # Database tables (retries while MySQL starts), then model warm-up in the background
    try:
        await asyncio.to_thread(init_db)
    except Exception:
        log.exception("Database initialisation failed at startup; the app will retry on first use")

    from bluebie.detection import start_warm_up
    start_warm_up()
    log.info("Server started (version %s, env %s)",
             os.environ.get("APP_VERSION", "dev"), os.environ.get("APP_ENV", "local"))
    yield


app = st.App(
    "app.py",
    lifespan=lifespan,
    routes=[
        Route("/session/start", session_start, methods=["POST"]),
        Route("/session/end", session_end, methods=["POST"]),
        Route("/healthz", healthz, methods=["GET"]),
    ],
    on_script_error=monitoring.capture_script_error,
)

if __name__ == "__main__":
    app.run()
