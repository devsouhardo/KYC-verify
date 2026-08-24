#!/usr/bin/env bash
# The migration gate, off GitHub Actions.
#
# ci.yml's `sql-migrations` job was the only place alembic up/down/up and the
# SQLStore integration tests ever ran — so a migration could not be verified
# before it was pushed, and `scripts/check.sh` reported PASS over 22 tests that
# had skipped themselves for want of a DSN. This runs the same gate against a
# throwaway Postgres.
#
#   ./scripts/sql-gate.sh          # locally (needs docker)
#   bash cbx.sh sql <name>         # ...on the box
#
# Its own container on its own port: never touches the compose stack's postgres
# (5433) and never leaves state behind, so it is safe to run beside `up full`.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${SQL_GATE_PORT:-5434}"
NAME="veritas-sql-gate-$$"
PY="${PY:-$PWD/.venv/bin/python}"   # absolute: pytest runs from services/api
[ -x "$PY" ] || { echo "no venv — run ./scripts/setup.sh"; exit 1; }

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:5432" -e POSTGRES_PASSWORD=x postgres:16 >/dev/null
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT

echo "==> waiting for postgres on :${PORT}"
for _ in $(seq 1 60); do
  docker exec "$NAME" pg_isready -U postgres >/dev/null 2>&1 && up=1 && break
  sleep 1
done
[ -n "${up:-}" ] || { echo "FAIL: postgres never became ready"; docker logs --tail 20 "$NAME"; exit 1; }

export VERITAS_SQL_DSN="postgresql://postgres:x@127.0.0.1:${PORT}/postgres"

# up -> down -> up, not just up: a downgrade that has fallen behind its own
# upgrade only shows itself on the way back down, and the next upgrade then
# dies on an object that was never dropped.
echo "==> alembic upgrade head"
"$PY" -m alembic -c migrations/alembic.ini upgrade head
echo "==> alembic downgrade -1"
"$PY" -m alembic -c migrations/alembic.ini downgrade -1
echo "==> alembic upgrade head"
"$PY" -m alembic -c migrations/alembic.ini upgrade head

# The tests skipif on VERITAS_SQL_DSN, so without the export above they pass
# vacuously — which is exactly how they passed in scripts/check.sh. Count them
# and fail on a fully-skipped run, or this gate re-learns nothing.
echo "==> SQLStore integration tests"
out=$(cd services/api && VERITAS_LOCAL=1 VERITAS_SQL_DSN="$VERITAS_SQL_DSN" \
  "$PY" -m pytest tests/test_sql_store.py -q 2>&1) || { echo "$out"; exit 1; }
echo "$out" | tail -3
grep -qE '[1-9][0-9]* passed' <<<"$out" \
  || { echo "FAIL: no SQLStore test actually ran — the DSN never reached pytest"; exit 1; }

echo "sql gate: PASS"
