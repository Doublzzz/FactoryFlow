import { useState } from "react";
import { api, message, type OrderDetail } from "../api";
import { msg, t, type UiMessage } from "../i18n";

export function OtherOrders({ orders, disabled, onChange }: {
  orders: OrderDetail[]; disabled: boolean; onChange: (additional: OrderDetail[]) => void;
}) {
  const [choices, setChoices] = useState(new Map<string, string>());
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<UiMessage>("");
  const first = orders[0]!;
  const options = [...choices].filter(([id]) => !orders.some(order => order.id === id));

  async function load() {
    setLoading(true); setError("");
    try {
      const page = await api.openLines(first.customer_id, cursor ?? undefined);
      const available = new Map(choices);
      for (const row of page.items) if (row.remaining_quantity !== "0") available.set(row.order_id, row.order_number);
      setChoices(available); setCursor(page.next_cursor); setLoaded(true);
    } catch (failure) { setError(message(failure)); }
    finally { setLoading(false); }
  }

  async function add(id: string) {
    if (!id || loading || disabled) return;
    setLoading(true); setError("");
    try {
      const next = await api.detail(id);
      if (next.customer_id !== first.customer_id || next.status !== "active" || !next.lines.some(line => line.remaining_quantity !== "0")) {
        setError(msg("这张订单已没有可合并的明细，请重新选择。")); return;
      }
      onChange([...orders.slice(1), next]);
    } catch (failure) { setError(message(failure)); }
    finally { setLoading(false); }
  }

  return <div className="actions delivery-add-source">
    {!loaded && <button type="button" className="secondary" onClick={() => void load()} disabled={disabled || loading}>{t("合并同客户订单")}</button>}
    {loaded && options.length > 0 && <label>{t("加到这张送货单")}<select value="" disabled={disabled || loading}
        onChange={event => void add(event.target.value)}>
      <option value="">{t("选择同客户的未交订单")}</option>
      {options.map(([id, number]) => <option key={id} value={id}>{number}</option>)}
    </select></label>}
    {!!cursor && <button type="button" className="text-button" disabled={disabled || loading} onClick={() => void load()}>{t("加载更多订单")}</button>}
    {loaded && !cursor && !options.length && <small>{t("没有其他未交订单")}</small>}
    {loading && <span role="status">{t("正在读取订单…")}</span>}
    {error && <p role="alert" className="danger-text">{t(error)}</p>}
  </div>;
}
