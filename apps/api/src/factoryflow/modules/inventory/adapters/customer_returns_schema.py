"""Return stock is linked to the original tracked dispatch, never to a later item choice."""

DDL = """
ALTER TABLE inventory_ledger DROP CONSTRAINT inventory_ledger_kind_check,
 DROP CONSTRAINT inventory_reversal_source,
 ADD COLUMN customer_return_id uuid,
 ADD FOREIGN KEY(organization_id,customer_return_id) REFERENCES fulfillment_adjustments,
 ADD CONSTRAINT inventory_ledger_kind_check CHECK(kind IN
 ('opening','receipt','count','delivery','skip','delivery_void','receipt_void',
  'purchase_receipt','purchase_receipt_void','material_issue','material_return',
  'production_receipt','production_receipt_void','customer_return','customer_return_void')),
 ADD CONSTRAINT inventory_reversal_source CHECK
 ((kind IN ('delivery_void','receipt_void','purchase_receipt_void',
 'production_receipt_void','customer_return_void'))=(reverses_id IS NOT NULL)),
 ADD CONSTRAINT inventory_customer_return CHECK
 ((kind IN ('customer_return','customer_return_void'))=(customer_return_id IS NOT NULL)
  AND (customer_return_id IS NULL OR reason IS NOT NULL));
CREATE UNIQUE INDEX return_inventory_once
 ON inventory_ledger(organization_id,customer_return_id,kind)
 WHERE customer_return_id IS NOT NULL;

CREATE FUNCTION check_return_inventory() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE org uuid:=NEW.organization_id; target uuid; original fulfillment_adjustments;
 tracked uuid; incoming inventory_ledger; outgoing inventory_ledger; reversed boolean;
BEGIN
 IF TG_TABLE_NAME='inventory_ledger' THEN target:=NEW.customer_return_id;
 ELSIF TG_TABLE_NAME='fulfillment_reversals' THEN target:=NEW.adjustment_id;
 ELSE target:=NEW.id; END IF;
 IF target IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO STRICT original FROM fulfillment_adjustments
  WHERE organization_id=org AND id=target;
 SELECT * INTO incoming FROM inventory_ledger
  WHERE organization_id=org AND customer_return_id=target
  AND kind='customer_return';
 SELECT * INTO outgoing FROM inventory_ledger
  WHERE organization_id=org AND customer_return_id=target
  AND kind='customer_return_void';
 IF NOT original.restock THEN
  IF incoming.id IS NOT NULL OR outgoing.id IS NOT NULL THEN
   RAISE EXCEPTION 'unexpected customer stock' USING ERRCODE='23000'; END IF;
  RETURN NULL;
 END IF;
 SELECT material_id INTO tracked FROM delivery_inventory_snapshots
  WHERE organization_id=org AND delivery_id=original.delivery_id
   AND order_line_id=original.order_line_id AND state='tracked';
 SELECT EXISTS(SELECT 1 FROM fulfillment_reversals WHERE organization_id=org
   AND adjustment_id=target) INTO reversed;
 IF tracked IS NULL OR incoming.id IS NULL OR incoming.material_id<>tracked
  OR incoming.delta<>original.quantity OR incoming.business_date<>original.business_date
  OR incoming.actor_id<>original.actor_id OR reversed<>(outgoing.id IS NOT NULL)
  OR (reversed AND (outgoing.reverses_id<>incoming.id OR outgoing.material_id<>tracked OR
    outgoing.delta<>-original.quantity OR outgoing.balance_after<0 OR NOT EXISTS(
    SELECT 1 FROM fulfillment_reversals r WHERE r.organization_id=org AND r.adjustment_id=target
    AND r.business_date=outgoing.business_date AND r.actor_id=outgoing.actor_id))) THEN
  RAISE EXCEPTION 'customer return stock mismatch' USING ERRCODE='23000';
 END IF;
 RETURN NULL;
END; $$;
CREATE CONSTRAINT TRIGGER customer_return_ledger AFTER INSERT ON inventory_ledger
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.customer_return_id IS NOT NULL)
 EXECUTE FUNCTION check_return_inventory();
CREATE CONSTRAINT TRIGGER customer_return_event AFTER INSERT ON fulfillment_adjustments
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_inventory();
CREATE CONSTRAINT TRIGGER customer_return_void AFTER INSERT ON fulfillment_reversals
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_return_inventory();
"""
