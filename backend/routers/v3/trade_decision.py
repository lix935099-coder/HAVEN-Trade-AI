"""Deterministic v3 trade calculations, policy lookup and SKU import."""

import csv
from collections.abc import Iterable, Iterator
from datetime import date
from decimal import DecimalException
from io import StringIO
from math import isfinite
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.routing import APIRoute
from psycopg2 import DataError, IntegrityError, Error as PostgresError
from pydantic import TypeAdapter, ValidationError

from ...core.evidence_pack import build_trade_evidence_pack
from ...domain.trade import CalculationStatus, MarketCode
from ...schemas.v3.trade import (
    CalculationRequest,
    CalculationResponse,
    ImportFieldError,
    ImportResponse,
    ImportRowError,
    ImportedProduct,
    PoliciesResponse,
    ScenarioRequest,
    ScenarioResponse,
    TradeProduct,
)
from ...services.policy_repository import (
    InMemoryPolicyRepository, InvalidStoredPolicy, PolicyRepository, PostgresPolicyRepository,
    ScenarioDates,
)
from ...services.profit_engine import calculate_contribution_profit
from ...services.policy_coverage import calculate_covered_tax_items
from functools import partial
from ...services.scenario_engine import ScenarioContext, build_pricing_actions, simulate_scenarios
from ...services.tariff_engine import calculate_tax_items, match_tariff_rules
from ...utils.report_export import build_trade_report_html
from ...utils.roadshow_export import build_trade_roadshow_zip
from ...utils.trade_evidence_export import evidence_response
from .local_access import require_local_request


class TradeRoute(APIRoute):
    def get_route_handler(self):
        handle_request = super().get_route_handler()

        async def handle_trade_request(request):
            try:
                return await handle_request(request)
            except RequestValidationError as error:
                # JSON numbers that overflow a float must stay serializable in validation errors.
                detail = jsonable_encoder(
                    error.errors(),
                    custom_encoder={float: lambda value: value if isfinite(value) else str(value)},
                )
                return JSONResponse({"detail": detail}, status_code=422)
            except InvalidStoredPolicy as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            except DecimalException as error:
                raise HTTPException(
                    status_code=422, detail="Values exceed the supported calculation range.",
                ) from error

        return handle_trade_request


router = APIRouter(prefix="/api/v3/trade", tags=["Trade Decision v3"], route_class=TradeRoute)
_in_memory_repository = InMemoryPolicyRepository()
_product_adapter = TypeAdapter(TradeProduct)
_CSV_COLUMNS = {
    "sku", "description", "market", "eu_member_state", "import_vat_recoverable",
    "hs_code_candidate", "origin", "currency", "sale_price", "taxable_value_amount",
    "taxable_value_currency", "purchase_cost", "packaging", "first_mile", "last_mile",
    "platform_fee_rate", "ad_fee_rate", "return_loss_rate", "fulfillment_mode",
    "target_contribution_margin",
}
# sale_price was optional in the original CSV contract; retain legacy imports but
# return an explicit NEEDS_INPUT state until the row can be calculated.
_CSV_REQUIRED = {
    "sku", "description", "market", "origin", "currency", "purchase_cost",
    "packaging", "first_mile", "last_mile", "platform_fee_rate", "ad_fee_rate",
    "return_loss_rate", "fulfillment_mode", "target_contribution_margin",
}


def get_policy_repository() -> Iterator[PolicyRepository]:
    from database.pg_client import create_pg_client, pg_is_configured

    if not pg_is_configured():
        yield _in_memory_repository
        return
    pg = create_pg_client()
    try:
        yield PostgresPolicyRepository(pg)
    finally:
        pg.close()


Repository = Annotated[PolicyRepository, Depends(get_policy_repository)]
ExportFormat = Annotated[Literal["result", "evidence", "html", "zip"], Query(alias="format")]

_EXPORT_CONTENT = {
    200: {"content": {"text/html": {}, "application/zip": {}}},
}


@router.get('/calculations/{snapshot_id}/evidence', dependencies=[Depends(require_local_request)])
def frozen_evidence(snapshot_id: UUID, repository: Repository,
                    format: Literal['json', 'html', 'zip'] = 'json'):
    try:
        pack = repository.get_snapshot_evidence(snapshot_id)
    except PostgresError as error:
        raise HTTPException(503, '快照数据库暂时不可用，请稍后重试。') from error
    if not pack:
        raise HTTPException(404, '快照不存在或演示服务已重启。可保存页面中的 JSON 证据；已保存商品请从历史记录下载。')
    if pack.get('product_reference'):
        raise HTTPException(404, '已保存商品的证据请登录工作区后从历史记录下载。')
    return evidence_response(pack, format)


def _decision_response(
    result: CalculationResponse | ScenarioResponse, export_format: ExportFormat,
) -> CalculationResponse | ScenarioResponse | Response:
    if export_format == "result":
        return result
    pack = result.evidence_pack
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    extension = "json" if export_format == "evidence" else export_format
    headers["Content-Disposition"] = f'attachment; filename="haven-{result.snapshot_id}.{extension}"'
    if export_format == "evidence":
        return JSONResponse(pack, headers=headers)
    if export_format == "html":
        return HTMLResponse(build_trade_report_html(pack), headers=headers)
    return Response(build_trade_roadshow_zip(pack), headers=headers, media_type="application/zip")


@router.get("/policies", response_model=PoliciesResponse)
def list_policies(
    market: MarketCode, as_of: date, repository: Repository, include_announced: bool = False,
) -> PoliciesResponse:
    return PoliciesResponse(
        market=market,
        as_of=as_of,
        include_announced=include_announced,
        policies=repository.list_effective_policies(market, as_of, include_announced),
    )


def _distinct(values: Iterable[str | None]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value is not None))


@router.post("/calculate", response_model=CalculationResponse, responses=_EXPORT_CONTENT)
def calculate(
    request: CalculationRequest, repository: Repository, export_format: ExportFormat = "result",
) -> CalculationResponse | Response:
    product = request.product
    policies = repository.list_policy_candidates(product.market)
    match = match_tariff_rules(
        product, policies, request.as_of, include_announced=request.include_announced
    )
    tax = calculate_covered_tax_items(
        product, match, product, policies=policies, assertions=repository.coverage_assertions(),
        source_kind=repository.provenance.source_kind,
    )
    profit = (
        calculate_contribution_profit(product, tax.contribution_tax_items)
        if tax.status == CalculationStatus.COMPUTED else None
    )
    status = tax.status if profit is None else profit.status
    matched_keys = set(match.policy_versions)
    result = CalculationResponse(
        snapshot_id=uuid4(),
        status=status,
        as_of=request.as_of,
        tax=tax,
        profit=profit,
        matched_policies=[p for p in policies if (p.policy_id, p.version) in matched_keys],
        assumptions=list(profit.assumptions) if profit is not None else [],
        review_reasons=_distinct((tax.reason, *(tax.coverage.blocking_reasons if tax.coverage else ()), profit.reason if profit is not None else None)),
    )
    result.evidence_pack = build_trade_evidence_pack(
        request=request, decision=result, policies=policies, provenance=repository.provenance,
    )
    repository.save_snapshot(
        result.snapshot_id, request.as_of, request.model_dump(mode="json"),
        policies, result.model_dump(mode="json"),
    )
    return _decision_response(result, export_format)


@router.post("/scenarios", response_model=ScenarioResponse, responses=_EXPORT_CONTENT)
def scenarios(
    request: ScenarioRequest, repository: Repository, export_format: ExportFormat = "result",
) -> ScenarioResponse | Response:
    product = request.product
    context = ScenarioContext(
        market=product.market,
        eu_member_state=product.eu_member_state,
        import_vat_recoverable=product.import_vat_recoverable,
        baseline_as_of=request.baseline_as_of,
        scenario_as_of=request.scenario_as_of,
        include_announced=request.include_announced,
        baseline_monthly_volume=request.baseline_monthly_volume,
        adjustments=request.adjustments,
    )
    policies = repository.list_policy_candidates(product.market)
    comparison = simulate_scenarios(product, policies, request.modes, context, tax_calculator=partial(
        calculate_covered_tax_items, policies=policies, assertions=repository.coverage_assertions(),
        source_kind=repository.provenance.source_kind,
    ))
    actions = build_pricing_actions(comparison, request.constraints)
    results = (comparison.baseline, *comparison.scenarios, comparison.target_margin, comparison.preserve_contribution)
    matched_keys = set(comparison.baseline_policy_versions) | set(comparison.scenario_policy_versions)
    # Report an unavailable baseline or scenario before optional target pricing.
    status = next(
        (outcome.status for outcome in (comparison.baseline, *comparison.scenarios)
         if outcome.status != CalculationStatus.COMPUTED),
        CalculationStatus.COMPUTED,
    )
    result = ScenarioResponse(
        snapshot_id=uuid4(),
        status=status,
        comparison=comparison,
        actions=actions,
        matched_policies=[p for p in policies if (p.policy_id, p.version) in matched_keys],
        assumptions=comparison.assumptions(),
        review_reasons=_distinct(outcome.reason for outcome in results if outcome is not None),
    )
    result.evidence_pack = build_trade_evidence_pack(
        request=request, decision=result, policies=policies, provenance=repository.provenance,
    )
    repository.save_snapshot(
        result.snapshot_id, context.scenario_as_of, request.model_dump(mode="json"),
        policies, result.model_dump(mode="json"),
        scenario=ScenarioDates(
            baseline_as_of=context.baseline_as_of,
            scenario_as_of=context.scenario_as_of,
            include_announced=context.include_announced,
        ),
    )
    return _decision_response(result, export_format)


def _product_row(headers: list[str], fields: list[str]) -> dict:
    product = {
        key: value.strip()
        for key, value in zip(headers, fields)
        if value.strip() or key == "description"
    }
    taxable_value = {
        kind: product.pop(f"taxable_value_{kind}")
        for kind in ("amount", "currency")
        if f"taxable_value_{kind}" in product
    }
    if taxable_value:
        product["taxable_value"] = taxable_value
    return product


@router.post("/products/import", response_model=ImportResponse)
def import_products(repository: Repository, file: Annotated[UploadFile, File()], variant_keys: bool = False) -> ImportResponse:
    try:
        content = file.file.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(status_code=422, detail="Expected a UTF-8 CSV file.") from error
    reader = csv.reader(StringIO(content, newline=""), strict=True)
    try:
        headers = [column.strip() for column in next(reader, [])]
    except csv.Error as error:
        raise HTTPException(status_code=422, detail="Invalid CSV header.") from error
    if not headers or "" in headers or len(set(headers)) != len(headers):
        raise HTTPException(status_code=422, detail="CSV headers must be present, non-empty and unique.")
    unknown = sorted(set(headers) - _CSV_COLUMNS)
    missing = sorted(_CSV_REQUIRED - set(headers))
    if unknown or missing:
        raise HTTPException(status_code=422, detail=(
            f"Invalid CSV header: unknown columns {', '.join(unknown) or 'none'}; "
            f"missing required columns {', '.join(missing) or 'none'}."
        ))

    imported = 0
    errors = []
    products = []
    seen_skus = set()
    while True:
        row_number = reader.line_num + 1
        try:
            fields = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            errors.append(ImportRowError(row=row_number, errors=[ImportFieldError(message=str(error))]))
            continue
        if not fields:
            errors.append(ImportRowError(
                row=row_number, errors=[ImportFieldError(message="Empty CSV row.")],
            ))
            continue
        if len(fields) != len(headers):
            errors.append(ImportRowError(
                row=row_number,
                errors=[ImportFieldError(message="Column count does not match the header.")],
            ))
            continue
        row = _product_row(headers, fields)
        vat_value = row.get("import_vat_recoverable")
        if vat_value is not None and vat_value.lower() not in {"true", "false"}:
            errors.append(ImportRowError(
                row=row_number, sku=row.get("sku"),
                errors=[ImportFieldError(
                    field="import_vat_recoverable", message="Use true, false, or leave blank.",
                )],
            ))
            continue
        try:
            product = _product_adapter.validate_python(row)
        except ValidationError as error:
            errors.append(ImportRowError(
                row=row_number, sku=row.get("sku"),
                errors=[
                    ImportFieldError(field=".".join(map(str, item["loc"])), message=item["msg"])
                    for item in error.errors(include_url=False)
                ],
            ))
            continue
        identity_key = (product.sku, product.market, product.eu_member_state) if variant_keys else product.sku
        if identity_key in seen_skus:
            errors.append(ImportRowError(
                row=row_number, sku=product.sku,
                errors=[ImportFieldError(field="sku", message="Duplicate SKU in this CSV file.")],
            ))
            continue
        try:
            repository.save_product(product)
        except (DataError, IntegrityError, ValueError):
            errors.append(ImportRowError(
                row=row_number, sku=row.get("sku"),
                errors=[ImportFieldError(message="The product could not be stored.")],
            ))
        else:
            seen_skus.add(identity_key)
            imported += 1
            issues = []
            if product.sale_price is None:
                issues.append(ImportFieldError(field="sale_price", message="Sale price is missing; edit before calculation."))
            products.append(ImportedProduct(
                row=row_number, product=product,
                status="NEEDS_INPUT" if issues else "READY", issues=issues,
            ))
    return ImportResponse(imported=imported, errors=errors, products=products)
