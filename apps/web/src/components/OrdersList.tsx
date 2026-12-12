import { t, type UiMessage } from "../i18n";
import { ItemIdentity } from "./ItemIdentity";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, message, type Customer, type OpenLine } from "../api";
import { deliveredShare, displayUnit, isZeroQuantity } from "../units";
import "./orders.css";

function localDay(day = new Date()) {
  return [day.getFullYear(), String(day.getMonth() + 1).padStart(2, "0"), String(day.getDate()).padStart(2, "0")].join("-");
}

function LineDue({ line, today, deleted }: { line: OpenLine; today: string; deleted: boolean }) {
  if (!line.due_date) return <small className="line-due">{t("未填交期")}</small>;
  const pending = !deleted && !isZeroQuantity(line.remaining_quantity);
  const overdue = pending && line.due_date < today;
  const dueToday = pending && line.due_date === today;
  return <small className={overdue ? "line-due late" : dueToday ? "line-due due" : "line-due"}>
    {overdue ? t("已逾期") : dueToday ? t("今天到期") : t("交期")} · <time dateTime={line.due_date}>{line.due_date}</time>
  </small>;
}

function Progress({ line }: { line: OpenLine }) {
  const share = deliveredShare(line.delivered_quantity, line.quantity);
  if (share === null) return null;
  return <span className="delivery-progress" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>;
}

export function OrdersList({ customers, canWrite, onNew, onUpload, onOpen }: {
  customers: Customer[]; canWrite: boolean; onNew: () => void; onUpload: () => void; onOpen: (id: string) => void;
}) {
  const [dueOn, setDueOn] = useState("");
  const [dueFilter, setDueFilter] = useState<"all" | "overdue" | "today" | "tomorrow" | "next7" | "undated" | "on">("all");
  const [sort, setSort] = useState<"newest" | "due_date">("newest");
  const [asOf, setAsOf] = useState(() => localDay());
  useEffect(() => {
    const now = new Date();
    const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    const handle = window.setTimeout(() => setAsOf(localDay()), midnight.getTime() - now.getTime() + 50);
    return () => window.clearTimeout(handle);
  }, [asOf]);
  const [customer, setCustomer] = useState("");
  const [status, setStatus] = useState<"active" | "all" | "deleted">("active");
  const [items, setItems] = useState<OpenLine[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<UiMessage>("");
  const serial = useRef(0);
  const load = useCallback(async (next?: string) => {
    const request = ++serial.current;
    setBusy(true); setError("");
    try {
      const tomorrow = new Date(asOf + "T12:00:00");
      tomorrow.setDate(tomorrow.getDate() + 1);
      const day = dueFilter === "tomorrow" ? localDay(tomorrow) : dueFilter === "on" ? dueOn : undefined;
      const bucket = dueFilter === "tomorrow" || dueFilter === "on" ? "all" : dueFilter;
      const result = await api.openLines(customer, next, status, bucket, sort, asOf, day);
      if (request === serial.current) { setItems(previous => next ? [...previous, ...result.items] : result.items); setCursor(result.next_cursor); }
    } catch (failure) { if (request === serial.current) setError(message(failure)); }
    finally { if (request === serial.current) setBusy(false); }
  }, [customer, status, dueFilter, sort, asOf, dueOn]);
  useEffect(() => { setItems([]); setCursor(null); void load(); return () => { serial.current++; }; }, [load]);

  const groups: { order: OpenLine; lines: OpenLine[] }[] = [];
  for (const line of items) {
    const group = groups.at(-1);
    if (group?.order.order_id === line.order_id) group.lines.push(line);
    else groups.push({ order: line, lines: [line] });
  }
  const filtered = dueFilter !== "all" || !!customer;

  return <section className="work-page orders-page">
    <div className="page-heading"><div><h1>{t("订单")}</h1></div>
      {canWrite && <div className="actions"><button onClick={() => onUpload()}>{t("上传订单照片 / 文件")}</button><button className="secondary" onClick={onNew}>{t("直接填写订单")}</button></div>}</div>
    <section className="work-panel work-list-panel" aria-label={t("订单筛选与交付明细")}>
    <div className="list-toolbar">
      <div className="tabs" aria-label={t("订单状态")}><button className={status === "active" ? "selected" : ""} onClick={() => setStatus("active")} aria-pressed={status === "active"}>{t("待交明细")}</button>
        <button className={status === "all" ? "selected" : ""} onClick={() => setStatus("all")} aria-pressed={status === "all"}>{t("全部订单")}</button>
        <button className={status === "deleted" ? "selected" : ""} onClick={() => setStatus("deleted")} aria-pressed={status === "deleted"}>{t("已删除")}</button></div>
      <div className="order-filters">
        <label className="filter">{t("筛选客户")}<select value={customer} onChange={e => setCustomer(e.target.value)}><option value="">{t("全部客户")}</option>{customers.map(c => <option value={c.id} key={c.id}>{c.full_name}</option>)}</select></label>
        <label>{t("交期")}
          <select value={dueFilter} onChange={e => {
            if (e.target.value === "on" && !dueOn) setDueOn(asOf);
            setDueFilter(e.target.value as typeof dueFilter);
          }}>
            <option value="all">{t("全部交期")}</option><option value="overdue">{t("已逾期")}</option>
            <option value="today">{t("今天到期")}</option><option value="tomorrow">{t("明天到期")}</option>
            <option value="next7">{t("未来7天")}</option><option value="undated">{t("未填交期")}</option>
            <option value="on">{t("指定交期")}</option>
          </select>
        </label>
        {dueFilter === "on" && <label>{t("指定交期")}<input type="date" value={dueOn} onChange={e => {
          setDueOn(e.target.value); if (!e.target.value) setDueFilter("all");
        }} /></label>}
        <label>{t("排序")}<select value={sort} onChange={e => setSort(e.target.value as typeof sort)}><option value="newest">{t("最新订单")}</option><option value="due_date">{t("交期从近到远")}</option></select></label>
        <button className="secondary" disabled={busy} onClick={() => void load()}>{t("刷新明细")}</button>
      </div>
    </div>
    {error && <p role="alert" className="error">{t(error)}</p>}
    {busy && !items.length ? <div role="status" className="loading"><div /><div /><div /><span>{t("正在读取订单…")}</span></div> : !items.length && !error ? <section className="empty">
      <h2>{filtered ? t("没有符合条件的订单") : status === "deleted" ? t("没有已删除订单") : status === "all" ? t("没有符合条件的订单") : customer ? t("这位客户目前没有待交明细") : t("目前没有待交明细")}</h2>{filtered ? <button type="button" className="secondary" onClick={() => { setCustomer(""); setDueFilter("all"); setDueOn(""); }}>{t("清除筛选")}</button> : <p>{status === "deleted" ? t("删除的订单会保留确认凭证，并可在详情中恢复。") : status === "all" ? t("已交完的订单也会保留在这里。") : t("新订单确认后，仍需交付的明细会出现在这里。")}</p>}
    </section> : <>
      <div className="table-wrap desktop-lines grouped-order-list"><table><thead><tr><th>{t("货物 / 规格")}</th><th className="numeric">{t("订购数量")}</th><th className="numeric delivered">{t("已交数量")}</th><th className="numeric remaining">{t("还需交付")}</th><th>{t("单位")}</th><th><span className="sr-only">{t("操作")}</span></th></tr></thead>
        {groups.map(({ order, lines }) => <tbody key={`${order.order_id}:${lines[0]!.id}`}><tr className="order-group-heading"><th colSpan={6} scope="rowgroup"><div className="order-group-context"><span className="customer-initial" aria-hidden="true">{order.customer_name.slice(0, 1)}</span><strong>{order.customer_name}</strong><span className="order-reference">{order.order_number}</span>{status === "deleted" && <span className="order-group-state is-deleted">{t("已删除")}</span>}<time dateTime={order.business_date}>{t("订单日期")} · {order.business_date}</time></div></th></tr>
          {lines.map(line => <tr key={line.id}><td><div className="order-item"><span className="order-item-mark" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"><path d="m4 7 8-4 8 4v10l-8 4-8-4ZM4 7l8 4 8-4M12 11v10" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg></span><div><ItemIdentity line={line} /><LineDue line={line} today={asOf} deleted={status === "deleted"} />{line.quantity_policy.warning_codes.length > 0 && <small className="warning-text">{t("单位精度未设定")}</small>}</div></div></td><td className="numeric">{line.quantity}</td><td className={`numeric ${isZeroQuantity(line.delivered_quantity) ? "muted" : "delivered"}`}>{line.delivered_quantity}<Progress line={line} /></td><td className="numeric remaining"><span>{line.remaining_quantity}</span>{!isZeroQuantity(line.short_closed_quantity) && <small className="closed-count">{t("已结清")} {line.short_closed_quantity}</small>}</td><td className="quantity-unit" title={line.canonical_unit ?? line.source_unit ?? undefined}>{displayUnit(line.canonical_unit ?? line.source_unit)}</td><td><button className="text-button" onClick={() => onOpen(line.order_id)} aria-label={t("查看 {0} 第{1}行", [line.order_number, line.line_number])}>{t("查看订单 →")}</button></td></tr>)}</tbody>)}
      </table></div>
      <div className="mobile-lines">{groups.map(({ order, lines }) => <section className="mobile-order-group" key={`${order.order_id}:${lines[0]!.id}`}><div className="mobile-order-heading"><strong>{order.customer_name}</strong><span>{order.order_number} · {order.business_date}</span>{status === "deleted" && <span className="danger-text">{t("已删除")}</span>}</div>{lines.map(line => <article key={line.id}><ItemIdentity line={line} /><LineDue line={line} today={asOf} deleted={status === "deleted"} /><div className="mobile-order-quantities"><span>{t("订购")}<strong>{line.quantity}</strong></span><span>{t("已交")}<strong className={isZeroQuantity(line.delivered_quantity) ? "muted" : "delivered"}>{line.delivered_quantity}</strong></span><span>{t("还需交付")}<strong className="remaining">{line.remaining_quantity} {displayUnit(line.canonical_unit ?? line.source_unit)}</strong>{!isZeroQuantity(line.short_closed_quantity) && <small className="closed-count">{t("已结清")} {line.short_closed_quantity}</small>}</span></div><Progress line={line} />{line.quantity_policy.warning_codes.length > 0 && <p className="warning-text">{t("单位精度未设定")}</p>}<button className="text-button" onClick={() => onOpen(line.order_id)} aria-label={t("查看 {0} 第{1}行", [line.order_number, line.line_number])}>{t("查看订单 →")}</button></article>)}</section>)}</div>
      <div className="list-footer"><span>{t("已显示{0} 条明细", [(items.length) ?? ""])}</span>{cursor && <button className="secondary" disabled={busy} onClick={() => void load(cursor)}>{busy ? t("读取中…") : t("加载更多")}</button>}</div>
    </>}
    </section>
  </section>;
}
