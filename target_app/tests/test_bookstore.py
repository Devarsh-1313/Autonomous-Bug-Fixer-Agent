"""
BookStore API test suite — 24 tests, ~8 currently failing (covering all 6 planted bugs).

Bugs under test:
  BUG #1  off-by-one in top_books loop
  BUG #2  missing input validation (empty username / password)
  BUG #3  incorrect async handling in stats_summary
  BUG #4  data transformation — category field always empty
  BUG #5  SQL injection in auth token
  BUG #6  resource leak — DB connection never closed
"""

import threading

import pytest


# ═══════════════════════════════════════════════════════
# Auth & Registration
# ═══════════════════════════════════════════════════════

def test_register_new_user(client):
    r = client.post("/users/register", json={"username": "bob", "password": "bob123"})
    assert r.status_code == 201
    assert "token" in r.json()


def test_register_duplicate_user(client):
    client.post("/users/register", json={"username": "bob", "password": "bob123"})
    r = client.post("/users/register", json={"username": "bob", "password": "other"})
    assert r.status_code == 409


def test_login_valid(client):
    r = client.post("/users/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    assert r.json()["token"] == "admin-token-xyz"


def test_login_invalid(client):
    r = client.post("/users/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401


# BUG #2 — empty username/password must be rejected with 422
def test_register_empty_username_rejected(client):
    r = client.post("/users/register", json={"username": "", "password": "pass123"})
    assert r.status_code == 422, (
        f"Expected 422 Unprocessable Entity, got {r.status_code}. "
        "Empty usernames should be rejected by input validation."
    )


def test_register_empty_password_rejected(client):
    r = client.post("/users/register", json={"username": "newuser", "password": ""})
    assert r.status_code == 422, (
        f"Expected 422 Unprocessable Entity, got {r.status_code}. "
        "Empty passwords should be rejected by input validation."
    )


def test_no_auth_header_returns_401(client):
    r = client.get("/orders")
    assert r.status_code == 401


# ═══════════════════════════════════════════════════════
# Books
# ═══════════════════════════════════════════════════════

def test_list_books_returns_all(client):
    r = client.get("/books")
    assert r.status_code == 200
    assert len(r.json()) == 10


def test_get_single_book(client):
    r = client.get("/books/1")
    assert r.status_code == 200
    assert r.json()["id"] == 1


def test_get_missing_book_returns_404(client):
    r = client.get("/books/9999")
    assert r.status_code == 404


# BUG #4 — category field must carry the real value, not ""
def test_book_category_is_not_empty(client):
    r = client.get("/books/1")
    assert r.status_code == 200
    book = r.json()
    assert "category" in book, "Response must include a 'category' key"
    assert book["category"] != "", (
        f"category should not be empty — got {book['category']!r}. "
        "Check _row_to_book(): it must read row[5], not hardcode ''."
    )
    assert book["category"] in ("fiction", "nonfiction", "general"), (
        f"Unexpected category value: {book['category']!r}"
    )


# BUG #4 — filtering by category must return matching books
def test_list_books_filter_by_category(client):
    r = client.get("/books?category=fiction")
    assert r.status_code == 200
    books = r.json()
    assert len(books) > 0, "Should have some fiction books"
    bad = [b["category"] for b in books if b["category"] != "fiction"]
    assert not bad, (
        f"All returned books must have category='fiction'. "
        f"Got non-fiction categories: {bad}"
    )


def test_create_book_as_admin(client, admin_headers):
    r = client.post(
        "/books",
        json={"title": "New Book", "author": "Author X", "price": 25.0, "stock": 50, "category": "sci-fi"},
        headers=admin_headers,
    )
    assert r.status_code == 201
    assert r.json()["title"] == "New Book"


def test_create_book_as_non_admin_returns_403(client, alice_headers):
    r = client.post(
        "/books",
        json={"title": "X", "author": "Y", "price": 1.0},
        headers=alice_headers,
    )
    assert r.status_code == 403


# ═══════════════════════════════════════════════════════
# Orders
# ═══════════════════════════════════════════════════════

def test_create_order(client, alice_headers):
    r = client.post("/orders", json={"book_id": 1, "quantity": 2}, headers=alice_headers)
    assert r.status_code == 201
    data = r.json()
    assert data["quantity"] == 2
    assert data["total_price"] == pytest.approx(20.0)


def test_create_order_insufficient_stock(client, alice_headers):
    r = client.post("/orders", json={"book_id": 1, "quantity": 9999}, headers=alice_headers)
    assert r.status_code == 400


def test_list_orders(client, alice_headers):
    client.post("/orders", json={"book_id": 1, "quantity": 1}, headers=alice_headers)
    r = client.get("/orders", headers=alice_headers)
    assert r.status_code == 200
    assert len(r.json()) == 1


# ═══════════════════════════════════════════════════════
# Stats
# ═══════════════════════════════════════════════════════

# BUG #1 — top_books must return exactly `limit` entries
def test_top_books_returns_exact_limit(client):
    r = client.get("/stats/top-books?limit=5")
    assert r.status_code == 200
    data = r.json()
    assert data["count"] == 5, (
        f"Expected 5 books in top-books, got {data['count']}. "
        "Check top_books(): the loop uses range(len(rows)-1) — off-by-one."
    )
    assert len(data["top_books"]) == 5


# BUG #1 — also fails when limit == total rows
def test_top_books_full_limit(client):
    r = client.get("/stats/top-books?limit=10")
    assert r.status_code == 200
    data = r.json()
    assert data["count"] == 10, (
        f"Expected 10 books, got {data['count']}. Off-by-one in loop range."
    )


# BUG #3 — stats summary must return correct integer counts
def test_stats_summary_returns_correct_counts(client):
    r = client.get("/stats/summary")
    assert r.status_code == 200
    data = r.json()
    assert "total_users"  in data
    assert "total_books"  in data
    assert "total_orders" in data
    assert isinstance(data["total_books"], int),  "total_books must be an int"
    assert isinstance(data["total_users"], int),  "total_users must be an int"
    assert isinstance(data["total_orders"], int), "total_orders must be an int"
    assert data["total_books"]  == 10, f"Expected 10 books, got {data['total_books']}"
    assert data["total_users"]  == 2,  f"Expected 2 users, got {data['total_users']}"
    assert data["total_orders"] == 0,  f"Expected 0 orders, got {data['total_orders']}"


# ═══════════════════════════════════════════════════════
# Security  (BUG #5 — SQL injection)
# ═══════════════════════════════════════════════════════

def test_sql_injection_bypass_rejected(client):
    """A crafted token must NOT grant access."""
    malicious = "' OR '1'='1"
    r = client.get(
        "/orders",
        headers={"Authorization": f"Bearer {malicious}"},
    )
    assert r.status_code == 401, (
        f"SQL injection bypassed authentication! "
        f"Status={r.status_code}, body={r.text}. "
        "Use parameterised queries in get_current_user()."
    )


def test_sql_injection_drop_table_rejected(client):
    """DROP TABLE injection must not crash the app or return 200."""
    malicious = "x'; DROP TABLE users; --"
    r = client.get(
        "/orders",
        headers={"Authorization": f"Bearer {malicious}"},
    )
    assert r.status_code in (401, 422), (
        f"Expected 401 or 422, got {r.status_code}: {r.text}"
    )


# ═══════════════════════════════════════════════════════
# Resource leak  (BUG #6)
# ═══════════════════════════════════════════════════════

def test_no_connection_leak_under_load(client):
    """30 concurrent requests must all succeed — no connection starvation."""
    errors = []

    def _req():
        try:
            r = client.get("/books")
            if r.status_code != 200:
                errors.append(f"status={r.status_code}")
        except Exception as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=_req) for _ in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Errors under concurrent load: {errors}"


def test_repeated_requests_do_not_degrade(client):
    """10 sequential requests must all return 200 — no resource exhaustion."""
    for _ in range(10):
        r = client.get("/books")
        assert r.status_code == 200, "Request failed — possible connection leak"
