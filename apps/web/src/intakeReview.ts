/** Read-only totals from the current form; printed evidence is supplied separately. */
export type IntakeLine = {
  quantity: string;
  unit: string | null;
  source_unit_price: string | null;
  source_amount: string | null;
  sourceReview?: { quantity: string; reasons: readonly string[] };
};
export type PrintedTotals = {
  printed_total_quantity?: string | null;
  printed_total_amount?: string | null;
  printed_line_count?: number | null;
};
type Status = 'match' | 'mismatch' | 'not_printed' | 'unknown' | 'mixed_units';
type Comparison = {
  current: string | null;
  printed: string | null;
  difference: string | null;
  status: Status;
  knownLines: number;
};

// Quantity: 3 fractional places; prices/amounts: 6. Products and sums stay exact.
function scaled(value: string | null | undefined, places: number): bigint | null {
  const text = value?.trim() ?? '';
  if (!new RegExp(`^[0-9]{1,18}(?:\\.[0-9]{1,${places}})?$`).test(text)) return null;
  const [whole = '0', fraction = ''] = text.split('.');
  return BigInt(whole) * 10n ** BigInt(places) + BigInt(fraction.padEnd(places, '0'));
}
function text(value: bigint, places: number, fixed = false): string {
  const sign = value < 0n ? '-' : '';
  const absolute = value < 0n ? -value : value;
  const scale = 10n ** BigInt(places);
  const fraction = (absolute % scale).toString().padStart(places, '0');
  const suffix = fixed ? fraction : fraction.replace(/0+$/, '');
  return sign + (absolute / scale).toString() + (suffix ? '.' + suffix : '');
}
function productCents(line: IntakeLine): bigint | null {
  const q = scaled(line.quantity, 3);
  const p = scaled(line.source_unit_price, 6);
  return q === null || q <= 0n || p === null ? null : (q * p + 5_000_000n) / 10_000_000n;
}
function amountCents(value: string | null): bigint | null {
  const amount = scaled(value, 6);
  return amount === null ? null : (amount + 5_000n) / 10_000n;
}
function hasAmountMismatch(line: IntakeLine, product = productCents(line)): boolean {
  const printed = amountCents(line.source_amount);
  return printed !== null && product !== null && product !== printed;
}
function quantityFromPrintedAmount(line: IntakeLine): string | null {
  const amount = scaled(line.source_amount, 6);
  const price = scaled(line.source_unit_price, 6);
  if (amount === null || price === null || amount <= 0n || price <= 0n || amount % price !== 0n) return null;
  return (amount / price).toString();
}
function unitKey(unit: string | null): string {
  const value = unit?.trim().toUpperCase() ?? '';
  const aliases: Record<string, string> = {
    '件': 'PCS', '个': 'PCS', PC: 'PCS', EA: 'PCS', 'PCS.': 'PCS',
    '千克': 'KG', '公斤': 'KG', KGS: 'KG', '克': 'G', '磅': 'LB', LBS: 'LB', '盎司': 'OZ',
    '米': 'M', '毫米': 'MM', '厘米': 'CM', '千米': 'KM', '公里': 'KM', '套': 'SET',
  };
  return aliases[value] ?? value;
}
function compare(
  current: bigint | null,
  printedText: string | null | undefined,
  places: number,
  knownLines: number,
): Comparison {
  const printed = scaled(printedText, 6);
  const currentScaled = current === null ? null : current * 10n ** BigInt(6 - places);
  const difference = currentScaled === null || printed === null ? null : currentScaled - printed;
  return {
    current: current === null ? null : text(current, places, places === 2),
    printed: printedText?.trim() || null,
    knownLines,
    difference: difference === null ? null
      : places === 2 && difference % 10_000n === 0n
        ? text(difference / 10_000n, 2, true) : text(difference, 6),
    status: !printedText?.trim() ? 'not_printed'
      : current === null || printed === null ? 'unknown'
        : currentScaled === printed ? 'match' : 'mismatch',
  };
}

export function reviewIntake(lines: readonly IntakeLine[], printed: PrintedTotals) {
  const quantities = lines.map(line => {
    const value = scaled(line.quantity, 3);
    return value !== null && value > 0n ? value : null;
  });
  const amounts = lines.map(productCents);
  const sum = (values: readonly (bigint | null)[]) => {
    if (!values.length || values.some(value => value === null)) return null;
    return values.reduce<bigint>((total, value) => total + value!, 0n);
  };
  const quantity = compare(
    sum(quantities), printed.printed_total_quantity, 3,
    quantities.filter(value => value !== null).length,
  );
  const units = lines.map(line => unitKey(line.unit));
  const distinctUnits = new Set(units.filter(Boolean));
  if (distinctUnits.size > 1) {
    quantity.status = 'mixed_units';
    quantity.current = null;
    quantity.difference = null;
  }
  const amount = compare(
    sum(amounts), printed.printed_total_amount, 2,
    amounts.filter(value => value !== null).length,
  );
  const printedLineCount = Number.isSafeInteger(printed.printed_line_count)
    && printed.printed_line_count! > 0 ? printed.printed_line_count! : null;
  const unit = units.every(Boolean) && distinctUnits.size === 1
    ? units[0]! : null;
  const amountMismatches = lines.flatMap((line, index) => {
    if (!hasAmountMismatch(line, amounts[index])) return [];
    return [{lineNumber: index + 1, suggestedQuantity: quantityFromPrintedAmount(line), unit: line.unit}];
  });
  return {
    quantity, amount, unit, printedLineCount, amountMismatches,
    lineCountMatches: printedLineCount === null ? null : printedLineCount === lines.length,
  };
}

// Display a possible O/0 mix-up only where OCR joined a letter prefix to digits.
// An order number is a business identifier. Never "correct" it by substitution.
export function ambiguousOrderPrefix(reading: string | null | undefined, current: string): string | null {
  if (!reading || current !== reading) return null;
  return /^([A-Za-z]+[O0])(?=\d{4})/i.exec(reading)?.[1] ?? null;
}

export function reviewLine(line: IntakeLine): string[] {
  const reasons: string[] = [];
  const quantity = scaled(line.quantity, 3);
  const amendmentUnchanged = line.sourceReview?.reasons.includes('QUANTITY_AMENDED')
    && line.quantity === line.sourceReview.quantity;
  if (amendmentUnchanged) reasons.push('QUANTITY_AMENDED');
  else if (quantity === null || quantity <= 0n) reasons.push('QUANTITY_UNREADABLE');
  if (line.source_unit_price?.trim() && scaled(line.source_unit_price, 6) === null) {
    reasons.push('PRICE_UNREADABLE');
  }
  if (line.source_amount?.trim() && amountCents(line.source_amount) === null) {
    reasons.push('AMOUNT_UNREADABLE');
  }
  if (hasAmountMismatch(line)) {
    reasons.push('ROW_AMOUNT_MISMATCH');
  }
  return reasons;
}

/** Group the integer portion of an exact decimal string without converting to Number. */
export function groupExact(value: string): string {
  const [whole = '', fraction] = value.split('.');
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
    + (fraction === undefined ? '' : '.' + fraction);
}
