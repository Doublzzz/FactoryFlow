import { useEffect, useRef, useState } from "react";
import { api, ApiError, message, type Receivable, type Schemas } from "../api";
import { t, type UiMessage } from "../i18n";

type Action = "receipt" | "refund" | "invoice" | "void" | "invoice_cancel";
const names: Record<Action, string> = { receipt: "收款", refund: "实退", invoice: "发票登记", void: "错记作废", invoice_cancel: "发票冲销" };
const today = () => new Date().toLocaleDateString("sv-SE");

export function ReceivableDetail({ statementId, canWrite, disabled, onGuardChange }: { statementId: string; canWrite: boolean; disabled: boolean; onGuardChange: (blocked: boolean) => void }) {
  const [data, setData] = useState<Receivable | null>(null);
  const [error, setError] = useState<UiMessage>("");
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const pending = useRef<null | (() => Promise<Receivable>)>(null);
  const [action, setAction] = useState<Action>("receipt");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(today);
  const [reference, setReference] = useState("");
  const [reason, setReason] = useState("");
  const [reverses, setReverses] = useState<string | null>(null);
  const [due, setDue] = useState("");
  const [terms, setTerms] = useState("");
  const [editing, setEditing] = useState<"terms" | "entry" | null>(null);
  const dirty = editing !== null;
  function resetDraft() {
    setEditing(null); setReverses(null); setAction("receipt"); setAmount("");
    setReference(""); setReason(""); setTerms(""); setDue(""); setDate(today());
  }
  useEffect(() => { onGuardChange(busy || uncertain || dirty); return () => onGuardChange(false); }, [busy, uncertain, dirty, onGuardChange]);
  useEffect(() => { const warn = (e: BeforeUnloadEvent) => { if (busy || uncertain || dirty) e.preventDefault(); }; window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [busy, uncertain, dirty]);
  async function load() { setBusy(true); setError(""); try { setData(await api.receivable(statementId)); } catch (e) { setError(message(e)); } finally { setBusy(false); } }
  useEffect(() => { void load(); }, [statementId]);
  async function execute() {
    if (!pending.current || busy) return;
    setBusy(true); setError("");
    try {
      setData(await pending.current());
      pending.current = null; setUncertain(false); resetDraft();
    } catch (e) {
      setError(message(e));
      const unknown = !(e instanceof ApiError) || e.status >= 500 || e.status === 401 || (uncertain && e.status === 403);
      setUncertain(unknown);
      if (!unknown) pending.current = null;
    }
    finally { setBusy(false); }
  }
  const locked = busy || uncertain || disabled;
  const termsLocked = locked || editing === "entry";
  const entryLocked = locked || editing === "terms";
  return <section id="statement-receivable" className="statement-panel receivable-panel" aria-label={t("应收与收款")}><h2>{t("应收与收款")}</h2>
    {error && <p className="error" role="alert">{t(error)}</p>}
    {!data && !busy && <button onClick={() => void load()}>{t("重新读取")}</button>}
    {busy && <p role="status">{t("正在处理…")}</p>}
    {data && <><p>{data.period_start} — {data.period_end} · {data.currency} · v{data.settlement_version}</p>
      <dl><div><dt>{t("正式结算金额")}</dt><dd>{data.amount} {data.currency}</dd></div><div><dt>{t("有效收款")}</dt><dd>{data.received} {data.currency}</dd></div><div><dt>{t("剩余应收")}</dt><dd><strong>{data.remaining} {data.currency}</strong></dd></div><div><dt>{t("实退累计")}</dt><dd>{data.refunded} {data.currency}</dd></div><div><dt>{t("净收款")}</dt><dd>{data.net_received} {data.currency}</dd></div><div><dt>{t("有效开票")}</dt><dd>{data.invoiced} {data.currency}</dd></div><div><dt>{t("到期日")}</dt><dd>{data.due_on ?? t("未约定")}{data.overdue ? ` · ${t("已逾期")}` : ""}</dd></div><div><dt>{t("付款条款快照")}</dt><dd>{data.terms ?? t("未登记")}</dd></div></dl>
      {canWrite && !data.terms && <form className="statement-filters" onSubmit={e => { e.preventDefault(); if (termsLocked) return; const key = crypto.randomUUID(); const body = { customer_id: data.customer_id, due_on: due || null, terms }; pending.current = () => api.receivableTerms(statementId, body, key); void execute(); }}>
        <label>{t("到期日")}<input type="date" value={due} disabled={termsLocked} onChange={e => { setDue(e.target.value); setEditing("terms"); }} /></label><label>{t("付款条款快照")}<input required maxLength={500} value={terms} disabled={termsLocked} onChange={e => { setTerms(e.target.value); setEditing("terms"); }} /></label><button disabled={termsLocked}>{t("固定到期与条款")}</button>
      </form>}
      <p className="muted">{t("实退单独记录，不自动重开应收。错记请作废后重记。")}</p>
      {canWrite && <form className="statement-filters" onSubmit={e => { e.preventDefault(); if (entryLocked) return; const key = crypto.randomUUID(); const body = { customer_id: data.customer_id, amount, occurred_on: date, reference, reason, reverses_id: reverses }; const selectedAction = action; pending.current = () => api.receivableEntry(statementId, selectedAction, body, key); void execute(); }}>
        <label>{t("登记类型")}<select aria-label={t("登记类型")} value={action} disabled={entryLocked || !!reverses} onChange={e => { setAction(e.target.value as Action); setEditing("entry"); }}>{(reverses ? [action] : ["receipt", "refund", "invoice"] as Action[]).map(a => <option key={a} value={a}>{t(names[a])}</option>)}</select></label>
        <label>{t("金额")} ({data.currency})<input required inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,2})?" value={amount} disabled={entryLocked || !!reverses} onChange={e => { setAmount(e.target.value); setEditing("entry"); }} /></label>
        <label>{t("发生日期")}<input required type="date" value={date} disabled={entryLocked} onChange={e => { setDate(e.target.value); setEditing("entry"); }} /></label>
        <label>{t("凭据或发票号")}<input required maxLength={120} value={reference} disabled={entryLocked} onChange={e => { setReference(e.target.value); setEditing("entry"); }} /></label>
        <label>{t("登记依据与原因")}<input required maxLength={500} value={reason} disabled={entryLocked} onChange={e => { setReason(e.target.value); setEditing("entry"); }} /></label>
        <button disabled={entryLocked}>{t("确认登记")}</button>
      </form>}
      {dirty && !uncertain && <button type="button" className="secondary" disabled={busy}
        onClick={() => { resetDraft(); setError(""); }}>{t("放弃未保存填写")}</button>}
      {uncertain && <div role="alert"><p>{t("结果尚未确认，请用同一请求重试。")}</p><button disabled={busy} onClick={() => void execute()}>{t("重试原请求")}</button></div>}
      {!!data.entries.length && <div className="table-wrap compact-lines"><table>
        <thead><tr>{["登记类型", "金额", "发生日期", "凭据或发票号", "登记依据与原因", "操作"].map(x => <th key={x}>{t(x)}</th>)}</tr></thead>
        <tbody>{data.entries.map(row => {
          const reversed = data.entries.some(x => x.reverses_id === row.id);
          return <tr key={row.id}>
            <td>{t(names[row.kind])}{reversed ? ` · ${t("已冲回")}` : ""}</td>
            <td data-label={t("金额")}>{row.amount} {data.currency}</td>
            <td data-label={t("发生日期")}>{row.occurred_on}</td>
            <td data-label={t("凭据或发票号")}>{row.reference}</td>
            <td data-label={t("登记依据与原因")}>{row.reason}{row.reverses_id && <small>{t("原记录")} {row.reverses_id}</small>}</td>
            <td>{canWrite && !reversed && ["receipt", "refund", "invoice"].includes(row.kind) &&
              <button type="button" className="text-button" disabled={locked || dirty} onClick={() => {
                setAction(row.kind === "invoice" ? "invoice_cancel" : "void");
                setAmount(row.amount); setReverses(row.id); setEditing("entry");
              }}>{t(row.kind === "invoice" ? "发票冲销" : "错记作废")}</button>}</td>
          </tr>;
        })}</tbody>
      </table></div>}
      {!data.entries.length && <p>{t("尚无收款、实退或发票登记。")}</p>}
    <button type="button" className="text-button" disabled={locked || dirty} onClick={() => void load()}>{t("刷新应收")}</button>
    </>}
  </section>;
}

export function Receivables({ customerId, currency, disabled, onOpen }: { customerId: string; disabled: boolean; currency: "CNY" | "USD"; onOpen: (id: string) => void }) {
  const [page, setPage] = useState<Schemas["ReceivablePage"] | null>(null);
  const [error, setError] = useState<UiMessage>("");
  const [busy, setBusy] = useState(false);
  async function load(more = false) { setBusy(true); setError(""); try { const next = await api.receivables(customerId, currency, more ? page?.next_cursor ?? undefined : undefined); setPage(old => more && old ? { ...next, items: [...old.items, ...next.items] } : next); } catch (e) { setError(message(e)); } finally { setBusy(false); } }
  useEffect(() => { setPage(null); void load(); }, [customerId, currency]);
  return <section className="work-panel receivables-list" aria-label={t("客户应收")}>
    <h2>{t("客户应收")} · {currency}</h2>
    {error && <p className="error" role="alert">{t(error)}</p>}
    {busy && <p role="status">{t("正在处理…")}</p>}
    {page && <>
      <p>{t("剩余应收")} <strong>{page.totals.remaining} {currency}</strong> · {t("实退累计")} {page.totals.refunded} {currency} · {t("净收款")} {page.totals.net_received} {currency}</p>
      {!page.items.length ? <p>{t("该客户暂无此币种正式应收。")}</p> :
        <div className="table-wrap compact-lines"><table>
          <thead><tr>{["对账期间", "正式结算金额", "有效开票", "剩余应收", "到期日", "操作"].map(x => <th key={x}>{t(x)}</th>)}</tr></thead>
          <tbody>{page.items.map(row => <tr key={row.statement_id}>
            <td>{row.period_start} — {row.period_end}</td>
            <td data-label={t("正式结算金额")}>{row.amount} {currency}</td>
            <td data-label={t("有效开票")}>{row.invoiced} {currency}</td>
            <td data-label={t("剩余应收")}><strong>{row.remaining} {currency}</strong></td>
            <td data-label={t("到期日")}>{row.due_on ?? t("未约定")}{row.overdue && <span className="danger-text"> · {t("已逾期")}</span>}</td>
            <td><button disabled={busy || disabled} onClick={() => onOpen(row.statement_id)}>{t("查看应收与收款")}</button></td>
          </tr>)}</tbody>
        </table></div>}
      {page.next_cursor && <button disabled={busy} onClick={() => void load(true)}>{t("加载更多")}</button>}
    </>}
    <button className="text-button" disabled={busy} onClick={() => void load()}>{t("刷新应收")}</button>
  </section>;
}
