import { msg, t, type UiMessage } from "../i18n";
import { ItemIdentity } from "./ItemIdentity";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, message, type DeliveryInput, type InventoryAccount, type OrderDetail } from "../api";
import { displayUnit, quantityExceeds } from "../units";
import { OtherOrders } from "./OtherOrders";

function localDay() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

export function DeliveryEntry({ order: initial, onSaved, onCancel, onGuardChange }: {
  order: OrderDetail; onSaved: (id: string) => void; onCancel: () => void; onGuardChange: (value: boolean) => void;
}) {
  const [order, setOrder] = useState(initial);
  const [day, setDay] = useState(localDay);
  const [added, setAdded] = useState<OrderDetail[]>([]);
  const orders = [order, ...added];
  const allLines = orders.flatMap(source => source.lines);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [error, setError] = useState<UiMessage>("");
  const [lineErrors, setLineErrors] = useState<Record<string, UiMessage>>({});
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [positions, setPositions] = useState<Record<string, InventoryAccount | null>>({});
  const [inventoryLoading, setInventoryLoading] = useState(initial.lines.some(line => !!line.material_id));
  const [inventoryError, setInventoryError] = useState<UiMessage>("");
  const [inventoryRefresh, setInventoryRefresh] = useState(0);
  const [syncInventory, setSyncInventory] = useState(true);
  const [confirmShortage, setConfirmShortage] = useState(false);
  const [serverShortage, setServerShortage] = useState(false);
  const materialIds = [...new Set(allLines.flatMap(line => line.material_id ? [line.material_id] : []))].sort().join(",");
  const pending = useRef<{ body: DeliveryInput; key: string } | null>(null);
  useEffect(() => {
    let live = true;
    setPositions({}); setInventoryError("");
    if (!materialIds) { setInventoryLoading(false); return; }
    setInventoryLoading(true);
    const ids = materialIds.split(",");
    const pages = Array.from({ length: Math.ceil(ids.length / 200) }, (_, index) => ids.slice(index * 200, (index + 1) * 200));
    Promise.all(pages.map(group => api.inventoryPreview(group))).then(results => {
      if (live) setPositions(Object.fromEntries(results.flatMap(result => result.items.map(item => [item.material_id, item.account]))));
    })
      .catch(failure => { if (live) setInventoryError(message(failure)); }).finally(() => { if (live) setInventoryLoading(false); });
    return () => { live = false; };
  }, [materialIds, inventoryRefresh]);
  useEffect(() => { onGuardChange(true); return () => onGuardChange(false); }, [onGuardChange]);
  useEffect(() => {
    const leave = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", leave);
    return () => window.removeEventListener("beforeunload", leave);
  }, []);

  function scaled(value: string): bigint | null {
    if (!/^-?\d+(?:\.\d{1,3})?$/.test(value)) return null;
    const negative = value.startsWith("-");
    const [whole = "0", fraction = ""] = (negative ? value.slice(1) : value).split(".");
    const amount = BigInt(whole) * 1000n + BigInt(fraction.padEnd(3, "0"));
    return negative ? -amount : amount;
  }
  const selectedManaged = allLines.filter(line => quantities[line.id]?.trim() && line.material_id && positions[line.material_id]);
  const totals = new Map<string, bigint>();
  for (const line of selectedManaged) { const amount = scaled(quantities[line.id]?.trim() ?? ""); if (amount !== null && amount > 0n) totals.set(line.material_id!, (totals.get(line.material_id!) ?? 0n) + amount); }
  const shortage = serverShortage || [...totals].some(([id, total]) => { const balance = scaled(positions[id]!.balance); return balance !== null && total > balance; });
  const unitMismatch = selectedManaged.some(line => !line.canonical_unit || line.canonical_unit !== positions[line.material_id!]!.canonical_unit);
  function inventoryLabel(line: OrderDetail["lines"][number]) {
    if (!line.material_id) return t("未关联物料");
    if (inventoryLoading || inventoryError) return t("库存状态待读取");
    const account = positions[line.material_id];
    return account ? t("账面 {0} {1}{2}", [account.balance, account.canonical_unit, account.has_skipped ? t(" · 待核对") : ""]) : t("库存未管理");
  }

  function quantityProblems(current: OrderDetail[]) {
    const problems: Record<string, UiMessage> = {};
    for (const line of current.flatMap(source => source.lines)) {
      const quantity = quantities[line.id]?.trim() ?? "";
      if (quantityExceeds(quantity, line.remaining_quantity)) problems[line.id] = msg("当前显示还能送 {0} {1}，本次填了 {2}，请核对。", [line.remaining_quantity, line.source_unit, quantity]);
    }
    return problems;
  }
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    if (!uncertain) {
      const problems = quantityProblems(orders);
      setLineErrors(problems);
      if (Object.keys(problems).length) { setError(msg("本次送货数量超过剩余数量，请修改标红的位置。")); return; }
    }
    if (!uncertain || !pending.current) {
      const sources = orders.map(source => ({
        order_id: source.id, revision_id: source.revision_id, expected_version: source.version,
        lines: source.lines.filter(line => quantities[line.id]?.trim()).map(line => ({
          order_line_id: line.id, quantity: quantities[line.id]!.trim(),
        })),
      })).filter(source => source.lines.length);
      const [first, ...additional_orders] = sources;
      if (!first) { setError(msg("请填写至少一条本次送货数量；不送的明细留空。")); return; }
      if (sources.reduce((count, source) => count + source.lines.length, 0) > 200) {
        setError(msg("一张送货单最多选 200 行，请分开登记。")); return;
      }
      pending.current = { key: crypto.randomUUID(), body: {
        ...first, customer_id: order.customer_id, delivery_date: day,
        ...(additional_orders.length ? { additional_orders } : {}),
        inventory_mode: syncInventory ? "sync" : "skip", confirm_inventory_shortage: syncInventory && confirmShortage,
      } };
    }
    setBusy(true); setError("");
    const command = pending.current;
    if (!command) { setBusy(false); return; }
    try { const result = await api.createDelivery(command.body, command.key); pending.current = null; setUncertain(false); onSaved(result.id); }
    catch (failure) { setError(message(failure)); setUncertain(previous => previous || !(failure instanceof ApiError) || failure.status >= 500); if (failure instanceof ApiError && failure.code === "INVENTORY_SHORTAGE") setServerShortage(true); }
    finally { setBusy(false); }
  }
  async function refresh() {
    setBusy(true); setError("");
    try {
      const current = await Promise.all(orders.map(source => api.detail(source.id)));
      const updatedIds = new Set(current.flatMap(source => source.lines.map(line => line.id)));
      const changed = Object.keys(quantities).some(id => quantities[id]?.trim() && !updatedIds.has(id));
      setOrder(current[0]!);
      setAdded(current.slice(1));
      setConfirmShortage(false);
      setServerShortage(false);
      if (changed) setError(msg("订单明细已修订，已移除失效行。请核对本次送货。"));
      setInventoryRefresh(value => value + 1);
      const problems = quantityProblems(current);
      setLineErrors(problems);
      if (Object.keys(problems).length) setError(msg("已更新订单，请核对标红数量。"));
      pending.current = null;
    }
    catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }
  return <section className="work-page delivery-entry-page">
    <button className="back-button" onClick={onCancel} disabled={busy || uncertain}>{t("返回订单详情")}</button>
    <div className="page-heading"><div><h1>{t("登记送货")}</h1><p>{order.customer_name} · {order.order_number}</p></div></div>
    <form onSubmit={submit} className="work-panel delivery-entry-form">
      <h2>{t("本次送货明细")}</h2>
      <p className="muted">{t("填写这次实际送出的数量。不送的明细留空；保存后立即减少未交数量。")}</p>
      <label className="delivery-date">{t("送货日期")}<input type="date" required value={day} onChange={event => setDay(event.target.value)} disabled={busy || uncertain} /></label>
      <OtherOrders orders={orders} disabled={busy || uncertain} onChange={rows => {
        setAdded(rows); setConfirmShortage(false); setServerShortage(false); setError("");
        const allowed = new Set([order, ...rows].flatMap(item => item.lines.map(line => line.id)));
        setQuantities(previous => Object.fromEntries(Object.entries(previous).filter(([id]) => allowed.has(id))));
      }} />
      {orders.map(source => <div key={source.id} className="delivery-source">
      {added.length > 0 && <div className="row-between"><h3>{source.order_number}</h3>
        {source.id !== order.id && <button type="button" className="text-button" disabled={busy || uncertain} onClick={() => {
          const removed = new Set(source.lines.map(line => line.id));
          setAdded(previous => previous.filter(row => row.id !== source.id));
          setQuantities(previous => Object.fromEntries(Object.entries(previous).filter(([id]) => !removed.has(id))));
          setConfirmShortage(false); setServerShortage(false);
        }}>{t("移出本次送货")}</button>}</div>}
      <div className="table-wrap compact-lines"><table>
        <thead><tr><th>{t("货物信息")}</th><th>{t("单位")}</th><th className="numeric">{t("还需交付")}</th><th>{t("本次送货")}</th></tr></thead>
        <tbody>{source.lines.map(line => <tr key={line.id}>
          <td>
            <ItemIdentity line={line} />
            <small id={`delivery-line-${line.id}`}>{t("订单第 {0} 行", [line.line_number])} · {line.due_date
              ? <>{t("交期")} <time dateTime={line.due_date}>{line.due_date}</time></> : t("未填交期")}</small>
            <small className="delivery-inventory-line">{inventoryLabel(line)}</small>
            {line.quantity_policy.warning_codes.length > 0 && <small className="warning-text">{t("单位待核对，请核实数量")}</small>}
          </td>
          <td data-label={t("单位")}>{displayUnit(line.source_unit)}</td>
          <td data-label={t("还需交付")} className="numeric">{line.remaining_quantity}</td>
          <td data-label={t("本次送货")}>
            <input aria-label={t("{0} 本次送货", [line.description])} aria-invalid={!!lineErrors[line.id]}
              aria-describedby={[`delivery-line-${line.id}`, lineErrors[line.id] && `delivery-error-${line.id}`].filter(Boolean).join(" ")}
              inputMode="decimal" maxLength={64} placeholder={t("不送则留空")} value={quantities[line.id] ?? ""}
              onChange={event => {
                setQuantities(previous => ({ ...previous, [line.id]: event.target.value }));
                setConfirmShortage(false); setServerShortage(false); setError("");
                setLineErrors(previous => { const next = { ...previous }; delete next[line.id]; return next; });
              }} disabled={busy || uncertain || line.remaining_quantity === "0"} />
            {lineErrors[line.id] && <small className="danger-text" id={`delivery-error-${line.id}`}>{t(lineErrors[line.id]!)}</small>}
          </td>
        </tr>)}</tbody>
      </table></div></div>)}
      {inventoryLoading && <p role="status" className="muted">{t("正在读取库存状态…")}</p>}
      {inventoryError && <div className="error" role="alert">{t("库存状态未读到，请重试后核对本次处理。")}{t(inventoryError)}<button type="button" className="text-button" disabled={busy || uncertain} onClick={() => setInventoryRefresh(value => value + 1)}>{t("重试读取库存")}</button></div>}
      {!!selectedManaged.length && <fieldset className="delivery-inventory-choice" disabled={busy || uncertain}><legend>{t("本次库存处理")}</legend>
        <label><input type="checkbox" checked={syncInventory} onChange={event => { setSyncInventory(event.target.checked); setConfirmShortage(false); }} />{t("同时扣减库存")}</label>
        {!syncInventory && <p className="warning">{t("本次只记送货，不扣库存；相关成品会标为待核对。")}</p>}
        {syncInventory && unitMismatch && <p className="warning">{t("有明细的订单单位与库存单位不一致或未知。请核对，或取消本次同步。")}</p>}
        {syncInventory && shortage && <label className="warning"><input type="checkbox" checked={confirmShortage} onChange={event => setConfirmShortage(event.target.checked)} />{t("实物已发出，入库尚未登记；确认按本次数量扣减，账面可为负。")}</label>}
      </fieldset>}
      {error && <div className="error" role="alert">{t(error)}{!uncertain && <button type="button" className="text-button" disabled={busy} onClick={() => void refresh()}>{t("重新读取订单（保留已填数量）")}</button>}</div>}
      {uncertain && <p role="status" className="warning">{t("结果待确认。请重试本次送货，系统会核对是否已经保存。")}</p>}
      <div className="actions delivery-actions"><button disabled={busy || orders.some(source => source.status !== "active") || !uncertain && (inventoryLoading || !!inventoryError)}>{busy ? t("保存中…") : uncertain ? t("重试本次送货") : t("确认实际送货")}</button><button type="button" className="secondary" onClick={onCancel} disabled={busy || uncertain}>{t("取消")}</button></div>
    </form>
  </section>;
}
