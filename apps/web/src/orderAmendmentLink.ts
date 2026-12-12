export type OrderChangeProposal = {
  order_id: string;
  expected_version: number;
  lines: {
    line_id: string;
    before_due_date: string | null;
    due_date: string | null;
    before_quantity?: string;
    quantity?: string;
  }[];
};

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function dateOrNull(value: unknown): value is string | null {
  if (value === null) return true;
  if (typeof value !== "string" || value.startsWith("0000-") || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.valueOf()) && parsed.toISOString().slice(0, 10) === value;
}

function quantityText(value: unknown): value is string {
  return typeof value === "string" && /^[0-9]{1,16}(?:\.[0-9]{1,3})?$/.test(value);
}

export function readOrderChangeProposal(hash: string): OrderChangeProposal | null {
  if (!hash.startsWith("#order-amendment=") || hash.length > 80000) return null;
  try {
    const data = JSON.parse(decodeURIComponent(hash.slice("#order-amendment=".length))) as OrderChangeProposal;
    if (!data || typeof data.order_id !== "string" || !uuid.test(data.order_id) || !Number.isSafeInteger(data.expected_version) || data.expected_version < 1 || !Array.isArray(data.lines) || !data.lines.length || data.lines.length > 200) return null;
    const lines: OrderChangeProposal["lines"] = [];
    const seen = new Set<string>();
    for (const line of data.lines) {
      if (!line || typeof line.line_id !== "string" || !uuid.test(line.line_id) || seen.has(line.line_id) ||
          !dateOrNull(line.before_due_date) || !dateOrNull(line.due_date)) return null;
      seen.add(line.line_id);
      const row: OrderChangeProposal["lines"][number] = {
        line_id: line.line_id, before_due_date: line.before_due_date, due_date: line.due_date,
      };
      // Existing date-only links intentionally leave the current quantity untouched.
      if (line.quantity !== undefined || line.before_quantity !== undefined) {
        if (!quantityText(line.before_quantity) || !quantityText(line.quantity)) return null;
        row.before_quantity = line.before_quantity;
        row.quantity = line.quantity;
      }
      lines.push(row);
    }
    return { order_id: data.order_id, expected_version: data.expected_version, lines };
  } catch { return null; }
}
