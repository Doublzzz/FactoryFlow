"""A return consumes unclaimed capacity, leaving original shipments and settlements intact."""

DDL = """
CREATE FUNCTION check_return_capacity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE org uuid:=NEW.organization_id; target uuid;
BEGIN
 IF TG_TABLE_NAME='deliveries' THEN target:=NEW.id;
 ELSIF TG_TABLE_NAME='statement_review_transfers' THEN
  SELECT delivery_id INTO target FROM statement_reviews
  WHERE organization_id=org AND id=NEW.review_id;
 ELSE target:=NEW.delivery_id; END IF;
 IF target IS NULL THEN RETURN NULL; END IF;
 PERFORM 1 FROM deliveries WHERE organization_id=org AND id=target FOR UPDATE;
 IF EXISTS(
  SELECT 1 FROM (
   SELECT order_line_id,sum(quantity) AS received,
     sum(CASE WHEN kind='return' THEN quantity ELSE 0 END) AS credited
     FROM active_fulfillment_adjustments
    WHERE organization_id=org AND delivery_id=target GROUP BY order_line_id
   ) a JOIN delivery_lines dl ON dl.organization_id=org AND dl.delivery_id=target
    AND dl.order_line_id=a.order_line_id
   JOIN deliveries d ON d.organization_id=org AND d.id=target
   LEFT JOIN statement_balances b ON b.organization_id=org AND b.delivery_id=target
    AND b.order_line_id=a.order_line_id
   WHERE d.status<>'active' OR a.received>dl.quantity OR a.credited+COALESCE(b.claimed,0)+(
    SELECT COALESCE(sum(r.quantity-(SELECT COALESCE(sum(t.quantity),0)
      FROM statement_review_transfers t WHERE t.organization_id=org AND t.review_id=r.id
      AND t.status IN ('claimed','approved'))),0) FROM statement_reviews r WHERE
    r.organization_id=org AND r.delivery_id=target AND r.order_line_id=a.order_line_id
   )>dl.quantity
 ) THEN RAISE EXCEPTION 'return exceeds unclaimed dispatch' USING ERRCODE='23000'; END IF;
 RETURN NULL;
END; $$;
CREATE CONSTRAINT TRIGGER returns_fit_delivery AFTER INSERT ON fulfillment_adjustments
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_capacity();
CREATE CONSTRAINT TRIGGER returns_prevent_void AFTER UPDATE ON deliveries
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_capacity();
CREATE CONSTRAINT TRIGGER return_claims AFTER INSERT OR UPDATE ON statement_balances
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_capacity();
CREATE CONSTRAINT TRIGGER return_reviews AFTER INSERT OR UPDATE ON statement_reviews
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_capacity();
CREATE CONSTRAINT TRIGGER return_transfers AFTER INSERT OR UPDATE ON statement_review_transfers
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_capacity();

CREATE FUNCTION prevent_settlement_return_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.status='superseded' AND EXISTS (
  SELECT 1 FROM statement_approvals p JOIN active_fulfillment_adjustments a ON
   a.organization_id=p.organization_id AND a.delivery_id=p.delivery_id
   AND a.order_line_id=p.order_line_id WHERE p.organization_id=NEW.organization_id
   AND a.kind='return' AND p.id=NEW.approval_id
 ) THEN RAISE EXCEPTION 'customer return requires review' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER return_protect_settlement BEFORE UPDATE ON statement_allocations
 FOR EACH ROW EXECUTE FUNCTION prevent_settlement_return_rewrite();
"""
