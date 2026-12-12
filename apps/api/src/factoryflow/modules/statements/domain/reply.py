"""Conservative, read-only proposals from an explicit acceptance and named shortfalls."""

import re
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.statements.domain.draft import calculate, canonical, source_key

# Match the whole acceptance. An unparsed clause, question or unrelated instruction
# must never be discarded just because the note also contains "approved".
_ACCEPT = re.compile(
    r"(?:(?:照|按)?(?:本期|本月|对账单|账单)?(?:全部|全数|整单|都)(?:确认)?(?:认可|同意|结算|无异议|无误)"
    r"|(?:本期|本月)?(?:认可|无异议|无误|照单结算)|(?:all )?(?:items )?(?:approved|accepted))",
    re.I,
)
_REST = re.compile(r"^(?:其余|其他|剩下的|all other |remaining )\s*(?:明细|各项|各行|部分)?", re.I)
_ADDRESS = re.compile(
    r"(?:(?:(?P<doc>[^，,。；;\s]+)\s*的\s*)?(?P<order>[^，,。；;\s]+?)\s+)?"
    r"第\s*(?P<line>[1-9][0-9]*)\s*行\s*[，,:：]\s*"
)
# A shortfall is an amount to hold, never the amount the customer says they received.
_HOLD = re.compile(
    r"(?:少(?:点|收|到|发)?了?|短少|缺少?|暂扣|暂留|暂缓|有|hold\s+)?\s*"
    r"(?P<qty>[0-9]+(?:\.[0-9]{1,3})?)\s*(?P<unit>[A-Za-z]+|公斤|千克|毫米|厘米|千米|公里|盎司|[件个套台箱卷克磅米])"
    r"(?P<tail>.*)",
    re.I,
)
_FOLLOWUP = re.compile(
    r"(?:未收到|没收到|没到|未到|待核(?:对)?|待复点|暂不结(?:算)?|先不结(?:算)?|"
    r"等(?:待)?(?:补证|核对|确认|复点|复核|补签|签收)(?:后再结(?:算)?)?|"
    r"待(?:仓库)?(?:二次)?(?:签收|确认|补证|复核|核对)|for recount)",
    re.I,
)


def unclear():
    raise BusinessError("STATEMENT_REPLY_UNCLEAR", 409)


def split_reply(note, statement):
    # A full stop surrounded by digits belongs to a decimal quantity.
    clauses = [
        c.strip()
        for c in re.split(
            r"[。；;\n]|(?<![0-9])\.|\.(?![0-9])|[，,](?=\s*(?:其余|其他|剩下的))", note
        )
        if c.strip()
    ]
    if not clauses:
        unclear()
    last = clauses.pop()
    acceptance = re.sub(r"^(?:当月|本期|本月)?明细(?:都|已)?核对(?:了|完毕)[，,]\s*", "", last)
    rest = _REST.match(acceptance)
    if not _ACCEPT.fullmatch(acceptance[rest.end() :] if rest else acceptance):
        unclear()
    receipt = clauses and re.fullmatch(
        r"(?:已)?收到(?:(?P<month>[0-9]{1,2})月|本期|本月)?对?账单", clauses[0]
    )
    if receipt:
        if receipt["month"]:
            start, end = statement["period_start"], statement["period_end"]
            if start[:7] != end[:7] or int(receipt["month"]) != int(start[5:7]):
                unclear()
        clauses.pop(0)
    if bool(clauses) != bool(rest):
        unclear()
    return last, clauses


def shortfall(clause, lines):
    address = _ADDRESS.match(clause)
    if address:
        ordinal = int(address["line"])
        if address["order"]:
            lines = [
                row
                for row in lines
                if row["source"]["order_number"] == address["order"]
                and row["source"]["line_number"] == ordinal
                and (not address["doc"] or row.get("external_document_number") == address["doc"])
            ]
        else:
            # Exports number rows in print order. Even one order may have shipped
            # out of sequence. Keep the alternatives for an explicit source choice.
            if len({row["source"]["order_number"] for row in lines}) > 1:
                unclear()
            if (len(lines) == 1 or ordinal > len(lines)) and not any(
                row["source"]["line_number"] == ordinal for row in lines
            ):
                unclear()
        clause = clause[address.end() :]
    parts = [p.strip() for p in re.split("[，,]", clause)]
    # A non-numeric reason may precede the quantity. Reject any unparsed
    # free text that could qualify the acceptance, quantity or the chosen line.
    if len(parts) > 1 and re.fullmatch(
        r"(?:(?:红|黄|绿|蓝|白|黑|尾|外|整|纸)?箱(?:子|标|标签)?|包装|标签|货物|"
        r"(?:送货单|随货单|签收单|回单)(?:原件|复印件)?)"
        r"(?:破损|损坏|拆封|签字不全|破包|缺签|丢失|未签收)",
        parts[0],
    ):
        parts.pop(0)
    match = _HOLD.fullmatch(parts[0])
    if not match:
        unclear()
    tails = [match["tail"].strip(), *parts[1:]]
    lead = parts[0][: match.start("qty")].strip()
    if (not tails[0] and lead in {"", "有"}) or any(not _FOLLOWUP.fullmatch(t) for t in tails if t):
        unclear()
    try:
        held = confirm_quantity(match["qty"], match["unit"])
    except QuantityError:
        unclear()
    if not held.value or not held.policy.canonical_unit or not lines:
        unclear()
    return held, lines


def propose(statement, note, delivery_id=None, order_line_id=None):
    """Never use quantities or prices supplied by a caller to compute acceptance."""
    lines = [r for r in statement["lines"] if r["status"] == "included"]
    acceptance, clauses = split_reply(note, statement)
    choice = (str(delivery_id), str(order_line_id)) if delivery_id or order_line_id else None
    holds = {}
    for clause in clauses:
        held, candidates = shortfall(clause, lines)
        if len(candidates) > 1 and len(clauses) == 1:
            if choice is None:
                options = [
                    {
                        "delivery_id": row["delivery_id"],
                        "order_line_id": row["order_line_id"],
                        "external_document_number": row.get("external_document_number", ""),
                        "quantity": row["quantity"],
                        **{
                            k: row["source"].get(k)
                            for k in (
                                "order_number",
                                "line_number",
                                "delivery_date",
                                "item_code",
                                "item_name",
                                "description",
                                "specification",
                            )
                        },
                    }
                    for row in candidates
                    if held.policy.canonical_unit == row["source"]["canonical_unit"]
                    and held.value <= Decimal(row["quantity"])
                ]
                if not options:
                    unclear()
                return {
                    "status": "choose_source",
                    "choices": options,
                    "held_quantity": held.canonical,
                    "held_unit": held.policy.canonical_unit,
                    "lines": [],
                    "calculation": None,
                }
            candidates = [r for r in candidates if source_key(r) == choice]
            choice = None
        if len(candidates) != 1:
            unclear()
        line = candidates[0]
        key = source_key(line)
        if (
            key in holds
            or held.policy.canonical_unit != line["source"]["canonical_unit"]
            or held.value > Decimal(line["quantity"])
        ):
            unclear()
        holds[key] = (held.value, clause)
    if choice is not None:
        unclear()
    rows = []
    for line in lines:
        amount, quote = holds.get(source_key(line), (Decimal(0), acceptance))
        rows.append(
            {
                **{
                    k: line[k]
                    for k in ("delivery_id", "order_line_id", "source", "quantity", "unit_price")
                },
                "external_document_number": line.get("external_document_number", ""),
                "approved_quantity": canonical(Decimal(line["quantity"]) - amount),
                "review_quantity": canonical(amount),
                "quote": quote,
            }
        )
    if not any(r["approved_quantity"] != "0" for r in rows):
        unclear()
    calculation = calculate(
        [
            {
                "quantity": r["approved_quantity"],
                "unit_price": r["unit_price"],
                "status": "included",
            }
            for r in rows
        ],
        statement["tax_mode"],
        statement["tax_rate"],
        statement["adjustments"],
    )
    for row, amount in zip(rows, calculation["line_amounts"], strict=True):
        row["approved_amount"] = amount
    return {
        "status": "ready",
        "lines": rows,
        "calculation": calculation,
        "held_quantity": None,
        "held_unit": None,
    }
