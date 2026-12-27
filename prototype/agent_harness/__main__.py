"""Run the prototype Agent Harness Workbench.

Usage:
    python -m prototype.agent_harness [--host 127.0.0.1] [--port 8787]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from .server import create_app, default_db_path


def main() -> None:
    parser = argparse.ArgumentParser(description="GIS Agent Harness prototype")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--db", default=None, help="SQLite path (default: ~/.webgis-agent-harness/prototype.sqlite3)")
    parser.add_argument("--reset", action="store_true", help="Delete the prototype DB before starting")
    args = parser.parse_args()

    db_path = args.db or default_db_path()
    if args.reset:
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    app = create_app(db_path=db_path)
    print(f"[agent-harness] db: {db_path}")  # noqa: T201
    print(f"[agent-harness] workbench: http://{args.host}:{args.port}/")  # noqa: T201
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
