"""Engine and session construction for the SQLite store."""

import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Engine, create_engine, event, func, make_url
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.intelligence.text import fold_diacritics

SQLITE_BUSY_TIMEOUT_MS = 5000
FOLD_FUNCTION = "vian_fold"
SEARCH_FOLD_FUNCTION = "vian_search_fold"


def fold_text(text: str | None) -> str | None:
    """`text` for a case-insensitive match that knows Vietnamese: NFC, then Unicode case folding
    ("CÁ LĂNG" and "cá lăng" fold alike; SQLite's own `lower`/`LIKE` fold ASCII letters only)."""
    if text is None:
        return None
    return unicodedata.normalize("NFC", text).casefold()


def folded(column: Any) -> ColumnElement[Any]:
    """`column` folded by `fold_text` inside SQL (compare it with a `fold_text`-ed value)."""
    return func.vian_fold(column)  # the SQL function named FOLD_FUNCTION, registered below


def search_fold(text: str | None, spaced: object = False) -> str | None:
    """`text` for a forgiving name search: case and Vietnamese marks ignored ("Chả Cá" and
    "cha ca" fold alike, "đ" is "d"; `intelligence.text.fold_diacritics`). With `spaced`, "-"
    and "_" are word gaps too ("cha-ca-lang" folds like "cha ca lang")."""
    if text is None:
        return None
    if spaced:
        text = text.replace("-", " ").replace("_", " ")
    return fold_diacritics(text)


def search_folded(column: Any, *, spaced: bool = False) -> ColumnElement[Any]:
    """`column` folded by `search_fold` inside SQL (compare it with a `search_fold`-ed value)."""
    return func.vian_search_fold(column, int(spaced))  # SEARCH_FOLD_FUNCTION, registered below


@event.listens_for(Engine, "connect")
def _register_sqlite_functions(dbapi_connection: Any, _record: Any) -> None:
    # On every engine, including ones built without `create_db_engine` (tools, tests).
    if isinstance(dbapi_connection, sqlite3.Connection):
        dbapi_connection.create_function(FOLD_FUNCTION, 1, fold_text, deterministic=True)
        dbapi_connection.create_function(SEARCH_FOLD_FUNCTION, 2, search_fold, deterministic=True)


def _apply_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


def create_db_engine(settings: Settings, *, url: str | None = None) -> Engine:
    """Create an engine for `url` (default `settings.database_url`).

    SQLite connections get foreign keys, WAL and a busy timeout on every connect, and the
    parent directory of a file database is created if missing.
    """
    database_url = make_url(url or settings.database_url)
    is_sqlite = database_url.get_backend_name() == "sqlite"
    if is_sqlite and database_url.database not in (None, "", ":memory:"):
        Path(database_url.database).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url)
    if is_sqlite:
        event.listen(engine, "connect", _apply_sqlite_pragmas)
    return engine


def session_factory(settings: Settings, *, engine: Engine | None = None) -> sessionmaker[Session]:
    """Return a typed session factory bound to `engine` or a new engine from `settings`."""
    return sessionmaker(bind=engine or create_db_engine(settings))
