"""Prefixed ids and tokens, per the API reference: vs_ session, lv_ level,
ev_ event, fl_ file. Session link tokens are >=128-bit urlsafe."""

import secrets


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def new_session_token() -> str:
    return "tk_" + secrets.token_urlsafe(24)
