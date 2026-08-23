# Golden set — real consented captures

The one fixture tier that cannot be generated: real Bangladeshi documents,
photographed by real hands. It is the only ground truth for calibrating
DocAI extraction and the face-match/liveness thresholds before real
applicants hit them. Everything else (synthetic docs, realistic renders,
MIDV-2020) approximates; this measures.

**Never commit images here.** `local/` is gitignored; the shared copy lives in
a private GCS prefix (`gs://<project-bucket>/golden/`, uniform access, no
public grants). Sync down with `gsutil -m rsync -r gs://<bucket>/golden e2e/fixtures/golden/local`.

## Capture protocol (~10 shots is the sweet spot)

Consent first: only your own documents or a teammate's, given knowingly, for
this purpose. Then per document (NID front+back, and ideally one passport and
one driving licence):

1. **good** — daylight, flat on a table, framed like the journey asks.
2. **bad-light** — dim room or harsh side lamp, slight angle.
3. **glare** — overhead light or flash bouncing off the laminate.

Phone camera, no editing, original JPEG. Name files
`<who>_<doc>_<side>_<condition>.jpg` (e.g. `siam_nid_front_glare.jpg`).

## expected.json

One entry per capture, next to the images in `local/`:

```json
[
  {
    "file": "siam_nid_front_good.jpg",
    "doc_type": "bd_nid_smart",
    "side": "front",
    "should_pass_quality": true,
    "fields": {
      "full_name": "MD EHSANUL HAQUE SIAM",
      "date_of_birth": "2002-01-01",
      "id_number": "1234567890"
    },
    "selfie": "siam_selfie.jpg"
  }
]
```

`fields` and `selfie` are optional — leave them out for shots that only
exercise the quality gate. `should_pass_quality: false` marks deliberate
bad captures the gate must reject.

## Running it

```sh
.venv/bin/python scripts/golden-eval.py            # local/ by default
.venv/bin/python scripts/golden-eval.py --dir /path/to/captures
```

The script grades every capture (doc quality + tamper false-positive check)
and, when `OCR_PROVIDER` is a real provider, diffs extracted fields against
`fields`. Extraction rows are skipped under the stub — the stub returns
canned values, comparing them would be theater.
