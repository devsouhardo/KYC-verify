#!/usr/bin/env bash
# The object-storage gate: the applicant's browser PUTs its capture straight
# into the bucket with a V4 signed URL and the API never sees the bytes
# (pipeline doc). This leg proves that whole path — the URL is minted and
# signed, the CORS preflight the browser makes first is answered, the PUT is
# accepted, and the object lands carrying the bytes that were sent.
#
# It exists because that path used to be untestable: with fake-gcs-server the
# API fell back to routing uploads through /j/upload-local, so nothing outside
# production ever exercised signing. floci-gcp serves real signed URLs and real
# per-bucket CORS, so this runs unchanged against compose and against a
# deployed API on real GCS.
#
#   API_URL=http://localhost:8000 TEST_KEY=vk_test_... \
#     [GUI_URL=http://localhost:8088] [GCS_URL=http://localhost:4588] ./e2e/storage-signed.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"
ORIGIN="${GUI_URL:-http://localhost:8088}"   # the journey origin the bucket must allow
BUCKET="${UPLOADS_BUCKET:-veritas-uploads}"

api() { curl -s -H "Authorization: Bearer $TEST_KEY" "$@"; }
fail() { echo "FAIL: $*"; exit 1; }

FRONT=$(mktemp /tmp/veritas-signed-XXXXXX.jpg)
base64 -d < fixtures/specimen.jpg.b64 > "$FRONT"
trap 'rm -f "$FRONT"' EXIT

LEVEL=$(api "$API_URL/v1/levels" | jq -r '.data[0].id')
[ "$LEVEL" != null ] || LEVEL=$(api -X POST "$API_URL/v1/levels" -H 'Content-Type: application/json' \
  -d '{"name":"storage-signed","documents":["bd_nid_smart"]}' | jq -r .id)

out=$(api -X POST "$API_URL/v1/sessions" -H 'Content-Type: application/json' \
  -d "{\"level\":\"$LEVEL\",\"reference\":\"storage-signed-$RANDOM\"}")
SID=$(jq -r .id <<<"$out"); TOK=$(jq -r .url <<<"$out" | sed 's|.*/s/||')
curl -sf -X POST "$API_URL/j/consent" -H 'Content-Type: application/json' -d "{\"token\":\"$TOK\"}" >/dev/null

# 1. The URL is minted, not stubbed. A relative /j/upload-local URL here means
#    the API gave up on signing and is proxying bytes — the exact regression
#    this leg exists to catch.
target=$(curl -sf -X POST "$API_URL/j/upload-url" -H 'Content-Type: application/json' \
  -d "{\"token\":\"$TOK\",\"kind\":\"doc-front\",\"frame\":0,\"doc_type\":\"bd_nid_smart\"}")
URL=$(jq -r .url <<<"$target"); RANGE=$(jq -r '.headers["x-goog-content-length-range"] // empty' <<<"$target")
case "$URL" in
  http://*|https://*) ;;
  *) fail "upload-url returned '$URL' — the API is proxying uploads, not signing them" ;;
esac
grep -q 'X-Goog-Algorithm=GOOG4-RSA-SHA256' <<<"$URL" || fail "upload URL carries no V4 signature: $URL"
grep -q 'X-Goog-Signature=' <<<"$URL" || fail "upload URL carries no V4 signature: $URL"
[ -n "$RANGE" ] || fail "upload target carries no x-goog-content-length-range header to sign the PUT with"
echo "signed PUT -> ${URL%%\?*} (v4, range $RANGE)"

# 2. The browser sends a preflight before that cross-origin PUT. Without the
#    bucket's CORS rule it never gets as far as the upload, and the journey
#    fails with nothing in the API logs to explain it.
pre=$(curl -s -o /dev/null -D - -X OPTIONS "$URL" \
  -H "Origin: $ORIGIN" -H 'Access-Control-Request-Method: PUT' \
  -H 'Access-Control-Request-Headers: content-type,x-goog-content-length-range' | tr -d '\r')
allow_origin=$(grep -i '^access-control-allow-origin:' <<<"$pre" | awk '{print $2}')
allow_headers=$(grep -i '^access-control-allow-headers:' <<<"$pre" | cut -d' ' -f2-)
[ "$allow_origin" = "$ORIGIN" ] || [ "$allow_origin" = "*" ] \
  || fail "bucket CORS does not allow $ORIGIN (got '${allow_origin:-none}') — browser uploads will fail"
grep -qi 'x-goog-content-length-range' <<<"$allow_headers" \
  || fail "bucket CORS does not allow the signed x-goog-content-length-range header (got '${allow_headers:-none}')"
echo "cors preflight -> allow-origin $allow_origin, allow-headers $allow_headers"

# 3. The PUT itself, exactly as the browser makes it: Origin set, signed headers
#    verbatim. The response needs its own allow-origin — a preflight that passes
#    and a response that does not is the nastiest shape of this bug, because the
#    bytes land and the applicant still sees the upload fail.
put_headers=$(curl -s -o /dev/null -D - -w '%{http_code}' -X PUT "$URL" \
  -H "Origin: $ORIGIN" -H 'Content-Type: image/jpeg' -H "x-goog-content-length-range: $RANGE" \
  --data-binary "@$FRONT" | tr -d '\r')
code=$(tail -1 <<<"$put_headers")
[[ "$code" =~ ^2 ]] || fail "signed PUT rejected with $code"
put_origin=$(grep -i '^access-control-allow-origin:' <<<"$put_headers" | awk '{print $2}')
[ "$put_origin" = "$ORIGIN" ] || [ "$put_origin" = "*" ] \
  || fail "the PUT response carries no allow-origin for $ORIGIN (got '${put_origin:-none}') — the browser will reject an upload that actually succeeded"
echo "PUT -> $code ($(wc -c < "$FRONT") bytes), allow-origin $put_origin"

# 4. The bytes are in the bucket, not merely accepted. Only assertable where the
#    object store is reachable from the runner — that is compose, not a
#    deployed environment whose buckets are private (as they must be).
if [ -n "${GCS_URL:-}" ]; then
  OBJ="${SID}%2F$(jq -r .path <<<"$target")"
  landed=$(mktemp /tmp/veritas-landed-XXXXXX.jpg)
  curl -sf "$GCS_URL/storage/v1/b/$BUCKET/o/$OBJ?alt=media" -o "$landed" \
    || fail "object $OBJ is not in $BUCKET after the PUT"
  cmp -s "$FRONT" "$landed" || fail "object in the bucket differs from the bytes that were PUT"
  echo "object -> $BUCKET/$(jq -r .path <<<"$target") byte-identical"
  rm -f "$landed"
else
  echo "bucket read-back skipped: set GCS_URL to assert the object landed (compose only)"
fi

# 5. The gate still holds on a signed URL: a selfie cannot be requested while
#    the session is on the document step, so no URL is minted for it at all.
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API_URL/j/upload-url" -H 'Content-Type: application/json' \
  -d "{\"token\":\"$TOK\",\"kind\":\"selfie\",\"frame\":0}")
[ "$code" = 409 ] || fail "selfie upload URL minted from the document step ($code, wanted 409)"
echo "state gate -> selfie refused with 409 from the document step"

echo "storage-signed OK: v4 signing + CORS + direct-to-bucket PUT against $API_URL"
