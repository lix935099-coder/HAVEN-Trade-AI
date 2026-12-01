"""Strict local rule packages and adapters to the existing coverage gate."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from ..domain.trade import FeeType, MarketCode, PolicyStatus, VatBaseComponent
from ..domain.trade.models import TariffRule
from .policy_repository import InMemoryPolicyRepository, PolicyVersion, PolicyDatasetProvenance


class Component(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    fee_type: Literal['AD_VALOREM_DUTY', 'FIXED_PARCEL_FEE', 'IMPORT_VAT']
    disposition: Literal['APPLICABLE', 'NOT_APPLICABLE', 'UNKNOWN'] = 'UNKNOWN'
    basis: str = Field(default='', max_length=4000)
    candidate_ids: list[UUID] = Field(default_factory=list, max_length=30)
    rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    fixed_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    vat_base: list[VatBaseComponent] = Field(default_factory=list, max_length=3)
    requires_stacking: bool = False

    @model_validator(mode='after')
    def consistent_fields(self):
        if len(set(self.candidate_ids)) != len(self.candidate_ids) or len(set(self.vat_base)) != len(self.vat_base):
            raise ValueError('Duplicate references or VAT base components.')
        if self.disposition == 'NOT_APPLICABLE' and (self.rate is not None or self.fixed_amount is not None or self.vat_base):
            raise ValueError('Inapplicable components cannot contain a numeric rule.')
        if self.fee_type != 'IMPORT_VAT' and self.vat_base:
            raise ValueError('Only import VAT may specify a VAT base.')
        if self.fee_type == 'FIXED_PARCEL_FEE' and self.rate is not None:
            raise ValueError('Parcel fees require a fixed amount, not a percentage.')
        if self.fee_type != 'FIXED_PARCEL_FEE' and self.fixed_amount is not None:
            raise ValueError('Percentage fees cannot contain fixed amounts.')
        return self


class RulePackage(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    title: str = Field(min_length=1, max_length=160)
    market: Literal['US', 'EU']
    eu_member_state: Literal['DE'] | None = None
    origin: Literal['CN'] = 'CN'
    currency: Literal['USD', 'EUR']
    hs_code: str = Field(pattern=r'^854442[0-9]{4}$')
    product_description: str = Field(default='', max_length=4000)
    effective_from: date
    effective_to: date
    classification_basis: str = Field(default='', max_length=4000)
    validity_basis: str = Field(default='', max_length=4000)
    scope_conditions: str = Field(default='', max_length=4000)
    classification_confirmed: bool = False
    additional_measures_resolved: bool = False
    valuation_confirmed: bool = False
    unresolved_conditions: list[str] = Field(default_factory=list, max_length=30)
    components: list[Component] = Field(default_factory=list, max_length=3)

    @model_validator(mode='after')
    def scope(self):
        if self.effective_to < self.effective_from:
            raise ValueError('Invalid effective interval.')
        if (self.market == 'EU') != (self.eu_member_state == 'DE'):
            raise ValueError('EU packages must specify DE, US packages must not specify a member state.')
        if self.currency != ('USD' if self.market == 'US' else 'EUR'):
            raise ValueError('Package currency must match the pilot destination.')
        if len({c.fee_type for c in self.components}) != len(self.components):
            raise ValueError('Only one component per fee; stacking is unsupported.')
        return self


def package_issues(package):
    issues = []
    def add(code, message): issues.append({'code': code, 'message': message})
    for flag, code, label in (
        (package.classification_confirmed, 'CLASSIFICATION_UNCONFIRMED', '商品完整税号归类尚未确认。'),
        (package.additional_measures_resolved, 'ADDITIONAL_MEASURES_UNRESOLVED', '附加税和其他适用措施尚未完整核查。'),
        (package.valuation_confirmed, 'VALUATION_UNCONFIRMED', '计税基础与模型条件尚未确认。'),
    ):
        if not flag: add(code, label)
    if not all(text.strip() for text in (package.product_description, package.classification_basis, package.validity_basis, package.scope_conditions)):
        add('SCOPE_BASIS_MISSING', '需填写归类、有效日期和适用条件依据。')
    if package.unresolved_conditions:
        add('UNRESOLVED_CONDITIONS', '仍有未解决的适用条件。')
    if len(package.components) != 3 or any(c.disposition == 'UNKNOWN' for c in package.components):
        add('COVERAGE_INCOMPLETE', '三类税费须分别有有效规则或有依据的不适用声明。')
    for c in package.components:
        if not c.basis.strip() or not c.candidate_ids:
            add('COMPONENT_EVIDENCE_MISSING', f'{c.fee_type} 缺少来源候选或适用依据。')
        if c.requires_stacking:
            add('UNSUPPORTED_STACKING', '当前模型不能表示多项关税叠加，不能用合并税率替代。')
        if c.disposition == 'APPLICABLE':
            if (c.fixed_amount is None if c.fee_type == 'FIXED_PARCEL_FEE' else c.rate is None):
                add('RULE_VALUE_MISSING', f'{c.fee_type} 缺少数值。')
            if c.fee_type == 'IMPORT_VAT' and VatBaseComponent.CUSTOMS_VALUE not in c.vat_base:
                add('VAT_BASE_MISSING', '进口 VAT 必须明确支持的计税基础。')
    return issues


def require_request_scope(package, request):
    p = request.product
    if (p.market.value != package.market or p.eu_member_state != package.eu_member_state or p.origin != package.origin
            or p.currency != package.currency or p.hs_code_candidate != package.hs_code
            or p.description != package.product_description
            or p.fulfillment_mode != 'direct' or not package.effective_from <= request.as_of <= package.effective_to):
        raise ValueError('商品、市场、币种、完整税号或测算日期不在本规则包范围内。')


def package_repository(package, release_id, references):
    if package_issues(package):
        raise ValueError('Incomplete rule package cannot become a calculation repository.')
    rules, assertions = [], []
    urls = {row['candidate_id']: row['source_url'] for row in references}
    if any(str(value) not in urls for component in package.components for value in component.candidate_ids):
        raise ValueError('Rule package source bindings are missing.')
    primary_url = next(iter(urls.values()))
    for component in package.components:
        source_url = urls[str(component.candidate_ids[0])]
        if component.disposition == 'NOT_APPLICABLE':
            assertions.append(dict(assertion_id=f'{release_id}-{component.fee_type}', fee_type=component.fee_type,
                market=package.market, eu_member_state=package.eu_member_state, origin=package.origin,
                hs_prefix=package.hs_code, status='NOT_APPLICABLE_CONFIRMED', policy_version=release_id,
                basis=component.basis, source_url=source_url, source_authority='Locally reviewed official source package',
                source_kind='curated', effective_from=package.effective_from, effective_to=package.effective_to))
        else:
            rules.append(TariffRule(fee_type=component.fee_type, origin=package.origin,
                hs_prefix=package.hs_code, eu_member_state=package.eu_member_state, rate=component.rate,
                fixed_amount={'amount': component.fixed_amount, 'currency': package.currency} if component.fixed_amount is not None else None,
                vat_base=frozenset(component.vat_base) or None))
    policy = PolicyVersion(policy_id=f'local-release-{release_id}', version='1', market=package.market,
        status=PolicyStatus.EFFECTIVE, effective_from=package.effective_from, effective_to=package.effective_to,
        source_url=primary_url, source_authority='Locally reviewed official source package', freeze_date=date.today(), rules=rules)
    return InMemoryPolicyRepository([policy], coverage_assertions=assertions,
        provenance=PolicyDatasetProvenance(source_kind='curated', label='Explicit reviewed local rule package', version=release_id))
