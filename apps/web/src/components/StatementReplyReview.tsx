import { useEffect, useRef, useState } from "react";
import type { Schemas } from "../api";
import { t } from "../i18n";
import { groupExact } from "../intakeReview";
import { displayUnit, isZeroQuantity } from "../units";
import { replyCommand, sourceKey, type ReplyPlan, type ReplySource } from "./statementReply";

type Line = Schemas["StatementLine"] | Schemas["StatementReplyLine"];
function identity(line: Line) {
  const source = line.source;
  return [
    t("送货单 {0}", [line.external_document_number || line.delivery_id.slice(-8)]),
    t("订单 {0} · 第 {1} 行", [source.order_number || source.order_id.slice(-8), source.line_number]),
    source.delivery_date, source.item_code, source.item_name || source.description, source.specification,
  ].filter(Boolean).join(" · ");
}
const unit = (line: Line) => displayUnit(line.source.canonical_unit ?? line.source.source_unit);

export function StatementReplyReview({ plan, lines, locked, onSelect, onApply, onManual }: {
  plan: ReplyPlan; lines: Schemas["StatementLine"][]; locked: boolean;
  onSelect: (selection: ReplySource) => void;
  onApply: (body: Schemas["ApplyStatementReplyInput"]) => void;
  onManual: () => void;
}) {
  const { feedback, sent, preview, selection } = plan;
  const [confirmed, setConfirmed] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    heading.current?.scrollIntoView({ block: "start" });
  }, []);
  const held = preview.lines.filter(line => !isZeroQuantity(line.review_quantity));
  const full = preview.lines.filter(line => isZeroQuantity(line.review_quantity));
  const ready = preview.status === "ready";
  const currency = preview.currency;
  const choices = new Set(preview.choices?.map(sourceKey));
  const selectable = ready ? lines : lines.filter(line => choices.has(sourceKey(line)));
  const command = replyCommand(plan, confirmed, t("已核对客户回复，按本次方案逐项登记认可并选入本期，差异留待核对。"));
  return <section className="reply-review" aria-labelledby="reply-review-title">
    <h3 ref={heading} id="reply-review-title" tabIndex={-1}>{ready ? t("按客户回复核对本期结算") : t("这笔差异是哪次送货的？")}</h3>
    <small>{t("客户原话")} · {feedback.person} · {feedback.occurred_on}</small>
    <blockquote>{feedback.note}</blockquote>
    <small>{t("对应发送记录")} · v{sent.statement_version} · {sent.occurred_on} · {sent.person} · {t("依据{0}", [sent.id.slice(-8)])}</small>
    <fieldset disabled={locked}>
      {(!ready || selection) && <label>
        {ready ? t("差异对应的送货明细") : t("请选择少了 {0} {1} 的送货明细", [preview.held_quantity, displayUnit(preview.held_unit)])}
        <select value={selection ? sourceKey(selection) : ""} onChange={event => {
          const line = lines.find(item => sourceKey(item) === event.target.value);
          if (line) onSelect({ delivery_id: line.delivery_id, order_line_id: line.order_line_id });
        }}>
          <option value="" disabled>{t("选择送货明细")}</option>
          {selectable.map(line => <option key={sourceKey(line)} value={sourceKey(line)}>{identity(line)} · {line.quantity} {unit(line)} · {line.unit_price} {currency}{line.external_document_number && ` · ${line.delivery_id.slice(-8)}`}</option>)}
        </select>
      </label>}
      {ready && <>
        <dl className="reply-totals">
          <div><dt>{t("原单合计")}</dt><dd>{groupExact(preview.original_total)} {currency}</dd></div>
          <div><dt>{t("差额")}</dt><dd>{groupExact(preview.total_difference ?? "")} {currency}</dd></div>
          <div><dt>{t("本期拟结")}</dt><dd>{groupExact(preview.calculation?.total ?? "")} {currency}</dd></div>
        </dl>
        <p>{t("{0} 项整行认可，{1} 项有差异", [full.length, held.length])}</p>
        {held.map(line => <article className="reply-exception" key={sourceKey(line)}>
          <strong>{identity(line)}</strong>
          <p>{t("原单 {0} {1} · 本期 {2} {1} · 待核 {3} {1}", [line.quantity, unit(line), line.approved_quantity, line.review_quantity])}</p>
          <small>{t("单价 {0} · 本期货款 {1} {2}", [line.unit_price, line.approved_amount, currency])}</small>
          {held.length > 1 && line.quote !== feedback.note && <small>{t("客户原话")} · {line.quote}</small>}
        </article>)}
        {full.length > 0 && <details>
          <summary>{t("查看整行认可的 {0} 项", [full.length])}</summary>
          <ul>{full.map(line => <li key={sourceKey(line)}>
            {identity(line)}<small>{line.approved_quantity} {unit(line)} × {line.unit_price} · {line.approved_amount} {currency} · {line.quote}</small>
          </li>)}</ul>
        </details>}
        <label className="lifecycle-check">
          <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
          {t("我已核对原话、送货明细和金额，差异留待核对。")}
        </label>
        <small>{t("只登记客户认可并选入本期。正式结算还要核对费用和回签。")}</small>
      </>}
      <div className="actions">
        {ready && <button type="button" disabled={!command} onClick={() => { if (command) onApply(command); }}>{t("确认认可并选入本期")}</button>}
        <button type="button" className="secondary" onClick={onManual}>{t("改为逐项处理")}</button>
      </div>
    </fieldset>
  </section>;
}
