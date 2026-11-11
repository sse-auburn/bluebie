"""Optional error reporting to Sentry (enabled when SENTRY_DSN is set)."""

from __future__ import annotations

import logging
import os

log = logging.getLogger("bluebie.monitoring")

_enabled = False


def init_sentry() -> None:
    global _enabled
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn or _enabled:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.logging import LoggingIntegration
    except ImportError:
        log.warning("SENTRY_DSN is set but sentry-sdk is not installed")
        return

    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("APP_ENV", "local"),
        release=os.environ.get("APP_VERSION", "dev"),
        # log.exception(...) calls become Sentry events; info logs become breadcrumbs
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
        traces_sample_rate=0.0,
        send_default_pii=False,
    )
    _enabled = True
    log.info("Sentry error reporting enabled")


def capture_script_error(exc: Exception) -> None:
    """st.App on_script_error hook: report uncaught page errors, keep default UI."""
    if _enabled:
        import sentry_sdk
        sentry_sdk.capture_exception(exc)
    return None
