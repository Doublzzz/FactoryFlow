import assert from "node:assert/strict";
import test from "node:test";
import { matchReply, replyCommand } from "../apps/web/src/components/statementReply.ts";

const lines = Array.from({ length: 48 }, (_, index) => ({
  delivery_id: "delivery-" + Math.floor(index / 2), order_line_id: "line-" + index, status: "included",
}));
const statement = { id: "draft", status: "draft", version: 3, currency: "CNY", lines: [
  ...lines, { delivery_id: "omitted", order_line_id: "line", status: "deferred" },
] };
const evidence = [
  { id: "sent", statement_id: "draft", kind: "sent" },
  { id: "earlier", statement_id: "draft", kind: "feedback" },
  { id: "latest", statement_id: "draft", kind: "feedback" },
];
const preview = {
  statement_id: "draft", currency: "CNY", expected_version: 3, feedback_id: "latest", sent_id: "sent",
  original_total: "10021.31", total_difference: "2.10", calculation: { total: "10019.21" },
  status: "ready", token: "preview", lines: lines.map((line, index) => ({ ...line, review_quantity: index === 9 ? "10" : "0" })),
};
const match = (patch, selection) => matchReply(statement, evidence, { ...preview, ...patch }, "latest", selection);

test("require a deliberate confirmation and exclude the source when no choice was requested", () => {
  const plan = match({});
  assert.equal(replyCommand(plan, false, "checked"), null);
  assert.deepEqual(replyCommand(plan, true, "checked"), {
    expected_version: 3, feedback_id: "latest", preview_token: "preview", confirmed: true, reason: "checked",
  });
});
test("source choice is a preview only and a confirmed pair must identify the held line", () => {
  const unassigned = { status: "choose_source", token: null, lines: [], calculation: null, held_quantity: "10", held_unit: "PCS" };
  assert.equal(match(unassigned), null);
  assert.equal(match({ ...unassigned, choices: [lines[0], lines[0]] }), null);
  assert.equal(match({ ...unassigned, choices: [{ ...lines[0], delivery_id: "other" }] }), null);
  const choose = match({ ...unassigned, choices: lines.slice(0, 2) });
  assert.equal(replyCommand(choose, true, "checked"), null);
  assert.equal(match({}, lines[8]), null);
  assert.equal(match({}, { ...lines[9], delivery_id: "other" }), null);
  const command = replyCommand(match({}, lines[9]), true, "checked");
  assert.equal(command.delivery_id, lines[9].delivery_id);
  assert.equal(command.order_line_id, lines[9].order_line_id);
  assert.ok(!("status" in command));
});
test("reject stale or incomplete evidence and previews without a complete set of lines", () => {
  for (const patch of [
    { expected_version: 4 }, { currency: "USD" }, { statement_id: "other" }, { feedback_id: "earlier" },
    { sent_id: "missing" }, { token: null }, { calculation: null }, { total_difference: null },
    { lines: preview.lines.slice(1) }, { lines: [preview.lines[1], ...preview.lines.slice(1)] },
  ]) assert.equal(match(patch), null);
  assert.equal(matchReply(statement, [...evidence, { ...evidence.at(-1), id: "newer" }], preview, "latest"), null);
  assert.equal(matchReply(statement, [...evidence, { ...evidence[0], id: "resent" }], preview, "latest"), null);
  assert.equal(matchReply({ ...statement, status: "confirmed" }, evidence, preview, "latest"), null);
});
test("an entirely approved statement retains exact zero totals and no difference", () => {
  const plan = match({ calculation: { total: "0.00" }, total_difference: "0.00",
    lines: preview.lines.map(line => ({ ...line, review_quantity: "0" })) });
  assert.equal(plan.preview.calculation.total, "0.00");
  assert.equal(plan.preview.total_difference, "0.00");
});
