import { useEffect, useRef, useState } from "react";
import { api, message, type Schemas, type Statement } from "../api";
import { msg, t, type UiMessage } from "../i18n";
import "./statement-ai-check.css";

type Context = Schemas["StatementCheckContext"];
type Result = Schemas["StatementCheckResult"];
type Finding = Schemas["StatementCheckFinding"];
const kinds: Record<Finding["kind"], string> = {
  quantity_difference: "本批数量有差异", next_period: "客户提到下期结算",
  unit_mismatch: "单位不一致", needs_confirmation: "需要进一步确认", no_issue: "本条未见疑点",
};

export function StatementAICheck({ statement, feedbacks, disabled, invalidate, hasManualDraft, onReview }: {
  statement: Statement; feedbacks: Schemas["StatementEvidence"][]; disabled: boolean;
  invalidate: boolean; hasManualDraft: boolean; onReview: (source: string, reason: string) => boolean;
}) {
  const [selected, setSelected] = useState("");
  const feedbackId = feedbacks.some(row => row.id === selected) ? selected : feedbacks[0]?.id ?? "";
  const [context, setContext] = useState<Context | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<UiMessage>("");
  const [reading, setReading] = useState(false), [checking, setChecking] = useState(false);
  const sequence = useRef(0), inFlight = useRef(false);
  const current = useRef({ disabled, hasManualDraft, onReview });
  current.current = { disabled, hasManualDraft, onReview };
  useEffect(() => {
    const request = ++sequence.current;
    setResult(null); setContext(null); setError(""); setChecking(false); inFlight.current = false;
    if (!feedbackId || invalidate) { setReading(false); return; }
    setReading(true);
    void api.statementCheckContext(statement.id, feedbackId).then(value => {
      if (request === sequence.current && value.kind === "context") setContext(value);
    }).catch(failure => { if (request === sequence.current) setError(message(failure)); })
      .finally(() => { if (request === sequence.current) setReading(false); });
    return () => { sequence.current += 1; };
  }, [statement.id, statement.version, feedbackId, invalidate]);

  async function analyze() {
    if (disabled || inFlight.current || !context?.feedback.has_text) return;
    const request = sequence.current;
    inFlight.current = true; setChecking(true); setError(""); setResult(null);
    try {
      const reply = await api.checkStatementReply(statement.id, {
        feedback_id: feedbackId, context_digest: context.context_digest,
      });
      if (request === sequence.current) setResult(reply);
    } catch (failure) { if (request === sequence.current) setError(message(failure)); }
    finally { if (request === sequence.current) { inFlight.current = false; setChecking(false); } }
  }

  const reasonFor = (finding: Finding) => `客户回复 ${feedbackId}：${finding.quote}`;
  async function openReview(finding: Finding) {
    if (!result || result.status !== "ready" || !finding.can_review || !finding.source_ref
      || current.current.disabled || current.current.hasManualDraft || inFlight.current) return;
    const request = sequence.current;
    const reason = reasonFor(finding);
    if (reason.length > 500) return;
    inFlight.current = true; setReading(true); setError("");
    try {
      const fresh = await api.statementCheckContext(statement.id, feedbackId);
      if (request !== sequence.current) return;
      if (fresh.kind !== "context" || fresh.context_digest !== result.context_digest
        || !fresh.lines.some(line => line.source_ref === finding.source_ref && line.can_review)) {
        setResult({ ...result, status: "stale" }); return;
      }
      if (current.current.disabled || current.current.hasManualDraft
        || !current.current.onReview(finding.source_ref, reason)) {
        setError(msg("请先完成或清空下方表单，手填内容会保留。"));
      }
    } catch (failure) { if (request === sequence.current) setError(message(failure)); }
    finally { if (request === sequence.current) { inFlight.current = false; setReading(false); } }
  }

  return <section className="statement-ai-check" aria-labelledby="statement-ai-heading">
    <header><h3 id="statement-ai-heading">{t("AI 检查客户回复")}</h3><span>DeepSeek</span></header>
    {!feedbacks.length ? <p>{t("先记录客户文字回复，再检查对应的明细。")}</p> : <>
      <label>{t("选择已保存的客户回复")}<select value={feedbackId} onChange={event => setSelected(event.target.value)}>
        {feedbacks.map(row => <option key={row.id} value={row.id}>{row.occurred_on} · v{row.statement_version} · {row.note || t("仅附件")}</option>)}
      </select></label>
      {context && <>
        <blockquote>{context.feedback.note || t("此回复没有文字。")}</blockquote>
        {context.feedback.has_attachment && <p className="warning">{t("本次不读取附件，只检查上方文字。")}</p>}
        {!context.feedback_current && <p className="warning">{t("回复登记版本与当前版本不同，须先核实对应范围。")}</p>}
        <p className="muted">{t("点击检查将把本单明细、相关处理余量和这条回复发送给 DeepSeek。建议须人工核对。")}</p>
        <button type="button" className="secondary" disabled={disabled || checking || reading || !context.feedback.has_text}
          onClick={() => void analyze()}>{checking ? t("正在检查…") : t("检查这条回复")}</button>
        {!context.feedback.has_text && <p>{t("文字不足，请先补充客户原话。")}</p>}
      </>}
      {reading && <p role="status">{t("正在读取检查资料…")}</p>}
      {checking && <p role="status">{t("等待模型回复，可继续查看本单。")}</p>}
      {error && <p className="error" role="alert">{t(error)}</p>}
      {result && context && <div className="statement-ai-results" aria-live="polite">
        {result.status === "stale" && <p className="warning" role="alert">{t("资料已变化，这份结果已过期。请刷新后重新检查。")}</p>}
        {!result.findings.length && <p>{t("在本次文字范围内未发现疑点，仍需人工核对。")}</p>}
        {result.findings.map((finding, index) => {
          const line = context.lines.find(row => row.source_ref === finding.source_ref);
          const unit = line?.source.source_unit ?? line?.source.canonical_unit ?? t("未知单位");
          return <article key={index}>
            <h4>{line ? `${line.source.item_code ?? ""} ${line.source.item_name ?? line.source.description} · ` : ""}{t(kinds[finding.kind])}</h4>
            <blockquote>{finding.quote}</blockquote>
            <p>{finding.reason}</p>{finding.question && <p>{finding.question}</p>}
            {finding.difference !== null && <p className="statement-ai-difference">{t("送货 {0} · 客户本批实收 {1} · 差额 {2}", [
              `${finding.comparison_quantity} ${unit}`, `${finding.reported_quantity} ${finding.reported_unit}`, `${finding.difference} ${unit}`,
            ])}</p>}
            {line && <details><summary>{t("查看对应来源与现有处理")}</summary>
              <p>{line.source.order_number} · {line.source.delivery_date} · {line.external_document_number}</p>
              <p>{t("原送货：{0}；当前草稿：{1}；单价：{2}", [
                `${line.source.quantity} ${unit}`, `${line.draft_quantity} ${unit}`,
                line.unit_price === null ? t("未知") : `${line.unit_price} ${context.statement.currency}/${unit}`,
              ])}</p>
              <p>{t("已有认可 {0} 条，待核对 {1} 条。", [line.approvals.length, line.reviews.length])}</p>
            </details>}
            {finding.kind === "next_period" && <p>{t("如核对属实，在下方“确认客户认可”中选择发送依据、回复和结算期间。")}</p>}
            {finding.can_review && result.status === "ready" && <>
              <button type="button" className="secondary" disabled={disabled || hasManualDraft || reading || reasonFor(finding).length > 500}
                onClick={() => void openReview(finding)}>{t("去核对这条明细")}</button>
              {hasManualDraft && <p className="muted">{t("请先完成或清空下方表单，手填内容会保留。")}</p>}
              {reasonFor(finding).length > 500 && <p>{t("原话较长，请在下方表单自行填写核对原因。")}</p>}
            </>}
          </article>;
        })}
        {result.uncovered_source_refs.length > 0 && <p className="muted">{t("还有 {0} 条来源未被这次结果覆盖。", [result.uncovered_source_refs.length])}</p>}
        <small>{result.response_model} · {t("耗时 {0} 秒", [(result.elapsed_ms / 1000).toFixed(1)])}</small>
      </div>}
    </>}
  </section>;
}
