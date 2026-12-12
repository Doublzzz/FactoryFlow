"""Exact positive money input; no implicit rounding."""

import re
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError


def money(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,2})?", value
    ):
        raise BusinessError("RECEIVABLE_AMOUNT_INVALID")
    amount = Decimal(value)
    if amount <= 0 or amount > Decimal("999999999999999.99"):
        raise BusinessError("RECEIVABLE_AMOUNT_INVALID")
    return amount
