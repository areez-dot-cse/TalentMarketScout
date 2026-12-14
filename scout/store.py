"""Long-term memory: user preferences in a LangGraph SqliteStore (one local file, no server)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional

from langgraph.store.base import BaseStore
from langgraph.store.sqlite import SqliteStore

PREFS_KEY = "preferences"


def open_store(path: str) -> SqliteStore:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    store = SqliteStore(conn)
    store.setup()
    return store


def _namespace(user_id: str) -> tuple[str, str]:
    return ("prefs", user_id or "anonymous")


def load_prefs(store: Optional[BaseStore], user_id: str) -> dict[str, Any]:
    if store is None:
        return {}
    item = store.get(_namespace(user_id), PREFS_KEY)
    return dict(item.value) if item else {}


def save_prefs(store: Optional[BaseStore], user_id: str, updates: dict[str, Any]) -> None:
    if store is None or not updates:
        return
    prefs = load_prefs(store, user_id)
    prefs.update(updates)
    store.put(_namespace(user_id), PREFS_KEY, prefs)
