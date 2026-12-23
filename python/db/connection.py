"""SQLite connection management, migrations, and optional sqlite-vec loading."""
from __future__ import annotations

import logging
import re
import sqlite3
import sys
from pathlib import Path

log = logging.getLogger(__name__)


def _resolve_migrations_dir() -> Path:
    local = Path(__file__).parent / "migrations"
    if local.is_dir():
        return local
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "db" / "migrations"
        if bundled.is_dir():
            return bundled
    return local


MIGRATIONS_DIR = _resolve_migrations_dir()
EMBED_DIM = 768

_vec_available: bool | None = None


def _try_load_vec(conn: sqlite3.Connection) -> bool:
    """Load sqlite-vec into this connection. Never raises."""
    try:
        import sqlite_vec  # noqa: PLC0415
    except ImportError:
        log.warning("sqlite-vec not installed; semantic search disabled")
        return False
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except Exception as exc:  # pragma: no cover - platform dependent
        log.warning("sqlite-vec failed to load (%s); semantic search disabled", exc)
        return False


def vec_available() -> bool:
    """Whether the vector extension loaded successfully at least once."""
    return bool(_vec_available)


def connect(db_path: Path) -> sqlite3.Connection:
    global _vec_available
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    loaded = _try_load_vec(conn)
    if _vec_available is None:
        _vec_available = loaded
    return conn


def get_embed_dim(conn: sqlite3.Connection) -> int:
    """Return the active vector dimension stored in settings (defaults to EMBED_DIM)."""
    try:
        stored = get_setting(conn, "embed_dim")
        if stored:
            dim = int(stored)
            if dim > 0:
                return dim
    except (sqlite3.OperationalError, ValueError):
        pass
    return EMBED_DIM


def _create_vec_tables(conn: sqlite3.Connection, dim: int | None = None) -> None:
    """Create vec0 virtual tables. No-op when the extension is unavailable."""
    if not vec_available():
        return
    vec_dim = dim if (isinstance(dim, int) and dim > 0) else get_embed_dim(conn)
    conn.executescript(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS vec_documents USING vec0(
          document_id INTEGER PRIMARY KEY,
          embedding   FLOAT[{vec_dim}]
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS vec_transactions USING vec0(
          transaction_id INTEGER PRIMARY KEY,
          embedding      FLOAT[{vec_dim}]
        );
        """
    )
    conn.commit()


def current_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return row["v"] if row and row["v"] is not None else 0
    except sqlite3.OperationalError:
        return 0  # schema_version itself does not exist yet


def _migration_files() -> list[tuple[int, Path]]:
    files = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        match = re.match(r"^(\d+)_", path.name)
        if match:
            files.append((int(match.group(1)), path))
    return sorted(files)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations in order. Idempotent. Returns the new version."""
    version = current_version(conn)
    for number, path in _migration_files():
        if number <= version:
            continue
        log.info("applying migration %s", path.name)
        try:
            conn.executescript(path.read_text(encoding="utf-8"))
            conn.commit()
        except sqlite3.OperationalError as exc:
            # ALTER TABLE ADD COLUMN is not idempotent in SQLite. If a partial
            # run already added the columns, move the version forward instead
            # of failing every subsequent startup.
            if "duplicate column name" in str(exc).lower():
                log.warning("migration %s already partially applied; continuing", path.name)
                conn.rollback()
                conn.execute("INSERT OR IGNORE INTO schema_version(version) VALUES (?)", (number,))
                conn.commit()
            else:
                raise
    _create_vec_tables(conn)
    version = current_version(conn)
    log.info("schema_version = %s", version)
    return version


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')",
        (key, value),
    )
    conn.commit()


def reset_vector_space(conn: sqlite3.Connection, dim: int | None = None) -> None:
    """Drop and rebuild vector tables. Used when the embedding model or dimension changes.

    Only vectors are destroyed. Extracted tax data is never touched.
    """
    vec_dim = dim if (isinstance(dim, int) and dim > 0) else get_embed_dim(conn)
    set_setting(conn, "embed_dim", str(vec_dim))
    conn.execute("DELETE FROM document_embeddings_meta")
    conn.execute("DELETE FROM transaction_embeddings_meta")
    if vec_available():
        conn.execute("DROP TABLE IF EXISTS vec_documents")
        conn.execute("DROP TABLE IF EXISTS vec_transactions")
        conn.commit()
        _create_vec_tables(conn, dim=vec_dim)
    conn.commit()
    log.info("vector space reset (dim=%s)", vec_dim)
