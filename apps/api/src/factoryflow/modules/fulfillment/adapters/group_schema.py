"""Line ownership is authoritative. A grouped header has no single source ID."""

DDL = """
ALTER TABLE deliveries
 ALTER COLUMN order_id DROP NOT NULL,
 ALTER COLUMN revision_id DROP NOT NULL,
 ADD CONSTRAINT paired_delivery_source CHECK ((order_id IS NULL)=(revision_id IS NULL)),
 ADD COLUMN replaces_delivery_id uuid,
 ADD COLUMN replacement_reason text,
 ADD FOREIGN KEY (organization_id,replaces_delivery_id) REFERENCES deliveries(organization_id,id),
 ADD CHECK ((replaces_delivery_id IS NULL AND replacement_reason IS NULL) OR
    (replaces_delivery_id IS NOT NULL AND replaces_delivery_id<>id
     AND replacement_reason IS NOT NULL AND length(btrim(replacement_reason)) BETWEEN 1 AND 500));
CREATE INDEX deliveries_replaced ON deliveries(organization_id,replaces_delivery_id)
 WHERE replaces_delivery_id IS NOT NULL AND status='active';

ALTER TABLE delivery_lines
 DROP CONSTRAINT delivery_lines_organization_id_delivery_id_order_id_revisi_fkey,
 DROP CONSTRAINT delivery_lines_organization_id_delivery_id_line_number_key,
 ADD FOREIGN KEY (organization_id,delivery_id) REFERENCES deliveries(organization_id,id),
 ADD UNIQUE(organization_id,delivery_id,order_id,line_number),
 ADD COLUMN source_order_number text;
CREATE INDEX delivery_source_lookup ON delivery_lines(organization_id,order_id,delivery_id);
CREATE INDEX delivery_line_totals ON delivery_lines(organization_id,order_line_id);

CREATE OR REPLACE FUNCTION check_delivery_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE head deliveries; parent deliveries; maximum numeric; supplied numeric;
BEGIN
 SELECT * INTO head FROM deliveries WHERE organization_id=NEW.organization_id AND id=NEW.delivery_id
 FOR UPDATE;
 IF EXISTS (SELECT 1 FROM fulfillment_actions WHERE organization_id=NEW.organization_id
  AND delivery_id=NEW.delivery_id AND action='create') THEN
  RAISE EXCEPTION 'sealed delivery lines' USING ERRCODE='23000';
 END IF;
 SELECT o.order_number INTO NEW.source_order_number FROM orders o JOIN order_lines l
  ON l.organization_id=o.organization_id AND l.order_id=o.id
  WHERE l.organization_id=NEW.organization_id AND l.id=NEW.order_line_id
  AND l.order_id=NEW.order_id AND l.revision_id=NEW.revision_id
  AND o.customer_id=head.customer_id AND o.current_revision_id=l.revision_id
  AND o.status='active' AND l.line_number=NEW.line_number AND l.description=NEW.description
  AND l.source_unit IS NOT DISTINCT FROM NEW.source_unit
  AND l.canonical_unit IS NOT DISTINCT FROM NEW.canonical_unit
  AND l.quantity_policy=NEW.quantity_policy;
 IF NEW.source_order_number IS NULL OR (head.order_id IS NOT NULL AND
  (head.order_id<>NEW.order_id OR head.revision_id<>NEW.revision_id
   OR head.order_number<>NEW.source_order_number)) THEN
  RAISE EXCEPTION 'invalid delivery source snapshot' USING ERRCODE='23000';
 END IF;
 IF head.replaces_delivery_id IS NOT NULL THEN
  SELECT * INTO parent FROM deliveries WHERE organization_id=head.organization_id
   AND id=head.replaces_delivery_id FOR UPDATE;
  SELECT quantity INTO maximum FROM delivery_lines WHERE organization_id=head.organization_id
   AND delivery_id=parent.id AND order_line_id=NEW.order_line_id;
  SELECT COALESCE(sum(dl.quantity),0) INTO supplied FROM deliveries d JOIN delivery_lines dl
   ON dl.organization_id=d.organization_id AND dl.delivery_id=d.id
   WHERE d.organization_id=head.organization_id AND d.replaces_delivery_id=parent.id
   AND d.status='active' AND dl.order_line_id=NEW.order_line_id;
  IF parent.status<>'active' OR parent.replaces_delivery_id IS NOT NULL
    OR head.delivery_date<parent.delivery_date OR maximum IS NULL
    OR NEW.quantity+supplied>maximum THEN
   RAISE EXCEPTION 'invalid replacement source or quantity' USING ERRCODE='23000';
  END IF;
 END IF;
 RETURN NEW;
END; $$;

CREATE OR REPLACE FUNCTION check_delivery_projection() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE org uuid:=NEW.organization_id; shipment uuid; source_orders uuid[]; head deliveries;
BEGIN
 IF TG_TABLE_NAME='orders' THEN source_orders:=ARRAY[NEW.id];
 ELSIF TG_TABLE_NAME='order_lines' THEN source_orders:=ARRAY[NEW.order_id];
 ELSE
  IF TG_TABLE_NAME='deliveries' THEN shipment:=NEW.id; ELSE shipment:=NEW.delivery_id; END IF;
  SELECT * INTO head FROM deliveries WHERE organization_id=org AND id=shipment;
  SELECT array_agg(DISTINCT order_id) INTO source_orders FROM delivery_lines
   WHERE organization_id=org AND delivery_id=shipment;
  IF source_orders IS NULL OR (head.order_id IS NULL)<>(cardinality(source_orders)>1)
   OR NOT EXISTS (SELECT 1 FROM fulfillment_actions a WHERE a.organization_id=org AND
     a.delivery_id=shipment AND a.action='create')
   OR (head.status='void')<>EXISTS (SELECT 1 FROM fulfillment_actions a
     WHERE a.organization_id=org AND a.delivery_id=shipment AND a.action='void')
   OR (head.status='void' AND EXISTS (SELECT 1 FROM deliveries d WHERE d.organization_id=org
     AND d.replaces_delivery_id=shipment AND d.status='active')) THEN
   RAISE EXCEPTION 'delivery ledger mismatch' USING ERRCODE='23000';
  END IF;
 END IF;
 IF EXISTS (
  SELECT 1 FROM order_lines l WHERE l.organization_id=org AND l.order_id=ANY(source_orders)
  AND l.delivered_quantity<>(SELECT COALESCE(sum(dl.quantity),0) FROM delivery_lines dl
   JOIN deliveries d ON d.organization_id=dl.organization_id AND d.id=dl.delivery_id
   WHERE dl.organization_id=l.organization_id AND dl.order_line_id=l.id
    AND d.status='active' AND d.replaces_delivery_id IS NULL)
 ) OR EXISTS (
  SELECT 1 FROM delivery_lines l JOIN deliveries d
   ON d.organization_id=l.organization_id AND d.id=l.delivery_id
   JOIN orders o ON o.organization_id=l.organization_id AND o.id=l.order_id
   WHERE l.organization_id=org AND l.order_id=ANY(source_orders) AND d.status='active'
   AND (o.current_revision_id<>l.revision_id OR o.status<>'active' OR o.customer_id<>d.customer_id)
 ) THEN RAISE EXCEPTION 'delivery ledger mismatch' USING ERRCODE='23000'; END IF;
 RETURN NULL;
END; $$;

-- Free reshipments can never create a second invoiceable source, even via direct SQL.
CREATE FUNCTION require_billable_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM deliveries WHERE organization_id=NEW.organization_id
  AND id=NEW.delivery_id AND replaces_delivery_id IS NOT NULL) THEN
  RAISE EXCEPTION 'non-billable replacement' USING ERRCODE='23000';
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER normal_statement_source BEFORE INSERT ON statement_lines
 FOR EACH ROW EXECUTE FUNCTION require_billable_delivery();
CREATE TRIGGER normal_approval_source BEFORE INSERT ON statement_approvals
 FOR EACH ROW EXECUTE FUNCTION require_billable_delivery();
CREATE TRIGGER normal_review_source BEFORE INSERT ON statement_reviews
 FOR EACH ROW EXECUTE FUNCTION require_billable_delivery();
"""
