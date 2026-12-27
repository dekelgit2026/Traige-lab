-- Same tables as services/triage/app/store.py, owned by triage_owner.
-- triage_app (the service) cannot UPDATE or DELETE approvals or the audit log.
SET ROLE triage_owner;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE requests (
  id text PRIMARY KEY, source_key text NOT NULL UNIQUE, thread_key text, channel text NOT NULL,
  sender text, sender_verified boolean NOT NULL, account_id text, category text, priority text,
  status text NOT NULL, received_at timestamptz NOT NULL, approval_due_at timestamptz,
  claimed_by text, claimed_at timestamptz, follow_up_of text, record jsonb NOT NULL, updated_at timestamptz NOT NULL);
CREATE INDEX ON requests (status); CREATE INDEX ON requests (thread_key); CREATE INDEX ON requests (account_id);

CREATE TABLE actions (
  id text PRIMARY KEY, request_id text NOT NULL REFERENCES requests(id), seq int NOT NULL, type text NOT NULL,
  risk text NOT NULL, status text NOT NULL, after_id text, attempts int NOT NULL DEFAULT 0,
  lease_until timestamptz, external_id text, error text, payload jsonb NOT NULL, updated_at timestamptz NOT NULL);
CREATE INDEX ON actions (status); CREATE INDEX ON actions (request_id);

CREATE TABLE approvals (
  id serial PRIMARY KEY, request_id text NOT NULL REFERENCES requests(id), approver text NOT NULL,
  outcome text NOT NULL, reason text, edits jsonb, decided_at timestamptz NOT NULL);

CREATE TABLE settings (key text PRIMARY KEY, value text NOT NULL, updated_by text, updated_at timestamptz);

CREATE TABLE audit_log (
  id serial PRIMARY KEY, at timestamptz NOT NULL, actor text NOT NULL, event text NOT NULL,
  request_id text, detail jsonb);

-- Values are encrypted in production (pgp_sym_encrypt with a key from the secrets manager,
-- applied in the service, never in SQL text, so the key never appears in database logs).
CREATE TABLE pii_tokens (
  request_id text NOT NULL, token text NOT NULL, value text NOT NULL, expires_at timestamptz NOT NULL,
  UNIQUE (request_id, token));

RESET ROLE;
GRANT CONNECT ON DATABASE triage TO triage_app;
GRANT USAGE ON SCHEMA public TO triage_app;
GRANT SELECT, INSERT, UPDATE ON requests, actions, settings TO triage_app;
GRANT SELECT, INSERT ON approvals, audit_log TO triage_app;
GRANT SELECT, INSERT, DELETE ON pii_tokens TO triage_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO triage_app;
