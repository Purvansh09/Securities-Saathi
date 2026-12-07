"""Lets the jobs reuse the backend's parsers, downloads and DB settings instead of copying them
(one definition of each source format). Importing this puts backend/ on sys.path.

The dependency only goes this way: jobs may import backend code, backend/app never imports
jobs (rule 15 keeps torch/transformers/lightgbm/arch out of the API)."""

import sys
from pathlib import Path

import asyncpg

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings  # noqa: E402
from app.core.db import init_connection  # noqa: E402


async def connect() -> asyncpg.Connection:
    """Same DATABASE_URL as the API: real environment variables first (CI), else backend/.env."""
    settings = Settings(_env_file=BACKEND_DIR / ".env")
    conn = await asyncpg.connect(settings.database_url)
    await init_connection(conn)
    return conn
