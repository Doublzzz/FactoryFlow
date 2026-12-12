import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("../apps/web/src/orderAmendmentLink.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { readOrderChangeProposal } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
const proposal = { order_id: "00000000-0000-4000-8000-000000000001", expected_version: 7, lines: [{ line_id: "00000000-0000-4000-8000-000000000002", before_due_date: "2026-12-15", due_date: "2026-12-22" }] };
const hash = data => "#order-amendment=" + encodeURIComponent(JSON.stringify(data));
assert.deepEqual(readOrderChangeProposal(hash(proposal)), proposal);
assert.equal(readOrderChangeProposal(hash({ ...proposal, lines: [{ ...proposal.lines[0], due_date: null }] })).lines[0].due_date, null);
for (const value of [null, {}, { ...proposal, expected_version: 0 }, { ...proposal, expected_version: 7.5 }, { ...proposal, order_id: "javascript:alert(1)" }, { ...proposal, lines: [...proposal.lines, ...proposal.lines] }, { ...proposal, lines: [{ ...proposal.lines[0], due_date: "2026-02-30" }] }, { ...proposal, lines: [] }]) {
  assert.equal(readOrderChangeProposal(hash(value)), null);
}
assert.equal(readOrderChangeProposal("#order-amendment=%"), null);
assert.equal(readOrderChangeProposal("#other=" + encodeURIComponent(JSON.stringify(proposal))), null);
console.log("Order amendment links: valid prefill and original version preserved; invalid input rejected.");

const mixed = { ...proposal, lines: [{ ...proposal.lines[0], before_quantity: "360", quantity: "300" }] };
assert.deepEqual(readOrderChangeProposal(hash(mixed)), mixed);
for (const change of [{ quantity: "300" }, { before_quantity: "360" }, { quantity: 300, before_quantity: "360" }, { quantity: "1e2", before_quantity: "360" }, { quantity: "-3", before_quantity: "360" }, { quantity: "0.1234", before_quantity: "360" }]) {
  assert.equal(readOrderChangeProposal(hash({ ...proposal, lines: [{ ...proposal.lines[0], ...change }] })), null);
}
