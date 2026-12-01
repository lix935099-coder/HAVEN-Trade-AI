"""Explicit local demo entry point using simulated policy records only."""

from fastapi import FastAPI

from backend.main import create_app
from backend.routers.v3.trade_decision import get_policy_repository
from backend.scripts.benchmark_haven import load_fixture
from backend.services.policy_repository import InMemoryPolicyRepository, PolicyDatasetProvenance
from backend.services.policy_coverage import load_simulated_coverage_assertions


def create_demo_app() -> FastAPI:
    fixture = load_fixture("gold_policies.json")
    repository = InMemoryPolicyRepository(
        fixture["policies"],
        provenance=PolicyDatasetProvenance(
            source_kind="simulated",
            label="HAVEN synthetic demo policy dataset",
            version=fixture["dataset_version"],
        ),
        coverage_assertions=load_simulated_coverage_assertions(),
    )
    application = create_app()
    application.dependency_overrides[get_policy_repository] = lambda: repository
    return application


app = create_demo_app()
