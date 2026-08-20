#!/usr/bin/env python3
"""DEPRECATED (G10.5): use the dashboard's Team page (POST /d/team/invite,
POST /d/team/{uid}/role) instead — it's self-serve, admin-gated, and writes an
audit event. This script is kept working as a break-glass fallback only.

Set the custom claims the dashboard auth verifies (customerId, role) on an
Identity Platform user. One-time per dashboard user; runs with ADC.

  python scripts/set-dashboard-claims.py <email> <customer_id> <admin|reviewer|viewer>
"""

import json
import os
import sys

import google.auth
import google.auth.transport.requests
import httpx


def main() -> None:
    email, customer_id, role = sys.argv[1], sys.argv[2], sys.argv[3]
    assert role in ("admin", "reviewer", "viewer"), "role must be admin|reviewer|viewer"
    creds, project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", project)
    creds.refresh(google.auth.transport.requests.Request())
    headers = {"Authorization": f"Bearer {creds.token}", "x-goog-user-project": project}
    base = "https://identitytoolkit.googleapis.com/v1"

    r = httpx.post(f"{base}/projects/{project}/accounts:lookup", headers=headers, json={"email": [email]})
    r.raise_for_status()
    users = r.json().get("users", [])
    assert users, f"no Identity Platform user for {email}"
    uid = users[0]["localId"]

    r = httpx.post(
        f"{base}/projects/{project}/accounts:update",
        headers=headers,
        json={"localId": uid, "customAttributes": json.dumps({"customerId": customer_id, "role": role})},
    )
    r.raise_for_status()
    print(f"claims set on {email}: customerId={customer_id} role={role} (takes effect on next token refresh)")


if __name__ == "__main__":
    main()
