import type { OrderChangeProposal } from "../orderAmendmentLink";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, message, type OrderDetail, type Schemas } from "../api";
import { t, type UiMessage } from "../i18n";
import { ItemIdentity } from "./ItemIdentity";
import { displayUnit } from "../units";

export function OrderAmendment({ order, proposal, onClose, onSaved }: {
  order: OrderDetail; proposal?: OrderChangeProposal | undefined; onClose: () => void; onSaved: () => void;
}) {
  const [lines, setLines] = useState(() => {
    const requested = new Map(proposal?.lines.map(line => [line.line_id, line]));
    return order.lines.map(line => ({
      line_id: line.id, quantity: requested.get(line.id)?.quantity ?? line.quantity,
      due_date: (requested.has(line.id) ? requested.get(line.id)?.due_date : line.due_date) ?? "",
    }));
  });
  const changes = lines.filter((line, index) =>
    line.quantity !== order.lines[index]!.quantity || line.due_date !== (order.lines[index]!.due_date ?? "")
  );
  const [reason, setReason] = useState("");
  const [words, setWords] = useState("");
  const [source, setSource] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState<UiMessage>("");
  const pending = useRef<{ key: string; body: Schemas["OrderAmendmentInput"] } | null>(null);
  const stale = order.status !== "active" || (!!proposal && (
    proposal.expected_version !== order.version || proposal.order_id !== order.id ||
    proposal.lines.some(row => !order.lines.some(line =>
      line.id === row.line_id && (line.due_date ?? null) === row.before_due_date &&
      (row.before_quantity === undefined || row.before_quantity === line.quantity)
    ))
  ));
  const locked = busy || uncertain || stale;
  useEffect(() => { const prevent = (event: BeforeUnloadEvent) => event.preventDefault(); window.addEventListener("beforeunload", prevent); return () => window.removeEventListener("beforeunload", prevent); }, []);
  async function save(event: FormEvent) {
    event.preventDefault(); if (busy || stale || !confirmed || !changes.length) return;
    if (!pending.current) pending.current = { key: crypto.randomUUID(), body: {
      expected_version: proposal?.expected_version ?? order.version, reason, customer_words: words, source,
      human_confirmation: true, lines: changes.map(line => ({ ...line, due_date: line.due_date || null })),
    } };
    setBusy(true); setError("");
    try { await api.amendOrder(order.id, pending.current.body, pending.current.key); setUncertain(false); onSaved(); }
    catch (failure) { setError(message(failure)); const unknown = !(failure instanceof ApiError) || failure.status >= 500 || failure.status === 401 || (uncertain && failure.status === 403); setUncertain(unknown); if (!unknown) pending.current = null; }
    finally { setBusy(false); }
  }
  if (stale) return <section className="work-panel form-section amendment-review">
    <p role="alert" className="error">{t("订单已变化，这份改单提议已过期。请重新查单并生成新提议后核对。")}</p>
    <button type="button" className="secondary" onClick={onClose}>{t("取消")}</button>
  </section>;
  return <form className="work-panel form-section amendment-review" onSubmit={save}
    onChange={event => { if (event.target instanceof HTMLElement && !event.target.matches('input[type="checkbox"]')) setConfirmed(false); }}>
    <h2>{t("客户改单")}</h2>
    <p>{t("核对本次数量和交期，原确认凭证与送货记录会保留。数量不能低于已交与已结清之和。")}</p>
    {error && <p role="alert" className="error">{t(error)}</p>}
    {lines.map((line, index) => <fieldset key={line.line_id} className={changes.includes(line) ? "entry-line amendment-changed" : "entry-line"}><legend>{t("第{0} 行", [index+1])}</legend>
      <div className="amendment-source">
        <ItemIdentity line={order.lines[index]!} />
        <p>{t("原数量")} · {order.lines[index]!.quantity} {displayUnit(order.lines[index]!.source_unit)}　{t("原交期")} · {order.lines[index]!.due_date ?? t("未填交期")}</p>
        <small>{t("已交")} {order.lines[index]!.delivered_quantity}　{t("已结清")} {order.lines[index]!.short_closed_quantity ?? "0"}</small>
      </div>
      <label>{t("新数量")}<input required inputMode="decimal" maxLength={64} disabled={locked} value={line.quantity} onChange={e => setLines(previous => previous.map((row, i) => i === index ? { ...row, quantity: e.target.value } : row))} /></label>
      <label>{t("新交期")}<input type="date" disabled={locked} value={line.due_date} onChange={e => setLines(previous => previous.map((row, i) => i === index ? { ...row, due_date: e.target.value } : row))} /></label>
    </fieldset>)}
    <div className="amendment-record"><label>{t("改单原因")}<textarea rows={2} required maxLength={500} disabled={locked} value={reason} onChange={e => setReason(e.target.value)} /></label>
    <label>{t("客户原话")}<textarea rows={2} required maxLength={2000} disabled={locked} value={words} onChange={e => setWords(e.target.value)} /></label>
    <label>{t("来源")}<textarea rows={2} required maxLength={2000} disabled={locked} placeholder={t("例如：客户微信消息的日期、联系人和文件位置")} value={source} onChange={e => setSource(e.target.value)} /></label></div>
    <label className="checkbox"><input type="checkbox" checked={confirmed} disabled={locked} onChange={e => setConfirmed(e.target.checked)} />{t("我已核对客户要求和每行数量、交期，确认保存本次改单。")}</label>
    {uncertain && <p role="status" className="warning">{t("结果待确认，请保留此页并重试本次操作。")}</p>}
    <div className="actions"><button disabled={busy || !confirmed || !changes.length || !reason.trim() || !words.trim() || !source.trim()}>{uncertain ? t("重试本次操作") : t("确认客户改单")}</button><button type="button" className="secondary" disabled={busy || uncertain} onClick={onClose}>{t("取消")}</button></div>
  </form>;
}
