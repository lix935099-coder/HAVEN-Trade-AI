"""Decimal amount and currency formatting rules."""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from .iso_codes import CURRENCY_CODES


MAX_INPUT_MONEY = Decimal("9999999999.99")
DECIMAL_ARITHMETIC_LIMIT = "DECIMAL_ARITHMETIC_LIMIT"


def require_assigned_currency(code: str) -> str:
    if code not in CURRENCY_CODES:
        raise ValueError("must be an assigned ISO 4217 code")
    return code


CurrencyCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True),
    Field(pattern=r"^[A-Za-z]{3}$"),
    AfterValidator(require_assigned_currency),
]


def round_to_cents(amount: Decimal) -> Decimal:
    with localcontext() as context:
        # Bound cent arithmetic independently of the input's exponent.
        context.prec = 28
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def validate_input_money(amount: Decimal) -> Decimal:
    if amount >= Decimal("10000000000"):
        raise ValueError(f"amount must be at most {MAX_INPUT_MONEY}")
    rounded = round_to_cents(amount)
    if rounded > MAX_INPUT_MONEY:
        raise ValueError(f"amount must be at most {MAX_INPUT_MONEY} after rounding")
    return rounded


NonNegativeMoneyAmount = Annotated[
    Decimal, Field(ge=0), AfterValidator(validate_input_money),
]


class Money(BaseModel):
    amount: Annotated[Decimal, AfterValidator(round_to_cents)]
    currency: CurrencyCode


class NonNegativeMoney(Money):
    amount: NonNegativeMoneyAmount

    @model_validator(mode="before")
    @classmethod
    def accept_money(cls, value: object) -> object:
        if isinstance(value, Money):
            return value.model_dump()
        return value
