#!/usr/bin/env python3
"""Bootstrap a customer + default level + API key against the deployed
Firestore (keys are dashboard-minted in steady state; this covers first-run
and testing). Runs with ADC; prints the raw key exactly once.

  GCP_PROJECT=veritas-dev python scripts/mint-key.py "Acme Bank" [--live]
"""

import hashlib
import os
import secrets
import sys


def main() -> None:
    name = sys.argv[1]
    live = "--live" in sys.argv
    project = os.environ["GCP_PROJECT"]

    from google.cloud import firestore, secretmanager

    pepper = (
        secretmanager.SecretManagerServiceClient()
        .access_secret_version(name=f"projects/{project}/secrets/api-key-pepper/versions/latest")
        .payload.data.decode()
    )
    db = firestore.Client(project=project)

    customer_id = "cus_" + secrets.token_hex(6)
    raw = ("vk_live_" if live else "vk_test_") + secrets.token_urlsafe(24)
    level_id = "lv_" + secrets.token_hex(6)

    db.collection("customers").document(customer_id).set({
        "name": name, "retentionDays": 90, "redirect_domains": [],
    })
    db.collection("apiKeys").document(raw[:16]).set({
        "customer_id": customer_id,
        "hash": hashlib.sha256((pepper + raw).encode()).hexdigest(),
        "live": live, "revoked": False,
    })
    db.collection("levels").document(level_id).set({
        "id": level_id, "customer_id": customer_id, "name": "default",
        "documents": ["bd_nid_smart", "bd_nid_old", "passport", "bd_dl"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    print(f"customer: {customer_id}\nlevel:    {level_id}\nkey:      {raw}   <- shown once, store it now")


if __name__ == "__main__":
    main()
