"""Read-only source lookup over statement-owned current and immutable records."""

from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text


class StatementTraceRepository:
    def __init__(self, conn):
        self.conn = conn

    def sources(self, actor, customer, query=None, delivery=None, line=None, file_sha256=None):
        if file_sha256 is not None:
            # Match the original bytes, even if the file was renamed. Do not parse
            # arbitrary workbooks or mix the digest with customer reference numbers.
            rows = (
                self.conn.execute(
                    text("""
                SELECT DISTINCT ON (l->>'delivery_id',l->>'order_line_id')
                  l->>'delivery_id' AS delivery_id,l->>'order_line_id' AS order_line_id,
                  l->'source' AS source
                FROM statement_exports e CROSS JOIN LATERAL jsonb_array_elements(
                  COALESCE(e.snapshot->'statement'->'lines','[]') ||
                  COALESCE(e.snapshot->'statement'->'settlement_lines','[]')) l
                WHERE e.organization_id=:org AND e.customer_id=:customer AND e.status='ready'
                  AND e.file_hash=:digest AND l->>'status'='included'
                ORDER BY l->>'delivery_id',l->>'order_line_id',e.id DESC LIMIT 401
            """),
                    {"org": actor.organization_id, "customer": customer, "digest": file_sha256},
                )
                .mappings()
                .all()
            )
            if len(rows) > 400:
                raise BusinessError("STATEMENT_TRACE_TOO_LARGE", 409)
            return [dict(row) for row in rows]
        # Export/event snapshots retain old textual identifiers and removed draft rows.
        rows = (
            self.conn.execute(
                text("""
            WITH entries AS (
              SELECT statement_id, delivery_id::text AS delivery_id,
                order_line_id::text AS order_line_id, source,
                external_document_number AS external_number
              FROM statement_lines WHERE organization_id=:org AND customer_id=:customer
              UNION ALL
              SELECT statement_id, delivery_id::text, order_line_id::text, source,
                external_document_number FROM statement_approvals
              WHERE organization_id=:org AND customer_id=:customer
              UNION ALL
              SELECT statement_id, delivery_id::text, order_line_id::text, source,
                external_document_number FROM statement_reviews
              WHERE organization_id=:org AND customer_id=:customer
              UNION ALL
              SELECT e.statement_id, l->>'delivery_id', l->>'order_line_id',
                l->'source', COALESCE(l->>'external_document_number','')
              FROM statement_events e JOIN statements s
                ON s.organization_id=e.organization_id AND s.id=e.statement_id
              CROSS JOIN LATERAL jsonb_array_elements(
                COALESCE(e.snapshot->'lines','[]') ||
                COALESCE(e.snapshot->'settlement_lines','[]')) l
              WHERE e.organization_id=:org AND s.customer_id=:customer
              UNION ALL
              SELECT e.statement_id, l->>'delivery_id', l->>'order_line_id',
                l->'source', COALESCE(l->>'external_document_number','')
              FROM statement_exports e CROSS JOIN LATERAL jsonb_array_elements(
                COALESCE(e.snapshot->'statement'->'lines','[]') ||
                COALESCE(e.snapshot->'statement'->'settlement_lines','[]')) l
              WHERE e.organization_id=:org AND e.customer_id=:customer
            )
            SELECT DISTINCT ON (delivery_id,order_line_id)
              delivery_id,order_line_id,source FROM entries i
            WHERE (CAST(:delivery AS text) IS NULL OR delivery_id=:delivery)
              AND (CAST(:line AS text) IS NULL OR order_line_id=:line)
              AND (CAST(:query AS text) IS NULL OR lower(btrim(external_number))=lower(:query)
                OR delivery_id=:query OR order_line_id=:query
                OR source->>'order_id'=:query OR lower(source->>'order_number')=lower(:query)
                OR statement_id::text=:query
                OR 'FF:' || delivery_id || ':' || order_line_id=:query
                OR EXISTS (SELECT 1 FROM statement_exports x
                  WHERE x.organization_id=:org AND x.customer_id=:customer
                  AND x.statement_id=i.statement_id AND x.id::text=:query
                  AND EXISTS(SELECT 1 FROM jsonb_array_elements(
                    COALESCE(x.snapshot->'statement'->'lines','[]') ||
                    COALESCE(x.snapshot->'statement'->'settlement_lines','[]')) l
                    WHERE l->>'delivery_id'=i.delivery_id
                    AND l->>'order_line_id'=i.order_line_id))
                OR EXISTS (SELECT 1 FROM statement_allocations a
                  JOIN statement_approvals p ON p.organization_id=a.organization_id
                  AND p.id=a.approval_id WHERE a.organization_id=:org
                  AND a.customer_id=:customer AND p.delivery_id::text=i.delivery_id
                  AND p.order_line_id::text=i.order_line_id AND a.id::text=:query)
                OR EXISTS (SELECT 1 FROM statement_approvals p
                  WHERE p.organization_id=:org AND p.customer_id=:customer
                  AND p.delivery_id::text=i.delivery_id AND p.order_line_id::text=i.order_line_id
                  AND p.id::text=:query))
            ORDER BY delivery_id,order_line_id LIMIT 101
            """),
                {
                    "org": actor.organization_id,
                    "customer": customer,
                    "query": query,
                    "delivery": str(delivery) if delivery else None,
                    "line": str(line) if line else None,
                },
            )
            .mappings()
            .all()
        )
        # Different snapshots of the same source are one candidate, not ambiguity.
        unique = {}
        for row in rows:
            unique.setdefault((row["delivery_id"], row["order_line_id"]), dict(row))
        if len(rows) > 100:
            raise BusinessError("STATEMENT_TRACE_TOO_LARGE", 409)
        return list(unique.values())

    def related(self, actor, customer, delivery, line):
        result = {}
        for kind in ("approvals", "reviews", "allocations", "review_transfers"):
            if kind in ("approvals", "reviews"):
                predicate = "e.delivery_id=:delivery AND e.order_line_id=:line"
            else:
                table, column = (
                    ("approvals", "approval_id")
                    if kind == "allocations"
                    else ("reviews", "review_id")
                )
                predicate = (
                    f"EXISTS(SELECT 1 FROM statement_{table} p "
                    f"WHERE p.organization_id=e.organization_id AND p.id=e.{column} "
                    "AND p.customer_id=:customer AND p.delivery_id=:delivery "
                    "AND p.order_line_id=:line)"
                )
            ids = list(
                self.conn.execute(
                    text(
                        f"SELECT e.id FROM statement_{kind} e WHERE e.organization_id=:org "
                        f"AND e.customer_id=:customer AND {predicate} ORDER BY e.id LIMIT 1001"
                    ),
                    {
                        "org": actor.organization_id,
                        "customer": customer,
                        "delivery": delivery,
                        "line": line,
                    },
                ).scalars()
            )
            if len(ids) > 1000:
                raise BusinessError("STATEMENT_TRACE_TOO_LARGE", 409)
            result[kind] = ids
        statement_ids = list(
            self.conn.execute(
                text("""
            SELECT DISTINCT statement_id FROM statement_lines
            WHERE organization_id=:org AND customer_id=:customer
              AND delivery_id=:delivery AND order_line_id=:line
            UNION SELECT DISTINCT e.statement_id FROM statement_events e
            JOIN statements s ON s.organization_id=e.organization_id AND s.id=e.statement_id
            CROSS JOIN LATERAL jsonb_array_elements(COALESCE(e.snapshot->'lines','[]') ||
              COALESCE(e.snapshot->'settlement_lines','[]')) l
            WHERE e.organization_id=:org AND s.customer_id=:customer
              AND l->>'delivery_id'=:delivery_text AND l->>'order_line_id'=:line_text
        """),
                {
                    "org": actor.organization_id,
                    "customer": customer,
                    "delivery": delivery,
                    "line": line,
                    "delivery_text": str(delivery),
                    "line_text": str(line),
                },
            ).scalars()
        )
        result["statements"] = statement_ids
        return result
