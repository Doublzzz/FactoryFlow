"""Additive receivables ledger and database enforcement."""

DDL = """
CREATE TABLE receivables (
 organization_id uuid NOT NULL, statement_id uuid NOT NULL, customer_id uuid NOT NULL,
 settlement_version integer NOT NULL, currency text NOT NULL CHECK(currency IN ('CNY','USD')),
 amount numeric NOT NULL CHECK(amount>=0 AND scale(amount)<=2),
 received numeric NOT NULL DEFAULT 0, refunded numeric NOT NULL DEFAULT 0,
 invoiced numeric NOT NULL DEFAULT 0,
 due_on date, terms text, terms_actor_id uuid, terms_recorded_at timestamptz,
 PRIMARY KEY(organization_id,statement_id),
 FOREIGN KEY(organization_id,statement_id,customer_id)
 REFERENCES statements(organization_id,id,customer_id),
 FOREIGN KEY(organization_id,statement_id,settlement_version)
 REFERENCES statement_events(organization_id,statement_id,version),
 FOREIGN KEY(organization_id,terms_actor_id) REFERENCES users(organization_id,id),
 CHECK(received>=0 AND received<=amount AND refunded>=0 AND refunded<=received
 AND invoiced>=0 AND invoiced<=amount),
 CHECK((terms IS NULL AND due_on IS NULL AND terms_actor_id IS NULL AND terms_recorded_at IS NULL)
 OR (terms IS NOT NULL AND length(btrim(terms)) BETWEEN 1 AND 500 AND terms_actor_id IS NOT NULL
 AND terms_recorded_at IS NOT NULL))
);
CREATE TABLE receivable_entries (
 organization_id uuid NOT NULL, id uuid NOT NULL, statement_id uuid NOT NULL,
 customer_id uuid NOT NULL, kind text NOT NULL
 CHECK(kind IN ('receipt','refund','invoice','void','invoice_cancel')),
 amount numeric NOT NULL CHECK(amount>0 AND amount<=999999999999999.99 AND scale(amount)<=2),
 occurred_on date NOT NULL,
 reference text NOT NULL CHECK(length(btrim(reference)) BETWEEN 1 AND 120),
 reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 500), reverses_id uuid,
 actor_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,id), UNIQUE(organization_id,reverses_id),
 FOREIGN KEY(organization_id,statement_id,customer_id)
 REFERENCES statements(organization_id,id,customer_id),
 FOREIGN KEY(organization_id,statement_id) REFERENCES receivables(organization_id,statement_id),
 FOREIGN KEY(organization_id,reverses_id) REFERENCES receivable_entries(organization_id,id),
 FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id),
 CHECK((kind IN ('void','invoice_cancel'))=(reverses_id IS NOT NULL))
);
CREATE INDEX receivables_customer ON receivables(organization_id,customer_id,currency);
CREATE TRIGGER receivable_entries_immutable BEFORE UPDATE OR DELETE ON receivable_entries
 FOR EACH ROW EXECUTE FUNCTION reject_evidence_change();

CREATE FUNCTION guard_receivable_entry() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE original receivable_entries; receipt_delta numeric:=0; refund_delta numeric:=0;
 invoice_delta numeric:=0; head statements;
BEGIN
 SELECT * INTO head FROM statements WHERE organization_id=NEW.organization_id
 AND id=NEW.statement_id FOR UPDATE;
 IF head.status IS DISTINCT FROM 'confirmed' OR head.customer_id<>NEW.customer_id THEN
 RAISE EXCEPTION 'receivable requires matching formal settlement' USING ERRCODE='23000'; END IF;
 IF NEW.reverses_id IS NOT NULL THEN
 SELECT * INTO original FROM receivable_entries WHERE organization_id=NEW.organization_id
 AND id=NEW.reverses_id;
 IF original.id IS NULL OR original.statement_id<>NEW.statement_id
 OR original.customer_id<>NEW.customer_id OR original.amount<>NEW.amount
 OR NOT ((NEW.kind='void' AND original.kind IN ('receipt','refund')) OR
 (NEW.kind='invoice_cancel' AND original.kind='invoice')) THEN
 RAISE EXCEPTION 'invalid receivable reversal' USING ERRCODE='23000'; END IF;
 END IF;
 IF NEW.kind='receipt' THEN receipt_delta:=NEW.amount;
 ELSIF NEW.kind='refund' THEN refund_delta:=NEW.amount;
 ELSIF NEW.kind='invoice' THEN invoice_delta:=NEW.amount;
 ELSIF NEW.kind='invoice_cancel' THEN invoice_delta:=-NEW.amount;
 ELSIF original.kind='receipt' THEN receipt_delta:=-NEW.amount;
 ELSE refund_delta:=-NEW.amount; END IF;
 UPDATE receivables SET received=received+receipt_delta, refunded=refunded+refund_delta,
 invoiced=invoiced+invoice_delta WHERE organization_id=NEW.organization_id
 AND statement_id=NEW.statement_id AND customer_id=NEW.customer_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'receivable missing' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER receivable_entry_guard BEFORE INSERT ON receivable_entries
 FOR EACH ROW EXECUTE FUNCTION guard_receivable_entry();

CREATE FUNCTION guard_receivable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'retain receivable' USING ERRCODE='23000'; END IF;
 IF (to_jsonb(NEW)-ARRAY['received','refunded','invoiced','due_on','terms','terms_actor_id',
 'terms_recorded_at','amount','settlement_version']) IS DISTINCT FROM
 (to_jsonb(OLD)-ARRAY['received','refunded','invoiced','due_on','terms','terms_actor_id',
 'terms_recorded_at','amount','settlement_version']) THEN
 RAISE EXCEPTION 'immutable receivable identity' USING ERRCODE='23000'; END IF;
 IF OLD.terms IS NOT NULL AND (NEW.terms,NEW.due_on,NEW.terms_actor_id,NEW.terms_recorded_at)
 IS DISTINCT FROM (OLD.terms,OLD.due_on,OLD.terms_actor_id,OLD.terms_recorded_at) THEN
 RAISE EXCEPTION 'immutable payment terms snapshot' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER receivable_guard BEFORE UPDATE OR DELETE ON receivables
 FOR EACH ROW EXECUTE FUNCTION guard_receivable();

CREATE FUNCTION sync_settlement_receivable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.snapshot->>'status'='confirmed' THEN
 INSERT INTO receivables(organization_id,statement_id,customer_id,
 settlement_version,currency,amount)
 VALUES(NEW.organization_id,NEW.statement_id,(NEW.snapshot->>'customer_id')::uuid,
 NEW.version,COALESCE(NEW.snapshot->>'currency','CNY'),
 (NEW.snapshot->'calculation'->>'total')::numeric)
 ON CONFLICT(organization_id,statement_id) DO UPDATE SET
 amount=excluded.amount,settlement_version=excluded.settlement_version;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER settlement_receivable AFTER INSERT ON statement_events
 FOR EACH ROW EXECUTE FUNCTION sync_settlement_receivable();
INSERT INTO receivables(organization_id,statement_id,customer_id,
 settlement_version,currency,amount)
 SELECT s.organization_id,s.id,s.customer_id,s.version,s.currency,
 (e.snapshot->'calculation'->>'total')::numeric FROM statements s JOIN statement_events e
 ON e.organization_id=s.organization_id AND e.statement_id=s.id AND e.version=s.version
 WHERE s.status='confirmed';

CREATE FUNCTION guard_financed_settlement() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM receivable_entries WHERE organization_id=OLD.organization_id
 AND statement_id=OLD.id) THEN
 RAISE EXCEPTION 'financial downstream effects require manual exception' USING ERRCODE='23000';
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER financed_settlement_guard BEFORE UPDATE ON statements
 FOR EACH ROW WHEN(OLD.status='confirmed') EXECUTE FUNCTION guard_financed_settlement();

CREATE FUNCTION check_receivable_totals() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r receivables; totals record;
BEGIN
 SELECT * INTO r FROM receivables WHERE organization_id=NEW.organization_id
 AND statement_id=NEW.statement_id;
 SELECT COALESCE(sum(CASE WHEN e.kind='receipt' THEN e.amount
 WHEN e.kind='void' AND o.kind='receipt' THEN -e.amount ELSE 0 END),0) AS received,
 COALESCE(sum(CASE WHEN e.kind='refund' THEN e.amount
 WHEN e.kind='void' AND o.kind='refund' THEN -e.amount ELSE 0 END),0) AS refunded,
 COALESCE(sum(CASE WHEN e.kind='invoice' THEN e.amount
 WHEN e.kind='invoice_cancel' THEN -e.amount ELSE 0 END),0) AS invoiced INTO totals
 FROM receivable_entries e LEFT JOIN receivable_entries o ON
 o.organization_id=e.organization_id AND o.id=e.reverses_id
 WHERE e.organization_id=r.organization_id AND e.statement_id=r.statement_id;
 IF NOT EXISTS(SELECT 1 FROM statements s JOIN statement_events e ON
 e.organization_id=s.organization_id AND e.statement_id=s.id AND e.version=s.version
 WHERE s.organization_id=r.organization_id AND s.id=r.statement_id
 AND s.status='confirmed' AND s.version=r.settlement_version AND s.currency=r.currency
 AND s.customer_id=r.customer_id AND (e.snapshot->'calculation'->>'total')::numeric=r.amount)
 THEN RAISE EXCEPTION 'receivable settlement mismatch' USING ERRCODE='23000'; END IF;
 IF (r.received,r.refunded,r.invoiced) IS DISTINCT FROM
 (totals.received,totals.refunded,totals.invoiced) THEN
 RAISE EXCEPTION 'receivable ledger mismatch' USING ERRCODE='23000'; END IF;
 RETURN NULL;
END; $$;
CREATE CONSTRAINT TRIGGER receivable_totals AFTER INSERT OR UPDATE ON receivables
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_receivable_totals();
"""
