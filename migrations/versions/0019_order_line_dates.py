"""Per-line due dates and immutable customer amendment evidence."""

from alembic import op

revision = "0019_order_line_dates"
down_revision = "0018_purchase_documents"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE order_lines ADD COLUMN due_date date;
    ALTER TABLE order_lines ADD COLUMN short_closed_quantity numeric NOT NULL DEFAULT 0;
    ALTER TABLE order_lines ADD CONSTRAINT order_lines_closed_bounds CHECK (
      short_closed_quantity >= 0 AND short_closed_quantity=trunc(short_closed_quantity,3)
      AND delivered_quantity+short_closed_quantity<=quantity);
    CREATE INDEX order_lines_due ON order_lines(organization_id,due_date,id);
    CREATE TABLE order_amendments (
      id uuid PRIMARY KEY, organization_id uuid NOT NULL, order_id uuid NOT NULL,
      version integer NOT NULL CHECK(version>0), actor_id uuid NOT NULL,
      created_at timestamptz NOT NULL, content jsonb NOT NULL,
      sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
      UNIQUE(organization_id,order_id,version),
      FOREIGN KEY(organization_id,order_id) REFERENCES orders(organization_id,id),
      FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
    );
    CREATE FUNCTION reject_order_amendment_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'order amendment evidence is immutable'; END $$;
    CREATE TRIGGER immutable_order_amendments BEFORE UPDATE OR DELETE ON order_amendments
      FOR EACH ROW EXECUTE FUNCTION reject_order_amendment_mutation();
    CREATE FUNCTION protect_order_amended_values() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM order_amendments a JOIN orders o
          ON o.organization_id=a.organization_id AND o.id=a.order_id,
          jsonb_array_elements(a.content->'lines') c
        WHERE a.organization_id=NEW.organization_id AND a.order_id=NEW.order_id
          AND a.version=o.version+1 AND c->>'line_id'=NEW.id::text
          AND (c->'before'->>'quantity')::numeric=OLD.quantity
          AND (c->'before'->>'due_date')::date IS NOT DISTINCT FROM OLD.due_date
          AND (c->'after'->>'quantity')::numeric=NEW.quantity
          AND (c->'after'->>'due_date')::date IS NOT DISTINCT FROM NEW.due_date
      ) THEN RAISE EXCEPTION 'order amendment evidence required' USING ERRCODE='23000';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER order_amended_values BEFORE UPDATE OF quantity,due_date ON order_lines
      FOR EACH ROW EXECUTE FUNCTION protect_order_amended_values();
    CREATE FUNCTION check_order_amendment_projection() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE revision uuid;
    BEGIN
      SELECT o.current_revision_id INTO revision
        FROM orders o JOIN order_events e ON e.organization_id=o.organization_id
          AND e.order_id=o.id AND e.version=o.version AND e.revision_id=o.current_revision_id
       WHERE o.organization_id=NEW.organization_id AND o.id=NEW.order_id
         AND o.status='active' AND o.version=NEW.version
         AND e.action='amend' AND e.actor_id=NEW.actor_id AND e.reason=NEW.content->>'reason';
      IF revision IS NULL OR NOT (NEW.content @> jsonb_build_object(
         'amendment_id',NEW.id,'organization_id',NEW.organization_id,'order_id',NEW.order_id,
         'revision_id',revision,'actor_id',NEW.actor_id,'version',NEW.version))
         OR jsonb_typeof(NEW.content->'lines') IS DISTINCT FROM 'array'
         OR jsonb_array_length(NEW.content->'lines') NOT BETWEEN 1 AND 200
         OR jsonb_array_length(NEW.content->'lines')<>(
           SELECT count(DISTINCT l.id) FROM jsonb_array_elements(NEW.content->'lines') c
             JOIN order_lines l ON l.organization_id=NEW.organization_id AND l.order_id=NEW.order_id
              AND l.revision_id=revision AND l.id::text=c->>'line_id'
            WHERE (c->'after'->>'quantity')::numeric=l.quantity
              AND c->'after' ? 'due_date'
              AND (c->'after'->>'due_date')::date IS NOT DISTINCT FROM l.due_date
              AND c->'before'<>c->'after'
         ) THEN RAISE EXCEPTION 'order amendment projection incomplete' USING ERRCODE='23000';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER amendment_projection AFTER INSERT ON order_amendments
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION check_order_amendment_projection();
    """)


def downgrade():
    raise RuntimeError("Destructive downgrade is not supported; restore a verified backup")
