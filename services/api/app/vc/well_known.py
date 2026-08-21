"""did:web resolution. Mounted at the root because the path is fixed by the
did:web method — `did:web:example.com` is *defined* as
`https://example.com/.well-known/did.json` and nothing else."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.vc.keys import did_document

router = APIRouter()

# Long enough that resolution is not a per-verification round trip, short
# enough that the rotation runbook's "wait for caches to clear" step is five
# minutes rather than a shrug.
CACHE_S = 300


@router.get("/.well-known/did.json", include_in_schema=False)
def did_json():
    """Public by design: a verifier who has never met us must be able to fetch
    this, from a browser wallet included — hence the open CORS header on this
    one document. It carries public keys and nothing else."""
    return JSONResponse(
        did_document(),
        media_type="application/did+json",
        headers={
            "Cache-Control": f"public, max-age={CACHE_S}",
            "Access-Control-Allow-Origin": "*",
        },
    )
