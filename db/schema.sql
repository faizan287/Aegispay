-- AegisPay schema (PostgreSQL 13+). Money is NUMERIC, never float.

-- ---------- Source data ----------
CREATE TABLE vendors (
  vendor_id      TEXT PRIMARY KEY,
  vendor_name    TEXT NOT NULL,
  category       TEXT NOT NULL,
  registered_at  TIMESTAMP NOT NULL,
  kyc_verified   BOOLEAN NOT NULL
);

-- Account HISTORY, not one column on vendors: without it a bank change is undetectable.
CREATE TABLE vendor_bank_accounts (
  account_id     TEXT PRIMARY KEY,
  vendor_id      TEXT NOT NULL REFERENCES vendors,
  account_number TEXT NOT NULL,
  ifsc           TEXT NOT NULL,
  added_at       TIMESTAMP NOT NULL,
  verified_at    TIMESTAMP,              -- NULL = never independently verified
  CHECK (verified_at IS NULL OR verified_at >= added_at)
);

-- Phone/email HISTORY: a contact changed just before a bank change must not be used to confirm it.
CREATE TABLE vendor_contacts (
  contact_id     TEXT PRIMARY KEY,
  vendor_id      TEXT NOT NULL REFERENCES vendors,
  channel        TEXT NOT NULL CHECK (channel IN ('PHONE','EMAIL')),
  value          TEXT NOT NULL,
  added_at       TIMESTAMP NOT NULL,
  verified_at    TIMESTAMP,
  CHECK (verified_at IS NULL OR verified_at >= added_at)
);
CREATE INDEX ON vendor_contacts (vendor_id, channel, added_at);

CREATE TABLE purchase_orders (
  po_id          TEXT PRIMARY KEY,
  vendor_id      TEXT NOT NULL REFERENCES vendors,
  item           TEXT NOT NULL,
  quantity       INTEGER NOT NULL CHECK (quantity > 0),
  unit_price     NUMERIC(14,2) NOT NULL CHECK (unit_price > 0),
  approved_amount NUMERIC(14,2) NOT NULL CHECK (approved_amount > 0),
  order_date     DATE NOT NULL
);

-- No UNIQUE(vendor_id, invoice_number): duplicates must be stored to be detected.
CREATE TABLE invoices (
  invoice_id     TEXT PRIMARY KEY,
  invoice_number TEXT NOT NULL,
  vendor_id      TEXT NOT NULL REFERENCES vendors,
  po_id          TEXT REFERENCES purchase_orders,   -- NULL = no PO supplied
  quantity       INTEGER NOT NULL CHECK (quantity > 0),
  unit_price     NUMERIC(14,2) NOT NULL CHECK (unit_price > 0),
  amount         NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  invoice_date   DATE NOT NULL,
  due_date       DATE NOT NULL,
  received_at    TIMESTAMP NOT NULL
);
CREATE INDEX ON invoices (vendor_id, received_at);
CREATE INDEX ON invoices (po_id);

-- vendor_id is reached through the invoice, so the two can never disagree.
CREATE TABLE payments (
  payment_id     TEXT PRIMARY KEY,
  invoice_id     TEXT NOT NULL REFERENCES invoices,
  amount         NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  destination_account TEXT NOT NULL,
  destination_ifsc    TEXT NOT NULL,
  requested_at   TIMESTAMP NOT NULL,
  status         TEXT NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','HELD','BLOCKED','RELEASED','REJECTED'))
);
CREATE INDEX ON payments (invoice_id);
CREATE INDEX ON payments (requested_at);

-- ---------- Application data ----------
CREATE TABLE users (
  user_id        SERIAL PRIMARY KEY,
  username       TEXT NOT NULL UNIQUE,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('REVIEWER','ADMIN'))
);

-- Versioned, so an old decision can be traced to the policy that made it.
CREATE TABLE policies (
  policy_id      SERIAL PRIMARY KEY,
  approval_limit NUMERIC(14,2) NOT NULL,
  hold_threshold INTEGER NOT NULL,
  block_threshold INTEGER NOT NULL,
  created_at     TIMESTAMP NOT NULL DEFAULT now(),
  CHECK (0 < hold_threshold AND hold_threshold < block_threshold AND block_threshold <= 100)
);
INSERT INTO policies (approval_limit, hold_threshold, block_threshold)
VALUES (100000, 30, 70);                 -- provisional, calibrate later

CREATE TABLE risk_assessments (
  assessment_id  SERIAL PRIMARY KEY,
  payment_id     TEXT NOT NULL REFERENCES payments,
  policy_id      INTEGER NOT NULL REFERENCES policies,
  model_version  TEXT NOT NULL,
  rule_score     NUMERIC(5,2) NOT NULL CHECK (rule_score BETWEEN 0 AND 100),
  anomaly_score  NUMERIC(5,2) CHECK (anomaly_score BETWEEN 0 AND 100),
  risk_score     NUMERIC(5,2) NOT NULL CHECK (risk_score BETWEEN 0 AND 100),
  low_confidence BOOLEAN NOT NULL DEFAULT FALSE,    -- cold-start vendor
  decision       TEXT NOT NULL CHECK (decision IN ('APPROVE','HOLD','BLOCK')),
  assessed_at    TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE risk_factors (
  factor_id      SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  source         TEXT NOT NULL CHECK (source IN ('RULE','ML')),
  factor_name    TEXT NOT NULL,
  contribution   NUMERIC(6,2) NOT NULL,
  minimum_decision TEXT CHECK (minimum_decision IN ('HOLD','BLOCK')),
  explanation    TEXT NOT NULL
);

CREATE TABLE reviews (
  review_id      SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  reviewer_id    INTEGER NOT NULL REFERENCES users,
  decision       TEXT NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
  comments       TEXT NOT NULL CHECK (length(trim(comments)) > 0),
  reviewed_at    TIMESTAMP NOT NULL DEFAULT now()
);

-- What-If runs live here only; they never touch payments or assessments.
CREATE TABLE simulations (
  simulation_id  SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  changed_conditions JSONB NOT NULL,
  simulated_score    NUMERIC(5,2) NOT NULL CHECK (simulated_score BETWEEN 0 AND 100),
  simulated_decision TEXT NOT NULL CHECK (simulated_decision IN ('APPROVE','HOLD','BLOCK')),
  created_at     TIMESTAMP NOT NULL DEFAULT now()
);

-- ---------- Tamper-EVIDENT audit log ----------
-- Each row hashes its content plus the previous row's hash.
-- Limit: a superuser can still rewrite the whole chain; store the latest hash elsewhere to catch that.
CREATE TABLE audit_log (
  audit_id   BIGINT PRIMARY KEY,
  payment_id TEXT NOT NULL REFERENCES payments,
  event      TEXT NOT NULL,
  actor      TEXT NOT NULL,
  details    JSONB NOT NULL,
  created_at TIMESTAMP NOT NULL,
  prev_hash  TEXT NOT NULL,
  row_hash   TEXT NOT NULL
);

CREATE FUNCTION audit_hash(a audit_log) RETURNS TEXT LANGUAGE sql STABLE AS $$
  SELECT encode(sha256(convert_to(jsonb_build_array(
    a.audit_id, a.payment_id, a.event, a.actor, a.details, a.created_at, a.prev_hash)::text,
    'UTF8')), 'hex')
$$;

CREATE FUNCTION audit_before_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last audit_log;
BEGIN
  PERFORM pg_advisory_xact_lock(4242);   -- one writer at a time keeps the chain linear
  SELECT * INTO last FROM audit_log ORDER BY audit_id DESC LIMIT 1;
  NEW.audit_id   := COALESCE(last.audit_id, 0) + 1;
  NEW.prev_hash  := COALESCE(last.row_hash, 'GENESIS');
  NEW.created_at := clock_timestamp();
  NEW.row_hash   := audit_hash(NEW);
  RETURN NEW;
END $$;
CREATE TRIGGER audit_chain BEFORE INSERT ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_before_insert();

CREATE FUNCTION audit_reject() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$;
CREATE TRIGGER audit_no_change BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit_reject();

-- Any row returned here means the log was tampered with.
CREATE VIEW audit_violations AS
SELECT audit_id FROM (
  SELECT a.audit_id, a.prev_hash, a.row_hash, audit_hash(a) AS expected,
         lag(a.row_hash, 1, 'GENESIS') OVER (ORDER BY a.audit_id) AS expected_prev
  FROM audit_log a) t
WHERE row_hash <> expected OR prev_hash <> expected_prev;
