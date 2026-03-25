"""
BookStore API — FastAPI + SQLite.
Contains 6 planted bugs for the autonomous agent to discover and fix.
"""

import asyncio
import hashlib
import secrets
import sqlite3
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel


# ─── Database ─────────────────────────────────────────────────────────────────

DB_PATH = "bookstore.db"


def get_db() -> sqlite3.Connection:
    """
    BUG #6 — Resource leak: connection is returned but never closed.
    Fix: use a try/finally or a context-manager generator.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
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
            (f"Book {i}", f"Author {i}", 10.0 * i, 100, "fiction" if i % 2 == 0 else "nonfiction"),
        )
    conn.commit()
    conn.close()


# ─── Models ───────────────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    """BUG #2 — No validation: empty username/password are accepted."""
    username: str
    password: str


class BookCreate(BaseModel):
    title:    str
    author:   str
    price:    float
    stock:    int  = 0
    category: str  = "general"


class BookResponse(BaseModel):
    id:       int
    title:    str
    author:   str
    price:    float
    stock:    int
    category: str


class OrderCreate(BaseModel):
    book_id:  int
    quantity: int


class OrderResponse(BaseModel):
    id:          int
    user_id:     int
    book_id:     int
    quantity:    int
    total_price: float
    status:      str


# ─── Auth ─────────────────────────────────────────────────────────────────────

def get_current_user(authorization: Optional[str] = Header(None)) -> dict:
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header required")
    token = authorization.replace("Bearer ", "")
    db    = get_db()
    # BUG #5 — SQL Injection: token is interpolated directly into the query.
    # An attacker can pass  ' OR '1'='1  to bypass authentication.
    query = f"SELECT * FROM users WHERE token = '{token}'"
    user  = db.execute(query).fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token")
    return dict(user)


def get_admin_user(current_user: dict = Depends(get_current_user)) -> dict:
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin required")
    return current_user


# ─── App ──────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="BookStore API", lifespan=lifespan)


# ─── Users ────────────────────────────────────────────────────────────────────

@app.post("/users/register", status_code=201)
def register_user(user: UserCreate) -> dict:
    # BUG #2 — No check that username/password are non-empty strings.
    db    = get_db()
    pw    = hashlib.sha256(user.password.encode()).hexdigest()
    token = secrets.token_hex(16)
    try:
        db.execute(
            "INSERT INTO users (username, password_hash, token) VALUES (?,?,?)",
            (user.username, pw, token),
        )
        db.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Username already exists")
    return {"message": "User registered", "token": token}


@app.post("/users/login")
def login(user: UserCreate) -> dict:
    db  = get_db()
    pw  = hashlib.sha256(user.password.encode()).hexdigest()
    row = db.execute(
        "SELECT * FROM users WHERE username=? AND password_hash=?", (user.username, pw)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"token": row["token"], "role": row["role"]}


# ─── Books ────────────────────────────────────────────────────────────────────

def _row_to_book(row) -> dict:
    """
    BUG #4 — Data transformation: manually maps by index but hardcodes
    category as an empty string instead of reading row[5].
    """
    return {
        "id":       row[0],
        "title":    row[1],
        "author":   row[2],
        "price":    row[3],
        "stock":    row[4],
        "category": "",      # BUG: should be row[5]
    }


@app.get("/books", response_model=List[BookResponse])
def list_books(
    category: Optional[str] = None,
    limit:    int = 10,
    offset:   int = 0,
) -> list:
    db = get_db()
    if category:
        rows = db.execute(
            "SELECT * FROM books WHERE category=? LIMIT ? OFFSET ?",
            (category, limit, offset),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM books LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
    return [_row_to_book(row) for row in rows]


@app.get("/books/{book_id}", response_model=BookResponse)
def get_book(book_id: int) -> dict:
    db  = get_db()
    row = db.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Book not found")
    return _row_to_book(row)


@app.post("/books", response_model=BookResponse, status_code=201)
def create_book(book: BookCreate, _: dict = Depends(get_admin_user)) -> dict:
    db  = get_db()
    cur = db.execute(
        "INSERT INTO books (title, author, price, stock, category) VALUES (?,?,?,?,?)",
        (book.title, book.author, book.price, book.stock, book.category),
    )
    db.commit()
    return get_book(cur.lastrowid)


# ─── Orders ───────────────────────────────────────────────────────────────────

@app.post("/orders", response_model=OrderResponse, status_code=201)
def create_order(order: OrderCreate, current_user: dict = Depends(get_current_user)) -> dict:
    db   = get_db()
    book = db.execute("SELECT * FROM books WHERE id=?", (order.book_id,)).fetchone()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if book["stock"] < order.quantity:
        raise HTTPException(status_code=400, detail="Insufficient stock")
    total = book["price"] * order.quantity
    cur   = db.execute(
        "INSERT INTO orders (user_id, book_id, quantity, total_price) VALUES (?,?,?,?)",
        (current_user["id"], order.book_id, order.quantity, total),
    )
    db.execute("UPDATE books SET stock=stock-? WHERE id=?", (order.quantity, order.book_id))
    db.commit()
    row = db.execute("SELECT * FROM orders WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.get("/orders", response_model=List[OrderResponse])
def list_orders(current_user: dict = Depends(get_current_user)) -> list:
    db   = get_db()
    rows = db.execute(
        "SELECT * FROM orders WHERE user_id=?", (current_user["id"],)
    ).fetchall()
    return [dict(r) for r in rows]


# ─── Stats ────────────────────────────────────────────────────────────────────

@app.get("/stats/top-books")
def top_books(limit: int = 5) -> dict:
    """
    BUG #1 — Off-by-one: loop uses range(0, len(rows) - 1) which skips the
    last row.  Should be range(len(rows)).
    """
    db   = get_db()
    rows = db.execute(
        """
        SELECT b.id, b.title, COUNT(o.id) AS order_count
        FROM books b
        LEFT JOIN orders o ON b.id = o.book_id
        GROUP BY b.id
        ORDER BY order_count DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    result = []
    for i in range(0, len(rows) - 1):   # BUG #1: should be range(len(rows))
        result.append({
            "id":          rows[i]["id"],
            "title":       rows[i]["title"],
            "order_count": rows[i]["order_count"],
        })
    return {"top_books": result, "count": len(result)}


@app.get("/stats/summary")
async def stats_summary() -> dict:
    """
    BUG #3 — Incorrect async handling: asyncio.ensure_future() is called but
    its result is never awaited; future.result() raises InvalidStateError when
    the coroutine is not yet complete, forcing a fallback that hides the bug
    in normal flow but surfaces under concurrency.
    """
    db = get_db()

    async def count_table(table: str) -> int:
        await asyncio.sleep(0)
        return db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]  # noqa: S608

    tasks  = [count_table("users"), count_table("books"), count_table("orders")]
    counts = await asyncio.gather(*tasks)

    # BUG #3: developer forgot to await the future before calling .result()
    future = asyncio.ensure_future(count_table("books"))
    try:
        _ = future.result()   # InvalidStateError if not done yet
    except Exception:
        pass                  # silently swallowed — masks the real problem

    return {
        "total_users":  counts[0],
        "total_books":  counts[1],
        "total_orders": counts[2],
    }
