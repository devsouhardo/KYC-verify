"""Tenant/day analytics rollups.

The persisted PostgreSQL views contain only dates, categories, counts, rates,
and latency percentiles.  In particular, no session identifier, customer
reference, extracted field, device signal, or reviewer note survives the
aggregation boundary.
"""

from datetime import date, datetime, timezone


METRICS = frozenset({"summary", "doc-mix", "decision-mix", "risk-distribution", "latency"})
VIEW_NAMES = (
    "analytics_daily_summary",
    "analytics_daily_documents",
    "analytics_daily_decisions",
    "analytics_daily_risk",
)


DDL = (
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS analytics_daily_summary AS
    WITH terminal_events AS (
      SELECT session_id, max(at) AS completed_at
      FROM session_events
      WHERE type = 'status'
        AND data->>'to' IN ('approved', 'declined', 'expired', 'abandoned_consent', 'canceled')
      GROUP BY session_id
    )
    SELECT
      s.customer_id,
      (s.created_at AT TIME ZONE 'UTC')::date AS day,
      count(*)::integer AS volume,
      CASE
        WHEN count(*) FILTER (WHERE s.status::text IN ('approved', 'declined', 'review')) = 0 THEN NULL
        ELSE (
          count(*) FILTER (WHERE s.status::text = 'approved')::double precision /
          count(*) FILTER (WHERE s.status::text IN ('approved', 'declined', 'review'))
        )
      END AS pass_rate,
      percentile_cont(0.50) WITHIN GROUP (
        ORDER BY extract(epoch FROM (te.completed_at - s.created_at)) * 1000
      ) FILTER (WHERE te.completed_at >= s.created_at) AS p50_ms,
      percentile_cont(0.95) WITHIN GROUP (
        ORDER BY extract(epoch FROM (te.completed_at - s.created_at)) * 1000
      ) FILTER (WHERE te.completed_at >= s.created_at) AS p95_ms
    FROM sessions s
    LEFT JOIN terminal_events te ON te.session_id = s.id
    GROUP BY s.customer_id, (s.created_at AT TIME ZONE 'UTC')::date
    WITH NO DATA
    """,
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS analytics_daily_documents AS
    SELECT
      customer_id,
      (created_at AT TIME ZONE 'UTC')::date AS day,
      coalesce(doc_type, 'unknown') AS doc_type,
      count(*)::integer AS count
    FROM sessions
    GROUP BY customer_id, (created_at AT TIME ZONE 'UTC')::date, coalesce(doc_type, 'unknown')
    WITH NO DATA
    """,
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS analytics_daily_decisions AS
    SELECT
      customer_id,
      (created_at AT TIME ZONE 'UTC')::date AS day,
      coalesce(nullif(decision->>'outcome', ''), status::text) AS decision,
      count(*)::integer AS count
    FROM sessions
    WHERE decision->>'outcome' IS NOT NULL OR status::text IN ('approved', 'declined', 'review')
    GROUP BY customer_id, (created_at AT TIME ZONE 'UTC')::date,
             coalesce(nullif(decision->>'outcome', ''), status::text)
    WITH NO DATA
    """,
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS analytics_daily_risk AS
    WITH scored AS (
      SELECT
        customer_id,
        (created_at AT TIME ZONE 'UTC')::date AS day,
        (risk_features->>'risk_score')::double precision AS score
      FROM sessions
      WHERE risk_features->>'risk_score' IS NOT NULL
    )
    SELECT
      customer_id,
      day,
      CASE
        WHEN score < 0.2 THEN '0.0-0.2'
        WHEN score < 0.4 THEN '0.2-0.4'
        WHEN score < 0.6 THEN '0.4-0.6'
        WHEN score < 0.8 THEN '0.6-0.8'
        ELSE '0.8-1.0'
      END AS bucket,
      count(*)::integer AS count
    FROM scored
    GROUP BY customer_id, day, bucket
    WITH NO DATA
    """,
)

INDEX_DDL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS analytics_daily_summary_key ON analytics_daily_summary (customer_id, day)",
    "CREATE UNIQUE INDEX IF NOT EXISTS analytics_daily_documents_key ON analytics_daily_documents (customer_id, day, doc_type)",
    "CREATE UNIQUE INDEX IF NOT EXISTS analytics_daily_decisions_key ON analytics_daily_decisions (customer_id, day, decision)",
    "CREATE UNIQUE INDEX IF NOT EXISTS analytics_daily_risk_key ON analytics_daily_risk (customer_id, day, bucket)",
)


def _utc_day(value) -> date:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).date()
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).date()


def _epoch(value) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def _percentile(values: list[float], fraction: float) -> float | None:
    """PostgreSQL percentile_cont interpolation, mirrored for local tests."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _risk_bucket(score: float) -> str:
    if score < 0.2:
        return "0.0-0.2"
    if score < 0.4:
        return "0.2-0.4"
    if score < 0.6:
        return "0.4-0.6"
    if score < 0.8:
        return "0.6-0.8"
    return "0.8-1.0"


def memory_rollup(sessions: list[dict], events: dict[str, list[dict]]) -> dict[str, list[dict]]:
    summaries: dict[tuple[str, date], dict] = {}
    documents: dict[tuple[str, date, str], int] = {}
    decisions: dict[tuple[str, date, str], int] = {}
    risks: dict[tuple[str, date, str], int] = {}
    latencies: dict[tuple[str, date], list[float]] = {}
    terminal = {"approved", "declined", "expired", "abandoned_consent", "canceled"}

    for session in sessions:
        customer_id = session["customer_id"]
        day = _utc_day(session["created_at"])
        key = (customer_id, day)
        summary = summaries.setdefault(key, {"volume": 0, "passed": 0, "decided": 0})
        summary["volume"] += 1

        status = session["status"]
        if status in {"approved", "declined", "review"}:
            summary["decided"] += 1
            summary["passed"] += int(status == "approved")

        doc_type = session.get("doc_type") or "unknown"
        documents[(customer_id, day, doc_type)] = documents.get((customer_id, day, doc_type), 0) + 1

        decision = (session.get("decision") or {}).get("outcome")
        if decision or status in {"approved", "declined", "review"}:
            outcome = decision or status
            decisions[(customer_id, day, outcome)] = decisions.get((customer_id, day, outcome), 0) + 1

        score = (session.get("risk_features") or {}).get("risk_score")
        if score is not None:
            bucket = _risk_bucket(float(score))
            risks[(customer_id, day, bucket)] = risks.get((customer_id, day, bucket), 0) + 1

        completed = [
            _epoch(event["at"])
            for event in events.get(session["id"], [])
            if event.get("type") == "status" and event.get("to") in terminal
        ]
        if completed:
            duration_ms = (max(completed) - _epoch(session["created_at"])) * 1000
            if duration_ms >= 0:
                latencies.setdefault(key, []).append(duration_ms)

    summary_rows = []
    for (customer_id, day), values in summaries.items():
        durations = latencies.get((customer_id, day), [])
        summary_rows.append({
            "customer_id": customer_id,
            "day": day,
            "volume": values["volume"],
            "pass_rate": values["passed"] / values["decided"] if values["decided"] else None,
            "p50_ms": _percentile(durations, 0.50),
            "p95_ms": _percentile(durations, 0.95),
        })

    return {
        "summary": summary_rows,
        "doc-mix": [
            {"customer_id": c, "day": d, "doc_type": category, "count": count}
            for (c, d, category), count in documents.items()
        ],
        "decision-mix": [
            {"customer_id": c, "day": d, "decision": category, "count": count}
            for (c, d, category), count in decisions.items()
        ],
        "risk-distribution": [
            {"customer_id": c, "day": d, "bucket": category, "count": count}
            for (c, d, category), count in risks.items()
        ],
    }


def public_rows(rows: list[dict], customer_id: str, since: date, metric: str) -> list[dict]:
    """Tenant-filter and remove the internal tenant key before returning data."""
    selected = [r for r in rows if r["customer_id"] == customer_id and r["day"] >= since]
    selected.sort(key=lambda r: (r["day"], *(str(v) for k, v in sorted(r.items()) if k not in {"customer_id", "day"})))
    out = []
    for row in selected:
        clean = {k: v for k, v in row.items() if k != "customer_id"}
        clean["date"] = clean.pop("day").isoformat()
        if metric == "summary":
            clean = {k: clean[k] for k in ("date", "volume", "pass_rate")}
        elif metric == "latency":
            clean = {k: clean[k] for k in ("date", "p50_ms", "p95_ms")}
        out.append(clean)
    return out


def refresh_sql(engine, sa) -> int:
    with engine.begin() as conn:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('veritas_analytics_refresh'))"))
        for statement in (*DDL, *INDEX_DDL):
            conn.execute(sa.text(statement))
        for view in VIEW_NAMES:
            conn.execute(sa.text(f"REFRESH MATERIALIZED VIEW {view}"))
        return int(conn.execute(sa.text("SELECT count(*) FROM analytics_daily_summary")).scalar_one())


def sql_rows(engine, sa, customer_id: str, since: date, metric: str) -> list[dict]:
    view, columns = {
        "summary": ("analytics_daily_summary", "day, volume, pass_rate"),
        "latency": ("analytics_daily_summary", "day, p50_ms, p95_ms"),
        "doc-mix": ("analytics_daily_documents", "day, doc_type, count"),
        "decision-mix": ("analytics_daily_decisions", "day, decision, count"),
        "risk-distribution": ("analytics_daily_risk", "day, bucket, count"),
    }[metric]
    query = sa.text(
        f"SELECT {columns} FROM {view} WHERE customer_id = :customer_id AND day >= :since ORDER BY 1, 2"
    )
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(query, {"customer_id": customer_id, "since": since}).mappings()]
    for row in rows:
        row["date"] = row.pop("day").isoformat()
        for key in ("pass_rate", "p50_ms", "p95_ms"):
            if row.get(key) is not None:
                row[key] = float(row[key])
    return rows
