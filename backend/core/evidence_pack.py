"""
Phase 3 证据包构建器

目标：
- 将会话中的关键结论、来源与辩论修订信息整理为结构化证据包
- 支持从 dataclass / dict 两种输入形态构建
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from decimal import getcontext
from typing import Any, Optional, TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from ..services.policy_repository import PolicyDatasetProvenance, PolicyVersion


def _to_dict(row: Any) -> dict[str, Any]:
    """将对象转换为 dict（兼容 dataclass、pydantic、普通对象）。"""
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    if hasattr(row, "model_dump"):
        try:
            return row.model_dump()  # type: ignore[call-arg]
        except Exception:
            pass
    if hasattr(row, "to_dict"):
        try:
            return row.to_dict()  # type: ignore[call-arg]
        except Exception:
            pass

    data: dict[str, Any] = {}
    for key in dir(row):
        if key.startswith("_"):
            continue
        try:
            value = getattr(row, key)
        except Exception:
            continue
        if callable(value):
            continue
        data[key] = value
    return data


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clip_text(text: Any, limit: int = 220) -> str:
    raw = str(text or "").strip()
    if len(raw) <= limit:
        return raw
    return raw[: max(0, limit - 1)] + "…"


def _normalize_source_list(raw_sources: Any) -> list[str]:
    """标准化来源列表，输出唯一 URL/文本引用列表。"""
    if not raw_sources:
        return []

    source_list: list[str] = []
    if isinstance(raw_sources, list):
        iterable = raw_sources
    else:
        iterable = [raw_sources]

    for item in iterable:
        if isinstance(item, str):
            value = item.strip()
        elif isinstance(item, dict):
            value = str(
                item.get("url")
                or item.get("source")
                or item.get("title")
                or item.get("id")
                or ""
            ).strip()
        else:
            value = str(item).strip()
        if value:
            source_list.append(value)

    # 去重并保持原顺序
    deduped: list[str] = []
    seen = set()
    for src in source_list:
        if src in seen:
            continue
        seen.add(src)
        deduped.append(src)
    return deduped


def _normalize_confidence(value: Any) -> float:
    try:
        num = float(value)
    except Exception:
        return 0.6
    return max(0.0, min(1.0, round(num, 3)))


def _build_source_index(agent_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """
    构建全局来源索引。

    Returns:
        (sources, value_to_id)
    """
    sources: list[dict[str, Any]] = []
    value_to_id: dict[str, str] = {}

    for row in agent_rows:
        agent_name = str(row.get("agent_name") or "unknown")
        for src in _normalize_source_list(row.get("sources")):
            if src in value_to_id:
                continue
            source_id = f"S{len(sources) + 1:03d}"
            value_to_id[src] = source_id
            sources.append(
                {
                    "source_id": source_id,
                    "source": src,
                    "first_seen_in_agent": agent_name,
                }
            )

    return sources, value_to_id


def build_evidence_pack(
    *,
    session_id: str,
    profile: Optional[dict[str, Any]],
    agent_results: list[Any],
    debate_exchanges: list[Any],
    final_report: str,
    generated_at: Optional[str] = None,
) -> dict[str, Any]:
    """
    构建 Evidence Pack 结构化输出。

    该函数不会抛出业务异常，保证在降级场景仍可输出最小证据包。
    """
    generated_at = generated_at or _now_iso()
    profile = profile or {}

    agent_rows = [_to_dict(r) for r in agent_results or []]
    debate_rows = [_to_dict(r) for r in debate_exchanges or []]

    sources, source_id_map = _build_source_index(agent_rows)
    claims: list[dict[str, Any]] = []
    traceability: list[dict[str, Any]] = []

    for idx, row in enumerate(agent_rows, start=1):
        agent_name = str(row.get("agent_name") or f"agent_{idx}")
        content = row.get("content") or ""
        confidence = _normalize_confidence(row.get("confidence"))
        source_refs = [
            source_id_map[src]
            for src in _normalize_source_list(row.get("sources"))
            if src in source_id_map
        ]

        claim_id = f"C{idx:03d}"
        claim = {
            "claim_id": claim_id,
            "agent": agent_name,
            "summary": _clip_text(content, limit=240),
            "confidence": confidence,
            "source_refs": source_refs,
            "generated_at": generated_at,
        }
        claims.append(claim)
        traceability.append(
            {
                "claim_id": claim_id,
                "from_agent": agent_name,
                "source_refs": source_refs,
            }
        )

    debate_adjustments = []
    for row in debate_rows:
        debate_adjustments.append(
            {
                "round_number": row.get("round_number"),
                "debate_type": row.get("debate_type"),
                "challenger": row.get("challenger"),
                "responder": row.get("responder"),
                "revised": bool(row.get("revised")),
                "challenge_summary": _clip_text(row.get("challenge_content"), 140),
                "response_summary": _clip_text(row.get("response_content"), 140),
            }
        )

    return {
        "version": "phase3.v1",
        "session_id": session_id,
        "generated_at": generated_at,
        "profile": {
            "target_market": profile.get("target_market"),
            "supply_chain": profile.get("supply_chain"),
            "seller_type": profile.get("seller_type"),
            "min_price": profile.get("min_price"),
            "max_price": profile.get("max_price"),
        },
        "report_excerpt": _clip_text(final_report, limit=300),
        "claims": claims,
        "sources": sources,
        "debate_adjustments": debate_adjustments,
        "traceability": traceability,
        "stats": {
            "claims_count": len(claims),
            "sources_count": len(sources),
            "debate_count": len(debate_adjustments),
        },
    }



TRADE_DISCLAIMER = (
    "Decision support only. Seek qualified customs, tax, legal and accounting review before acting. "
    "Confirm tariff classification, transaction terms and applicability with official authorities."
)

TRADE_FINANCIAL_BASIS = {
    "metric": "单件贡献利润",
    "revenue": "单件售价按扣除代收销售税后的销售收入填报；系统不自动拆税。",
    "currency": "单个商品的售价、采购、包装、物流、计税价格及税费必须使用同一币种；无自动汇率换算。",
    "costs": "采购、包装、头程、尾程与税费分别填报；已含在采购价中的同项费用应先拆分，避免重复扣减。",
    "rates": "平台、广告及退货损失费率均乘单件售价，逐项舍入到分；退货损失率不是退货发生率。",
    "vat": "可抵扣进口 VAT 展示税款、贡献成本记零，不代表无需支付；抵扣事实由用户提供。",
    "parcel": "整笔固定包裹费计入一个测算单件；未实现多件分摊。",
    "unmodeled": "当前模型未纳入：企业固定经营费用、所得税、融资与汇兑成本、销售税自动拆分、VAT 回收期和部分抵扣、包裹分摊及销量变化。",
}

_TRADE_FORMULAS = {
    "tax_items": (
        "Use the cent-normalized fixed parcel fee or multiply the cent-normalized taxable value "
        "by the full ad valorem rate, then apply HALF_UP to cents. For import VAT, sum customs "
        "value and the already rounded duties or fixed fees selected by the VAT-base rule. "
        "A selected fee confirmed not applicable by the coverage gate contributes zero; "
        "an unknown category blocks a complete v3 calculation. Normalize the base to cents and "
        "apply HALF_UP to cents again after multiplying by the VAT rate. Recoverable VAT has "
        "a 0.00 contribution cost. Other contribution costs equal their rounded charge."
    ),
    "percentage_costs": (
        "Multiply sale price by each platform, advertising and return-loss rate and apply "
        "HALF_UP to cents separately for each fee before summing."
    ),
    "total_variable_cost": (
        "Sum cent-normalized purchase, packaging, first-mile and last-mile costs, rounded "
        "percentage costs and per-item tax contribution costs. Apply HALF_UP to cents."
    ),
    "contribution_profit": "Apply HALF_UP to cents after subtracting total variable cost from revenue.",
    "contribution_margin": (
        "Divide contribution profit by revenue using the Decimal context without display quantization "
        "(45.50 / 100.00 yields 0.455). Display percentages to two decimal places only. "
        "Constraints compare exact amounts and rational input rates, never displayed ratios."
    ),
    "target_price": (
        "Search positive cent prices, using ceiling-to-cent bounds. Choose the lowest candidate "
        "whose contribution amount is at least candidate price × target margin. Reapply HALF_UP "
        "to cents separately for each percentage cost at that candidate. Keep unit taxes fixed "
        "and compare against the target before rounding the displayed margin."
    ),
    "break_even_price": "Apply the target-price formula with target margin set to zero.",
    "price_search": "Exact rational bounds and cent-fee HALF_UP predicates; search at most 10000 candidates. For zero slope, check one rounding period. Distinguish proven unattainable_margin, price_search_budget_exceeded and price_out_of_range. Supported prices: 0.01 through 9,999,999,999.99.",
}

_SCENARIO_FORMULAS = {
    "preserve_contribution": "Minimum positive cent price whose scenario contribution is at least baseline contribution, with scenario costs, rates and tax amounts held fixed. This is not a market recommendation. Cent rounding can leave a small surplus.",
    "contribution_change": "Scenario contribution minus baseline contribution. Divide by baseline contribution only when baseline is positive; otherwise return null with NONPOSITIVE_BASELINE_CONTRIBUTION.",
    "additional_tax_per_unit": (
        "Subtract the sum of rounded baseline tax contribution costs from the sum of rounded "
        "scenario tax contribution costs. Apply HALF_UP to cents."
    ),
    "pass_through_price": (
        "Add max(additional tax per unit, 0) × pass-through fraction (FULL 1, PARTIAL 0.5, ABSORB 0) "
        "to the baseline price, then apply HALF_UP to cents before computing percentage costs."
    ),
    "simple_full_pass_through_price": "Apply the pass-through formula with fraction 1.",
    "scenario_logistics_costs": "Apply HALF_UP to cents to each supplied logistics adjustment.",
    "monthly_contribution_at_reference_volume": (
        "Multiply unit contribution profit by the supplied reference volume, then apply HALF_UP to cents."
    ),
    "max_sales_volume_decline": (
        "For a positive baseline, divide (scenario unit contribution - baseline unit contribution) "
        "by scenario unit contribution if scenario contribution is at least baseline. For a "
        "nonpositive baseline, use 1 if scenario contribution is at least baseline. Otherwise "
        "no maximum decline starting at zero is returned. The Decimal ratio has no cent quantization."
    ),
    "unrecovered_unit_contribution": (
        "Apply HALF_UP to cents to max(baseline unit contribution - scenario unit contribution, 0)."
    ),
    "action_price_increase": (
        "Divide (rounded scenario price - baseline price) by baseline price without cent quantization."
    ),
    "action_constraints": (
        "Compare the price change with baseline price × max price increase and scenario contribution "
        "amount with scenario price × minimum margin before rounding displayed ratios."
    ),
}


def build_trade_evidence_pack(
    *, request: BaseModel, decision: BaseModel, policies: Sequence[PolicyVersion],
    provenance: PolicyDatasetProvenance,
) -> dict[str, Any]:
    """Freeze the actual result and the examined versions that explain its outcome."""
    result = decision.model_dump(mode="json", exclude={"evidence_pack"})
    comparison = result.get("comparison")
    if comparison is None:
        outcomes = [{
            "kind": "calculation", "status": result["status"],
            "tax": result["tax"], "profit": result["profit"],
        }]
        formulas = dict(_TRADE_FORMULAS)
    else:
        outcomes = [
            {"kind": "baseline", **comparison["baseline"]},
            *({"kind": "pass_through", **row} for row in comparison["scenarios"]),
            {"kind": "target_margin", **comparison["target_margin"]},
        ]
        if comparison.get("preserve_contribution") is not None:
            outcomes.append({"kind": "preserve_contribution", **comparison["preserve_contribution"]})
        formulas = {**_TRADE_FORMULAS, **_SCENARIO_FORMULAS}

    frozen = {(policy["policy_id"], policy["version"]): policy for policy in result["matched_policies"]}
    blocking_keys = {
        (entry["policy"]["policy_id"], entry["policy"]["version"])
        for outcome in outcomes for entry in outcome["tax"]["blocking_rules"]
    }
    for policy in policies:
        key = (policy.policy_id, policy.version)
        if key in blocking_keys and key not in frozen:
            frozen[key] = policy.model_dump(mode="json")

    decimal_context = getcontext()
    return {
        "version": "haven.evidence.v2",
        "snapshot_id": result["snapshot_id"],
        "status": result["status"],
        "policy_dataset": provenance.model_dump(mode="json"),
        "input_provenance": "caller_provided",
        "financial_basis": dict(TRADE_FINANCIAL_BASIS),
        "input_snapshot": request.model_dump(mode="json"),
        "frozen_policies": list(frozen.values()),
        # Additive v2 extension: keep the old matched-policy contract and freeze
        # every examined candidate separately, including excluded dates/statuses.
        "considered_policies": [policy.model_dump(mode="json") for policy in policies],
        "coverage_contract": "haven.coverage.v1",
        "coverage_checks": [
            {"kind": outcome["kind"], "mode": outcome.get("mode"),
             "final_status": outcome["status"], "coverage": outcome["tax"].get("coverage")}
            for outcome in outcomes
        ],
        "scenario_summary": ({
            key: comparison[key] for key in ("additional_tax_per_unit", "simple_full_pass_through_price")
        } if comparison is not None else None),
        "formulas": formulas,
        "rounding": {
            "cent_quantum": "0.01",
            "cent_mode": "ROUND_HALF_UP",
            "cent_applies_to": ["currency amounts"],
            "ratio_quantization": None,
            "percentage_display_decimal_places": 2,
            "constraint_comparison": "exact rational amounts and rates, before display rounding",
            "price_search_bound_mode": "ROUND_CEILING",
            "decimal_precision": decimal_context.prec,
            "decimal_rounding": decimal_context.rounding,
        },
        "outcomes": outcomes,
        "assumptions": result["assumptions"],
        "scenario_assumptions": result["assumptions"] if comparison is not None else [],
        "actions": result.get("actions", []),
        "review": {
            "reasons": result["review_reasons"],
            "evidence_status": result.get("evidence_status"),
            "findings": result.get("evidence_findings", []),
        },
        "disclaimer": TRADE_DISCLAIMER,
    }
