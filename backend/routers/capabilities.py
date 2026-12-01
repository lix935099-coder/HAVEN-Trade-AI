"""Public, read-only readiness for the active repository and optional v2 services."""

from dataclasses import dataclass, replace
import os
import json
from pathlib import Path
from typing import Literal

import psycopg2
from fastapi import Response
from pydantic import BaseModel

from core.ark_client import recent_ai_availability
from core.config import settings
from database.pg_client import PgClient, load_pg_dsn_from_env, pg_is_configured
from .v3.trade_decision import Repository
from ..services.policy_repository import InMemoryPolicyRepository


DatabaseStatus = Literal["not_configured", "unavailable", "connected"]


@dataclass
class DatabaseChecks:
    status: DatabaseStatus
    policy_rules: bool = False
    import_products: bool = False
    snapshots: bool = False
    scenarios: bool = False
    history: bool = False


def check_database(*, trade_uses_postgres: bool) -> DatabaseChecks:
    if not pg_is_configured():
        return DatabaseChecks("not_configured")
    # Bound this read-only probe independently of normal trade requests.
    dsn = load_pg_dsn_from_env()
    pg = PgClient(replace(dsn, connect_timeout=2))
    try:
        pg.execute("SET statement_timeout = '1500ms'")
        history, products, snapshots, scenarios, policies, rules = pg.fetchone("""
            SELECT has_table_privilege(to_regclass('public.sessions'), 'SELECT'),
                   has_table_privilege(to_regclass('public.trade_products'), 'INSERT'),
                   has_table_privilege(to_regclass('public.calculation_snapshots'), 'INSERT'),
                   has_table_privilege(to_regclass('public.decision_scenarios'), 'INSERT')
                       AND has_column_privilege(to_regclass('public.calculation_snapshots'), 'id', 'SELECT'),
                   has_table_privilege(to_regclass('public.tariff_policies'), 'SELECT'),
                   has_table_privilege(to_regclass('public.tariff_rules'), 'SELECT')
        """)
        has_rules = False
        if trade_uses_postgres and policies and rules:
            has_rules, = pg.fetchone("""
                SELECT EXISTS (SELECT 1 FROM public.tariff_policies p
                    JOIN public.tariff_rules r ON (r.policy_id, r.policy_version) = (p.policy_id, p.version))
            """)
        return DatabaseChecks("connected", has_rules, bool(products), bool(snapshots),
                              bool(scenarios), bool(history))
    except psycopg2.Error:
        return DatabaseChecks("unavailable")
    finally:
        pg.close()


class Capabilities(BaseModel):
    application_mode: Literal["demo", "standard"]
    policy_dataset: Literal["simulated", "curated", "unspecified"]
    policy_dataset_version: str | None
    policy_rules_available: bool
    storage_type: Literal["memory", "postgres"]
    database_status: DatabaseStatus
    ai_configured: bool
    ai_available: bool | None
    supported_features: list[str]
    unavailable_features: list[str]
    unverified_features: list[str]


def capabilities(repository: Repository, response: Response) -> Capabilities:
    response.headers["Cache-Control"] = "no-store"
    memory = isinstance(repository, InMemoryPolicyRepository)
    db = check_database(trade_uses_postgres=not memory)
    rules = repository.has_policy_rules if memory else db.policy_rules
    calculate = rules and (memory or db.snapshots)
    scenarios = calculate and (memory or db.scenarios)
    configured = bool((settings.ark_api_key or "").strip())
    ai = recent_ai_availability() if configured else False
    features = {
        "product_import": memory or db.import_products,
        "trade_calculation": calculate,
        "scenario_comparison": scenarios,
        "evidence_export": calculate,
        "market_insight": ai,
        "session_history": db.history,
    }
    source = repository.provenance
    workspace_ready = False
    if os.getenv('HAVEN_PRODUCT_WORKSPACE') == '1':
        try:
            from ..services.product_store import ProductStore
            from psycopg2.extensions import make_dsn
            from ..services.workspace_database import runtime_configuration
            config = runtime_configuration()
            ProductStore(make_dsn(**{**config, 'connect_timeout': 2})).list_products(limit=1)
            workspace_ready = True
        except (OSError, ValueError, psycopg2.Error):
            workspace_ready = False
    if workspace_ready:
        features['product_workspace'] = True
    return Capabilities(
        application_mode="demo" if source.source_kind == "simulated" else "standard",
        policy_dataset=source.source_kind, policy_dataset_version=source.version,
        policy_rules_available=rules, storage_type="memory" if memory else "postgres",
        database_status=db.status, ai_configured=configured, ai_available=ai,
        supported_features=[name for name, ready in features.items() if ready is True],
        unavailable_features=[name for name, ready in features.items() if ready is False],
        unverified_features=[name for name, ready in features.items() if ready is None],
    )
