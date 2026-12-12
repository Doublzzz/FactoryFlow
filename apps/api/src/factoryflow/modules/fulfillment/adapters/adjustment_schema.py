"""Independent append-only events. A reversal references exactly one original event."""

DDL = """
CREATE TABLE fulfillment_adjustments(
 organization_id uuid NOT NULL,id uuid NOT NULL,kind text NOT NULL,
 order_id uuid NOT NULL,revision_id uuid NOT NULL,order_line_id uuid NOT NULL,
 delivery_id uuid,quantity numeric NOT NULL,business_date date NOT NULL,
 restock boolean NOT NULL,reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 500),
 actor_id uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(organization_id,id),
 CHECK(quantity>0 AND quantity<=9223372036854775.807 AND scale(quantity)<=3),
 CHECK((kind='short_close' AND delivery_id IS NULL AND NOT restock)
    OR (kind IN ('return','exchange') AND delivery_id IS NOT NULL)),
 FOREIGN KEY(organization_id,order_id,revision_id,order_line_id)
  REFERENCES order_lines(organization_id,order_id,revision_id,id),
 FOREIGN KEY(organization_id,delivery_id,order_line_id) REFERENCES delivery_lines,
 FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
);
CREATE INDEX adjustment_order ON fulfillment_adjustments(organization_id,order_id,order_line_id);
CREATE INDEX adjustment_dispatch
 ON fulfillment_adjustments(organization_id,delivery_id,order_line_id)
 WHERE delivery_id IS NOT NULL;
CREATE TABLE fulfillment_reversals(
 organization_id uuid NOT NULL,adjustment_id uuid NOT NULL,actor_id uuid NOT NULL,
 reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 500),
 business_date date NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(organization_id,adjustment_id),
 FOREIGN KEY(organization_id,adjustment_id) REFERENCES fulfillment_adjustments,
 FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
);
CREATE TRIGGER fulfillment_adjustments_immutable BEFORE UPDATE OR DELETE ON fulfillment_adjustments
 FOR EACH ROW EXECUTE FUNCTION reject_evidence_change();
CREATE TRIGGER fulfillment_reversals_immutable BEFORE UPDATE OR DELETE ON fulfillment_reversals
 FOR EACH ROW EXECUTE FUNCTION reject_evidence_change();

CREATE VIEW active_fulfillment_adjustments AS
 SELECT a.* FROM fulfillment_adjustments a WHERE NOT EXISTS (
 SELECT 1 FROM fulfillment_reversals r WHERE r.organization_id=a.organization_id
 AND r.adjustment_id=a.id);

CREATE FUNCTION guard_adjustment_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source order_lines; original fulfillment_adjustments; dispatch deliveries;
BEGIN
 IF TG_TABLE_NAME='fulfillment_reversals' THEN
  SELECT * INTO STRICT original FROM fulfillment_adjustments
   WHERE organization_id=NEW.organization_id AND id=NEW.adjustment_id;
  IF NEW.business_date<original.business_date THEN
   RAISE EXCEPTION 'reversal predates source' USING ERRCODE='23000'; END IF;
 ELSE original:=NEW; END IF;
 PERFORM 1 FROM orders WHERE organization_id=original.organization_id AND id=original.order_id
  AND current_revision_id=original.revision_id AND status='active' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive adjustment source' USING ERRCODE='23000'; END IF;
 SELECT * INTO STRICT source FROM order_lines WHERE organization_id=original.organization_id
  AND id=original.order_line_id;
 IF source.quantity_policy->>'mode'='INTEGER_ONLY'
  AND original.quantity<>trunc(original.quantity) THEN
  RAISE EXCEPTION 'integer unit required' USING ERRCODE='23000'; END IF;
 IF original.delivery_id IS NOT NULL THEN
  SELECT * INTO STRICT dispatch FROM deliveries WHERE organization_id=original.organization_id
   AND id=original.delivery_id FOR UPDATE;
  IF dispatch.status<>'active' OR dispatch.replaces_delivery_id IS NOT NULL
     OR original.business_date<dispatch.delivery_date THEN
   RAISE EXCEPTION 'invalid return source' USING ERRCODE='23000'; END IF;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER adjustment_source BEFORE INSERT ON fulfillment_adjustments
 FOR EACH ROW EXECUTE FUNCTION guard_adjustment_source();
CREATE TRIGGER reversal_source BEFORE INSERT ON fulfillment_reversals
 FOR EACH ROW EXECUTE FUNCTION guard_adjustment_source();

CREATE FUNCTION check_closed_balance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE org uuid:=NEW.organization_id; target uuid;
BEGIN
 IF TG_TABLE_NAME='orders' THEN target:=NEW.id;
 ELSIF TG_TABLE_NAME='fulfillment_reversals' THEN
  SELECT order_id INTO target FROM fulfillment_adjustments
    WHERE organization_id=org AND id=NEW.adjustment_id;
 ELSE target:=NEW.order_id; END IF;
 IF EXISTS (SELECT 1 FROM order_lines l JOIN orders o ON o.organization_id=l.organization_id
  AND o.id=l.order_id WHERE l.organization_id=org AND l.order_id=target AND
  (l.short_closed_quantity<>(SELECT COALESCE(sum(a.quantity),0)
    FROM active_fulfillment_adjustments a WHERE a.organization_id=org AND a.order_line_id=l.id
    AND a.kind='short_close') OR (l.short_closed_quantity>0 AND
      (o.status<>'active' OR o.current_revision_id<>l.revision_id)))) THEN
  RAISE EXCEPTION 'open quantity ledger mismatch' USING ERRCODE='23000'; END IF;
 RETURN NULL;
END; $$;
CREATE CONSTRAINT TRIGGER close_projection AFTER INSERT OR UPDATE ON order_lines
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_closed_balance();
CREATE CONSTRAINT TRIGGER close_state AFTER UPDATE ON orders
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_closed_balance();
CREATE CONSTRAINT TRIGGER close_actions AFTER INSERT ON fulfillment_adjustments
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_closed_balance();
CREATE CONSTRAINT TRIGGER close_reversals AFTER INSERT ON fulfillment_reversals
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_closed_balance();
"""
