"""``python -m supportops`` — serve API using ``APP_HOST`` / ``APP_PORT``."""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn

    from supportops.config import app_host, load_env

    load_env()
    host = app_host()
    port = int((os.environ.get("APP_PORT") or "8000").strip() or "8000")
    uvicorn.run(
        "supportops.api.app:app_factory",
        factory=True,
        host=host,
        port=port,
    )


if __name__ == "__main__":
    main()
