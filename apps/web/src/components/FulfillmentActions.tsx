import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, message, type Delivery, type OrderDetail, type Schemas } from "../api";
import { msg, t, type UiMessage } from "../i18n";
import { displayUnit, isZeroQuantity, quantityExceeds } from "../units";
import "./fulfillment.css";

type Action = Schemas["FulfillmentAdjustment"];
type Source = { order: OrderDetail; delivery?: never } | { delivery: Delivery; order?: never };
type Form = "short_close" | "return" | "replace" | "reverse";
type Props = Source & {
  canWrite: boolean; locked: boolean; onGuard: (flag: boolean) => void;
  onChanged: () => void; onOpenDelivery?: (id: string) => void;
};

function today() {
  const now = new Date();
  return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0")].join("-");
}

export function FulfillmentActions({ order, delivery, canWrite, locked, onGuard, onChanged, onOpenDelivery }: Props) {
  const [history, setHistory] = useState<Action[]>([]);
  const [selected, setSelected] = useState<Action | null>(null);
  const [mode, setMode] = useState<Form | null>(null);
  const [lineId, setLineId] = useState("");
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState("");
  const [day, setDay] = useState(today);
  const [restock, setRestock] = useState(false);
  const [purpose, setPurpose] = useState<"return" | "exchange" | "">("");
  const [syncStock, setSyncStock] = useState(true);
  const [shortage, setShortage] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState<UiMessage>("");
  const [loaded, setLoaded] = useState(false);
  const [retry, setRetry] = useState(0);
  const pending = useRef<(() => Promise<Action | Delivery>) | null>(null);
  const orderId = order?.id;
  const deliveryId = delivery?.id;
  const source = order ?? delivery;
  const rows = order ? order.lines.map(line => ({
    id: line.id, label: t("第 {0} 行 · {1}", [line.line_number, line.description]),
    amount: line.remaining_quantity, unit: displayUnit(line.source_unit), tracked: false,
  })) : delivery.lines.map(row => ({
    id: row.order_line_id, label: t("{0} · 第 {1} 行 · {2}", [row.order_number ?? delivery.order_number, row.line_number, row.description]),
    amount: row.quantity, unit: displayUnit(row.source_unit), tracked: row.inventory?.state === "tracked",
  }));
  const options = rows.filter(row => !isZeroQuantity(row.amount));
  const chosen = options.find(row => row.id === lineId);
  const disabled = busy || locked || uncertain;
  const canAct = canWrite && source.status === "active";

  useEffect(() => {
    let active = true;
    setLoaded(false); setError("");
    const request = orderId ? api.shortClosures(orderId) : api.customerReturns(deliveryId!);
    request.then(items => { if (active) { setHistory(items); setLoaded(true); } })
      .catch(failure => { if (active) setError(message(failure)); });
    return () => { active = false; };
  }, [orderId, deliveryId, retry]);
  useEffect(() => {
    onGuard(!!mode);
    if (!mode) return;
    const leave = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", leave);
    return () => { window.removeEventListener("beforeunload", leave); onGuard(false); };
  }, [mode, onGuard]);

  function start(kind: Form, item: Action | null = null) {
    setMode(kind); setSelected(item); setLineId(options[0]?.id ?? "");
    setReason(""); setDay(today()); setQuantity(""); setRestock(false); setPurpose(""); setSyncStock(true);
    setError(""); setShortage(false); setConfirmed(false); setUncertain(false); pending.current = null;
  }

  function prepare(id: string) {
    const base = { business_date: day, reason: reason.trim() };
    const item = { order_line_id: lineId, quantity: quantity.trim() };
    if (mode === "reverse") return () => api.reverseFulfillment(selected!.id, base, id);
    if (order) return () => api.shortClose(order.id, { ...base, ...item, expected_version: order.version }, id);
    if (mode === "return") {
      if (!purpose) return null;
      return () => api.customerReturn(delivery.id, { ...base, ...item, restock, purpose }, id);
    }
    return () => api.replaceDelivery(delivery.id, { ...item, reason: base.reason, delivery_date: day, expected_version: delivery.version,
      inventory_mode: syncStock ? "sync" : "skip", confirm_inventory_shortage: syncStock && confirmed }, id);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || locked) return;
    if (!uncertain) {
      if (mode !== "reverse" && (!chosen || quantityExceeds(quantity.trim(), chosen.amount))) {
        setError(msg("请核对所选明细及数量。")); return;
      }
      pending.current = prepare(crypto.randomUUID());
    }
    if (!pending.current) return;
    setBusy(true); setError("");
    try {
      const result = await pending.current();
      pending.current = null; setUncertain(false); setMode(null); onGuard(false);
      if ("lines" in result) { onOpenDelivery?.(result.id); return; }
      setHistory(previous => [result, ...previous.filter(item => item.id !== result.id)]);
      onChanged();
    } catch (failure) {
      setError(message(failure));
      setUncertain(previous => previous || !(failure instanceof ApiError) || failure.status >= 500);
      if (failure instanceof ApiError && failure.code === "INVENTORY_SHORTAGE") setShortage(true);
    } finally { setBusy(false); }
  }

  if (!canAct && !history.length && !delivery?.replacements?.length && !error) return null;
  const title = mode === "reverse" ? (order ? t("撤回结清") : t("撤回退货")) :
    mode === "replace" ? t("登记补发") : order ? t("结清未交") : t("登记退货");
  return <section className="fulfillment-actions work-panel">
    {!mode && <div className="row-between">
      <h3>{order ? t("未交结清记录") : t("退货与补发")}</h3>
      {canAct && !!options.length && <div className="actions">
        {order ? <button className="secondary" disabled={disabled || !loaded} type="button" onClick={() => start("short_close")}>{t("结清未交")}</button> : <>
          <button className="secondary" disabled={disabled || !loaded} type="button" onClick={() => start("return")}>{t("登记退货")}</button>
          <button className="secondary" disabled={disabled || !loaded} type="button" onClick={() => start("replace")}>{t("登记补发")}</button>
        </>}
      </div>}
    </div>}
    {mode && <form className="status-form" onSubmit={submit}>
      <h3>{title}</h3>
      {mode === "short_close" && <p>{t("客户已同意这部分不再交付。结清只减少未交，不计入送货，不改变库存和货款。")}</p>}
      {mode === "replace" && <p>{t("补发另开送货单，不重复计算订单已交和应收。")}</p>}
      {mode === "reverse" && selected && <p>{t("撤回 {0} 登记的 {1}。当时的原因为“{2}”。", [selected.business_date, selected.quantity, selected.reason])}
        {selected.restock && t("将同时扣回已入库数量。")}</p>}
      <fieldset disabled={disabled} className="fulfillment-fields">
        {mode !== "reverse" && <>
          <label>{t("选择明细")}<select required value={lineId} onChange={event => {
            setLineId(event.target.value); setQuantity(""); setRestock(false); setConfirmed(false); setShortage(false);
          }}>{options.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</select></label>
          <label>{order ? t("结清数量") : mode === "return" ? t("退货数量") : t("补发数量")}
            <input required inputMode="decimal" maxLength={64} value={quantity} onChange={event => {
              setQuantity(event.target.value); setShortage(false); setConfirmed(false);
            }} />
            {chosen && <small>{order ? t("未交 {0} {1}", [chosen.amount, chosen.unit]) : t("原送 {0} {1}", [chosen.amount, chosen.unit])}</small>}
          </label>
        </>}
        {mode === "return" && <label className="wide">{t("这批货怎么结算？")}
          <select required value={purpose} onChange={event => setPurpose(event.target.value as typeof purpose)}>
            <option value="">{t("选择退货或换货")}</option>
            <option value="return">{t("退货，扣减可对账数量")}</option>
            <option value="exchange">{t("换货，照原数量结算")}</option>
          </select>
          {purpose && <small>{purpose === "exchange"
            ? t("再次发货时在原单登记补发，保留原货款。")
            : t("保留原送货记录。实际退款需在应收中另记。")}</small>}
        </label>}
        <label>{t("业务日期")}<input type="date" required value={day} onChange={event => setDay(event.target.value)} /></label>
        <label className="wide">{t("处理原因")}<textarea required maxLength={500} value={reason} onChange={event => setReason(event.target.value)} /></label>
        {mode === "return" && (chosen?.tracked ? <label className="wide check"><input type="checkbox" checked={restock} onChange={event => setRestock(event.target.checked)} />
          {t("已验合格，退回可用库存。未勾选按待检登记。")}</label> : <p className="wide">{t("原单没有扣减库存，本次只登记待检。")}</p>)}
        {mode === "replace" && <label className="wide check"><input type="checkbox" checked={syncStock} onChange={event => { setSyncStock(event.target.checked); setConfirmed(false); }} />
          {t("同时扣减库存")}</label>}
        {mode === "replace" && syncStock && shortage && <label className="wide check warning">
          <input type="checkbox" required checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
          {t("实物已发出，入库尚未登记；确认按本次数量扣减，账面可为负。")}</label>}
      </fieldset>
      {uncertain && <p role="alert">{t("结果待核对，请重试同一笔。")}</p>}
      <div className="actions"><button disabled={busy || locked || !reason.trim()}>{busy ? t("保存中…") : uncertain ? t("重试本次操作") : t("确认{0}", [title])}</button>
        <button className="secondary" type="button" disabled={disabled} onClick={() => { setMode(null); setError(""); }}>{t("取消")}</button>
      </div>
    </form>}
    {error && <div role="alert" className="error">{t(error)}{!loaded && <button type="button" className="text-button" onClick={() => setRetry(value => value + 1)}>{t("重新读取")}</button>}</div>}
    {!!history.length && <ul className="fulfillment-history">{history.map(item => {
      const row = rows.find(line => line.id === item.order_line_id);
      return <li className="row-between" key={item.id}>
        <div><strong>{item.business_date} · {row?.label ?? item.order_line_id} · {item.quantity} {row?.unit}</strong>
          <span>{item.kind === "short_close" ? t("已结清") : <>
            {item.kind === "exchange" ? t("换货，照原数量结算") : t("退货，扣减可对账数量")} · {item.restock ? t("已回库") : t("待检，未回库")}
          </>} · {item.reason}</span>
          {item.reversal && <span>{t("{0} 已撤回 · {1}", [item.reversal.business_date, item.reversal.reason])}</span>}</div>
        {canAct && !item.reversal && !mode && <button type="button" className="text-button" disabled={disabled} onClick={() => start("reverse", item)}>{order ? t("撤回结清") : t("撤回退货")}</button>}
      </li>;
    })}</ul>}
    {!!delivery?.replacements?.length && <ul className="fulfillment-history">{delivery.replacements.map(item => {
      const row = rows.find(line => line.id === item.order_line_id);
      return <li className="row-between" key={item.id}>
        <div><strong>{item.delivery_date} · {row?.label} · {item.quantity} {row?.unit}</strong>
          <span>{item.status === "active" ? t("补发") : t("补发已作废")} · {item.reason}</span></div>
        <button type="button" className="text-button" disabled={disabled || !!mode} onClick={() => onOpenDelivery?.(item.id)}>{t("查看补发单")}</button>
      </li>;
    })}</ul>}
  </section>;
}
