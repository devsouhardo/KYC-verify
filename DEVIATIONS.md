# Deviations from the VerifyFlow technical document

Source: `VerifyFlow_Technical_Document.pdf` (24 pp, 2025). This file records every
place where veritas-serverless deliberately does NOT follow that document, and
why ours is the better call for this product. Decisions confirmed by Siam on
2026-08-19. Everything not listed here is being followed — tracked as the 13
milestone groups (G0–G12) on the repo issues / project board.

## Language & architecture

| PDF says | We do | Why ours is better |
|---|---|---|
| Go 1.22 + Gin core API, gRPC microservices | Python FastAPI, two Cloud Run services | The API layer is I/O-bound orchestration — latency lives in Document AI calls (seconds) and face inference, not the runtime. Go's real wins (cold start, RAM) are neutralized by Cloud Run min-instances for cents. The ML half must stay Python regardless, so Go would mean maintaining two languages with a 2–3 person team, permanently, for no user-visible speed. Revisit only if a profiled bottleneck lands in the API layer itself. |
| Kubernetes (GKE Autopilot), Helm, ArgoCD, Kong + Nginx gateway | Cloud Run + Firebase Hosting rewrite, Cloud Build deploy | Repo golden rule: Cloud Run only. Request-based billing, scale-to-zero, no cluster to operate. Gateway concerns (rate limits, auth, body caps) live in `ApiGuards` middleware — including the cross-instance rate limiter. Revisit at sustained ~10M verifications/day, which is a nice problem to have. |
| Multi-region active-active | Single region (asia-southeast1) + PITR backups | Active-active doubles infra cost and complexity for an SLA no current customer buys. Data-residency siloing joins the same G12 evaluation spike when a regulated customer requires it. Not built now. |
| Per-field envelope encryption (per-row DEK + Vault KEK) | Google-managed encryption at rest (Firestore/Cloud SQL/GCS default) | Every byte is already AES-encrypted at rest by GCP; the PDF's envelope layer defends against DB-dump exfiltration specifically. Deliberately deferred: G0.1 designs PII columns so a per-field envelope can be added without schema change, and the G12.4 threat model evaluates when CMEK/envelope is warranted (likely: first enterprise/regulated tenant). |

## Data layer

| PDF says | We do | Why |
|---|---|---|
| Supabase-managed PostgreSQL | **PostgreSQL — but on Cloud SQL** (G0 migration, replacing Firestore) | We agree with the PDF that the compliance-shaped workload (audit exports, jurisdiction rules, risk features, credential registries) is relational — that migration is happening. But Supabase adds a second vendor for auth helpers and realtime we don't need: auth is Identity Platform, and we're GCP-native for IAM, private networking, and Terraform. |
| Redis 7 + Upstash for cache/rate limits | Shared window counters in the primary store (Firestore today, SQL after G0) + Cloud Tasks | Our distributed rate limiter and webhook queue already work without a cache tier. Add Memorystore only when a profiled hot path demands it. |
| ClickHouse for analytics | SQL materialized views first, BigQuery when scale demands | Self-hosting ClickHouse is an ops tax that makes no sense below billions of rows. BigQuery is the GCP-native step when rollups outgrow Postgres (G10.1). |

## AI / ML stack (model-choice rule: ours if better)

| PDF says | We do | Why |
|---|---|---|
| GPT-4o Vision + fine-tuned LLaMA 3 8B for extraction | Document AI OCR + Gemini extraction ladder | Already built, GCP-native, no OpenAI vendor+DPA addition, and the gate ladder controls spend per document. Accuracy is enforced per doc type by the G11 eval gates — if the ladder loses on evals for a doc class, that's the trigger to revisit, not vendor fashion. |
| FaceNet for biometric match | InsightFace ArcFace (buffalo_l) | ArcFace outperforms FaceNet on every public benchmark that matters; the PDF's own comparable products use ArcFace-class embeddings. Already serving. |
| Fine-tuned ViT-B/16 classifier trained on 12M images | Gemini-vision classification behind a swappable interface (G1.2) | We have no 12M-image dataset and don't need one to hit the accuracy bar for our supported doc set. The interface is designed so a trained model can replace the prompt-based classifier without call-site changes — the eval set (G1.1) decides when that's warranted. |
| XGBoost risk model trained on 50M labeled sessions | Transparent weighted-rules aggregator v1 (G3.4) | We have zero labeled fraud sessions; training data doesn't exist yet. G3.6 collects reviewer labels from day one so a learned model becomes possible when volume exists. Explainable weights also make regulator conversations easier. |
| NVIDIA Triton GPU inference serving | CPU Cloud Run face container | Existing spec decision: CPU first, attach serverless GPU only if p95 demands. Triton is for fleets of GPU models we don't run. |
| Weekly retraining, MLflow + Vertex pipelines, Stable Diffusion synthetic data | Deferred | Meaningless until custom models exist (see above). Becomes real work the day G1/G3 evals justify a trained model. |

## Security & platform tooling

| PDF says | We do | Why |
|---|---|---|
| HashiCorp Vault | Secret Manager | Native, audited, Terraform-wired, zero servers. Vault earns its keep with dynamic DB creds across many platforms — we have one. |
| Open Policy Agent (RBAC) | App-level role checks (admin/reviewer/viewer claims) + key scopes | Three roles and six scopes don't need a policy engine sidecar. |
| Auth0 for dashboard auth | GCP Identity Platform | Already integrated (custom claims, Firebase tokens). Auth0 is a parallel vendor for the same job. |
| Prometheus + Grafana + Jaeger + Loki + PagerDuty | Cloud Monitoring / Logging / Trace + alert policies | The managed equivalents, already partly wired (G12.3 completes coverage). Self-hosting an observability stack on a serverless platform is backwards. |
| Snyk | pip-audit + Trivy + OWASP ZAP (G12.1) | Same coverage classes without a paid seat; ZAP and Trivy are kept as the PDF says. |

## Product scope trims (agreed)

- **Flow builder v1 is scoped to a level-config editor** (steps, doc types,
  thresholds, review rules) — not an arbitrary workflow DAG engine. The PDF's
  "custom workflow builder" as a general DAG product is a company in itself.
- **B2C consumer wallet app** (PDF Phase 4) is not scheduled; the holder wallet
  MVP lives inside the hosted journey (G6.6). Native wallet app is a future
  decision after credential volume exists.
- **Pricing figures, revenue projections, fundraising, GTM sections** of the PDF
  are business content — not tracked on the engineering board. Billing
  *mechanics* (Stripe metering, plan gates) are G7.
- **SMS OTP fallback and result SMS** ship behind the environment-level
  `TWILIO_ENABLED=0` flag (Twilio cost) in G9, plus a per-tenant opt-in; email
  notifications (SendGrid) are the default channel. The Twilio auth token stays
  in Secret Manager and is not mounted unless the environment flag is enabled.
- **Sanctions/PEP data**: free official OFAC/UN/EU consolidated lists with
  in-house fuzzy matching first (G5); a commercial feed (Dow Jones etc.) is a
  drop-in behind the same interface when a customer's risk appetite pays for it.

## Where the PDF wins and we changed course

For the record, the document changed our minds on two things: PostgreSQL as the
primary store (G0 — Firestore was the right MVP call, wrong compliance-platform
call), and full native mobile capture SDKs rather than webview wrappers (G8).
