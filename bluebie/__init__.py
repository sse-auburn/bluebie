"""Blueberry Yield Analyzer application package."""

import os


def _load_dotenv() -> None:
    """
    For local (non-Docker) runs: read KEY=VALUE pairs from ./.env without
    overriding variables that are already set (Docker sets its own).
    """

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()
