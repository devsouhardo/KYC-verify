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

# 1. Reachable, and honest about what that proves. /health does NOT prove a
#    model loaded: `model` echoes $FACE_MODEL_PACK, `embedder` is a ternary
#    that is never empty, and the InsightFace detector loads lazily on first
#    use — a container shipped without its baked weights answers this
#    identically. The one thing /health reads off disk is whether pad.onnx is
#    baked, so that is the only thing asserted here. Detector and embedder are
#    proven for real by step 4's ghost_match, PAD by step 6's `pad` mode.
health=$(curl -sf "$FACE_URL/health") || fail "face service unreachable at $FACE_URL"
echo "health -> $health"
[ "$(jq -r .ok <<<"$health")" = true ] || fail "face /health not ok: $health"
[ "$(jq -r .pad <<<"$health")" = true ] \
  || fail "pad.onnx is not in the image — liveness would fall back to detector confidence: $health"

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

# 6. The biometric half: /liveness-match, and with it MiniFASNet PAD, the
#    frame-quality floor, the top-k aggregation and embed B. Nothing else in
#    the repo executes any of it — every e2e session uses a test key, so
#    services/api answers from sandbox templates with canned scores.
#
#    A DISCRIMINATION, not a 200: the doc staged in step 3 carries face_id 0
#    (fixtures/realistic/manifest.json), so face 00 is the cardholder and face
#    01 is a different person — both scored against the SAME doc embedding
#    step 4 cached. A dead embedder, a broken cosine, or a match path that
#    stopped reading the frames cannot separate the two.
#
#    The frames are BUILT, not taken from fixtures/realistic/selfies/: those are
#    512x512 crops where the head fills the whole frame, and SCRFD misses a face
#    that large relative to its input. Measured against this container — the same
#    portrait scores 0 detections at 100% of frame and 0.88-0.90 once padded to
#    67% or less — which is why this leg answered `no_usable_frames` on every
#    run until the fixture was reshaped like an actual selfie.
SELFIES=fixtures/selfies
if [ ! -f "$SELFIES/face_00/selfie-001.jpg" ] || [ ! -f "$SELFIES/face_01/selfie-001.jpg" ]; then
  PY=../.venv/bin/python; [ -x "$PY" ] || PY=python3
  "$PY" fixtures/make-selfie-frames.py --face 00 --frames 2 >/dev/null \
    || fail "could not build the selfie frames (needs numpy + Pillow: ./scripts/setup.sh)"
  "$PY" fixtures/make-selfie-frames.py --face 01 --frames 2 >/dev/null \
    || fail "could not build the impostor selfie frames"
fi
lm() { curl -sf -X POST "$FACE_URL/liveness-match" -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"frame_count\":2}"; }
put "$SID/selfie-000.jpg" "$SELFIES/face_00/selfie-000.jpg"
put "$SID/selfie-001.jpg" "$SELFIES/face_00/selfie-001.jpg"
spoof=$(lm) || fail "/liveness-match errored on the pasted-photo burst"
echo "liveness-match spoof -> $(jq -c '{pad, pad_score, liveness, match, eligible_frames, portrait_px}' <<<"$spoof")"

# The frames reached the detector. Without this, everything below would also be
# true of a burst where no face was found at all — which is exactly the state
# this leg sat in while it used the tight-crop fixtures.
[ "$(jq -r '.portrait_px // empty' <<<"$spoof")" != "" ] \
  || fail "no portrait_px: the doc embedding never happened, so nothing was scored: $spoof"

# MiniFASNet actually produced a verdict. `pad` reports the scoring ATTEMPT, not
# Path.is_file(), so this is the line that catches PAD going quiet: it read
# "minifasnet" for months while pad_adapter.evaluate() returned score=None on
# every call and `liveness` was really RetinaFace detection confidence — which a
# printed photo maxes out.
[ "$(jq -r .pad <<<"$spoof")" = minifasnet ] \
  || fail "passive PAD scored nothing — liveness falls back to detector confidence: $spoof"

# ...and its verdict is the RIGHT one. These frames are a portrait pasted flat
# onto a background: a presentation attack, and PAD must refuse it. A model
# swapped for a stub, a threshold inverted, or scores that stop varying would
# all show up here as an accepted spoof.
THRESH=${PAD_REVIEW_THRESHOLD:-0.50}
awk -v s="$(jq -r .pad_score <<<"$spoof")" -v t="$THRESH" 'BEGIN { exit !(s < t) }' \
  || fail "PAD accepted a pasted-photo selfie (score $(jq -r .pad_score <<<"$spoof") >= $THRESH): $spoof"
# Ordering, not just the label: a rejected frame must contribute no match. The
# spec is explicit that a spoofed frame can never supply the winning similarity.
[ "$(jq -r .eligible_frames <<<"$spoof")" = 0 ] \
  || fail "a frame PAD rejected was still allowed to contribute a match score: $spoof"

echo "face-service OK: quality gate discriminates, rectify writes, portrait embeds, tamper scores, MiniFASNet scores and refuses a pasted-photo selfie"
# NOT covered here, and it is a fixture limit rather than a harness one: the
# accept side of liveness. Passing PAD needs a genuine live capture of a real
# person, which this repo deliberately does not carry — every face fixture is
# GAN-generated and flat, and PAD is right to refuse all of them. So the
# cardholder-vs-impostor match comparison has no runnable path here; the match
# maths itself is covered by step 4's ghost cross-check. See verify/SKILL.md.
