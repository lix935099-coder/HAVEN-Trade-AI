"""Per-unit contribution profit and price projections for a single currency."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, DecimalException
from fractions import Fraction
from math import ceil, floor, lcm

from ..domain.trade import CalculationStatus, FeeType, Money, ProductCostProfile
from ..domain.trade.models import DIRECT_FULFILLMENT, UNSUPPORTED_FULFILLMENT_MODE
from ..domain.trade.money import DECIMAL_ARITHMETIC_LIMIT, MAX_INPUT_MONEY


MAX_PRICE_SEARCH_CENTS = 10_000


@dataclass(frozen=True)
class TaxItem:
    fee_type: FeeType
    amount: Money | None
    taxable_value: Money | None = None


@dataclass(frozen=True)
class ProfitResult:
    status: CalculationStatus
    tax_items: tuple[TaxItem, ...]
    revenue: Money | None = None
    controllable_costs: dict[str, Money] = field(default_factory=dict)
    total_variable_cost: Money | None = None
    contribution_profit: Money | None = None
    contribution_margin: Decimal | None = None
    break_even_price: Money | None = None
    target_price: Money | None = None
    assumptions: tuple[str, ...] = ()
    reason: str | None = None
    break_even_price_reason: str | None = None
    target_price_reason: str | None = None


def _input_issue(profile: ProductCostProfile, tax_items: Sequence[TaxItem]) -> str | None:
    if profile.fulfillment_mode != DIRECT_FULFILLMENT:
        return UNSUPPORTED_FULFILLMENT_MODE
    if profile.sale_price is None or profile.sale_price <= 0:
        return "sale_price"
    for item in tax_items:
        if item.fee_type != FeeType.FIXED_PARCEL_FEE and item.taxable_value is None:
            return "taxable_value"
        if item.amount is None:
            return "tax_amount"
        if item.fee_type == FeeType.FIXED_PARCEL_FEE and item.amount.amount < 0:
            return "INVALID_FIXED_AMOUNT"
        if any(
            money is not None and money.currency != profile.currency
            for money in (item.amount, item.taxable_value)
        ):
            return "currency"
    return None


def _fixed_costs(profile: ProductCostProfile) -> dict[str, Decimal]:
    return {
        "purchase_cost": profile.purchase_cost,
        "packaging": profile.packaging,
        "first_mile": profile.first_mile,
        "last_mile": profile.last_mile,
    }


def _fee_rates(profile: ProductCostProfile) -> dict[str, Decimal]:
    return {
        "platform_fee": profile.platform_fee_rate,
        "advertising_fee": profile.ad_fee_rate,
        "return_loss": profile.return_loss_rate,
    }


def _percentage_costs(
    sale_price: Decimal, rates: dict[str, Decimal]
) -> dict[str, Decimal]:
    # Exact multiplication before the mandated cent rounding, including long
    # fractional input rates near a half-cent. Use the same rule in the solver.
    return {
        name: Decimal(_fee_cents(Fraction(sale_price) * 100, Fraction(rate))) / 100
        for name, rate in rates.items()
    }


def _fee_cents(price_cents: int | Fraction, rate: Fraction) -> int:
    return floor(price_cents * rate + Fraction(1, 2))


def _tax_total(tax_items: Sequence[TaxItem]) -> Decimal:
    return sum((item.amount.amount for item in tax_items if item.amount is not None), Decimal(0))


def _price(
    fixed_total: Decimal, rates: dict[str, Decimal], target_margin: Decimal, currency: str,
    *, required_contribution: Decimal = Decimal(0),
) -> Money:
    """Find the first feasible positive cent, with exact rational bounds and predicates.

    Rounded fees are not monotone in aggregate, so binary search is not valid.
    Exhaust a proven finite interval (or a full rounding period when slope is zero)
    before declaring impossibility. A search budget is never a proof of no solution.
    """
    if not target_margin.is_finite() or not Decimal(0) <= target_margin <= Decimal(1):
        raise ValueError("invalid_margin")
    fractions = tuple(Fraction(rate) for rate in rates.values())
    margin = Fraction(target_margin)
    slope = 1 - sum(fractions) - margin
    needed = (Fraction(fixed_total) + Fraction(required_contribution)) * 100
    allowance = Fraction(sum(rate > 0 for rate in fractions), 2)
    limit = int(MAX_INPUT_MONEY * 100)
    first = 1
    if slope > 0:
        first = max(1, ceil((needed - allowance) / slope))
        last = max(1, ceil((needed + allowance) / slope))
    elif slope < 0:
        last = floor((allowance - needed) / -slope)
    else:
        if needed > allowance:
            raise ValueError("unattainable_margin")
        # Each rational rate repeats its cent-rounding error after this period.
        last = lcm(*(rate.denominator for rate in fractions))
    if last < first:
        raise ValueError("unattainable_margin")
    if first > limit:
        raise ValueError("price_out_of_range")
    stop = min(last, limit, first + MAX_PRICE_SEARCH_CENTS - 1)
    for cents in range(first, stop + 1):
        fees = sum(_fee_cents(cents, rate) for rate in fractions)
        if cents * (1 - margin) - fees >= needed:
            return Money(amount=Decimal(cents) / 100, currency=currency)
    if stop < min(last, limit):
        raise ValueError("price_search_budget_exceeded")
    if stop < last:
        raise ValueError("price_out_of_range")
    raise ValueError("unattainable_margin")


def calculate_target_price(
    profile: ProductCostProfile, tax_items: Sequence[TaxItem], target_margin: Decimal
) -> Money:
    """Return the projected target price or raise ValueError with the reason."""
    try:
        issue = _input_issue(profile, tax_items)
        if issue is not None:
            raise ValueError(issue)
        fixed_total = sum(_fixed_costs(profile).values(), _tax_total(tax_items))
        return _price(fixed_total, _fee_rates(profile), target_margin, profile.currency)
    except DecimalException as error:
        raise ValueError(DECIMAL_ARITHMETIC_LIMIT) from error


def calculate_break_even_price(profile: ProductCostProfile, tax_items: Sequence[TaxItem]) -> Money:
    """Return the projected break-even price or raise ValueError with the reason."""
    return calculate_target_price(profile, tax_items, Decimal(0))


def calculate_preserved_contribution_price(
    profile: ProductCostProfile, tax_items: Sequence[TaxItem], contribution: Money,
) -> Money:
    """Minimum cent price whose unit contribution is at least the baseline amount."""
    issue = _input_issue(profile, tax_items)
    if issue is not None:
        raise ValueError(issue)
    if contribution.currency != profile.currency:
        raise ValueError("currency")
    try:
        return _price(
            sum(_fixed_costs(profile).values(), _tax_total(tax_items)),
            _fee_rates(profile), Decimal(0), profile.currency,
            required_contribution=contribution.amount,
        )
    except DecimalException as error:
        raise ValueError(DECIMAL_ARITHMETIC_LIMIT) from error


def _price_or_reason(
    fixed_total: Decimal, rates: dict[str, Decimal], margin: Decimal, currency: str
) -> tuple[Money | None, str | None]:
    try:
        return _price(fixed_total, rates, margin, currency), None
    except DecimalException:
        return None, DECIMAL_ARITHMETIC_LIMIT
    except ValueError as error:
        return None, str(error)


def calculate_contribution_profit(
    profile: ProductCostProfile, tax_items: Sequence[TaxItem]
) -> ProfitResult:
    """Calculate current per-unit contribution and projected price points."""
    tax_items = tuple(tax_items)
    try:
        return _calculate_contribution_profit(profile, tax_items)
    except DecimalException:
        return ProfitResult(
            CalculationStatus.NOT_COMPUTABLE, tax_items, reason=DECIMAL_ARITHMETIC_LIMIT,
        )


def _calculate_contribution_profit(
    profile: ProductCostProfile, tax_items: tuple[TaxItem, ...],
) -> ProfitResult:
    issue = _input_issue(profile, tax_items)
    sale_price = profile.sale_price
    if issue is not None or sale_price is None:
        return ProfitResult(
            status=CalculationStatus.NOT_COMPUTABLE, tax_items=tax_items, reason=issue
        )

    fixed_costs = _fixed_costs(profile)
    rates = _fee_rates(profile)
    currency = profile.currency
    tax_total = _tax_total(tax_items)
    costs = {**fixed_costs, **_percentage_costs(sale_price, rates)}
    variable_total = sum(costs.values(), tax_total)
    contribution = sale_price - variable_total
    fixed_total = sum(fixed_costs.values(), tax_total)
    break_even, break_even_reason = _price_or_reason(
        fixed_total, rates, Decimal(0), currency
    )
    target, target_reason = _price_or_reason(
        fixed_total, rates, profile.target_contribution_margin, currency
    )
    return ProfitResult(
        status=CalculationStatus.COMPUTED,
        tax_items=tax_items,
        revenue=Money(amount=sale_price, currency=currency),
        controllable_costs={
            name: Money(amount=amount, currency=currency) for name, amount in costs.items()
        },
        total_variable_cost=Money(amount=variable_total, currency=currency),
        contribution_profit=Money(amount=contribution, currency=currency),
        contribution_margin=contribution / sale_price,
        break_even_price=break_even,
        target_price=target,
        assumptions=(
            "售价按扣除代收销售税后的单件销售收入填报；系统不自动拆税。",
            "所有金额使用商品币种；没有自动汇率换算。采购、包装、物流与税费应分别填报，避免重复计入。",
            "退货损失率是按销售收入估算的预期损失比例，不是退货发生率。",
            "固定包裹费按一个测算单件承担一次费用计入；可抵扣进口 VAT 不计入贡献成本，但不代表无需支付。",
            "当前模型未纳入：企业固定经营费用、所得税、融资与汇兑成本、VAT 回收期和部分抵扣、包裹分摊及销量变化。",
            "Platform, advertising and return-loss rates apply to the unit sale price.",
            "Price projections hold supplied tax amounts constant and round percentage fees to cents.",
        ),
        break_even_price_reason=break_even_reason,
        target_price_reason=target_reason,
    )
