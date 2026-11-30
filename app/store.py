"""SQLite persistence: accumulated sold comps, saved searches (watches), seen listings, notifications.

Sold comps are kept forever and de-duplicated, so the app builds its own sales history over time.
That matters because eBay's sold-data API only reaches back 90 days, while we want a 1-year view.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Sale

SCHEMA = """
CREATE TABLE IF NOT EXISTS sales (
    key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    price REAL NOT NULL,
    shipping REAL,
    currency TEXT,
    sold_at TEXT,
    url TEXT,
    item_id TEXT,
    source TEXT,
    added_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sales_sold_at ON sales(sold_at);

CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    grader TEXT,
    grade TEXT,
    category TEXT DEFAULT '',
    max_price REAL,
    min_rating TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_checked TEXT,
    last_comp_refresh TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS seen_listings (
    watch_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    PRIMARY KEY (watch_id, item_id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read INTEGER NOT NULL DEFAULT 0,
    payload TEXT NOT NULL,
    UNIQUE (watch_id, item_id)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sale_key(s: Sale) -> str:
    if s.item_id:
        return f"{s.source}:{s.item_id}:{s.sold_at.date().isoformat() if s.sold_at else ''}"
    raw = f"{s.title}|{s.price}|{s.sold_at.isoformat() if s.sold_at else ''}"
    return "h:" + hashlib.sha1(raw.encode()).hexdigest()


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _exec(self, sql: str, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # ---------- sales ----------
    def add_sales(self, sales: list[Sale]) -> int:
        rows = [
            (sale_key(s), s.title, s.price, s.shipping, s.currency,
             s.sold_at.isoformat() if s.sold_at else None, s.url, s.item_id, s.source, _now())
            for s in sales if s.price > 0
        ]
        with self.lock:
            before = self.conn.total_changes
            self.conn.executemany(
                "INSERT OR IGNORE INTO sales (key,title,price,shipping,currency,sold_at,url,item_id,source,added_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            self.conn.commit()
            return self.conn.total_changes - before

    def sales_since(self, days: int) -> list[Sale]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = self._all("SELECT * FROM sales WHERE sold_at IS NULL OR sold_at >= ?", (since,))
        return [
            Sale(title=r["title"], price=r["price"], shipping=r["shipping"], currency=r["currency"] or "USD",
                 sold_at=datetime.fromisoformat(r["sold_at"]) if r["sold_at"] else None,
                 url=r["url"], item_id=r["item_id"], source=r["source"] or "unknown")
            for r in rows
        ]

    # ---------- watches ----------
    def add_watch(self, title: str, grader: str | None, grade: str | None, category: str = "",
                  max_price: float | None = None, min_rating: str | None = None) -> int:
        cur = self._exec(
            "INSERT INTO watches (title,grader,grade,category,max_price,min_rating,created_at) VALUES (?,?,?,?,?,?,?)",
            (title, grader, grade, category, max_price, min_rating, _now()))
        return int(cur.lastrowid)

    def list_watches(self, active_only: bool = False) -> list[dict]:
        sql = "SELECT w.*, (SELECT COUNT(*) FROM notifications n WHERE n.watch_id=w.id AND n.read=0) AS unread FROM watches w"
        if active_only:
            sql += " WHERE active=1"
        return self._all(sql + " ORDER BY id DESC")

    def get_watch(self, watch_id: int) -> dict | None:
        rows = self._all("SELECT * FROM watches WHERE id=?", (watch_id,))
        return rows[0] if rows else None

    def update_watch(self, watch_id: int, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE watches SET {cols} WHERE id=?", (*fields.values(), watch_id))

    def delete_watch(self, watch_id: int) -> None:
        self._exec("DELETE FROM watches WHERE id=?", (watch_id,))
        self._exec("DELETE FROM seen_listings WHERE watch_id=?", (watch_id,))
        self._exec("DELETE FROM notifications WHERE watch_id=?", (watch_id,))

    # ---------- seen listings ----------
    def unseen(self, watch_id: int, item_ids: list[str]) -> list[str]:
        if not item_ids:
            return []
        seen = {r["item_id"] for r in self._all(
            f"SELECT item_id FROM seen_listings WHERE watch_id=? AND item_id IN ({','.join('?' * len(item_ids))})",
            (watch_id, *item_ids))}
        return [i for i in item_ids if i not in seen]

    def mark_seen(self, watch_id: int, item_ids: list[str]) -> None:
        with self.lock:
            self.conn.executemany("INSERT OR IGNORE INTO seen_listings VALUES (?,?,?)",
                                  [(watch_id, i, _now()) for i in item_ids])
            self.conn.commit()

    # ---------- notifications ----------
    def add_notification(self, watch_id: int, item_id: str, payload: dict) -> None:
        self._exec("INSERT OR IGNORE INTO notifications (watch_id,item_id,created_at,payload) VALUES (?,?,?,?)",
                   (watch_id, item_id, _now(), json.dumps(payload, default=str)))

    def list_notifications(self, unread_only: bool = False, limit: int = 100) -> list[dict]:
        sql = ("SELECT n.*, w.title AS watch_title FROM notifications n LEFT JOIN watches w ON w.id=n.watch_id"
               + (" WHERE n.read=0" if unread_only else "") + " ORDER BY n.id DESC LIMIT ?")
        rows = self._all(sql, (limit,))
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def unread_count(self) -> int:
        return self._all("SELECT COUNT(*) AS c FROM notifications WHERE read=0")[0]["c"]

    def mark_read(self, ids: list[int] | None = None) -> None:
        if ids is None:
            self._exec("UPDATE notifications SET read=1")
        elif ids:
            self._exec(f"UPDATE notifications SET read=1 WHERE id IN ({','.join('?' * len(ids))})", ids)
