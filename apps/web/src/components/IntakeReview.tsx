import { t } from '../i18n';
import { displayUnit } from '../units';
import { groupExact, reviewIntake, type IntakeLine, type PrintedTotals } from '../intakeReview';

export function IntakeReview({ lines, printed, currency }: {
  lines: readonly IntakeLine[]; printed: PrintedTotals; currency: string;
}) {
  const result = reviewIntake(lines, printed);
  const moneyUnit = currency === 'CNY' ? t('元') : currency === 'USD' ? t('美元') : currency;
  const quantityText = result.quantity.current === null ? ''
    : groupExact(result.quantity.current) + (result.unit ? ' ' + displayUnit(result.unit) : '');
  const amountText = result.amount.current === null ? ''
    : groupExact(result.amount.current) + (moneyUnit ? ' ' + moneyUnit : '');
  const bothMatch = result.quantity.status === 'match' && result.amount.status === 'match';

  function comparison(part: typeof result.amount, kind: 'quantity' | 'amount') {
    const label = kind === 'quantity' ? t('数量') : t('金额');
    const current = kind === 'quantity' ? quantityText : amountText;
    if (part.status === 'mixed_units') return t('明细单位混用，数量不相加。');
    if (part.current === null) {
      return t('{0}未齐（{1}/{2} 行可算）', [label, part.knownLines, lines.length]);
    }
    if (part.status === 'match') return t('{0} {1}，和单上一致。', [label, current]);
    if (part.status === 'mismatch') {
      return t('{0} {1}；单上 {2}，相差 {3}。', [
        label, current, groupExact(part.printed!), groupExact(part.difference!),
      ]);
    }
    return t('明细{0} {1}；单上合计未可靠提取。', [label, current]);
  }

  return <section className="intake-totals work-panel" aria-label={t('合计核对')}
    role="status" aria-live="polite" aria-atomic="true">
    {bothMatch ? <p><strong>{t('明细合计 {0} / {1}，和单上一致', [quantityText, amountText])}</strong></p>
      : <>{(['quantity', 'amount'] as const).map(kind =>
        <p key={kind} className={result[kind].status === 'mismatch' ? 'warning-text' : undefined}>
          {comparison(result[kind], kind)}
        </p>)}</>}
    {result.lineCountMatches === false && <p className="warning-text">
      {t('当前 {0} 行；原单明确印出 {1} 行。', [lines.length, result.printedLineCount])}
    </p>}
    {result.amountMismatches.map(row => <p key={row.lineNumber} className="warning-text">
      {t('第 {0} 行：数量×单价≠行金额，请核对。', [row.lineNumber])}
      {row.suggestedQuantity && ' ' + t('单上行金额对应 {0}。', [
        groupExact(row.suggestedQuantity) + (row.unit?.trim() ? ' ' + displayUnit(row.unit.trim()) : ''),
      ])}
    </p>)}
  </section>;
}
