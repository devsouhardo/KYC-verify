-- 0001_init.sql — G0.1: full relational schema for the Firestore -> Cloud SQL
-- migration (issue #18). One table per collection in services/api/app/db.py,
-- plus the auxiliary collections the code writes (tokens, webhookConfig,
-- events, files, idempotency, rateLimits, audit, outbox).
--
-- Conventions:
--   * IDs stay the app-generated TEXT ids ("cus_…", "vs_…", "lv_…", "ev_…").
--   * Firestore's ISO-string created_at / float expires_at_epoch become
--     TIMESTAMPTZ; the G0.3 adapter converts at the boundary. Microsecond
--     precision is preserved, so string-cursor ordering == timestamp ordering.
--   * PII-bearing values (extracted field values, face embedding) are opaque
--     BYTEA blobs with a nullable key_version column: NULL = plaintext UTF-8
--     today; when per-field envelope encryption lands (DEVIATIONS.md), the
--     blob becomes ciphertext and key_version names the DEK version — no
--     schema change needed.
--   * Applied via alembic (versions/0001_init.py executes this file verbatim)
--     or directly: psql --single-transaction -f migrations/0001_init.sql.
--     No BEGIN/COMMIT here — the runner owns the transaction.

-- Status machine (services/api/app/state.py). The value domain is enforced
-- here; legal *transitions* stay in app code behind the CAS (G0.4).
CREATE TYPE session_status AS ENUM (
  'created',
  'doc_captured',
  'extracting',
  'extraction_failed',
  'face_pending',
  'deciding',
  'approved',
  'review',
  'declined',
  'expired',
  'abandoned_consent',
  'canceled'
);

-- customers/{id}
CREATE TABLE tenants (
  id               TEXT PRIMARY KEY,
  name             TEXT NOT NULL DEFAULT '',
  redirect_domains TEXT[] NOT NULL DEFAULT '{}',
  retention_days   INT NOT NULL DEFAULT 90 CHECK (retention_days BETWEEN 1 AND 3650),
  monthly_cap      INT CHECK (monthly_cap >= 0),  -- NULL = uncapped
  metadata         JSONB NOT NULL DEFAULT '{}',
  compliance_jurisdictions TEXT[] NOT NULL DEFAULT '{}',  -- keys into jurisdiction_rules (G5.4)
  -- Billing (G7.1). The plan is ours and every tenant has one; the Stripe id is
  -- theirs and only exists once a billing action has needed it. UNIQUE because
  -- two tenants sharing a Stripe customer would bill one for the other's usage.
  plan             TEXT NOT NULL DEFAULT 'starter' CHECK (plan IN ('starter','growth','enterprise')),
  stripe_customer_id TEXT UNIQUE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- apiKeys/{prefix} — hash is sha256(pepper + raw key); raw is never stored.
CREATE TABLE api_keys (
  prefix      TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  key_hash    TEXT NOT NULL,
  live        BOOLEAN NOT NULL,
  revoked     BOOLEAN NOT NULL DEFAULT FALSE,
  scopes      TEXT[] NOT NULL DEFAULT '{*}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX api_keys_by_customer ON api_keys (customer_id);

-- levels/{id} — customer_id NULL = shared/system level (v1.py accepts both).
CREATE TABLE levels (
  id                 TEXT PRIMARY KEY,
  customer_id        TEXT REFERENCES tenants(id),
  name               TEXT NOT NULL DEFAULT '',
  documents          TEXT[] NOT NULL DEFAULT '{}',
  steps              TEXT[] NOT NULL DEFAULT '{document,face}',
  thresholds         JSONB NOT NULL DEFAULT '{}',
  auto_approve       BOOLEAN NOT NULL DEFAULT TRUE,
  -- G6.3: no level issues a credential until someone turns it on. A credential
  -- is a durable statement about a person; minting them is a decision.
  issue_credential   BOOLEAN NOT NULL DEFAULT FALSE,
  credential_claims  TEXT[] NOT NULL DEFAULT '{}',  -- empty = the module default subset
  thresholds_updated JSONB,  -- {at, by} audit stamp from /d threshold tweaks
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX levels_by_customer ON levels (customer_id);

-- sessions/{id} — creation fields from v1.py create_session_for, plus the
-- fields journey.py/dashboard.py attach as the verification progresses.
-- extraction.fields is normalized into extracted_fields below; the extraction
-- column keeps the non-PII remainder (path, checks).
CREATE TABLE sessions (
  id             TEXT PRIMARY KEY,
  customer_id    TEXT NOT NULL REFERENCES tenants(id),
  live           BOOLEAN NOT NULL,
  level          TEXT NOT NULL REFERENCES levels(id),
  reference      TEXT NOT NULL DEFAULT '',
  redirect_url   TEXT NOT NULL DEFAULT '',
  locale         TEXT NOT NULL DEFAULT 'en',
  status         session_status NOT NULL DEFAULT 'created',
  erased         BOOLEAN NOT NULL DEFAULT FALSE,
  attempts       JSONB NOT NULL DEFAULT '{}',      -- {stage: count}
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at     TIMESTAMPTZ NOT NULL,             -- was expires_at_epoch (float)
  level_snapshot JSONB,                            -- level config as of session creation (G10.8); pipeline decides against this, never the live level. NULL = pre-G10.8 session, falls back to live
  -- attached during the journey
  doc_type       TEXT,
  corners        JSONB,                            -- {kind: flat quad points}
  signals        JSONB,                            -- device hints from /j/consent (G3.1); see docs/privacy.html
  extraction     JSONB,                            -- {path, checks} — fields live in extracted_fields
  id_number_key  TEXT,                             -- normalized doc-number key for duplicate detection
  face_challenge JSONB,                            -- {prompt, issued_at}
  face           JSONB,                            -- scores {match, liveness, ...}
  tamper         JSONB,                            -- {probability, signals, regions} — fused tamper score (G2.4)
  risk_features  JSONB,                            -- {features, risk_score, risk_flags, fraud_category} frozen at decision time (G3.3/G3.4)
  screening      JSONB,                            -- watchlist screening outcome (G5.3): filed whenever screening ran, hit or not
  decision       JSONB,                            -- {outcome, reasons[], decided_by, reviewer_note, decided_at}
  evidence_paths JSONB,                            -- {name: {bucket, path, file_id}}
  face_embed     BYTEA,                            -- biometric template, opaque (envelope-ready)
  face_embed_key_version SMALLINT,                 -- NULL = plaintext
  fast_pass      JSONB,                            -- presented-credential anchor (G6.5): {vc_id, subject_id, anchor_session, claims}. Set = this session is a fast pass; the anchor id never leaves the server
  credential_issued TEXT,                          -- the vc_id issued on approval (G6.3); NULL = none. The id, not a flag: "which credential came out of this session" is the question actually asked
  metadata       JSONB NOT NULL DEFAULT '{}'       -- customer-supplied metadata (PDF port)
);
-- List/pagination path: list_sessions(customer_id, status?, live, before_created).
CREATE INDEX sessions_list ON sessions (customer_id, live, created_at DESC);
-- Cron sweeps: expire_stale / purge-sandbox filter on expiry + status + erased.
CREATE INDEX sessions_sweep ON sessions (expires_at);
-- Duplicate-identity lookup among approved sessions (journey.py).
CREATE INDEX sessions_id_number_key ON sessions (customer_id, id_number_key)
  WHERE id_number_key IS NOT NULL;

-- Reviewer feedback labels (G3.6): one append-only row per manual decision,
-- pairing the risk features the machine saw with the verdict a human reached.
-- This is the training set a learned risk model needs and does not have yet
-- (DEVIATIONS.md) — collecting from day one is what makes it possible later.
-- No FK to sessions on purpose: a label must outlive erasure of the session's
-- PII, and it can, because it holds only derived counts and an outcome.
CREATE TABLE risk_labels (
  id           TEXT PRIMARY KEY,
  customer_id  TEXT NOT NULL REFERENCES tenants(id),
  session_id   TEXT NOT NULL,
  live         BOOLEAN NOT NULL DEFAULT TRUE,   -- sandbox rows would poison a training set
  at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  outcome      TEXT NOT NULL,                   -- the label: what the reviewer decided
  auto_outcome TEXT NOT NULL DEFAULT '',        -- what the machine had decided (the error signal)
  reasons      TEXT[] NOT NULL DEFAULT '{}',
  note         TEXT NOT NULL DEFAULT '',
  risk_score   DOUBLE PRECISION,
  risk_flags   TEXT[] NOT NULL DEFAULT '{}',
  features     JSONB NOT NULL DEFAULT '{}'      -- the frozen feature vector (G3.3)
);
CREATE INDEX risk_labels_by_customer ON risk_labels (customer_id, at DESC);

-- extraction.fields normalized: one row per extracted field, per-field
-- confidence (issue: PDF port). value is an opaque blob — see header note.
CREATE TABLE extracted_fields (
  session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  value       BYTEA,
  key_version SMALLINT,                            -- NULL = plaintext UTF-8
  confidence  DOUBLE PRECISION NOT NULL DEFAULT 0,  -- REAL would mangle 0.98 -> 0.9800000190…
  edited      BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (session_id, name)
);

-- sessions/{id}/events subcollection. No FK to sessions on purpose: the app
-- also writes tenant-level audit streams under pseudo-ids ("settings",
-- "keys", "offboard") via the same append_event path (dashboard.py).
CREATE TABLE session_events (
  id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  session_id TEXT NOT NULL,
  at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  type       TEXT NOT NULL,
  data       JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX session_events_stream ON session_events (session_id, at);

-- tokens/{token} — journey link tokens (auth.py require_session_token).
CREATE TABLE tokens (
  token      TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX tokens_by_session ON tokens (session_id);

-- webhookConfig/{customerId}_{env} — composite key replaces the string id.
-- G0.7 migration: a legacy env-less doc is copied into both env rows.
CREATE TABLE webhook_configs (
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  live        BOOLEAN NOT NULL,
  url         TEXT,
  events      TEXT[] NOT NULL DEFAULT '{}',
  secret      TEXT NOT NULL,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (customer_id, live)
);

-- events/{id} — webhook delivery log behind /v1/events (webhooks.py emit).
CREATE TABLE events (
  id          TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  type        TEXT NOT NULL,
  live        BOOLEAN NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL,
  data        JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX events_list ON events (customer_id, live, created_at DESC);

-- files/{id} — evidence file registry behind /v1/files/{id}.
CREATE TABLE files (
  id          TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  bucket      TEXT NOT NULL,
  path        TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX files_by_session ON files (session_id);

-- usage/{customerId_yyyymm} — the Firestore doc's dynamic counter fields
-- (sessions_created, extraction_*, decisions_*, hist_*) become one row per
-- metric; bump_usage is INSERT .. ON CONFLICT DO UPDATE SET n = usage.n + 1.
CREATE TABLE usage (
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  month       CHAR(6) NOT NULL,                    -- 'YYYYMM'
  metric      TEXT NOT NULL,
  n           BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (customer_id, month, metric)
);

-- idempotency/{sha256(rate_key:path:idem_key)} (middleware.py).
CREATE TABLE idempotency (
  id         TEXT PRIMARY KEY,
  body_hash  TEXT NOT NULL,
  response   TEXT NOT NULL,
  status     SMALLINT NOT NULL,
  at         TIMESTAMPTZ NOT NULL DEFAULT now()   -- 24 h TTL, reaped by cron
);
CREATE INDEX idempotency_expiry ON idempotency (at);

-- rateLimits/{key_window} — shared fixed-window counters (db.py rate_count).
-- Firestore TTL reaping becomes a cron DELETE on expires_at.
CREATE TABLE rate_windows (
  rate_key   TEXT NOT NULL,
  window_id  BIGINT NOT NULL,                      -- epoch // window seconds
  n          INT NOT NULL DEFAULT 0,
  expires_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (rate_key, window_id)
);
CREATE INDEX rate_windows_expiry ON rate_windows (expires_at);

-- audit/{id} — tenant-scoped audit records written outside a session stream
-- (v1.py patch_level). Found in code beyond the issue's table list.
CREATE TABLE audit (
  id          TEXT PRIMARY KEY,
  customer_id TEXT REFERENCES tenants(id),
  type        TEXT NOT NULL,
  data        JSONB NOT NULL DEFAULT '{}',
  at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- outbox/{event_id} — local-mode webhook delivery record (webhooks.py); tests
-- assert on it, and G0.6 runs dev-local + e2e against Postgres.
CREATE TABLE outbox (
  event_id   TEXT PRIMARY KEY,
  url        TEXT NOT NULL,
  signature  TEXT NOT NULL,
  body       TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- watchlistEntries/{list}:{entry_id} — the consolidated sanctions lists
-- (G5.1). Global, not tenant-scoped: one copy of OFAC/UN/EU serves everyone.
-- Loads are whole-list replacements stamped with load_version, so a delisting
-- disappears and re-running an unchanged download is a no-op (db.py
-- load_watchlist).
CREATE TABLE watchlist_entries (
  id           TEXT PRIMARY KEY,                  -- "{list}:{entry_id}"
  list         TEXT NOT NULL,                     -- ofac | un | eu
  entry_id     TEXT NOT NULL,                     -- the source's own id
  names        TEXT[] NOT NULL DEFAULT '{}',      -- normalized, primary first
  dob          TEXT NOT NULL DEFAULT '',          -- 'YYYY-MM-DD' or 'YYYY' or ''
  meta         JSONB NOT NULL DEFAULT '{}',       -- raw names, aliases, programs, all dobs
  tokens       TEXT[] NOT NULL DEFAULT '{}',      -- literal name tokens + phonetic keys
  load_version TEXT NOT NULL,                     -- content hash + normalizer revision
  loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX watchlist_entries_by_list ON watchlist_entries (list, loaded_at DESC);
-- Candidate retrieval is an array-overlap on tokens; GIN is what keeps a check
-- against the full lists inside its latency budget (db.py search_watchlist).
CREATE INDEX watchlist_entries_tokens ON watchlist_entries USING GIN (tokens);

-- jurisdictionRules/{jurisdiction} — what a KYC level must do to satisfy a
-- regulator (G5.4). Seeded from app/compliance/jurisdictions.py the first time
-- the table is empty, then never overwritten: an operator has to be able to
-- correct a rule without waiting for a release, so the row wins over the code.
CREATE TABLE jurisdiction_rules (
  jurisdiction         TEXT PRIMARY KEY,              -- 'FATF' baseline, then ISO-3166 alpha-2
  name                 TEXT NOT NULL DEFAULT '',
  required_steps       TEXT[] NOT NULL DEFAULT '{}',  -- every one must be in the level's steps
  required_doc_classes TEXT[] NOT NULL DEFAULT '{}',  -- the level must accept at least one
  retention_min_days   INT NOT NULL DEFAULT 0,
  notes                TEXT NOT NULL DEFAULT ''
);

-- level_revisions/{id} — append-only: one row per level config change,
-- snapshotting the config as it stood BEFORE the change (G10.6 flow builder
-- rollback). Editing a level never writes here retroactively and never
-- touches sessions — an in-flight session's own row is untouched by a level
-- edit, only future decisions read the new config.
CREATE TABLE level_revisions (
  id          TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES tenants(id),
  level_id    TEXT NOT NULL REFERENCES levels(id),
  snapshot    JSONB NOT NULL,
  created_by  TEXT NOT NULL DEFAULT '',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX level_revisions_by_level ON level_revisions (level_id, created_at DESC);

-- credentials/{vc_id} — the issuer's own copy of every W3C VC we sign (G6.1).
-- trust_level: 1 doc-only, 2 doc+liveness, 3 doc+liveness+biometric binding —
-- a ladder, not a score (services/api/app/vc/__init__.py, docs/credentials.html).
-- No FK to sessions: a credential must outlive erasure of the session that
-- earned it, exactly like risk_labels.
CREATE TABLE verifiable_credentials (
  vc_id             TEXT PRIMARY KEY,             -- 'vc_…'
  -- Who the credential is about, minted fresh per credential and linking to
  -- nothing (G6.T8) — which is why there is no subjects table for it to
  -- reference. Two credentials for the same person share no identifier, so
  -- the registry can say a credential is revoked without ever being able to
  -- say two of them are one person. docs/credentials.html has the reasoning
  -- and what it costs.
  subject_id        TEXT NOT NULL,                -- 'sub_…
  customer_id       TEXT NOT NULL REFERENCES tenants(id),
  session_id        TEXT,                         -- the verification it attests, when there was one
  live              BOOLEAN NOT NULL DEFAULT TRUE,
  issuer_did        TEXT NOT NULL,                -- did:web:<domain> that signed it
  payload_jwt       TEXT NOT NULL DEFAULT '',     -- the signed VC-JWT, cleared by erasure
  claims            JSONB NOT NULL DEFAULT '{}',  -- the disclosed subset, cleared by erasure
  trust_level       SMALLINT NOT NULL CHECK (trust_level BETWEEN 1 AND 3),
  issued_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at        TIMESTAMPTZ NOT NULL,
  revoked           BOOLEAN NOT NULL DEFAULT FALSE,
  revoked_at        TIMESTAMPTZ,
  -- The bit this credential owns in the published Bitstring Status List
  -- (G6.4). Unique per issuer: two credentials sharing a bit means revoking
  -- one revokes both.
  status_list_index INTEGER NOT NULL UNIQUE,
  -- G6.6 holder wallet: the passkey bound to this credential (WebAuthn
  -- credential id, DER public key, signature counter) and the sha256 of the
  -- emailed fallback link. Hashed like an API key: a database copy must not be
  -- enough to open somebody's wallet. Cleared by erasure with the claims.
  holder            JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX credentials_by_customer ON verifiable_credentials (customer_id, live, issued_at DESC);
CREATE INDEX credentials_by_session ON verifiable_credentials (session_id) WHERE session_id IS NOT NULL;

-- The bit each credential owns in the published Bitstring Status List (G6.3).
-- A sequence rather than max()+1: two approvals landing together would race for
-- the same bit and one would lose to the unique constraint. Gaps are free.
CREATE SEQUENCE vc_status_list_index AS INTEGER MINVALUE 0 START 0;
