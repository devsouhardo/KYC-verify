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
    def list_sessions(
        self, customer_id: str, status: str | None, limit: int,
        *, live: bool | None = None, before_created: str | None = None,
    ) -> list[dict]: ...
    def list_events(
        self, customer_id: str, live: bool, limit: int, before_created: str | None = None
    ) -> list[dict]: ...
    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]: ...
    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None: ...
    def sweep_sessions(
        self, *, before_epoch: float, statuses: list[str] | None = None,
        live: bool | None = None, unerased: bool = False, limit: int = 500,
    ) -> list[dict]: ...
    def rate_count(self, key: str, window: int, n: int = 1) -> int: ...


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

    def list_sessions(
        self, customer_id: str, status: str | None, limit: int,
        *, live: bool | None = None, before_created: str | None = None,
    ) -> list[dict]:
        rows = [
            dict(s)
            for s in self._data.get("sessions", {}).values()
            if s["customer_id"] == customer_id
            and (status is None or s["status"] == status)
            and (live is None or s.get("live", True) == live)
            and (before_created is None or s["created_at"] < before_created)
        ]
        rows.sort(key=lambda s: s["created_at"], reverse=True)
        return rows[:limit]

    def list_events(self, customer_id: str, live: bool, limit: int, before_created: str | None = None) -> list[dict]:
        rows = [
            dict(e)
            for e in self._data.get("events", {}).values()
            if e["customer_id"] == customer_id
            and e.get("live", True) == live
            and (before_created is None or e["created_at"] < before_created)
        ]
        rows.sort(key=lambda e: e["created_at"], reverse=True)
        return rows[:limit]

    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]:
        return [dict(v) for v in self._data.get(collection, {}).values() if v.get("customer_id") == customer_id]

    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None:
        key = f"{customer_id}_{time.strftime('%Y%m')}"
        with self._lock:
            doc = self._data.setdefault("usage", {}).setdefault(key, {})
            doc[field] = doc.get(field, 0) + n

    def sweep_sessions(
        self, *, before_epoch: float, statuses: list[str] | None = None,
        live: bool | None = None, unerased: bool = False, limit: int = 500,
    ) -> list[dict]:
        rows = [
            dict(s)
            for s in self._data.get("sessions", {}).values()
            if s["expires_at_epoch"] < before_epoch
            and (statuses is None or s["status"] in statuses)
            and (live is None or s.get("live", True) == live)
            and not (unerased and s.get("erased"))
        ]
        return rows[:limit]

    def rate_count(self, key: str, window: int, n: int = 1) -> int:
        with self._lock:
            doc = self._data.setdefault("rateLimits", {}).setdefault(f"{key}_{window}", {"n": 0})
            doc["n"] += n
            return doc["n"]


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

    def list_sessions(
        self, customer_id: str, status: str | None, limit: int,
        *, live: bool | None = None, before_created: str | None = None,
    ) -> list[dict]:
        q = self._db.collection("sessions").where("customer_id", "==", customer_id)
        if status:
            q = q.where("status", "==", status)
        if live is not None:
            q = q.where("live", "==", live)
        if before_created:
            q = q.where("created_at", "<", before_created)
        q = q.order_by("created_at", direction=self._fs.Query.DESCENDING).limit(limit)
        return [d.to_dict() for d in q.stream()]

    def list_events(self, customer_id: str, live: bool, limit: int, before_created: str | None = None) -> list[dict]:
        q = self._db.collection("events").where("customer_id", "==", customer_id).where("live", "==", live)
        if before_created:
            q = q.where("created_at", "<", before_created)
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

    def sweep_sessions(
        self, *, before_epoch: float, statuses: list[str] | None = None,
        live: bool | None = None, unerased: bool = False, limit: int = 500,
    ) -> list[dict]:
        # Cron sweeps (firestore.indexes.json carries the composites). The
        # `erased == False` filter needs the field present: sessions are
        # created with it since the sweep landed; older docs are skipped.
        q = self._db.collection("sessions").where("expires_at_epoch", "<", before_epoch)
        if statuses is not None:
            q = q.where("status", "in", statuses)
        if live is not None:
            q = q.where("live", "==", live)
        if unerased:
            q = q.where("erased", "==", False)
        return [d.to_dict() for d in q.limit(limit).stream()]

    def rate_count(self, key: str, window: int, n: int = 1) -> int:
        """Shared fixed-window counter (rate limiting across instances).
        Blind increment + read = 2 small in-region RPCs; expireAt is reaped by
        the Firestore TTL policy (infra/terraform)."""
        from datetime import datetime, timedelta, timezone

        ref = self._db.collection("rateLimits").document(f"{key}_{window}")
        ref.set({"n": self._fs.Increment(n), "expireAt": datetime.now(timezone.utc) + timedelta(hours=1)}, merge=True)
        snap = ref.get()
        return (snap.to_dict() or {}).get("n", n)


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = MemoryStore() if settings().local else FirestoreStore()
    return _store
