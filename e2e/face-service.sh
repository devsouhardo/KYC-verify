#!/usr/bin/env bash
# The face container's own gate.
#
# Why it exists: nothing else in the repo touches services/face at runtime.
# `_doc_quality` and `_tamper_signals` swallow every exception by design (a
# missed check must never strand an applicant — pipeline.py), and a test-key
# session answers from sandbox templates, so the whole e2e suite passes with
# the face container STOPPED. Measured, not assumed: with
# `docker stop veritas-serverless-face-1`, e2e/run.sh printed "e2e gate: PASS".
#
# So this talks to the container directly and asserts the vision actually runs.
#
#   FACE_URL=http://localhost:8100 GCS_URL=http://localhost:4588 ./e2e/face-service.sh
#   bash cbx.sh face <name>        # ...on the box, against `up`
#
# Compose/`up full` only: quick mode has no face container and no bucket.
set -euo pipefail
cd "$(dirname "$0")"
: "${FACE_URL:?set FACE_URL (compose: http://localhost:8100)}"
: "${GCS_URL:?set GCS_URL (compose: http://localhost:4588)}"
UPLOADS="${UPLOADS_BUCKET:-veritas-uploads}"
EVIDENCE="${EVIDENCE_BUCKET:-veritas-evidence}"
SID="face-gate-$RANDOM"

fail() { echo "FAIL: $*"; exit 1; }
put() { # $1 object path, $2 local file
  curl -sf -X POST "$GCS_URL/upload/storage/v1/b/$UPLOADS/o?uploadType=media&name=$1" \
    -H 'Content-Type: image/jpeg' --data-binary @"$2" >/dev/null \
    || fail "could not stage $2 into $UPLOADS/$1"
}
face() { curl -sf -X POST "$FACE_URL/$1" -H 'Content-Type: application/json' -d "{\"session_id\":\"$2\"}"; }

# 1. Models loaded, not merely a process listening. /health reports which
#    detector, which embedder and whether the PAD model is present — a
#    container that started without its baked models answers this differently.
health=$(curl -sf "$FACE_URL/health") || fail "face service unreachable at $FACE_URL"
echo "health -> $health"
[ "$(jq -r .ok <<<"$health")" = true ] || fail "face /health not ok: $health"
[ "$(jq -r '.model // empty' <<<"$health")" != "" ] || fail "no detector model loaded: $health"
[ "$(jq -r '.embedder // empty' <<<"$health")" != "" ] || fail "no embedder loaded: $health"
[ "$(jq -r .pad <<<"$health")" = true ] \
  || fail "PAD model missing — liveness would silently fall back to detector confidence: $health"

# 2. The quality gate discriminates. Same card, two capture tiers: the sharp
#    one must pass clean and the defocused one must come back naming "blur".
#    A stub, a broken OpenCV, or a rectify that returns garbage fails this —
#    asserting only "it answered 200" would not.
put "$SID-clean/doc-front.jpg" fixtures/docs/bd_nid_smart/bd_nid_smart_front_clean_00.png
put "$SID-blur/doc-front.jpg"  fixtures/docs/bd_nid_smart/bd_nid_smart_front_blur_00.png
clean=$(face doc-quality "$SID-clean") || fail "/doc-quality errored on the clean capture"
blur=$(face doc-quality "$SID-blur")   || fail "/doc-quality errored on the blurred capture"
echo "doc-quality clean -> $(jq -c '{quality_score, warnings}' <<<"$clean")"
echo "doc-quality blur  -> $(jq -c '{quality_score, reason, warnings}' <<<"$blur")"
[ "$(jq -r '.warnings | length' <<<"$clean")" = 0 ] || fail "the clean capture was flagged: $clean"
jq -e '.warnings | index("blur")' <<<"$blur" >/dev/null || fail "the blurred capture was NOT flagged: $blur"
# Ordering, not just labels: a gate that scores both frames identically has
# stopped measuring anything.
awk -v c="$(jq -r .quality_score <<<"$clean")" -v b="$(jq -r .quality_score <<<"$blur")" \
  'BEGIN { exit !(c > b) }' || fail "blurred capture did not score below the clean one"

# 3. Rectify writes the perspective-corrected side into evidence. This is the
#    object extraction and the portrait crop both prefer, so its absence
#    silently degrades both.
put "$SID/doc-front.jpg" fixtures/realistic/docs/bd_nid_smart/bd_nid_smart_front_captured_00.jpg
rect=$(curl -sf -X POST "$FACE_URL/rectify" -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"corners\":{}}") || fail "/rectify errored"
echo "rectify -> $rect"
curl -sf -o /dev/null "$GCS_URL/storage/v1/b/$EVIDENCE/o/$SID%2Fdoc-front-rect.jpg?alt=media" \
  || fail "/rectify reported $rect but wrote no $EVIDENCE/$SID/doc-front-rect.jpg"

# 4. The biometric half: detection + embedding on a document portrait. The
#    ghost cross-check is the tell that a SECOND embedding ran and was
#    compared — the card repeats its portrait, and a working embedder scores
#    the pair high. `found: true` alone would pass on a detector with no
#    embedder behind it.
portrait=$(face portrait "$SID") || fail "/portrait errored"
echo "portrait -> $portrait"
[ "$(jq -r .found <<<"$portrait")" = true ] || fail "no portrait found on the document: $portrait"
[ "$(jq -r .low_quality <<<"$portrait")" = false ] || fail "portrait came back low_quality: $portrait"
ghost=$(jq -r '.ghost_match // empty' <<<"$portrait")
[ -n "$ghost" ] || fail "no ghost_match: the second embedding never ran ($portrait)"
awk -v g="$ghost" 'BEGIN { exit !(g > 0.5) }' \
  || fail "ghost_match $ghost — the portrait and its own ghost image no longer match (was 0.90)"

# 5. Tamper signals: every named signal present. The API fuses these into
#    tamper_probability and fails open on any error, so a container that
#    returned {} here would cost the fraud signal in total silence.
tamper=$(face tamper-signals "$SID") || fail "/tamper-signals errored"
echo "tamper -> $(jq -c .signals <<<"$tamper")"
for signal in exif_software missing_camera_metadata double_compression ela_hotspot copy_move splicing; do
  jq -e ".signals | has(\"$signal\")" <<<"$tamper" >/dev/null || fail "tamper signal $signal missing: $tamper"
done

echo "face-service OK: models loaded, quality gate discriminates, rectify writes, portrait embeds, tamper scores"
