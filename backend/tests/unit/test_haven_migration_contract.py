"""Static contract for the documented PostgreSQL deployment."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def test_migration_006_restricts_trade_tables_and_documents_installation():
    migration = ROOT / "backend" / "database" / "migrations" / "006_haven_trade_ai.sql"
    sql = migration.read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tables = (
        "trade_products", "tariff_policies", "tariff_rules",
        "calculation_snapshots", "decision_scenarios",
    )

    assert readme.index("005_phase4_tool_metrics.sql") < readme.index(migration.name)
    assert "GRANT haven_trade_app TO" in readme
    assert re.search(r"CREATE ROLE haven_trade_app NOLOGIN\b", sql)
    assert sql.strip().startswith("BEGIN;")
    assert sql.strip().endswith("COMMIT;")
    assert len(re.findall(r"DO \$\$.*?END;\s+\$\$;", sql, re.S)) == 2
    for table in tables:
        assert f"CREATE TABLE IF NOT EXISTS public.{table}" in sql
        assert f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY" in sql

    policies = set(re.findall(
        r"CREATE POLICY \w+ ON public\.(\w+)\s+FOR (\w+) TO haven_trade_app\b", sql
    ))
    assert policies == {
        ("tariff_policies", "SELECT"), ("tariff_rules", "SELECT"),
        ("trade_products", "INSERT"), ("calculation_snapshots", "INSERT"),
        ("calculation_snapshots", "SELECT"), ("decision_scenarios", "INSERT"),
    }
    assert "GRANT SELECT (id) ON public.calculation_snapshots TO haven_trade_app;" in sql
    assert not re.search(r"\bGRANT [^;]+ TO (?:PUBLIC|anon|authenticated)\b", sql, re.I)



def test_readme_distinguishes_new_database_from_v2_upgrade():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "### 新建数据库初始化" in readme
    assert "### 已有 WeaveAI v2 数据库升级" in readme

    fresh = readme.split("### 新建数据库初始化", 1)[1].split("\n### ", 1)[0]
    upgrade = readme.split("### 已有 WeaveAI v2 数据库升级", 1)[1].split("\n### ", 1)[0]
    assert fresh.index("001_initial_schema.sql") < fresh.index("006_haven_trade_ai.sql")
    assert "只执行尚未应用的迁移" in upgrade
    assert re.search(
        r"^psql\b[^\n]*-v ON_ERROR_STOP=1[^\n]*-f\s+"
        r"backend/database/migrations/006_haven_trade_ai\.sql\s*$",
        upgrade, re.M,
    )
    assert "不要重跑已应用的 001–005" in upgrade
