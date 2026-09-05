"""The error responses every /v1 operation can answer, declared once.

The customer API returns one JSON shape for every refusal (`{"error":
{code, message, doc_url}}`, docs/api.html error table). Until this map was
attached to the routers, the published /v1/openapi.json declared 200/422
only, so e2e/api-contract.sh (schemathesis) reported every documented 400,
401, 404 and 409 as "undocumented" — a gate nobody could turn green.
"""

_ERROR_SCHEMA = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message"],
            "properties": {
                "code": {"type": "string"},
                "message": {"type": "string"},
                "doc_url": {"type": "string"},
            },
        }
    },
}

ERROR_RESPONSES = {
    code: {"description": description, "content": {"application/json": {"schema": _ERROR_SCHEMA}}}
    for code, description in {
        400: "invalid_request — the body or query failed validation; message names the field",
        401: "unauthorized — missing, malformed or revoked API key",
        403: "insufficient_scope — valid key without the scope this operation needs",
        404: "not_found — no such resource for this account",
        409: "session_terminal / bad_state / result_not_ready / idempotency_conflict",
        413: "invalid_request — body over the cap",
        429: "rate_limited / usage_cap_exceeded",
    }.items()
}
