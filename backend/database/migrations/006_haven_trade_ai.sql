BEGIN;

CREATE TABLE IF NOT EXISTS public.trade_products (
    version bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku text NOT NULL CHECK (btrim(sku) <> ''),
    market text NOT NULL CHECK (market IN ('US', 'EU')),
    profile jsonb NOT NULL CHECK (jsonb_typeof(profile) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS trade_products_sku_market_version_idx
    ON public.trade_products (sku, market, version DESC);

CREATE TABLE IF NOT EXISTS public.tariff_policies (
    policy_id text NOT NULL CHECK (btrim(policy_id) <> ''),
    version text NOT NULL CHECK (btrim(version) <> ''),
    market text NOT NULL CHECK (market IN ('US', 'EU')),
    status text NOT NULL CHECK (status IN ('EFFECTIVE', 'ANNOUNCED', 'DRAFT', 'RISK_SIGNAL', 'EXPIRED')),
    source_url text NOT NULL CHECK (btrim(source_url) <> ''),
    source_authority text NOT NULL CHECK (btrim(source_authority) <> ''),
    effective_from date NOT NULL,
    effective_to date CHECK (effective_to >= effective_from),
    freeze_date date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (policy_id, version)
);

CREATE INDEX IF NOT EXISTS tariff_policies_market_status_dates_idx
    ON public.tariff_policies (market, status, effective_from, effective_to);

CREATE TABLE IF NOT EXISTS public.tariff_rules (
    policy_id text NOT NULL,
    policy_version text NOT NULL,
    position integer NOT NULL CHECK (position >= 0),
    rule jsonb NOT NULL CHECK (jsonb_typeof(rule) = 'object'),
    PRIMARY KEY (policy_id, policy_version, position),
    FOREIGN KEY (policy_id, policy_version) REFERENCES public.tariff_policies (policy_id, version)
);

CREATE TABLE IF NOT EXISTS public.calculation_snapshots (
    id uuid PRIMARY KEY,
    schema_version integer NOT NULL DEFAULT 1 CHECK (schema_version > 0),
    as_of date NOT NULL,
    inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
    policy_versions jsonb NOT NULL CHECK (jsonb_typeof(policy_versions) = 'array'),
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.decision_scenarios (
    snapshot_id uuid PRIMARY KEY REFERENCES public.calculation_snapshots (id),
    baseline_as_of date NOT NULL,
    scenario_as_of date NOT NULL,
    include_announced boolean NOT NULL
);

ALTER TABLE public.trade_products ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tariff_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tariff_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.calculation_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.decision_scenarios ENABLE ROW LEVEL SECURITY;

-- The login used by the backend inherits this role. Keep policy curation separate.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'haven_trade_app') THEN
        CREATE ROLE haven_trade_app NOLOGIN;
    END IF;
END;
$$;

REVOKE ALL ON public.trade_products, public.tariff_policies, public.tariff_rules,
    public.calculation_snapshots, public.decision_scenarios FROM PUBLIC;

-- Supabase can grant these roles access to newly created public tables by default.
DO $$
DECLARE
    api_role text;
BEGIN
    FOR api_role IN
        SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')
    LOOP
        EXECUTE format(
            'REVOKE ALL ON public.trade_products, public.tariff_policies, public.tariff_rules,
            public.calculation_snapshots, public.decision_scenarios FROM %I',
            api_role
        );
    END LOOP;
END;
$$;

GRANT USAGE ON SCHEMA public TO haven_trade_app;
GRANT SELECT ON public.tariff_policies, public.tariff_rules TO haven_trade_app;
GRANT INSERT ON public.trade_products, public.calculation_snapshots, public.decision_scenarios
    TO haven_trade_app;
-- The scenario insert uses RETURNING id on its calculation snapshot.
GRANT SELECT (id) ON public.calculation_snapshots TO haven_trade_app;

DROP POLICY IF EXISTS haven_read_tariff_policies ON public.tariff_policies;
CREATE POLICY haven_read_tariff_policies ON public.tariff_policies
    FOR SELECT TO haven_trade_app USING (true);

DROP POLICY IF EXISTS haven_read_tariff_rules ON public.tariff_rules;
CREATE POLICY haven_read_tariff_rules ON public.tariff_rules
    FOR SELECT TO haven_trade_app USING (true);

DROP POLICY IF EXISTS haven_insert_trade_products ON public.trade_products;
CREATE POLICY haven_insert_trade_products ON public.trade_products
    FOR INSERT TO haven_trade_app WITH CHECK (true);

DROP POLICY IF EXISTS haven_insert_snapshots ON public.calculation_snapshots;
CREATE POLICY haven_insert_snapshots ON public.calculation_snapshots
    FOR INSERT TO haven_trade_app WITH CHECK (true);

DROP POLICY IF EXISTS haven_return_snapshot_id ON public.calculation_snapshots;
CREATE POLICY haven_return_snapshot_id ON public.calculation_snapshots
    FOR SELECT TO haven_trade_app USING (true);

DROP POLICY IF EXISTS haven_insert_scenarios ON public.decision_scenarios;
CREATE POLICY haven_insert_scenarios ON public.decision_scenarios
    FOR INSERT TO haven_trade_app WITH CHECK (true);

COMMIT;
