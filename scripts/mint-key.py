#!/usr/bin/env python3
"""Onboard a customer against the deployed Firestore: customer + default level
+ API key in one shot (keys are dashboard-minted in steady state; this covers
first-run and testing). Runs with ADC; prints the raw key exactly once.

  GCP_PROJECT=veritas-serverless python scripts/mint-key.py "Acme Bank" \
      [--live] [--retention 90] [--cap 10000] [--domain app.acme.com --domain acme.com] \
      [--custom-domain verify.acme.com]

--custom-domain only takes effect once its Certificate Manager cert-map entry
is provisioned (infra/terraform/hosting.tf, var.tenant_domains) — add it there
first, then terraform apply, then mint/patch the tenant.

redirect_domains and caps are then self-serve via the dashboard (/d/settings).
"""

import argparse
import hashlib
import os
import secrets


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--retention", type=int, default=90, help="evidence retention in days")
    ap.add_argument("--cap", type=int, default=None, help="monthly session cap (unset = uncapped)")
    ap.add_argument("--domain", action="append", default=[], help="redirect_url domain allowlist entry (repeatable)")
    ap.add_argument("--custom-domain", default=None, help="hosted-journey CNAME, e.g. verify.acme.com (G10.4)")
    args = ap.parse_args()
    project = os.environ["GCP_PROJECT"]

    from google.cloud import firestore, secretmanager

    pepper = (
        secretmanager.SecretManagerServiceClient()
        .access_secret_version(name=f"projects/{project}/secrets/api-key-pepper/versions/latest")
        .payload.data.decode()
    )
    db = firestore.Client(project=project)

    customer_id = "cus_" + secrets.token_hex(6)
    raw = ("vk_live_" if args.live else "vk_test_") + secrets.token_urlsafe(24)
    level_id = "lv_" + secrets.token_hex(6)

    customer = {"name": args.name, "retentionDays": args.retention, "redirect_domains": args.domain}
    if args.cap is not None:
        customer["monthly_cap"] = args.cap
    if args.custom_domain:
        customer["custom_domain"] = args.custom_domain
    db.collection("customers").document(customer_id).set(customer)
    # Same doc shape as app.auth.mint_key — keep in sync.
    db.collection("apiKeys").document(raw[:16]).set({
        "prefix": raw[:16],
        "customer_id": customer_id,
        "hash": hashlib.sha256((pepper + raw).encode()).hexdigest(),
        "live": args.live, "revoked": False, "scopes": ["*"],
    })
    db.collection("levels").document(level_id).set({
        "id": level_id, "customer_id": customer_id, "name": "default",
        "documents": ["bd_nid_smart", "bd_nid_old", "passport", "bd_dl"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    print(f"customer: {customer_id}\nlevel:    {level_id}\nkey:      {raw}   <- shown once, store it now")


if __name__ == "__main__":
    main()
