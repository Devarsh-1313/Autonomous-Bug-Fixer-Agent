"""
conftest.py — shared pytest fixtures.

Every test gets a fresh temporary SQLite database via monkeypatching,
so tests never interfere with each other or with the real bookstore.db.
"""

import hashlib
import sqlite3

import pytest
from fastapi.testclient import TestClient


# ── DB bootstrap helper ───────────────────────────────────────────────────────

def _bootstrap(db_path: str) -> None:
    """Create schema and seed data in db_path."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            username      TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role          TEXT DEFAULT 'user',
            token         TEXT
        );
        CREATE TABLE IF NOT EXISTS books (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            title    TEXT NOT NULL,
            author   TEXT NOT NULL,
            price    REAL NOT NULL,
            stock    INTEGER DEFAULT 0,
            category TEXT DEFAULT 'general'
        );
        CREATE TABLE IF NOT EXISTS orders (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            book_id     INTEGER NOT NULL,
            quantity    INTEGER NOT NULL,
            total_price REAL NOT NULL,
            status      TEXT DEFAULT 'pending',
            created_at  TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    c.execute(
        "INSERT OR IGNORE INTO users (username, password_hash, role, token) VALUES (?,?,?,?)",
        ("admin", hashlib.sha256("admin123".encode()).hexdigest(), "admin", "admin-token-xyz"),
    )
    c.execute(
        "INSERT OR IGNORE INTO users (username, password_hash, role, token) VALUES (?,?,?,?)",
        ("alice", hashlib.sha256("alice123".encode()).hexdigest(), "user", "alice-token-abc"),
    )
    for i in range(1, 11):
        c.execute(
            "INSERT OR IGNORE INTO books (title, author, price, stock, category) VALUES (?,?,?,?,?)",
            (
                f"Book {i}",
                f"Author {i}",
                10.0 * i,
                100,
                "fiction" if i % 2 == 0 else "nonfiction",
            ),
        )
    conn.commit()
    conn.close()


# ── Autouse fixture — isolates every test ─────────────────────────────────────

@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """
    Point the app at a fresh temp database for every single test.
    Monkeypatches both DB_PATH and get_db so the app never touches the real file.
    """
    db_file = str(tmp_path / "test.db")

    # Patch the module-level DB_PATH string
    import target_app.main as m
    monkeypatch.setattr(m, "DB_PATH", db_file)

    # Patch get_db to always open the temp file
    def _get_db():
        conn = sqlite3.connect(db_file)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(m, "get_db", _get_db)

    # Patch init_db so the lifespan event also uses the temp file
    def _init_db():
        _bootstrap(db_file)

    monkeypatch.setattr(m, "init_db", _init_db)

    # Seed the database before the test runs
    _bootstrap(db_file)
    yield


# ── Reusable client / header fixtures ─────────────────────────────────────────

@pytest.fixture
def client():
    from target_app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_headers():
    return {"Authorization": "Bearer admin-token-xyz"}


@pytest.fixture
def alice_headers():
    return {"Authorization": "Bearer alice-token-abc"}
