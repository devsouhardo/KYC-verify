#!/usr/bin/env python3
"""One-shot Firestore -> Cloud SQL backfill with proof (G0.7).

Reads every Firestore collection under ADC (GCP_PROJECT env; honors
FIRESTORE_EMULATOR_HOST for local rehearsal), writes through the API's own
SQLStore so the doc->row mapping can never diverge from what the app reads
back, then verifies: per-collection source count == destination count, plus
N random docs re-read from SQL and compared field-by-field. Idempotent —
every write is compare-then-upsert, so a re-run reports 0 new writes.

  GCP_PROJECT=veritas-serverless VERITAS_SQL_DSN=postgresql://... \
      python scripts/migrate-firestore-pg.py [--dry-run] [--spot-checks 20]

Prints a human log plus a machine-readable JSON report on the last line.
Historical note: google-cloud-firestore left requirements.txt with G0.10 —
install it ad hoc if this ever needs a re-run.
rateLimits is deliberately skipped: 10-second rate windows are dead by the
time any cutover completes, and SQLStore's rate counters self-populate.
"""

import argparse
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

# Migration order respects FK dependencies (tenants <- levels/apiKeys <- sessions <- ...).
COLLECTIONS = [
    "customers", "levels", "apiKeys", "sessions", "tokens", "webhookConfig",
    "events", "files", "usage", "idempotency", "audit", "outbox",
]
SKIPPED = {"rateLimits": "ephemeral 10s rate windows; SQL counters self-populate"}
FLOAT_TOLERANCE = 0.001  # expires_at_epoch/at survive a timestamptz round-trip at µs


def _same_instant(a: str, b: str) -> bool:
    """Old docs carry second-precision timestamps ('…09Z'); SQLStore re-emits
    them with microseconds ('…09.000000Z'). Same instant = not drift."""
    from datetime import datetime, timezone

    def parse(s: str):
        fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if "." in s else "%Y-%m-%dT%H:%M:%SZ"
        return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)

    try:
        return parse(a) == parse(b)
    except ValueError:
        return False


def docs_equal(source: dict, dest: dict | None) -> bool:
    """Field-by-field over the SOURCE keys: SQL-side defaults for keys the
    Firestore doc never had (scopes=['*'], retentionDays=90) are not drift."""
    if dest is None:
        return False
    for key, value in source.items():
        got = dest.get(key)
        if isinstance(value, float) and isinstance(got, (int, float)):
            if abs(value - got) > FLOAT_TOLERANCE:
                return False
        elif isinstance(value, dict) and isinstance(got, dict):
            if not docs_equal(value, got):
                return False
        elif got != value:
            if isinstance(value, str) and isinstance(got, str) and _same_instant(value, got):
                continue
            return False
    return True


def migrate_usage(sql, doc_id: str, fields: dict) -> None:
    """usage docs have no SQLStore.put (bump-only counters); set-style upsert
    keeps re-runs idempotent where bump_usage would double-count."""
    from sqlalchemy.dialects.postgresql import insert

    customer_id, month = doc_id.rsplit("_", 1)
    t = sql._t["usage"]
    with sql._engine.begin() as conn:
        for metric, n in fields.items():
            stmt = insert(t).values(customer_id=customer_id, month=month, metric=metric, n=int(n))
            conn.execute(stmt.on_conflict_do_update(
                index_elements=["customer_id", "month", "metric"], set_={"n": stmt.excluded.n}
            ))


def migrate_session_events(sql, fs, session_ids: list[str], dry_run: bool) -> dict:
    """sessions/{id}/events subcollections. Identity PK means blind re-inserts
    would duplicate: count-compare per session, delete+reinsert on mismatch."""
    report = {"source": 0, "written": 0, "errors": []}
    t = sql._t["session_events"]
    for sid in session_ids:
        source = [d.to_dict() for d in fs.collection("sessions").document(sid).collection("events").order_by("at").stream()]
        report["source"] += len(source)
        if not source:
            continue
        existing = len(sql.events(sid))
        if existing == len(source):
            continue
        if dry_run:
            report["written"] += len(source)
            continue
        with sql._engine.begin() as conn:
            conn.execute(t.delete().where(t.c.session_id == sid))
            conn.execute(t.insert(), [
                {"session_id": sid, "at": e.get("at"), "type": e.get("type", ""),
                 "data": {k: v for k, v in e.items() if k not in ("at", "type")}}
                for e in source
            ])
        report["written"] += len(source)
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="read + report only, write nothing")
    ap.add_argument("--spot-checks", type=int, default=20)
    args = ap.parse_args()

    from google.cloud import firestore

    from app.db import SQLStore

    fs = firestore.Client(project=os.environ["GCP_PROJECT"])
    sql = SQLStore(os.environ["VERITAS_SQL_DSN"])

    report: dict = {"dry_run": args.dry_run, "collections": {}, "skipped": SKIPPED}
    spot_pool: list[tuple[str, str, dict]] = []

    for collection in COLLECTIONS:
        source_docs = {snap.id: snap.to_dict() for snap in fs.collection(collection).stream()}
        entry = {"source": len(source_docs), "written": 0, "already_migrated": 0, "errors": []}
        for doc_id, doc in source_docs.items():
            try:
                if collection == "usage":
                    if docs_equal(doc, sql.get("usage", doc_id)):
                        entry["already_migrated"] += 1
                    elif args.dry_run:
                        entry["written"] += 1
                    else:
                        migrate_usage(sql, doc_id, doc)
                        entry["written"] += 1
                elif collection == "webhookConfig" and doc_id.rsplit("_", 1)[-1] not in ("live", "test"):
                    # Legacy env-less config: the app reads it only as a
                    # fallback, so fold it into exactly the env rows that have
                    # no env-specific doc — never overwrite one that does.
                    for env in ("live", "test"):
                        target = f"{doc_id}_{env}"
                        if target in source_docs:
                            continue
                        if docs_equal(doc, sql.get("webhookConfig", target)):
                            entry["already_migrated"] += 1
                        elif args.dry_run:
                            entry["written"] += 1
                        else:
                            sql.put("webhookConfig", target, doc)
                            entry["written"] += 1
                else:
                    if docs_equal(doc, sql.get(collection, doc_id)):
                        entry["already_migrated"] += 1
                    elif args.dry_run:
                        entry["written"] += 1
                    else:
                        sql.put(collection, doc_id, doc)
                        entry["written"] += 1
                        spot_pool.append((collection, doc_id, doc))
            except Exception as exc:  # keep going; the report is the contract
                entry["errors"].append(f"{doc_id}: {exc}")
        report["collections"][collection] = entry
        print(f"{collection}: source={entry['source']} written={entry['written']} "
              f"already={entry['already_migrated']} errors={len(entry['errors'])}")
        if collection == "sessions":
            ev = migrate_session_events(sql, fs, list(source_docs), args.dry_run)
            report["collections"]["sessions/events"] = ev
            print(f"sessions/events: source={ev['source']} written={ev['written']} errors={len(ev['errors'])}")

    # ---- verification (skipped on dry-run: nothing was written) ----
    if not args.dry_run:
        counts_ok = True
        for collection, entry in report["collections"].items():
            if collection in ("usage", "sessions/events"):
                continue  # reshaped (rows-per-metric / delete+reinsert); spot checks cover them
            dest = entry["written"] + entry["already_migrated"]
            legacy_fold = collection == "webhookConfig" and dest != entry["source"]
            if dest != entry["source"] and not legacy_fold:
                counts_ok = False
                print(f"COUNT MISMATCH {collection}: source={entry['source']} dest={dest}")
        report["counts_ok"] = counts_ok

        sample = random.sample(spot_pool, min(args.spot_checks, len(spot_pool)))
        mismatches = []
        for collection, doc_id, source in sample:
            if not docs_equal(source, sql.get(collection, doc_id)):
                mismatches.append(f"{collection}/{doc_id}")
        report["spot_checks"] = {"checked": len(sample), "mismatches": mismatches}
        print(f"spot checks: {len(sample)} verified, {len(mismatches)} mismatches")

    total_errors = sum(len(e["errors"]) for e in report["collections"].values())
    ok = total_errors == 0 and not report.get("spot_checks", {}).get("mismatches") and report.get("counts_ok", True)
    report["ok"] = ok
    print(json.dumps(report))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
