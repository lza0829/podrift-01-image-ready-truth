from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app import config

_DEFAULT_DB_PATH = config.DB_PATH
# Retained as a patch seam for fixtures written against the old module constant.
DB_PATH = _DEFAULT_DB_PATH


def database_path() -> Path | str:
    """Resolve the DB path at call time so test fixtures can override it."""
    raw = os.environ.get("PODRIFT_DB")
    if raw:
        return Path(raw)

    # Support both monkeypatch targets: app.db.DB_PATH and app.config.DB_PATH.
    if DB_PATH != _DEFAULT_DB_PATH:
        return DB_PATH if isinstance(DB_PATH, Path) else Path(DB_PATH)
    return config.DB_PATH


def connect() -> sqlite3.Connection:
    path = database_path()
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    # autocommit mode + explicit BEGIN gives us one clear transaction boundary.
    conn = sqlite3.connect(
        str(path),
        check_same_thread=False,
        timeout=30.0,
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        # WAL lets readers inspect the last committed stamp while a writer is
        # committing, without reading a half-written readiness decision.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.DatabaseError:
        # Some temporary/network filesystems do not support WAL; rollback DB is
        # still correct because all write paths use BEGIN IMMEDIATE.
        pass
    return conn


@contextmanager
def db(write: bool = True):
    conn = connect()
    try:
        # This small application has one readiness truth. Taking the write lock
        # before reading image/order state makes concurrent pull and start
        # requests linearizable instead of allowing a check-then-write race.
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        if conn.in_transaction:
            conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS images (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          tag TEXT NOT NULL,
          pull_state TEXT NOT NULL,
          layers_done INTEGER NOT NULL DEFAULT 0,
          layers_total INTEGER NOT NULL DEFAULT 4,
          ready_at TEXT
        );
        CREATE TABLE IF NOT EXISTS pods (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          image_id INTEGER,
          run_state TEXT NOT NULL,
          sidecar TEXT,
          cpu_quota REAL NOT NULL DEFAULT 1.0,
          mem_quota_mb INTEGER NOT NULL DEFAULT 512,
          FOREIGN KEY(image_id) REFERENCES images(id)
        );
        CREATE TABLE IF NOT EXISTS start_orders (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          target_image_id INTEGER,
          decision_ready_at TEXT,
          status TEXT NOT NULL,
          note TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(pod_id) REFERENCES pods(id),
          FOREIGN KEY(target_image_id) REFERENCES images(id)
        );
        CREATE TABLE IF NOT EXISTS probes (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL UNIQUE,
          color TEXT NOT NULL,
          fail_streak INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        CREATE TABLE IF NOT EXISTS quotas (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          cpu_used REAL NOT NULL,
          cpu_limit REAL NOT NULL,
          mem_used_mb INTEGER NOT NULL,
          mem_limit_mb INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS restart_policy (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          mode TEXT NOT NULL,
          backoff_sec INTEGER NOT NULL DEFAULT 5
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_start_orders_pod_id_id
          ON start_orders(pod_id, id);
        CREATE INDEX IF NOT EXISTS idx_start_orders_target_image
          ON start_orders(target_image_id);
        CREATE INDEX IF NOT EXISTS idx_pods_image_id
          ON pods(image_id);
        """
    )

    # Lightweight migrations for databases created before the decision snapshot.
    order_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(start_orders)")
    }
    if "decision_ready_at" not in order_columns:
        conn.execute("ALTER TABLE start_orders ADD COLUMN decision_ready_at TEXT")

    normalize_materialized_readiness(conn)


def normalize_materialized_readiness(conn: sqlite3.Connection, image_id: int | None = None) -> None:
    """Align derived columns with the selected source of truth: images.ready_at.

    This deliberately never computes or writes ready_at from events or layer
    percentages. ready_at is the materialized truth; pull_state/layer columns
    are display projections and may be repaired to match it.
    """
    def normalize(sql_prefix: str, extra_conditions: list[str]) -> None:
        conditions = list(extra_conditions)
        params: tuple = ()
        if image_id is not None:
            conditions.insert(0, "id = ?")
            params = (image_id,)
        where = " WHERE " + " AND ".join(conditions)
        conn.execute(sql_prefix + where, params)

    normalize(
        """
        UPDATE images
        SET pull_state = '已就绪',
            layers_done = layers_total
        """,
        [
            "ready_at IS NOT NULL",
            "(pull_state != '已就绪' OR layers_done != layers_total)",
        ],
    )

    normalize(
        """
        UPDATE images
        SET pull_state = '拉取中'
        """,
        ["ready_at IS NULL", "pull_state = '已就绪'"],
    )

    normalize(
        """
        UPDATE images
        SET layers_done = layers_total
        """,
        ["layers_done > layers_total"],
    )
