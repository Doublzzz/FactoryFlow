import { useEffect, useRef, useState } from "react";
import { api, message, type Schemas } from "../api";
import { msg, t, type UiMessage } from "../i18n";
import { CorrectionEvidence } from "./StatementLifecycle";
import { displayUnit } from "../units";
import "./statement-trace.css";

type Source = Schemas["StatementTraceSource"];
type Trace = Schemas["StatementTraceDetail"];

export function StatementTrace({ customerId, onOpen, onOrder, onDelivery, initialSource }: {
  initialSource?: Pick<Source, "delivery_id" | "order_line_id"> | undefined;
  customerId: string; onOpen: (id: string) => void;
  onOrder: (id: string) => void; onDelivery: (id: string) => void;
}) {
  const [query, setQuery] = useState(initialSource ? `FF:${initialSource.delivery_id}:${initialSource.order_line_id}` : "");
  const [matches, setMatches] = useState<Source[] | null>(null);
  const [trace, setTrace] = useState<Trace | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<UiMessage>("");
  const generation = useRef(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState("");
  async function select(source: Pick<Source, "delivery_id" | "order_line_id">) {
    const version = ++generation.current;
    setBusy(true); setError(""); setTrace(null);
    try {
      const result = await api.statementTrace(customerId, source.delivery_id, source.order_line_id);
      if (generation.current === version) setTrace(result);
    } catch (failure) { if (generation.current === version) setError(message(failure)); }
    finally { if (generation.current === version) setBusy(false); }
  }
  async function search(file?: File) {
    const version = ++generation.current;
    setBusy(true); setError(""); setTrace(null); setMatches(null);
    try {
      setFileName(file?.name ?? "");
      if (file) setQuery("");
      let filter: { query: string } | { file_sha256: string } = { query: query.trim() };
      if (file) {
        // Only the fingerprint leaves the browser. Never parse, run, or upload a workbook.
        try {
          const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
          filter = { file_sha256: Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("") };
        } catch {
          if (generation.current === version) setError(msg("无法读取这份文件，请改用导出编号查询。"));
          return;
        }
      }
      if (generation.current !== version) return;
      const result = await api.searchStatementTrace(customerId, filter);
      if (generation.current !== version) return;
      setMatches(result.items);
      if (result.items.length === 1 && result.items[0]) { await select(result.items[0]); return; }
    } catch (failure) { if (generation.current === version) setError(message(failure)); }
    finally { if (generation.current === version) setBusy(false); }
  }
  useEffect(() => {
    if (initialSource) void select(initialSource);
    return () => { generation.current++; };
  }, [initialSource?.delivery_id, initialSource?.order_line_id, customerId]);
  const unit = trace ? displayUnit(trace.source.canonical_unit ?? trace.source.source_unit) : "";
  return <section className="work-panel statement-trace" aria-label={t("对账倒查")}>
    <h2>{t("对账倒查")}</h2>
    <form className="trace-search" onSubmit={event => { event.preventDefault(); if (!busy && query.trim()) void search(); }}>
      <label>{t("导出编号、外部单号或来源回查索引")}<input value={query} maxLength={300} disabled={busy} onChange={event => {
        setQuery(event.target.value); setFileName(""); setMatches(null); setTrace(null); setError("");
      }} required /></label>
      <button disabled={busy || !query.trim()}>{t("查来源与反馈")}</button>
      <input type="file" hidden ref={fileInput} accept=".xlsx" aria-label={t("选择原版 Excel")} onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = "";
        if (file) void search(file);
      }} />
      <button type="button" className="secondary" disabled={busy} onClick={() => fileInput.current?.click()}>{t("选择原版 Excel")}</button>
    </form>
    {fileName && <p className="trace-file" role="status">{fileName} · {t("仅在本机核对文件，未上传表格。")}</p>}
    {busy && <p role="status">{t("正在倒查…")}</p>}
    {error && <p role="alert">{t(error)}</p>}
    {matches?.length === 0 && <p role="status">{fileName
      ? t("没有找到与这份文件完全相同的导出记录。请核对客户，另存或改过的表可用导出编号查询。")
      : t("该客户没有匹配记录。请核对完整编号；没有登记的反馈无法还原。")}</p>}
    {matches && matches.length > 1 && <><p>{t("找到多条来源，请选择送货行。")}</p><ul>{matches.map(source => <li key={`${source.delivery_id}/${source.order_line_id}`}>
      <button className="text-button" disabled={busy} onClick={() => void select(source)}>{source.source.order_number ?? t("无订单号")} · {source.source.delivery_date} · {source.source.description} · {source.source.quantity} {displayUnit(source.source.canonical_unit ?? source.source.source_unit)}</button>
      <small>{t("订单行")} {source.source.line_number} · {t("送货")} {source.delivery_id.slice(-8)}</small>
    </li>)}</ul></>}
    {trace && <div className="trace-result">
      <h3>{trace.source.order_number ?? t("无订单号")} · {trace.source.description}</h3>
      <div className="trace-balances">
        <span>{t("送货")} <strong>{trace.source.quantity} {unit}</strong></span>
        {trace.returned_quantity !== "0" && <span>{t("退货扣减")} <strong>{trace.returned_quantity} {unit}</strong></span>}
        <span>{t("已认可")} <strong>{trace.approved_quantity} {unit}</strong></span>
        <span>{t("已正式结算")} <strong>{trace.settled_quantity} {unit}</strong></span>
        <span>{t("认可待结")} <strong>{trace.pending_quantity} {unit}</strong></span>
        <span className={trace.review_quantity === "0" ? "" : "warning-text"}>{t("仍待核对")} <strong>{trace.review_quantity} {unit}</strong></span>
      </div>
      {(trace.reserved_quantity !== "0" || trace.available_quantity !== "0") && <p>
        {t("尚可选入")} {trace.available_quantity} {unit} · {t("预留")} {trace.reserved_quantity} {unit}
      </p>}
      <p><button className="text-button" onClick={() => onOrder(trace.source.order_id)}>{t("查看原订单与原件")}</button> <button className="text-button" onClick={() => onDelivery(trace.delivery_id)}>{t("查看原送货")}</button></p>
      <details><summary>{t("来源回查索引")}</summary><code>{`FF:${trace.delivery_id}:${trace.order_line_id}`}</code></details>
      <h3>{t("跨期结算与分配")}</h3>
      <div className="table-wrap compact-lines">
        <table>
          <thead>
            <tr>
              <th>{t("对账期间")}</th>
              <th className="numeric">{t("数量")}</th>
              <th className="numeric">{t("单价")}</th>
              <th className="numeric">{t("行金额")}</th>
              <th>{t("状态")}</th>
              <th>{t("版本")}</th>
              <th>{t("原因")}</th>
            </tr>
          </thead>
          <tbody>{trace.lifecycle.allocations.map(a => {
            const statement = trace.statements.find(s => s.id === a.statement_id);
            return <tr key={a.id}>
              <td><button className="text-button" onClick={() => onOpen(a.statement_id)}>
                {statement ? `${statement.period_start} – ${statement.period_end}` : a.statement_id}
              </button></td>
              <td className="numeric" data-label={t("数量")}>{a.quantity} {unit}</td>
              <td className="numeric" data-label={t("单价")}>{a.unit_price} {trace.source.currency}</td>
              <td className="numeric" data-label={t("行金额")}>{trace.allocation_amounts[a.id] ?? t("未登记")} {trace.source.currency}</td>
              <td data-label={t("状态")}>{t(({ settled: "已正式结算", reserved: "预留", released: "已取消", superseded: "已被更正版本替代" })[a.status])}</td>
              <td data-label={t("版本")}>v{a.settlement_version ?? a.version}</td>
              <td data-label={t("原因")}>{a.reason}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <h3>{t("认可与待核依据")}</h3>
      <ul>{trace.lifecycle.approvals.map(a => <li key={a.id}>{t("已认可")} {a.quantity} {unit} · {t("单价")} {a.unit_price} {a.source.currency} · {a.reason}<br />
        <a href={`#trace-evidence-${a.feedback_id}`}>{t("查看对应客户反馈")}</a> · <a href={`#trace-evidence-${a.sent_id}`}>{t("查看对应发送记录")}</a>
        <CorrectionEvidence correction={a.correction} evidence={trace.lifecycle.evidence} />
      </li>)}{trace.lifecycle.reviews.map(r => <li key={r.id}>{t("仍待核对")} {r.remaining_quantity} {unit} · {r.reason}</li>)}</ul>
      <h3>{t("发送与客户反馈")}</h3>
      {!trace.lifecycle.evidence.length && <p>{t("未登记反馈依据。")}</p>}
      <ul className="trace-evidence">{trace.lifecycle.evidence.map(e => <li key={e.id} id={`trace-evidence-${e.id}`}>
        <strong>{e.kind === "sent" ? t("实际发送") : t("客户反馈")}</strong> · {e.person} · {e.occurred_on} · v{e.statement_version}<p style={{ whiteSpace: "pre-wrap" }}>{e.note || t("无文字备注")}</p>
        {e.filename && <a href={`/api/v1/statement-evidence/${e.id}/file`} download>{e.filename}</a>}
        {e.export_id && <span><a href={`/api/v1/statement-exports/${e.export_id}/file?historical=true`} download>{t("下载当时发送文件")}</a> · {t("导出编号")} {e.export_id}</span>}
      </li>)}</ul>
      <details><summary>{t("认可与差异历史")}</summary><ol>{trace.lifecycle.history.map(h => <li key={`${h.kind}/${h.entity_id}/${h.version}`}>v{h.version} · {h.created_at} · {String(h.snapshot.reason ?? t("未登记原因"))} · {t("数量")} {String(h.snapshot.quantity ?? "")} {unit}
        {h.snapshot.correction && typeof h.snapshot.correction === "object" ? <CorrectionEvidence correction={h.snapshot.correction as Schemas["StatementCorrection"]} evidence={trace.lifecycle.evidence} /> : null}
      </li>)}</ol>{trace.statements.map(s => <details key={s.id}><summary>{s.period_start} – {s.period_end}</summary><button className="text-button" onClick={() => onOpen(s.id)}>{t("打开对账单")}</button><ol>{s.history.map(h => <li key={h.version}>v{h.version} · {h.reason || t("未登记原因")}</li>)}</ol></details>)}</details>
    </div>}
  </section>;
}
