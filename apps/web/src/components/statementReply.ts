import type { Schemas, Statement } from "../api";

type Evidence = Schemas["StatementEvidence"];
type ReplyPreview = Schemas["StatementReplyPreview"];
export type ReplySource = Pick<Schemas["StatementLine"], "delivery_id" | "order_line_id">;
export const sourceKey = (row: ReplySource) => `${row.delivery_id}/${row.order_line_id}`;

export type ReplyPlan = {
  preview: ReplyPreview;
  feedback: Evidence;
  sent: Evidence;
  selection: ReplySource | undefined;
};

// The lifecycle endpoint returns evidence in creation order. Never silently replace the
// just-recorded reply with a newer one or reuse a selection for a different draft.
export function matchReply(statement: Statement, evidence: Evidence[], preview: ReplyPreview, feedbackId: string, selection?: ReplySource): ReplyPlan | null {
  const feedback = evidence.at(-1);
  const sent = evidence.find(e => e.kind === "sent" && e.id === preview.sent_id);
  if (statement.status !== "draft" || statement.id !== preview.statement_id
    || statement.version !== preview.expected_version || (statement.currency ?? "CNY") !== preview.currency
    || !sent || sent.statement_id !== statement.id || feedback?.kind !== "feedback" || feedback.statement_id !== statement.id
    || feedback.id !== feedbackId || preview.feedback_id !== feedback.id) return null;
  if (preview.status === "ready") {
    const sources = new Set(statement.lines.filter(line => line.status === "included").map(sourceKey));
    if (!preview.token || !preview.calculation?.total || !preview.total_difference || !preview.lines.length
      || preview.lines.length !== sources.size || preview.lines.some(line => !sources.delete(sourceKey(line)))
      || (selection && !preview.lines.some(line => sourceKey(line) === sourceKey(selection) && /[1-9]/.test(line.review_quantity)))) return null;
  } else {
    const sources = new Set(statement.lines.filter(line => line.status === "included").map(sourceKey));
    if (selection || !preview.held_quantity || !preview.held_unit || !preview.choices?.length
      || preview.choices.some(choice => !sources.delete(sourceKey(choice)))) return null;
  }
  return { preview, feedback, sent, selection };
}

export function replyCommand(plan: ReplyPlan, confirmed: boolean, reason: string): Schemas["ApplyStatementReplyInput"] | null {
  const { preview, selection } = plan;
  if (!confirmed || preview.status !== "ready" || !preview.token) return null;
  return {
    expected_version: preview.expected_version, feedback_id: preview.feedback_id,
    ...(selection && { delivery_id: selection.delivery_id, order_line_id: selection.order_line_id }),
    preview_token: preview.token, confirmed, reason,
  };
}
