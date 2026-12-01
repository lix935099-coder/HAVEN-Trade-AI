"""Versioned tariff policy reads and immutable trade decision records."""

import json
from collections.abc import Iterable, Sequence
from copy import deepcopy
from datetime import date
from decimal import Decimal, DecimalException
from typing import Literal, Protocol
from uuid import UUID

from psycopg2.extras import Json
from pydantic import BaseModel, ValidationError

from ..domain.trade import MarketCode, PolicyStatus, ProductCostProfile, TariffPolicy
from ..domain.trade.models import RequiredText
from ..domain.trade.coverage import CoverageAssertion


class PolicyVersion(TariffPolicy):
    policy_id: RequiredText
    version: RequiredText
    source_url: RequiredText
    source_authority: RequiredText
    freeze_date: date


class ScenarioDates(BaseModel):
    baseline_as_of: date
    scenario_as_of: date
    include_announced: bool = False


class PolicyDatasetProvenance(BaseModel, frozen=True):
    source_kind: Literal["unspecified", "curated", "simulated"] = "unspecified"
    label: str = "Policy repository"
    version: str | None = None


class InvalidStoredPolicy(ValueError):
    """A curated policy needs correction before it can be used."""


class PolicyRepository(Protocol):
    @property
    def provenance(self) -> PolicyDatasetProvenance: ...

    def list_policy_candidates(self, market: MarketCode) -> list[PolicyVersion]: ...

    def coverage_assertions(self) -> tuple[CoverageAssertion, ...]: ...

    def list_effective_policies(
        self, market: MarketCode, as_of: date, include_announced: bool = False
    ) -> list[PolicyVersion]: ...

    def get_policy_version(self, policy_id: str, version: str) -> PolicyVersion | None: ...

    def save_product(self, product: ProductCostProfile) -> None: ...

    def get_snapshot_evidence(self, snapshot_id: UUID) -> dict | None: ...

    def save_snapshot(
        self, snapshot_id: UUID, as_of: date, inputs: dict, policies: Sequence[PolicyVersion],
        result: dict, *, scenario: ScenarioDates | None = None,
    ) -> None: ...


def _eligible_statuses(include_announced: bool) -> list[str]:
    statuses = [PolicyStatus.EFFECTIVE.value]
    if include_announced:
        statuses.append(PolicyStatus.ANNOUNCED.value)
    return statuses


class InMemoryPolicyRepository:
    """Load curated rows or JSON fixtures and retain writes for the running process."""

    def __init__(
        self, policies: Iterable[PolicyVersion | dict] = (),
        *, provenance: PolicyDatasetProvenance = PolicyDatasetProvenance(),
        coverage_assertions: Iterable[CoverageAssertion | dict] = (),
    ):
        self.provenance = provenance
        self._coverage_assertions = tuple(CoverageAssertion.model_validate(row) for row in coverage_assertions)
        self._policies: dict[tuple[str, str], PolicyVersion] = {}
        for row in policies:
            policy = PolicyVersion.model_validate(row).model_copy(deep=True)
            key = (policy.policy_id, policy.version)
            if key in self._policies:
                raise ValueError(f"Duplicate policy ID and version: {key}")
            self._policies[key] = policy
        self.products: list[dict] = []
        self.snapshots: dict[str, dict] = {}

    @property
    def has_policy_rules(self) -> bool:
        return any(policy.rules for policy in self._policies.values())

    def list_policy_candidates(self, market: MarketCode) -> list[PolicyVersion]:
        return [p.model_copy(deep=True) for _, p in sorted(self._policies.items()) if p.market == market]

    def coverage_assertions(self) -> tuple[CoverageAssertion, ...]:
        return tuple(row.model_copy(deep=True) for row in self._coverage_assertions)

    def list_effective_policies(
        self, market: MarketCode, as_of: date, include_announced: bool = False
    ) -> list[PolicyVersion]:
        statuses = _eligible_statuses(include_announced)
        return [
            policy.model_copy(deep=True)
            for _, policy in sorted(self._policies.items())
            if policy.market == market and policy.status in statuses
            and policy.effective_from <= as_of
            and (policy.effective_to is None or as_of <= policy.effective_to)
        ]

    def get_policy_version(self, policy_id: str, version: str) -> PolicyVersion | None:
        policy = self._policies.get((policy_id, version))
        return policy.model_copy(deep=True) if policy is not None else None

    def save_product(self, product: ProductCostProfile) -> None:
        self.products.append(product.model_dump(mode="json"))

    def get_snapshot_evidence(self, snapshot_id: UUID) -> dict | None:
        snapshot = self.snapshots.get(str(snapshot_id))
        return deepcopy(snapshot['result'].get('evidence_pack')) if snapshot else None

    def save_snapshot(
        self, snapshot_id: UUID, as_of: date, inputs: dict, policies: Sequence[PolicyVersion],
        result: dict, *, scenario: ScenarioDates | None = None,
    ) -> None:
        self.snapshots[str(snapshot_id)] = {
            "as_of": as_of.isoformat(),
            "inputs": deepcopy(inputs),
            "policies": [policy.model_dump(mode="json") for policy in policies],
            "result": deepcopy(result),
            "scenario": scenario.model_dump(mode="json") if scenario is not None else None,
        }


class PostgresPolicyRepository:
    """Read policy versions and write snapshots through the application's PgClient."""

    _SELECT = """
        SELECT (to_jsonb(p) - 'created_at' || jsonb_build_object(
            'rules', COALESCE((
                SELECT jsonb_agg(r.rule ORDER BY r.position)
                FROM public.tariff_rules AS r
                WHERE r.policy_id = p.policy_id AND r.policy_version = p.version
            ), '[]'::jsonb)
        ))::text
        FROM public.tariff_policies AS p
    """

    _INSERT_SNAPSHOT = """
        INSERT INTO public.calculation_snapshots
            (id, as_of, inputs, policy_versions, result)
        VALUES (%s, %s, %s, %s, %s)
    """

    provenance = PolicyDatasetProvenance()

    def __init__(self, pg):
        self._pg = pg

    def list_policy_candidates(self, market: MarketCode) -> list[PolicyVersion]:
        rows = self._pg.fetchall(
            self._SELECT + ' WHERE p.market = %s ORDER BY p.policy_id, p.version', (market.value,),
        )
        return [self._decode(row) for row in rows]

    def coverage_assertions(self) -> tuple[CoverageAssertion, ...]:
        # No database migration or implicit exemption. Until a reviewed storage
        # adapter exists, categories without an applicable rule remain unknown.
        return ()

    @staticmethod
    def _decode(row) -> PolicyVersion:
        try:
            return PolicyVersion.model_validate(json.loads(row[0], parse_float=Decimal))
        except (ValidationError, json.JSONDecodeError, DecimalException) as error:
            raise InvalidStoredPolicy("A stored curated policy contains invalid data.") from error

    def list_effective_policies(
        self, market: MarketCode, as_of: date, include_announced: bool = False
    ) -> list[PolicyVersion]:
        rows = self._pg.fetchall(
            self._SELECT + """
            WHERE p.market = %s AND p.status = ANY(%s)
              AND p.effective_from <= %s AND (p.effective_to IS NULL OR %s <= p.effective_to)
            ORDER BY p.policy_id, p.version
            """,
            (market.value, _eligible_statuses(include_announced), as_of, as_of),
        )
        return [self._decode(row) for row in rows]

    def get_policy_version(self, policy_id: str, version: str) -> PolicyVersion | None:
        row = self._pg.fetchone(
            self._SELECT + "WHERE p.policy_id = %s AND p.version = %s",
            (policy_id, version),
        )
        return self._decode(row) if row is not None else None

    def save_product(self, product: ProductCostProfile) -> None:
        self._pg.execute(
            "INSERT INTO public.trade_products (sku, market, profile) VALUES (%s, %s, %s)",
            (product.sku, product.market.value, Json(product.model_dump(mode="json"))),
        )

    def get_snapshot_evidence(self, snapshot_id: UUID) -> dict | None:
        row = self._pg.fetchone(
            "SELECT result->'evidence_pack' FROM public.calculation_snapshots WHERE id = %s",
            (str(snapshot_id),),
        )
        return deepcopy(row[0]) if row else None

    def save_snapshot(
        self, snapshot_id: UUID, as_of: date, inputs: dict, policies: Sequence[PolicyVersion],
        result: dict, *, scenario: ScenarioDates | None = None,
    ) -> None:
        params = (
            str(snapshot_id), as_of, Json(inputs),
            Json([policy.model_dump(mode="json") for policy in policies]), Json(result),
        )
        if scenario is None:
            self._pg.execute(self._INSERT_SNAPSHOT, params)
            return
        self._pg.execute(
            f"WITH snapshot AS ({self._INSERT_SNAPSHOT} RETURNING id)" + """
            INSERT INTO public.decision_scenarios
                (snapshot_id, baseline_as_of, scenario_as_of, include_announced)
            SELECT id, %s, %s, %s FROM snapshot
            """,
            (*params, scenario.baseline_as_of, scenario.scenario_as_of, scenario.include_announced),
        )
