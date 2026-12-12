import { FulfillmentActions } from "./FulfillmentActions";
import { getLocale, t, type UiMessage } from "../i18n";
import { displayUnit } from "../units";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, message, type Customer, type Delivery, type DeliverySummary } from "../api";
import { StatementTrace } from "./StatementTrace";
import { DeliveryLayout } from "./DeliveryLayout";

export function Deliveries({ customers, selected, canWrite, onSelect, onOrder, onGuardChange, onStatement }: {
  onStatement: (customerId: string, id: string) => void;
  customers: Customer[]; selected?: string | undefined; canWrite: boolean; onSelect: (id?: string) => void; onOrder: (id: string) => void; onGuardChange: (value: boolean) => void;
}) {
  const [traceSource, setTraceSource] = useState<{ delivery_id: string; order_line_id: string } | undefined>();
  const [items, setItems] = useState<DeliverySummary[]>([]);
  const [delivery, setDelivery] = useState<Delivery | null>(null);
  const [customer, setCustomer] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<UiMessage>("");
  const [adjusting, setAdjusting] = useState(false);
  const [voiding, setVoiding] = useState(false);
  const [reason, setReason] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [layoutOpen, setLayoutOpen] = useState(false);
  const [layoutGuard, setLayoutGuard] = useState(false);
  const pending = useRef<{ id: string; version: number; reason: string; key: string } | null>(null);
  useEffect(() => { onGuardChange(busy || adjusting || voiding || uncertain || layoutGuard); return () => onGuardChange(false); }, [busy, adjusting, voiding, uncertain, layoutGuard, onGuardChange]);
  async function load(more = false) {
    setBusy(true); setError("");
    try {
      if (selected) setDelivery(await api.delivery(selected));
      else { const page = await api.deliveries(customer || undefined, more ? cursor ?? undefined : undefined); setItems(previous => more ? [...previous, ...page.items] : page.items); setCursor(page.next_cursor); }
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    let active = true;
    setBusy(true); setError(""); setDelivery(null); setItems([]); setCursor(null);
    (selected ? api.delivery(selected).then(data => { if (active) setDelivery(data); }) : api.deliveries(customer || undefined).then(page => { if (active) { setItems(page.items); setCursor(page.next_cursor); } }))
      .catch(failure => { if (active) setError(message(failure)); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [selected, customer]);
  async function submitVoid(event: FormEvent) {
    event.preventDefault(); if (!delivery || busy) return;
    if (!uncertain || !pending.current) pending.current = { id: delivery.id, version: delivery.version, reason, key: crypto.randomUUID() };
    setBusy(true); setError("");
    try {
      const command = pending.current;
      const perform = delivery.replaces_delivery_id ? api.voidReplacement : api.voidDelivery;
      setDelivery(await perform(command.id, command.version, command.reason, command.key));
      pending.current = null; setUncertain(false); setVoiding(false); setReason("");
    } catch (failure) { setError(message(failure)); setUncertain(previous => previous || !(failure instanceof ApiError) || failure.status >= 500); }
    finally { setBusy(false); }
  }
  if (layoutOpen && delivery) return <DeliveryLayout delivery={delivery} canWrite={canWrite} onClose={() => { setLayoutOpen(false); setLayoutGuard(false); }} onGuardChange={setLayoutGuard} />;
  return <section className="work-page deliveries-page">
    {selected && <button className="back-button" disabled={busy || adjusting || voiding || uncertain} onClick={() => onSelect()}>{t("返回送货记录")}</button>}
    <div className="page-heading"><div><h1>{selected ? t("送货详情") : t("送货记录")}</h1><p>{t("每次实际送货与作废记录均保留。")}</p></div></div>
    {error && <div className="error" role="alert">{t(error)}{!uncertain && <button className="text-button" disabled={busy} onClick={() => void load()}>{t("重新读取送货")}</button>}</div>}
    {!selected && <section className="work-panel work-list-panel" aria-label={t("送货筛选与记录")}><div className="list-toolbar"><label className="filter">{t("客户")}<select value={customer} onChange={event => setCustomer(event.target.value)} disabled={busy}><option value="">{t("全部客户")}</option>{customers.map(item => <option key={item.id} value={item.id}>{item.full_name}</option>)}</select></label></div>
      {!busy && !error && !items.length && <p className="empty-state">{t("暂无送货记录。从订单详情选择“登记送货”开始。")}</p>}
      {!!items.length && <div className="table-wrap compact-lines"><table><thead><tr><th>{t("送货日期")}</th><th>{t("客户")}</th><th>{t("来源订单")}</th><th>{t("状态")}</th><th>{t("查看")}</th></tr></thead><tbody>{items.map(item => <tr key={item.id}><td>{item.delivery_date}</td><td data-label={t("客户")}>{item.customer_name}</td><td data-label={t("来源订单")}>{item.order_number}{item.replaces_delivery_id && <small className="warning-text">{t("补发")}</small>}</td><td data-label={t("状态")}>{item.status === "active" ? t("有效") : t("已作废")}</td><td><button className="text-button" disabled={busy} onClick={() => onSelect(item.id)}>{t("查看送货")}</button></td></tr>)}</tbody></table></div>}
      {cursor && <button className="secondary" disabled={busy} onClick={() => void load(true)}>{t("加载更多送货")}</button>}</section>}
    {busy && <p role="status" className="muted">{t("正在处理…")}</p>}
    {delivery && <><section className="detail-section delivery-detail work-panel"><div className="row-between work-panel-heading"><h2>{delivery.customer_name}</h2><span className={`state-label ${delivery.status === "void" ? "deleted" : "active"}`}>{delivery.status === "void" ? t("已作废") : t("有效送货")}</span></div><p>{t("{0} · 来源订单{1}", [(delivery.delivery_date) ?? "", (delivery.order_number) ?? ""])}</p>
      <div className="actions delivery-detail-actions"><a className="print-link" href={`/api/v1/deliveries/${delivery.id}/print?locale=${getLocale()}`} target="_blank" rel="noopener noreferrer">{t("打开打印页")}</a><button type="button" className="secondary" disabled={busy || adjusting || voiding || uncertain} onClick={() => setLayoutOpen(true)}>{t("版面与模板")}</button>{delivery.order_id && <button className="text-button" disabled={busy || adjusting || voiding || uncertain} onClick={() => onOrder(delivery.order_id!)}>{t("查看来源订单")}</button>}{canWrite && delivery.status === "active" && <button className="text-button danger-text" disabled={busy || adjusting || voiding || uncertain} onClick={() => setVoiding(true)}>{delivery.replaces_delivery_id ? t("作废补发") : t("作废送货")}</button>}</div>
      {delivery.replaces_delivery_id && <p className="warning">{t("补发，不重复计款。原因为“{0}”。", [delivery.replacement_reason])}
        <button className="text-button" disabled={busy || adjusting || voiding || uncertain} onClick={() => onSelect(delivery.replaces_delivery_id!)}>{t("查看原送货单")}</button></p>}
      {delivery.status === "void" && <p className="warning" role="status">{delivery.replaces_delivery_id
        ? t("补发已作废，原订单已交量不变。原因是“{0}”。", [delivery.void_reason])
        : t("已作废，数量已回到订单未交。原因：{0}", [(delivery.void_reason) ?? ""])}</p>}
      <h3 className="work-subheading">{t("本次送货明细")}</h3><div className="table-wrap compact-lines"><table><thead><tr><th>{t("品名")}</th><th className="numeric">{t("本次数量")}</th><th>{t("单位")}</th><th>{t("库存处理")}</th></tr></thead><tbody>{delivery.lines.map(line => <tr key={line.order_line_id}><td>{line.description}
        {!delivery.replaces_delivery_id && <button className="text-button" disabled={busy || adjusting || voiding || uncertain} onClick={() => setTraceSource({ delivery_id: delivery.id, order_line_id: line.order_line_id })}>{t("查来源与反馈")}</button>}
        {!delivery.order_id && line.order_id && <div><button className="text-button" disabled={busy || adjusting || voiding || uncertain}
          onClick={() => onOrder(line.order_id!)}>{t("{0} · 第 {1} 行", [line.order_number, line.line_number])}</button></div>}
        {line.quantity_policy.warning_codes.length > 0 && <small className="warning-text">{t("单位待核对")}</small>}</td><td data-label={t("本次数量")} className="numeric">{line.quantity}</td><td data-label={t("单位")}>{displayUnit(line.source_unit)}</td><td data-label={t("库存处理")}>{!line.inventory ? t("历史未计库存") : line.inventory.state === "tracked" ? delivery.status === "void" ? t("原扣减已冲回") : line.inventory.reason === "MISSING_RECEIPT" ? t("已扣减；入库当时未登记") : t("已扣减库存") : line.inventory.state === "skipped" ? t("本次只记送货") : line.inventory.state === "unmanaged" ? t("库存未管理") : t("未关联物料")}</td></tr>)}</tbody></table></div><details className="work-secondary-details"><summary>{t("送货记录标识")}</summary><p className="hash">{delivery.id}</p></details></section>
      {!adjusting && !voiding && traceSource && <StatementTrace key={`${traceSource.delivery_id}/${traceSource.order_line_id}`} initialSource={traceSource} customerId={delivery.customer_id} onOrder={onOrder} onDelivery={onSelect} onOpen={id => onStatement(delivery.customer_id, id)} />}
      {!delivery.replaces_delivery_id && <FulfillmentActions key={delivery.id} delivery={delivery} canWrite={canWrite}
          locked={busy || voiding || uncertain} onGuard={setAdjusting} onChanged={() => void load()} onOpenDelivery={onSelect} />}
      {voiding && <form className="status-form" onSubmit={submitVoid}><h2>{delivery.replaces_delivery_id ? t("作废补发") : t("作废这次送货")}</h2><p>{delivery.replaces_delivery_id ?
          t("撤回本次补发的库存变动，原订单已交量不变。") : t("将按原送货数量恢复订单未交；原先已扣库存的数量同时冲回，送货内容保留。")}</p><label>{t("作废原因")}<textarea autoFocus required maxLength={500} value={reason} disabled={busy || uncertain} onChange={event => setReason(event.target.value)} /></label>{uncertain && <p className="warning" role="status">{t("结果待确认，请重试同一次作废。")}</p>}<div className="actions"><button disabled={busy || !reason.trim()}>{busy ? t("处理中…") : uncertain ? t("重试本次作废") : t("确认作废送货")}</button><button type="button" className="secondary" disabled={busy || uncertain} onClick={() => setVoiding(false)}>{t("取消")}</button></div></form>}</>}
  </section>;
}
