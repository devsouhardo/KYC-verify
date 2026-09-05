"""Store: Cloud SQL Postgres in the cloud (IAM connector or DSN), in-memory
locally. Collections mirror the spec's data model: customers, apiKeys (by
prefix), levels, sessions, sessions/{id}/events, usage. Only the operations
the app needs — this is an adapter, not an ORM. Callers see the historical
document shape; SQLStore maps docs to relational rows at the boundary."""

import json
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Protocol

from app.config import settings


class Store(Protocol):
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def put(self, collection: str, doc_id: str, doc: dict) -> None: ...
    def update_session(self, session_id: str, fn: Callable[[dict], dict]) -> dict: ...
    def append_event(self, session_id: str, event: dict) -> None: ...
    def events(self, session_id: str) -> list[dict]: ...
    # before_created/before_id are one cursor in two parts: everything ordered
    # strictly before (created_at, id). created_at alone is not a cursor — see
    # _before() for what goes wrong when two rows share a timestamp.
    def list_sessions(
        self, customer_id: str, status: str | None, limit: int,
        *, live: bool | None = None, before_created: str | None = None, before_id: str | None = None,
    ) -> list[dict]: ...
    def list_events(
        self, customer_id: str, live: bool, limit: int, before_created: str | None = None,
        *, before_id: str | None = None,
    ) -> list[dict]: ...
    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]: ...
    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None: ...
    def billing_tenants(self) -> list[dict]: ...
    def sweep_sessions(
        self, *, before_epoch: float, statuses: list[str] | None = None,
        live: bool | None = None, unerased: bool = False, limit: int = 500,
    ) -> list[dict]: ...
    def rate_count(self, key: str, window: int, n: int = 1) -> int: ...
    def next_status_index(self) -> int: ...
    def revoked_status_indexes(self, start: int, count: int) -> list[int]: ...
    def velocity_counts(
        self, customer_id: str, *, live: bool, exclude_session: str, since_h: int,
        device_hash: str, ip_hash: str, id_number_key: str,
    ) -> dict[str, int]: ...
    def refresh_analytics(self) -> int: ...
    def analytics(self, customer_id: str, since: date, metric: str) -> list[dict]: ...
    def load_watchlist(self, list_name: str, version: str, entries: list[dict]) -> dict: ...
    def watchlist_status(self) -> list[dict]: ...
    def search_watchlist(self, tokens: list[str], limit: int = 200) -> list[dict]: ...


def _page_key(row: dict) -> tuple[str, str]:
    """The total order every paged listing is read in: newest first, ties
    broken by id.

    created_at is minted with microsecond precision so that it rarely ties, but
    rarely is not never — two sessions created in the same microsecond are one
    burst away, and the timestamp is only as fine as the clock behind it."""
    return row["created_at"], row["id"]


def _before(row: dict, before_created: str | None, before_id: str | None) -> bool:
    """Is `row` strictly past the cursor?

    Ordering by created_at alone and paging with `created_at < cursor` loses a
    row whenever two of them share a timestamp across a page boundary: the last
    row of a page sets the cursor, and its twin — which the next query would
    have to return — is excluded by the same strict comparison that excludes
    the row already seen. Comparing the whole ordering key instead makes every
    row's position unique, so the boundary can only ever fall between two
    rows."""
    if before_created is None:
        return True
    if before_id is None:  # cursors minted before the id half existed
        return row["created_at"] < before_created
    return _page_key(row) < (before_created, before_id)


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict]] = {}
        self._events: dict[str, list[dict]] = {}
        self._analytics: dict[str, list[dict]] = {}
        # Stands in for the vc_status_list_index sequence (G6.3). A process
        # counter is enough: the in-memory store is one process by definition.
        self._status_index = 0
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
        *, live: bool | None = None, before_created: str | None = None, before_id: str | None = None,
    ) -> list[dict]:
        rows = [
            dict(s)
            for s in self._data.get("sessions", {}).values()
            if s["customer_id"] == customer_id
            and (status is None or s["status"] == status)
            and (live is None or s.get("live", True) == live)
            and _before(s, before_created, before_id)
        ]
        rows.sort(key=_page_key, reverse=True)
        return rows[:limit]

    def list_events(
        self, customer_id: str, live: bool, limit: int, before_created: str | None = None,
        *, before_id: str | None = None,
    ) -> list[dict]:
        rows = [
            dict(e)
            for e in self._data.get("events", {}).values()
            if e["customer_id"] == customer_id
            and e.get("live", True) == live
            and _before(e, before_created, before_id)
        ]
        rows.sort(key=_page_key, reverse=True)
        return rows[:limit]

    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]:
        return [dict(v) for v in self._data.get(collection, {}).values() if v.get("customer_id") == customer_id]

    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None:
        key = f"{customer_id}_{time.strftime('%Y%m')}"
        with self._lock:
            doc = self._data.setdefault("usage", {}).setdefault(key, {})
            doc[field] = doc.get(field, 0) + n

    def billing_tenants(self) -> list[dict]:
        with self._lock:
            return [
                {"id": cid, "stripe_customer_id": doc["stripe_customer_id"], "plan": doc.get("plan", "starter")}
                for cid, doc in self._data.get("customers", {}).items()
                if doc.get("stripe_customer_id")
            ]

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

    def next_status_index(self) -> int:
        with self._lock:
            self._status_index += 1
            return self._status_index - 1

    def revoked_status_indexes(self, start: int, count: int) -> list[int]:
        return sorted(
            r["status_list_index"]
            for r in self._data.get("credentials", {}).values()
            if r["revoked"] and start <= r["status_list_index"] < start + count
        )

    def velocity_counts(
        self, customer_id: str, *, live: bool, exclude_session: str, since_h: int,
        device_hash: str, ip_hash: str, id_number_key: str,
    ) -> dict[str, int]:
        since = _iso(datetime.now(timezone.utc) - timedelta(hours=since_h))
        device = ip = id_number = 0
        for s in self._data.get("sessions", {}).values():
            if s["customer_id"] != customer_id or s["id"] == exclude_session or s.get("live", True) != live:
                continue
            # The ID-number repeat is deliberately unwindowed; the two rate
            # counts are not. Mirrors the SQL below — keep the two in step.
            if id_number_key and s.get("id_number_key") == id_number_key:
                id_number += 1
            if s["created_at"] < since:
                continue
            signals = s.get("signals") or {}
            if device_hash and signals.get("device_hash") == device_hash:
                device += 1
            if ip_hash and (signals.get("network") or {}).get("ip_hash") == ip_hash:
                ip += 1
        return {"device": device, "ip": ip, "id_number": id_number}

    def refresh_analytics(self) -> int:
        from app.analytics import memory_rollup

        with self._lock:
            sessions = [dict(row) for row in self._data.get("sessions", {}).values()]
            events = {key: [dict(event) for event in rows] for key, rows in self._events.items()}
        self._analytics = memory_rollup(sessions, events)
        return len(self._analytics["summary"])

    def analytics(self, customer_id: str, since, metric: str) -> list[dict]:
        from app.analytics import public_rows

        rows = self._analytics.get("summary" if metric == "latency" else metric, [])
        return public_rows(rows, customer_id, since, metric)

    def load_watchlist(self, list_name: str, version: str, entries: list[dict]) -> dict:
        with self._lock:
            table = self._data.setdefault("watchlistEntries", {})
            held = [k for k, r in table.items() if r["list"] == list_name]
            if held and table[held[0]]["load_version"] == version:
                return {"rows": len(held), "reloaded": False}
            rows = _prepare_watchlist(list_name, entries, len(held))
            for key in held:
                del table[key]
            now = _iso(datetime.now(timezone.utc))
            for e in rows:
                table[f"{list_name}:{e['entry_id']}"] = _watchlist_row(list_name, version, now, e)
            return {"rows": sum(1 for r in table.values() if r["list"] == list_name), "reloaded": True}

    def watchlist_status(self) -> list[dict]:
        out: dict[str, dict] = {}
        for r in self._data.get("watchlistEntries", {}).values():
            row = out.setdefault(r["list"], {
                "list": r["list"], "version": r["load_version"], "loaded_at": r["loaded_at"], "rows": 0,
            })
            row["rows"] += 1
        return sorted(out.values(), key=lambda r: r["list"])

    def search_watchlist(self, tokens: list[str], limit: int = 200) -> list[dict]:
        wanted = set(tokens)
        hits = []
        for r in self._data.get("watchlistEntries", {}).values():
            overlap = len(wanted & set(r["tokens"]))
            if overlap:
                hits.append((overlap, r))
        hits.sort(key=lambda h: (-h[0], h[1]["id"]))
        return [dict(r) for _, r in hits[:limit]]


# ---------- SQLStore doc <-> row mapping ----------
# One pair of functions per simple collection; sessions and usage are special
# (field normalization / counter rows) and live on SQLStore itself.

_ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(_ISO)


def _ts(s: str) -> datetime:
    fmt = _ISO if "." in s else "%Y-%m-%dT%H:%M:%SZ"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)


def _epoch_ts(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def _page(q, t, before_created: str | None, before_id: str | None):
    """Order a listing newest-first and apply the (created_at, id) cursor.

    The SQL half of _before(): same total order, same reason. Written as an OR
    rather than a row-value comparison so it reads the same on every engine the
    tests and the migrations job run against.

    ponytail: `sessions_list`/`events_list` are indexed on
    (customer_id, live, created_at DESC), so Postgres reads the index for the
    created_at half and sorts only within each timestamp group — incremental
    sort over ties that are almost always one row deep. Extend the indexes with
    `id DESC` the day a plan says otherwise."""
    from sqlalchemy import and_, or_

    if before_created is not None:
        cursor = _ts(before_created)
        q = q.where(
            t.c.created_at < cursor if before_id is None
            else or_(t.c.created_at < cursor, and_(t.c.created_at == cursor, t.c.id < before_id))
        )
    return q.order_by(t.c.created_at.desc(), t.c.id.desc())


def _customer_row(doc_id: str, doc: dict) -> dict:
    from app.billing import DEFAULT_PLAN

    return {
        "id": doc_id, "name": doc.get("name", ""),
        "redirect_domains": doc.get("redirect_domains", []),
        "retention_days": doc.get("retentionDays", 90),
        "monthly_cap": doc.get("monthly_cap"),
        "metadata": doc.get("metadata", {}),
        "compliance_jurisdictions": doc.get("compliance_jurisdictions", []),
        # G7.1. The column is NOT NULL with a default, so the doc omitting it
        # has to become the default here rather than a null the DDL rejects.
        "plan": doc.get("plan") or DEFAULT_PLAN,
        "stripe_customer_id": doc.get("stripe_customer_id"),
        "custom_domain": doc.get("custom_domain"),
        # G10.3 white-label theme; a JSONB blob like metadata (migration 0019).
        "theme": doc.get("theme", {}),
    }


def _customer_doc(r: dict) -> dict:
    doc = {"name": r["name"], "redirect_domains": list(r["redirect_domains"]), "retentionDays": r["retention_days"]}
    if r["monthly_cap"] is not None:
        doc["monthly_cap"] = r["monthly_cap"]
    if r["metadata"]:
        doc["metadata"] = r["metadata"]
    if r["compliance_jurisdictions"]:
        doc["compliance_jurisdictions"] = list(r["compliance_jurisdictions"])
    doc["plan"] = r["plan"]
    if r["stripe_customer_id"]:
        doc["stripe_customer_id"] = r["stripe_customer_id"]
    if r["custom_domain"]:
        doc["custom_domain"] = r["custom_domain"]
    if r["theme"]:
        doc["theme"] = dict(r["theme"])
    return doc


def _api_key_row(doc_id: str, doc: dict) -> dict:
    return {
        "prefix": doc_id, "customer_id": doc["customer_id"], "key_hash": doc["hash"],
        "live": doc["live"], "revoked": doc["revoked"], "scopes": doc.get("scopes", ["*"]),
    }


def _api_key_doc(r: dict) -> dict:
    return {
        "prefix": r["prefix"], "customer_id": r["customer_id"], "hash": r["key_hash"],
        "live": r["live"], "revoked": r["revoked"], "scopes": list(r["scopes"]),
    }


def _level_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "customer_id": doc.get("customer_id"), "name": doc.get("name", ""),
        "documents": doc.get("documents", []), "steps": doc.get("steps", ["document", "face"]),
        "thresholds": doc.get("thresholds", {}), "auto_approve": doc.get("auto_approve", True),
        "issue_credential": doc.get("issue_credential", False),
        "credential_claims": doc.get("credential_claims", []),
        "thresholds_updated": doc.get("thresholds_updated"),
    }


def _level_doc(r: dict) -> dict:
    doc = {
        "id": r["id"], "customer_id": r["customer_id"], "name": r["name"],
        "documents": list(r["documents"]), "steps": list(r["steps"]),
        "thresholds": r["thresholds"], "auto_approve": r["auto_approve"],
        "issue_credential": r["issue_credential"],
        "credential_claims": list(r["credential_claims"]),
    }
    if r["thresholds_updated"] is not None:
        doc["thresholds_updated"] = r["thresholds_updated"]
    return doc


def _webhook_key(doc_id: str) -> tuple[str, bool] | None:
    """webhookConfig/{cus}_{live|test}. Legacy env-less ids have no SQL row
    (the G0.7 migration folds them into both env rows) -> None."""
    for suffix, live in (("_live", True), ("_test", False)):
        if doc_id.endswith(suffix):
            return doc_id.removesuffix(suffix), live
    return None


def _event_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "customer_id": doc["customer_id"], "type": doc["type"],
        # Events predating the env split carry no live flag; readers default
        # it to True (list_events semantics), so the row does too.
        "live": doc.get("live", True), "created_at": _ts(doc["created_at"]), "data": doc.get("data", {}),
    }


def _event_doc(r: dict) -> dict:
    return {
        "id": r["id"], "customer_id": r["customer_id"], "type": r["type"],
        "live": r["live"], "created_at": _iso(r["created_at"]), "data": r["data"],
    }


def _file_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "customer_id": doc["customer_id"], "session_id": doc["session_id"],
        "bucket": doc["bucket"], "path": doc["path"],
    }


def _file_doc(r: dict) -> dict:
    return {"customer_id": r["customer_id"], "session_id": r["session_id"], "bucket": r["bucket"], "path": r["path"]}


def _idempotency_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "body_hash": doc["body_hash"], "response": doc["response"],
        "status": doc["status"], "at": _epoch_ts(doc["at"]),
    }


def _idempotency_doc(r: dict) -> dict:
    return {"body_hash": r["body_hash"], "response": r["response"], "status": r["status"], "at": r["at"].timestamp()}


_AUDIT_KNOWN = {"type", "customer_id", "at"}


def _audit_row(doc_id: str, doc: dict) -> dict:
    row = {
        "id": doc_id, "customer_id": doc.get("customer_id"), "type": doc["type"],
        "data": {k: v for k, v in doc.items() if k not in _AUDIT_KNOWN},
    }
    if doc.get("at"):
        row["at"] = _ts(doc["at"])
    return row


def _audit_doc(r: dict) -> dict:
    return {"type": r["type"], "customer_id": r["customer_id"], "at": _iso(r["at"]), **r["data"]}


def _outbox_row(doc_id: str, doc: dict) -> dict:
    return {"event_id": doc_id, "url": doc["url"], "signature": doc["signature"], "body": doc["body"]}


def _outbox_doc(r: dict) -> dict:
    return {"url": r["url"], "signature": r["signature"], "body": r["body"]}


def _risk_label_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "customer_id": doc["customer_id"], "session_id": doc["session_id"],
        "live": doc.get("live", True), "at": _ts(doc["at"]),
        "outcome": doc["outcome"], "auto_outcome": doc.get("auto_outcome", ""),
        "reasons": doc.get("reasons", []), "note": doc.get("note", ""),
        "risk_score": doc.get("risk_score"), "risk_flags": doc.get("risk_flags", []),
        "features": doc.get("features", {}),
    }


def _risk_label_doc(r: dict) -> dict:
    return {
        "id": r["id"], "customer_id": r["customer_id"], "session_id": r["session_id"],
        "live": r["live"], "at": _iso(r["at"]),
        "outcome": r["outcome"], "auto_outcome": r["auto_outcome"],
        "reasons": list(r["reasons"]), "note": r["note"],
        "risk_score": r["risk_score"], "risk_flags": list(r["risk_flags"]),
        "features": r["features"],
    }


def _watchlist_row(list_name: str, version: str, at, entry: dict) -> dict:
    """One watchlist_entries row. Shared by both stores so a parser change can
    never mean two shapes; `at` is a datetime on SQL and an ISO string in
    memory, and both get() and watchlist_status() hand back ISO either way.

    The retrieval keys are derived here rather than in the parser: they are an
    index, not list data, and deriving them in one place is what keeps them in
    step with the query side."""
    from app.compliance.match import index_tokens

    names = list(entry["names"])
    return {
        "id": f"{list_name}:{entry['entry_id']}",
        "list": list_name, "entry_id": entry["entry_id"],
        "names": names, "dob": entry.get("dob", ""), "tokens": index_tokens(names),
        "meta": entry.get("meta", {}), "load_version": version, "loaded_at": at,
    }


# A load replaces a list wholesale, which is right for a delisting and
# catastrophic for a bad download: a source that serves a truncated file, or
# whose schema moves so the parser matches nothing, would empty the list and
# leave screening answering "checked, clean" for everyone on it — with the
# freshness gauge reporting a healthy load, because one did happen. Real
# consolidated lists do not halve overnight, so a load that would is refused and
# the previous rows stand until a human looks.
MIN_RETAINED_FRACTION = 0.5


def _prepare_watchlist(list_name: str, entries: list[dict], current_rows: int) -> list[dict]:
    """-> the rows to write, or raise if writing them would gut a live list.

    Also dedupes on entry_id, which the two backends would otherwise disagree
    about: a dict keyed by id silently keeps the last, while Postgres raises on
    the primary key and aborts the whole load. Sources do repeat an id."""
    deduped: dict[str, dict] = {}
    for entry in entries:
        deduped.setdefault(entry["entry_id"], entry)
    rows = list(deduped.values())
    floor = max(1, int(current_rows * MIN_RETAINED_FRACTION))
    if current_rows and len(rows) < floor:
        raise ValueError(
            f"refusing to shrink the {list_name} watchlist from {current_rows} to {len(rows)} rows"
        )
    return rows


def _watchlist_entry_row(doc_id: str, doc: dict) -> dict:
    return {**_watchlist_row(doc["list"], doc["load_version"], _ts(doc["loaded_at"]), doc), "id": doc_id}


def _watchlist_entry_doc(r: dict) -> dict:
    return {
        "id": r["id"], "list": r["list"], "entry_id": r["entry_id"],
        "names": list(r["names"]), "dob": r["dob"], "meta": r["meta"],
        "tokens": list(r["tokens"]), "load_version": r["load_version"], "loaded_at": _iso(r["loaded_at"]),
    }


def _level_revision_row(doc_id: str, doc: dict) -> dict:
    return {
        "id": doc_id, "customer_id": doc["customer_id"], "level_id": doc["level_id"],
        "snapshot": doc["snapshot"], "created_by": doc.get("created_by", ""), "created_at": _ts(doc["created_at"]),
    }


def _level_revision_doc(r: dict) -> dict:
    return {
        "id": r["id"], "customer_id": r["customer_id"], "level_id": r["level_id"],
        "snapshot": r["snapshot"], "created_by": r["created_by"], "created_at": _iso(r["created_at"]),
    }


def _credential_row(doc_id: str, doc: dict) -> dict:
    return {
        "vc_id": doc_id, "subject_id": doc["subject_id"], "customer_id": doc["customer_id"],
        "session_id": doc.get("session_id"), "live": doc.get("live", True),
        "issuer_did": doc["issuer_did"], "payload_jwt": doc.get("payload_jwt", ""),
        "claims": doc.get("claims", {}), "trust_level": doc["trust_level"],
        "issued_at": _ts(doc["issued_at"]), "expires_at": _ts(doc["expires_at"]),
        # NULL until someone revokes — and back to NULL is not a thing, so the
        # column is written on every upsert rather than left to drift.
        "revoked": doc.get("revoked", False),
        "revoked_at": _ts(doc["revoked_at"]) if doc.get("revoked_at") else None,
        "status_list_index": doc["status_list_index"],
        "holder": doc.get("holder", {}),
    }


def _credential_doc(r: dict) -> dict:
    return {
        "vc_id": r["vc_id"], "subject_id": r["subject_id"], "customer_id": r["customer_id"],
        "session_id": r["session_id"], "live": r["live"], "issuer_did": r["issuer_did"],
        "payload_jwt": r["payload_jwt"], "claims": r["claims"], "trust_level": r["trust_level"],
        "issued_at": _iso(r["issued_at"]), "expires_at": _iso(r["expires_at"]),
        "revoked": r["revoked"], "status_list_index": r["status_list_index"],
        **({"revoked_at": _iso(r["revoked_at"])} if r["revoked_at"] else {}),
        **({"holder": r["holder"]} if r["holder"] else {}),
    }


_JURISDICTION_FIELDS = ("name", "required_steps", "required_doc_classes", "retention_min_days", "notes")


def _jurisdiction_row(doc_id: str, doc: dict) -> dict:
    return {"jurisdiction": doc_id, **{k: doc[k] for k in _JURISDICTION_FIELDS}}


def _jurisdiction_doc(r: dict) -> dict:
    return {
        "jurisdiction": r["jurisdiction"], "name": r["name"],
        "required_steps": list(r["required_steps"]),
        "required_doc_classes": list(r["required_doc_classes"]),
        "retention_min_days": r["retention_min_days"], "notes": r["notes"],
    }


# collection -> (table name, to_row(doc_id, doc), from_row(row))
_SIMPLE = {
    "customers": ("tenants", _customer_row, _customer_doc),
    "apiKeys": ("api_keys", _api_key_row, _api_key_doc),
    "levels": ("levels", _level_row, _level_doc),
    "tokens": ("tokens", lambda i, d: {"token": i, "session_id": d["session_id"]}, lambda r: {"session_id": r["session_id"]}),
    "events": ("events", _event_row, _event_doc),
    "files": ("files", _file_row, _file_doc),
    "idempotency": ("idempotency", _idempotency_row, _idempotency_doc),
    "audit": ("audit", _audit_row, _audit_doc),
    "outbox": ("outbox", _outbox_row, _outbox_doc),
    # Append-only in practice: every row gets a fresh rl_ id, and nothing in the
    # Store can delete one (G3.6).
    "riskLabels": ("risk_labels", _risk_label_row, _risk_label_doc),
    # Bulk-written by load_watchlist, never one row at a time — registered here
    # so a single get() reads the same on Postgres as it does in memory (G5.1).
    "watchlistEntries": ("watchlist_entries", _watchlist_entry_row, _watchlist_entry_doc),
    "jurisdictionRules": ("jurisdiction_rules", _jurisdiction_row, _jurisdiction_doc),
    # Append-only, like riskLabels: a level edit inserts a fresh lr_ row, never
    # updates or deletes one (G10.6).
    "levelRevisions": ("level_revisions", _level_revision_row, _level_revision_doc),
    # The credential registry (G6.1). Updated in place, unlike the append-only
    # pair above: revoking sets a flag on the row a verifier already holds the
    # id of, so a revocation has to land on that row and not beside it.
    #
    # One table, not two. `subject_id` is minted per credential and links to
    # nothing (G6.T8), so a subjects table would hold one row per credential
    # carrying an id the credential already has.
    "credentials": ("verifiable_credentials", _credential_row, _credential_doc),
}

_SESSION_OPTIONAL = ("doc_type", "corners", "signals", "id_number_key", "face_challenge", "face", "tamper", "risk_features", "screening", "decision", "evidence_paths", "level_snapshot", "credential_issued", "fast_pass")


def _session_row(doc: dict) -> tuple[dict, dict]:
    """-> (sessions row, extraction.fields to normalize into extracted_fields)."""
    ex = doc.get("extraction")
    row = {
        "id": doc["id"], "customer_id": doc["customer_id"], "live": doc.get("live", True),
        "level": doc["level"], "reference": doc.get("reference", ""),
        "redirect_url": doc.get("redirect_url", ""), "locale": doc.get("locale", "en"),
        "status": doc["status"], "erased": doc.get("erased", False),
        "attempts": doc.get("attempts", {}),
        "created_at": _ts(doc["created_at"]),
        "expires_at": _epoch_ts(doc["expires_at_epoch"]),
        "extraction": {k: v for k, v in ex.items() if k != "fields"} if ex is not None else None,
        "face_embed": json.dumps(doc["face_embed"]).encode() if doc.get("face_embed") is not None else None,
        "metadata": doc.get("metadata", {}),
        **{k: doc.get(k) for k in _SESSION_OPTIONAL},
    }
    return row, (ex or {}).get("fields", {})


def _session_doc(row: dict, field_rows: list[dict]) -> dict:
    doc = {
        "id": row["id"], "customer_id": row["customer_id"], "live": row["live"],
        "level": row["level"], "reference": row["reference"],
        "redirect_url": row["redirect_url"], "locale": row["locale"],
        "status": row["status"], "erased": row["erased"], "attempts": row["attempts"],
        "created_at": _iso(row["created_at"]),
        "expires_at_epoch": row["expires_at"].timestamp(),
    }
    for k in _SESSION_OPTIONAL:
        if row[k] is not None:
            doc[k] = row[k]
    if row["extraction"] is not None or field_rows:
        doc["extraction"] = {
            **(row["extraction"] or {}),
            "fields": {
                r["name"]: {
                    "value": json.loads(bytes(r["value"]).decode()) if r["value"] is not None else None,
                    "confidence": r["confidence"], "edited": r["edited"],
                }
                for r in field_rows
            },
        }
    if row["face_embed"] is not None:
        doc["face_embed"] = json.loads(bytes(row["face_embed"]).decode())
    if row["metadata"]:
        doc["metadata"] = row["metadata"]
    return doc


class SQLStore:
    """Cloud SQL PostgreSQL backend (G0). Reflects the tables created by
    migrations/0001_init.sql — the DDL is the only schema definition. SQLAlchemy
    Core, no ORM; small pre-ping pool (Cloud Run: few connections per instance,
    works over a plain DSN or the Cloud SQL Python Connector's local socket)."""

    _POOL = {"pool_pre_ping": True, "pool_size": 2, "max_overflow": 3, "pool_recycle": 1800}

    def __init__(self, dsn: str = "", *, instance: str = "", db: str = "", user: str = "") -> None:
        import sqlalchemy as sa

        self._sa = sa
        if instance:
            # Cloud path (G0.8 flip): the Cloud SQL Python Connector with IAM
            # auth — the instance enforces connector-only access, so a plain
            # DSN cannot reach it. mTLS + IAM, no password anywhere.
            from google.cloud.sql.connector import Connector  # lazy: hermetic tests never import this

            connector = Connector()
            self._engine = sa.create_engine(
                "postgresql+pg8000://",
                creator=lambda: connector.connect(instance, "pg8000", user=user, db=db, enable_iam_auth=True),
                **self._POOL,
            )
        else:
            self._engine = sa.create_engine(
                dsn.replace("postgresql://", "postgresql+psycopg://", 1), **self._POOL
            )
        self._md: "sa.MetaData | None" = None

    @property
    def _t(self):
        """Tables reflected from the live schema, lazily — construction stays
        connection-free so a Cloud Run boot never blocks on the database."""
        if self._md is None:
            md = self._sa.MetaData()
            md.reflect(bind=self._engine)
            self._md = md
        return self._md.tables

    def _upsert(self, conn, table, row: dict) -> None:
        from sqlalchemy.dialects.postgresql import insert

        stmt = insert(table).values(**row)
        pk = [c.name for c in table.primary_key]
        conn.execute(stmt.on_conflict_do_update(
            index_elements=pk, set_={k: stmt.excluded[k] for k in row if k not in pk}
        ))

    def _write_session(self, conn, doc: dict) -> None:
        row, fields = _session_row(doc)
        self._upsert(conn, self._t["sessions"], row)
        ef = self._t["extracted_fields"]
        conn.execute(ef.delete().where(ef.c.session_id == doc["id"]))
        if fields:
            conn.execute(ef.insert(), [
                {
                    "session_id": doc["id"], "name": name,
                    "value": json.dumps(f.get("value")).encode(),
                    "confidence": f.get("confidence", 0), "edited": f.get("edited", False),
                }
                for name, f in fields.items()
            ])

    def _field_rows(self, conn, session_ids: list[str]) -> dict[str, list[dict]]:
        if not session_ids:
            return {}
        ef = self._t["extracted_fields"]
        out: dict[str, list[dict]] = {}
        for r in conn.execute(ef.select().where(ef.c.session_id.in_(session_ids))).mappings():
            out.setdefault(r["session_id"], []).append(dict(r))
        return out

    def _session_docs(self, conn, rows: list[dict]) -> list[dict]:
        fields = self._field_rows(conn, [r["id"] for r in rows])
        return [_session_doc(r, fields.get(r["id"], [])) for r in rows]

    def get(self, collection: str, doc_id: str) -> dict | None:
        with self._engine.begin() as conn:
            if collection == "sessions":
                t = self._t["sessions"]
                row = conn.execute(t.select().where(t.c.id == doc_id)).mappings().first()
                return self._session_docs(conn, [dict(row)])[0] if row else None
            if collection == "usage":
                customer_id, month = doc_id.rsplit("_", 1)
                t = self._t["usage"]
                rows = conn.execute(t.select().where(
                    (t.c.customer_id == customer_id) & (t.c.month == month)
                )).mappings().all()
                return {r["metric"]: r["n"] for r in rows} or None
            if collection == "webhookConfig":
                key = _webhook_key(doc_id)
                if key is None:
                    return None
                t = self._t["webhook_configs"]
                row = conn.execute(t.select().where(
                    (t.c.customer_id == key[0]) & (t.c.live == key[1])
                )).mappings().first()
                return {"url": row["url"], "events": list(row["events"]), "secret": row["secret"]} if row else None
            table_name, _, from_row = _SIMPLE[collection]
            t = self._t[table_name]
            pk = list(t.primary_key)[0]
            row = conn.execute(t.select().where(pk == doc_id)).mappings().first()
            return from_row(dict(row)) if row else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        with self._engine.begin() as conn:
            if collection == "sessions":
                self._write_session(conn, {**doc, "id": doc_id})
                return
            if collection == "webhookConfig":
                key = _webhook_key(doc_id)
                if key is None:
                    raise ValueError(f"legacy env-less webhookConfig id: {doc_id}")
                self._upsert(conn, self._t["webhook_configs"], {
                    "customer_id": key[0], "live": key[1], "url": doc.get("url"),
                    "events": doc.get("events", []), "secret": doc["secret"],
                })
                return
            table_name, to_row, _ = _SIMPLE[collection]
            self._upsert(conn, self._t[table_name], to_row(doc_id, doc))

    def update_session(self, session_id: str, fn: Callable[[dict], dict]) -> dict:
        t = self._t["sessions"]
        with self._engine.begin() as conn:
            row = conn.execute(
                t.select().where(t.c.id == session_id).with_for_update()
            ).mappings().one()
            doc = self._session_docs(conn, [dict(row)])[0]
            updated = fn(doc)
            self._write_session(conn, updated)
            return dict(updated)

    def append_event(self, session_id: str, event: dict) -> None:
        e = dict(event)
        etype = e.pop("type", "")
        with self._engine.begin() as conn:
            conn.execute(self._t["session_events"].insert().values(
                session_id=session_id, type=etype, data=e
            ))

    def events(self, session_id: str) -> list[dict]:
        t = self._t["session_events"]
        with self._engine.begin() as conn:
            rows = conn.execute(
                t.select().where(t.c.session_id == session_id).order_by(t.c.at, t.c.id)
            ).mappings().all()
        return [{"at": r["at"], "type": r["type"], **r["data"]} for r in rows]

    def list_sessions(
        self, customer_id: str, status: str | None, limit: int,
        *, live: bool | None = None, before_created: str | None = None, before_id: str | None = None,
    ) -> list[dict]:
        t = self._t["sessions"]
        q = t.select().where(t.c.customer_id == customer_id)
        if status is not None:
            q = q.where(t.c.status == status)
        if live is not None:
            q = q.where(t.c.live == live)
        q = _page(q, t, before_created, before_id).limit(limit)
        with self._engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(q).mappings()]
            return self._session_docs(conn, rows)

    def list_events(
        self, customer_id: str, live: bool, limit: int, before_created: str | None = None,
        *, before_id: str | None = None,
    ) -> list[dict]:
        t = self._t["events"]
        q = t.select().where((t.c.customer_id == customer_id) & (t.c.live == live))
        q = _page(q, t, before_created, before_id).limit(limit)
        with self._engine.begin() as conn:
            return [_event_doc(dict(r)) for r in conn.execute(q).mappings()]

    def list_by_customer(self, collection: str, customer_id: str) -> list[dict]:
        with self._engine.begin() as conn:
            if collection == "sessions":
                t = self._t["sessions"]
                rows = [dict(r) for r in conn.execute(t.select().where(t.c.customer_id == customer_id)).mappings()]
                return self._session_docs(conn, rows)
            table_name, _, from_row = _SIMPLE[collection]
            t = self._t[table_name]
            rows = conn.execute(t.select().where(t.c.customer_id == customer_id)).mappings()
            return [from_row(dict(r)) for r in rows]

    def bump_usage(self, customer_id: str, field: str, n: int = 1) -> None:
        from sqlalchemy.dialects.postgresql import insert

        t = self._t["usage"]
        stmt = insert(t).values(customer_id=customer_id, month=time.strftime("%Y%m"), metric=field, n=n)
        with self._engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(
                index_elements=["customer_id", "month", "metric"], set_={"n": t.c.n + stmt.excluded.n}
            ))

    def billing_tenants(self) -> list[dict]:
        """Only the tenants a billing run has anything to say about.

        Filtered in SQL rather than in the caller: the metering job runs over
        every tenant on the platform, and most of them in a sandbox have never
        reached a billing action."""
        t = self._t["tenants"]
        with self._engine.begin() as conn:
            rows = conn.execute(
                t.select().with_only_columns(t.c.id, t.c.stripe_customer_id, t.c.plan)
                .where(t.c.stripe_customer_id.isnot(None)).order_by(t.c.id)
            ).mappings().all()
        return [dict(r) for r in rows]

    def sweep_sessions(
        self, *, before_epoch: float, statuses: list[str] | None = None,
        live: bool | None = None, unerased: bool = False, limit: int = 500,
    ) -> list[dict]:
        t = self._t["sessions"]
        q = t.select().where(t.c.expires_at < _epoch_ts(before_epoch))
        if statuses is not None:
            q = q.where(t.c.status.in_(statuses))
        if live is not None:
            q = q.where(t.c.live == live)
        if unerased:
            q = q.where(t.c.erased.is_(False))
        with self._engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(q.limit(limit)).mappings()]
            return self._session_docs(conn, rows)

    def rate_count(self, key: str, window: int, n: int = 1) -> int:
        from sqlalchemy.dialects.postgresql import insert

        t = self._t["rate_windows"]
        stmt = insert(t).values(
            rate_key=key, window_id=window, n=n,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with self._engine.begin() as conn:
            return conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["rate_key", "window_id"], set_={"n": t.c.n + stmt.excluded.n}
                ).returning(t.c.n)
            ).scalar_one()

    def next_status_index(self) -> int:
        """The next free bit in the published status list. nextval is atomic
        and never hands the same number to two transactions, which max()+1
        cannot promise the moment two approvals land together."""
        with self._engine.begin() as conn:
            return int(conn.execute(self._sa.text("SELECT nextval('vc_status_list_index')")).scalar_one())

    def revoked_status_indexes(self, start: int, count: int) -> list[int]:
        """Only the revoked rows, which is a rounding error beside the list
        they are published in — the other 131k bits are zero and need no row."""
        t = self._t["verifiable_credentials"]
        q = self._sa.select(t.c.status_list_index).where(
            t.c.revoked.is_(True)
            & (t.c.status_list_index >= start)
            & (t.c.status_list_index < start + count)
        ).order_by(t.c.status_list_index)
        with self._engine.begin() as conn:
            return [int(r) for r in conn.execute(q).scalars()]

    def velocity_counts(
        self, customer_id: str, *, live: bool, exclude_session: str, since_h: int,
        device_hash: str, ip_hash: str, id_number_key: str,
    ) -> dict[str, int]:
        """Two statements rather than one, because they want different indexes:
        the rate counts ride (customer_id, live, created_at) inside the window,
        while the ID-number repeat is unwindowed and rides the partial index on
        (customer_id, id_number_key). Raw SQL — JSONB path equality through Core
        reads worse than the query it generates. An empty key never matches, so
        a session with no device hints contributes no phantom counts, and
        sandbox traffic never inflates a live session's counts."""
        import sqlalchemy as sa

        since = datetime.now(timezone.utc) - timedelta(hours=since_h)
        rates = sa.text("""
            SELECT
              count(*) FILTER (WHERE :dh <> '' AND signals->>'device_hash' = :dh) AS device,
              count(*) FILTER (WHERE :ih <> '' AND signals->'network'->>'ip_hash' = :ih) AS ip
            FROM sessions
            WHERE customer_id = :cid AND live = :live AND id <> :self AND created_at >= :since
        """)
        repeats = sa.text("""
            SELECT count(*) FROM sessions
            WHERE customer_id = :cid AND live = :live AND id <> :self
              AND :ik <> '' AND id_number_key = :ik
        """)
        args = {"cid": customer_id, "live": live, "self": exclude_session,
                "dh": device_hash, "ih": ip_hash, "ik": id_number_key}
        with self._engine.connect() as conn:
            row = conn.execute(rates, {**args, "since": since}).one()
            return {"device": row.device, "ip": row.ip, "id_number": conn.execute(repeats, args).scalar_one()}

    def refresh_analytics(self) -> int:
        from app.analytics import refresh_sql

        return refresh_sql(self._engine, self._sa)

    def analytics(self, customer_id: str, since, metric: str) -> list[dict]:
        from app.analytics import sql_rows

        return sql_rows(self._engine, self._sa, customer_id, since, metric)

    def load_watchlist(self, list_name: str, version: str, entries: list[dict]) -> dict:
        """Replace one list's rows in a single transaction, or do nothing when
        the version already on the table matches. Replace rather than upsert:
        a delisting has to actually disappear, and diffing two consolidated
        lists costs more than rewriting one."""
        sa = self._sa
        t = self._t["watchlist_entries"]
        with self._engine.begin() as conn:
            held = conn.execute(sa.select(t.c.load_version).where(t.c.list == list_name).limit(1)).scalar()
            current = int(conn.execute(
                sa.select(sa.func.count()).select_from(t).where(t.c.list == list_name)
            ).scalar() or 0)
            if held == version:
                return {"rows": current, "reloaded": False}
            # Raises before the delete, and the transaction is still open, so a
            # refusal leaves the existing list exactly as it was.
            prepared = _prepare_watchlist(list_name, entries, current)
            conn.execute(t.delete().where(t.c.list == list_name))
            now = datetime.now(timezone.utc)
            rows = [_watchlist_row(list_name, version, now, e) for e in prepared]
            # Chunked: one INSERT carrying all ~18k OFAC rows is a parameter
            # count no driver enjoys.
            for i in range(0, len(rows), 1000):
                conn.execute(t.insert(), rows[i:i + 1000])
            return {"rows": len(rows), "reloaded": True}

    def watchlist_status(self) -> list[dict]:
        sa = self._sa
        t = self._t["watchlist_entries"]
        q = (
            sa.select(
                t.c.list, sa.func.max(t.c.load_version).label("version"),
                sa.func.max(t.c.loaded_at).label("loaded_at"), sa.func.count().label("rows"),
            )
            .group_by(t.c.list).order_by(t.c.list)
        )
        with self._engine.begin() as conn:
            return [
                {"list": r["list"], "version": r["version"], "loaded_at": _iso(r["loaded_at"]), "rows": int(r["rows"])}
                for r in conn.execute(q).mappings()
            ]

    def search_watchlist(self, tokens: list[str], limit: int = 200) -> list[dict]:
        """Candidate rows sharing at least one retrieval key, most shared first.

        The GIN index answers the `&&`; the ordering then costs one array
        intersection per surviving row, which is what keeps a common token like
        a popular given name from truncating the real hit out of the limit."""
        if not tokens:
            return []
        sql = self._sa.text("""
            SELECT id, list, entry_id, names, dob, meta, tokens,
                   cardinality(ARRAY(SELECT unnest(tokens) INTERSECT SELECT unnest(CAST(:q AS text[])))) AS overlap
            FROM watchlist_entries
            WHERE tokens && CAST(:q AS text[])
            ORDER BY overlap DESC, id
            LIMIT :lim
        """)
        with self._engine.begin() as conn:
            return [
                {
                    "id": r["id"], "list": r["list"], "entry_id": r["entry_id"],
                    "names": list(r["names"]), "dob": r["dob"], "meta": r["meta"],
                    "tokens": list(r["tokens"]),
                }
                for r in conn.execute(sql, {"q": list(tokens), "lim": limit}).mappings()
            ]


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        if settings().sql_instance:
            _store = SQLStore(instance=settings().sql_instance, db=settings().sql_db, user=settings().sql_user)
        elif settings().sql_dsn:
            _store = SQLStore(settings().sql_dsn)
        elif settings().local:
            _store = MemoryStore()
        else:
            raise RuntimeError(
                "no store configured: set VERITAS_SQL_INSTANCE (cloud), "
                "VERITAS_SQL_DSN, or VERITAS_LOCAL=1 (G0.10 removed Firestore)"
            )
        print(f"veritas store backend: {type(_store).__name__}", flush=True)
    return _store
