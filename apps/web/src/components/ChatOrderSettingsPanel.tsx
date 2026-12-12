import { useCallback, useEffect, useState } from "react";
import { api, message, type ChatOrderCredentials, type ChatOrderSettings } from "../api";
import { msg, t, type UiMessage } from "../i18n";

export function ChatOrderSettingsPanel({ onGuardChange, disabled }: {
  onGuardChange: (value: boolean) => void; disabled: boolean;
}) {
  const [settings, setSettings] = useState<ChatOrderSettings | null>(null);
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [settingsError, setSettingsError] = useState<UiMessage>("");
  const [changing, setChanging] = useState(false);
  const [credentials, setCredentials] = useState<ChatOrderCredentials | null>(null);
  const [notice, setNotice] = useState<UiMessage>("");

  const loadSettings = useCallback(async () => {
    setSettingsLoading(true); setSettingsError("");
    try { setSettings(await api.chatOrderSettings()); }
    catch (failure) { setSettings(null); setSettingsError(message(failure)); }
    finally { setSettingsLoading(false); }
  }, []);
  useEffect(() => { void loadSettings(); }, [loadSettings]);
  useEffect(() => {
    onGuardChange(changing);
    return () => onGuardChange(false);
  }, [changing, onGuardChange]);

  async function change(action: "enable" | "rotate" | "disable") {
    if (disabled || changing || !settings) return;
    if (action === "rotate" && !window.confirm(t("更换后旧密钥立即失效，需要重新配置两处连接。继续吗？"))) return;
    setChanging(true); setSettingsError(""); setNotice(""); setCredentials(null);
    try {
      const result = action === "disable" ? await api.disableChatOrders() : await api.enableChatOrders(action === "rotate");
      setSettings({ enabled: result.enabled, actor_id: result.actor_id ?? null });
      if ("credential" in result || "approval_credential" in result) setCredentials(result as ChatOrderCredentials);
      setNotice(msg(action === "disable" ? "手机对话确认已关闭。" : "连接设置已更新。"));
    } catch (failure) {
      setSettings(null); setSettingsError(message(failure));
      setNotice(msg("保存结果尚未确定，请读取连接状态；若密钥未收到，请明确更换连接密钥。"));
    } finally { setChanging(false); }
  }

  return <section>
    <details className="evidence-panel" onToggle={event => { if (!event.currentTarget.open) setCredentials(null); }}>
      <summary>{t("手机对话连接设置")}</summary>
      <p>{t("仅支持订单确认。开启后仍需客户端可信地传递人的回复；普通聊天回复不能代替验真。")}</p>
      <p role="status">{settingsLoading ? t("正在读取…") : !settings ? t("尚未读取连接状态") : settings.enabled ? t("状态：已开启") : t("状态：已关闭")}</p>
      {settingsError && <p role="alert" className="error">{t(settingsError)}</p>}
      {notice && <p role="status" className="success">{t(notice)}</p>}
      <div className="list-toolbar">
        <button type="button" className="secondary" disabled={disabled || changing || settingsLoading} onClick={() => void loadSettings()}>{t("读取连接状态")}</button>
        {settings && !settings.enabled && <button type="button" disabled={disabled || changing || settingsLoading} onClick={() => void change("enable")}>{t("允许手机对话确认订单")}</button>}
        {settings?.enabled && <><button type="button" className="secondary" disabled={disabled || changing || settingsLoading} onClick={() => void change("disable")}>{t("关闭手机对话确认")}</button><button type="button" className="secondary" disabled={disabled || changing || settingsLoading} onClick={() => void change("rotate")}>{t("更换连接密钥")}</button></>}
      </div>
      {changing && <p role="status">{t("正在保存…")}</p>}
      {(credentials?.credential || credentials?.approval_credential) && <div>
        <p>{t("密钥仅本次显示。分别存入私有本地配置，关闭本区或离开页面后不再显示。")}</p>
        {credentials.credential && <label>{t("订单连接密钥（供订单 Agent 使用）")}<input type="text" readOnly autoComplete="off" spellCheck={false} value={credentials.credential} /></label>}
        {credentials.approval_credential && <label>{t("独立验真密钥（仅供可信回复桥接程序）")}<input type="text" readOnly autoComplete="off" spellCheck={false} value={credentials.approval_credential} /></label>}
        <p className="warning">{t("独立验真密钥不能发给订单 Agent、粘贴到聊天或写进模型可读配置；否则无法区分人的确认与 Agent 自行确认。")}</p>
        <button type="button" className="secondary" onClick={() => setCredentials(null)}>{t("已保存，隐藏密钥")}</button>
      </div>}
    </details>
  </section>;
}
