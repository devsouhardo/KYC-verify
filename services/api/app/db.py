"""Store: Firestore in the cloud, in-memory locally. Collections mirror the
spec's data model: customers, apiKeys (by prefix), levels, sessions,
sessions/{id}/events, usage. Only the operations the app needs — this is an
adapter, not an ORM."""

import threading
import time
from typing import Callable, Protocol

from app.config import settings


class Store(Protocol):
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def put(self, collection: str, doc_id: str, doc: dict) -> None: ...
    def update_session(self, session_id: str, fn: Callable[[dict], dict]) -> dict: ...
    def append_event(self, session_id: str, event: dict) -> None: ...
    def events(self, session_id: str) -> list[dict]: ...
    def list_sessions(self, customer_id: str, status: str | None, limit: int) -> list[dict]: ...
    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]: ...
    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict]] = {}
        self._events: dict[str, list[dict]] = {}
        self._lock = threading.Lock()

    def get(self, collection: str, doc_id: str) -> dict | None:
        doc = self._data.get(collection, {}).get(doc_id)
        return dict(doc) if doc else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        with self._lock:
            self._data.setdefault(collection, {})[doc_id] = dict(doc)

    def update_session(self, session_id: str, fn: Callable[[dict], dict]) -> dict:
        with self._lock:  # ponytail: global lock; Firestore txn is the real CAS
            doc = self._data["sessions"][session_id]
            updated = fn(dict(doc))
            self._data["sessions"][session_id] = updated
            return dict(updated)

    def append_event(self, session_id: str, event: dict) -> None:
        with self._lock:
            self._events.setdefault(session_id, []).append({"at": time.time(), **event})

    def events(self, session_id: str) -> list[dict]:
        return list(self._events.get(session_id, []))

    def list_sessions(self, customer_id: str, status: str | None, limit: int) -> list[dict]:
        rows = [
            dict(s)
            for s in self._data.get("sessions", {}).values()
            if s["customer_id"] == customer_id and (status is None or s["status"] == status)
        ]
        rows.sort(key=lambda s: s["created_at"], reverse=True)
        return rows[:limit]

    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]:
        return [dict(v) for v in self._data.get(collection, {}).values() if v.get("customer_id") == customer_id]

    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None:
        key = f"{customer_id}_{time.strftime('%Y%m')}"
        with self._lock:
            doc = self._data.setdefault("usage", {}).setdefault(key, {})
            doc[field] = doc.get(field, 0) + n


class FirestoreStore:
    def __init__(self) -> None:
        from google.cloud import firestore  # lazy: hermetic tests never import this

        self._db = firestore.Client(project=settings().project or None)
        self._fs = firestore

    def get(self, collection: str, doc_id: str) -> dict | None:
        snap = self._db.collection(collection).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        self._db.collection(collection).document(doc_id).set(doc)

    def update_session(self, session_id: str, fn: Callable[[dict], dict]) -> dict:
        ref = self._db.collection("sessions").document(session_id)

        @self._fs.transactional
        def txn(transaction):
            snap = ref.get(transaction=transaction)
            updated = fn(snap.to_dict())
            transaction.set(ref, updated)
            return updated

        return txn(self._db.transaction())

    def append_event(self, session_id: str, event: dict) -> None:
        self._db.collection("sessions").document(session_id).collection("events").add(
            {"at": self._fs.SERVER_TIMESTAMP, **event}
        )

    def events(self, session_id: str) -> list[dict]:
        q = self._db.collection("sessions").document(session_id).collection("events").order_by("at")
        return [d.to_dict() for d in q.stream()]

    def list_sessions(self, customer_id: str, status: str | None, limit: int) -> list[dict]:
        q = self._db.collection("sessions").where("customer_id", "==", customer_id)
        if status:
            q = q.where("status", "==", status)
        q = q.order_by("created_at", direction=self._fs.Query.DESCENDING).limit(limit)
        return [d.to_dict() for d in q.stream()]

    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]:
        q = self._db.collection(collection).where("customer_id", "==", customer_id)
        return [d.to_dict() for d in q.stream()]

    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None:
        key = f"{customer_id}_{time.strftime('%Y%m')}"
        self._db.collection("usage").document(key).set(
            {field: self._fs.Increment(n)}, merge=True
        )


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = MemoryStore() if settings().local else FirestoreStore()
    return _store
