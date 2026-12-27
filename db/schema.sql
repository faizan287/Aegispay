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

CREATE TABLE users (
  user_id        SERIAL PRIMARY KEY,
  username       TEXT NOT NULL UNIQUE,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('CLERK','MANAGER'))
);
-- Only a hash of the login token is stored, so a stolen database gives nobody a login.
CREATE TABLE sessions (
  token_hash     TEXT PRIMARY KEY,
  user_id        INTEGER NOT NULL REFERENCES users,
  expires_at     TIMESTAMPTZ NOT NULL
);

-- vendor_id is reached through the invoice, so the two can never disagree.
CREATE TABLE payments (
  payment_id     TEXT PRIMARY KEY,
  invoice_id     TEXT NOT NULL REFERENCES invoices,
  amount         NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  destination_account TEXT NOT NULL,
  destination_ifsc    TEXT NOT NULL,
  requested_at   TIMESTAMP NOT NULL,
  status         TEXT NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','HELD','BLOCKED','RELEASED','REJECTED','PAID')),   -- RELEASED = allowed, PAID = the bank sent it
  submitted_by   INTEGER REFERENCES users,
  imported       BOOLEAN NOT NULL DEFAULT FALSE     -- paid before AegisPay was installed; never assessed
);
CREATE INDEX ON payments (invoice_id);
CREATE INDEX ON payments (requested_at);
CREATE INDEX ON payments (status);
CREATE SEQUENCE new_ids START 100001;               -- for payments and invoices entered in the app

-- ---------- Application data ----------
-- Versioned: the newest row is in force, and an old decision can be traced to the policy that made it.
CREATE TABLE policies (
  policy_id      SERIAL PRIMARY KEY,
  settings       JSONB NOT NULL,
  created_by     INTEGER REFERENCES users,
  created_at     TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE risk_assessments (
  assessment_id  SERIAL PRIMARY KEY,
  payment_id     TEXT NOT NULL REFERENCES payments,
  policy_id      INTEGER NOT NULL REFERENCES policies,
  model_version  TEXT,                               -- NULL = rules only
  risk_score     INTEGER NOT NULL CHECK (risk_score BETWEEN 0 AND 100),
  decision       TEXT NOT NULL CHECK (decision IN ('APPROVE','HOLD','BLOCK')),
  rule_points    INTEGER NOT NULL,
  fraud_points   REAL NOT NULL,
  unusual_points REAL NOT NULL,
  fraud_probability REAL,
  anomaly_score  REAL,
  low_confidence BOOLEAN NOT NULL,                   -- new vendor, little history
  facts          JSONB NOT NULL,                     -- what was known at that moment, for What-If and replay
  explanation    JSONB NOT NULL,
  assessed_at    TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX ON risk_assessments (payment_id, assessment_id DESC);

CREATE TABLE risk_factors (
  factor_id      SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  rule           TEXT NOT NULL,
  points         INTEGER NOT NULL,
  minimum_decision TEXT CHECK (minimum_decision IN ('HOLD','BLOCK')),
  reason         TEXT NOT NULL
);
CREATE INDEX ON risk_factors (assessment_id);

CREATE TABLE reviews (
  review_id      SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  reviewer_id    INTEGER NOT NULL REFERENCES users,
  decision       TEXT NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
  checks_done    JSONB NOT NULL DEFAULT '[]',
  contact_id     TEXT REFERENCES vendor_contacts,    -- the safe contact used to confirm a bank change
  comments       TEXT NOT NULL CHECK (length(trim(comments)) >= 5),
  reviewed_at    TIMESTAMP NOT NULL DEFAULT now()
);

-- What-If runs live here only; they never touch payments or assessments.
CREATE TABLE simulations (
  simulation_id  SERIAL PRIMARY KEY,
  assessment_id  INTEGER NOT NULL REFERENCES risk_assessments,
  user_id        INTEGER NOT NULL REFERENCES users,
  changed_conditions JSONB NOT NULL,
  simulated_score    INTEGER NOT NULL CHECK (simulated_score BETWEEN 0 AND 100),
  simulated_decision TEXT NOT NULL CHECK (simulated_decision IN ('APPROVE','HOLD','BLOCK')),
  created_at     TIMESTAMP NOT NULL DEFAULT now()
);

-- Outcomes known afterwards. Used ONLY to judge a policy in replay, never to assess a payment.
CREATE TABLE known_outcomes (
  payment_id     TEXT PRIMARY KEY REFERENCES payments,
  is_fraud       BOOLEAN NOT NULL,
  source         TEXT NOT NULL
);

-- The bill the clerk uploaded, kept so a reviewer can look at the original.
CREATE TABLE documents (
  document_id    SERIAL PRIMARY KEY,
  payment_id     TEXT UNIQUE REFERENCES payments,    -- NULL until the clerk has checked and sent the form
  filename       TEXT NOT NULL,
  sha256         TEXT NOT NULL,
  content        BYTEA NOT NULL,
  preview        BYTEA NOT NULL,                     -- first page as a PNG
  suggested      JSONB NOT NULL,                     -- what was read, to compare with what the clerk entered
  uploaded_by    INTEGER NOT NULL REFERENCES users,
  uploaded_at    TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX ON documents (sha256);

-- ---------- The demo bank ----------
-- It stands in for a real bank: it pays only what the firewall has released, exactly as it was checked, and only once.
CREATE TABLE bank_transfers (
  transfer_id    TEXT PRIMARY KEY,
  payment_id     TEXT NOT NULL UNIQUE REFERENCES payments,
  account_number TEXT NOT NULL,
  ifsc           TEXT NOT NULL,
  amount         NUMERIC(14,2) NOT NULL,
  paid_by        INTEGER REFERENCES users,
  paid_at        TIMESTAMP NOT NULL DEFAULT now()
);
CREATE SEQUENCE transfer_ids START 700000001;

CREATE FUNCTION bank_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p payments;
BEGIN
  SELECT * INTO p FROM payments WHERE payment_id = NEW.payment_id FOR UPDATE;
  IF p.status IS DISTINCT FROM 'RELEASED' THEN
    RAISE EXCEPTION 'bank: AegisPay has not released this payment';
  END IF;
  IF (NEW.account_number, NEW.ifsc, NEW.amount) IS DISTINCT FROM (p.destination_account, p.destination_ifsc, p.amount) THEN
    RAISE EXCEPTION 'bank: the transfer is not the payment that was checked';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER bank_check BEFORE INSERT ON bank_transfers FOR EACH ROW EXECUTE FUNCTION bank_check();
CREATE FUNCTION bank_done() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE payments SET status = 'PAID' WHERE payment_id = NEW.payment_id;
  RETURN NULL;
END $$;
CREATE TRIGGER bank_done AFTER INSERT ON bank_transfers FOR EACH ROW EXECUTE FUNCTION bank_done();
CREATE FUNCTION bank_final() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'bank: a transfer cannot be changed'; END $$;
CREATE TRIGGER bank_final BEFORE UPDATE OR DELETE ON bank_transfers FOR EACH ROW EXECUTE FUNCTION bank_final();

-- ---------- The firewall ----------
-- Enforced by the database itself, so a mistake in the backend cannot let a stopped payment through.
CREATE FUNCTION firewall() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a risk_assessments;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'PENDING' AND NOT NEW.imported THEN
      RAISE EXCEPTION 'firewall: a new payment must start as PENDING';
    END IF;
    RETURN NEW;
  END IF;
  IF (NEW.payment_id, NEW.invoice_id, NEW.amount, NEW.destination_account, NEW.destination_ifsc, NEW.requested_at, NEW.submitted_by, NEW.imported)
     IS DISTINCT FROM
     (OLD.payment_id, OLD.invoice_id, OLD.amount, OLD.destination_account, OLD.destination_ifsc, OLD.requested_at, OLD.submitted_by, OLD.imported) THEN
    RAISE EXCEPTION 'firewall: payment details cannot be changed after the request';
  END IF;
  IF NEW.status = 'PAID' AND OLD.status <> 'PAID'
     AND (OLD.status <> 'RELEASED' OR NOT EXISTS (SELECT 1 FROM bank_transfers WHERE payment_id = NEW.payment_id)) THEN
    RAISE EXCEPTION 'firewall: only the bank can mark a released payment as paid';
  END IF;
  IF (OLD.status IN ('REJECTED','PAID') OR (OLD.status = 'RELEASED' AND NEW.status <> 'PAID')) AND NEW.status <> OLD.status THEN
    RAISE EXCEPTION 'firewall: % is final', OLD.status;
  END IF;
  IF NEW.status = 'RELEASED' AND OLD.status <> 'RELEASED' THEN
    SELECT * INTO a FROM risk_assessments WHERE payment_id = NEW.payment_id ORDER BY assessment_id DESC LIMIT 1;
    IF a.assessment_id IS NULL THEN
      RAISE EXCEPTION 'firewall: payment was never assessed';
    END IF;
    IF a.decision <> 'APPROVE' AND NOT EXISTS (
        SELECT 1 FROM reviews r JOIN users u ON u.user_id = r.reviewer_id
        WHERE r.assessment_id = a.assessment_id AND r.decision = 'APPROVE'
          AND r.reviewer_id IS DISTINCT FROM NEW.submitted_by
          AND (a.decision = 'HOLD' OR u.role = 'MANAGER')) THEN
      RAISE EXCEPTION 'firewall: a % payment needs an approving review first', a.decision;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payment_firewall BEFORE INSERT OR UPDATE ON payments FOR EACH ROW EXECUTE FUNCTION firewall();

-- ---------- Tamper-EVIDENT audit log ----------
-- Each row hashes its content plus the previous row's hash.
-- Limit: a superuser can still rewrite the whole chain; store the latest hash elsewhere to catch that.
CREATE TABLE audit_log (
  audit_id   BIGINT PRIMARY KEY,
  payment_id TEXT REFERENCES payments,          -- NULL = about the system, such as a policy change
  event      TEXT NOT NULL,
  actor      TEXT NOT NULL,
  details    JSONB NOT NULL,
  created_at TIMESTAMP NOT NULL,
  prev_hash  TEXT NOT NULL,
  row_hash   TEXT NOT NULL
);

CREATE INDEX ON audit_log (payment_id);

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
