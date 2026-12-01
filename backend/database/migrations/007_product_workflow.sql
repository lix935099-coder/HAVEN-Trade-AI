BEGIN;

-- Additive local pilot schema. No legacy ownership inference or JSON rewrites.
CREATE TABLE public.trade_product_identities (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    shop_key text NOT NULL CHECK (btrim(shop_key) <> ''),
    seller_sku text NOT NULL CHECK (btrim(seller_sku) <> ''),
    sku_key text NOT NULL CHECK (btrim(sku_key) <> ''),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, shop_key, sku_key),
    UNIQUE (workspace_id, shop_key, id)
);

CREATE TABLE public.trade_import_batches (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    shop_key text NOT NULL CHECK (btrim(shop_key) <> ''),
    file_sha256 text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key text CHECK (btrim(idempotency_key) <> ''),
    row_results jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(row_results) = 'array'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, shop_key, file_sha256),
    UNIQUE (workspace_id, shop_key, idempotency_key),
    UNIQUE (workspace_id, shop_key, id)
);

-- Every supplied key stays reserved, including keys supplied on file replay.
CREATE TABLE public.trade_import_batch_keys (
    workspace_id uuid NOT NULL,
    shop_key text NOT NULL,
    idempotency_key text NOT NULL CHECK (btrim(idempotency_key) <> ''),
    batch_id uuid NOT NULL,
    PRIMARY KEY (workspace_id, shop_key, idempotency_key),
    FOREIGN KEY (workspace_id, shop_key, batch_id)
        REFERENCES public.trade_import_batches (workspace_id, shop_key, id)
);

ALTER TABLE public.trade_products
    ADD COLUMN workspace_id uuid,
    ADD COLUMN shop_key text,
    ADD COLUMN product_id uuid,
    ADD COLUMN destination_key text,
    ADD COLUMN business_version_no integer,
    ADD COLUMN profile_sha256 text,
    ADD COLUMN import_batch_id uuid,
    ADD COLUMN source_row integer,
    ADD CONSTRAINT trade_product_link_complete CHECK (
        (product_id IS NULL AND workspace_id IS NULL AND shop_key IS NULL
            AND destination_key IS NULL AND business_version_no IS NULL
            AND profile_sha256 IS NULL AND import_batch_id IS NULL AND source_row IS NULL)
        OR (product_id IS NOT NULL AND workspace_id IS NOT NULL AND shop_key IS NOT NULL
            AND destination_key IS NOT NULL AND business_version_no IS NOT NULL
            AND business_version_no > 0 AND profile_sha256 IS NOT NULL
            AND profile_sha256 ~ '^[0-9a-f]{64}$'
            AND ((market = 'US' AND destination_key = 'US')
                OR (market = 'EU' AND destination_key ~ '^EU:[A-Z]{2}$'
                    AND profile->>'eu_member_state' IS NOT NULL
                    AND destination_key = 'EU:' || (profile->>'eu_member_state'))))
    ),
    ADD CONSTRAINT trade_product_import_pair CHECK (
        (import_batch_id IS NULL AND source_row IS NULL)
        OR (import_batch_id IS NOT NULL AND source_row IS NOT NULL AND source_row > 0)),
    ADD CONSTRAINT trade_product_identity_fk FOREIGN KEY (workspace_id, shop_key, product_id)
        REFERENCES public.trade_product_identities (workspace_id, shop_key, id),
    ADD CONSTRAINT trade_product_batch_fk FOREIGN KEY (workspace_id, shop_key, import_batch_id)
        REFERENCES public.trade_import_batches (workspace_id, shop_key, id),
    ADD CONSTRAINT trade_product_business_version_unique UNIQUE (product_id, destination_key, business_version_no),
    ADD CONSTRAINT trade_product_snapshot_target UNIQUE (workspace_id, product_id, version);

CREATE INDEX trade_products_current_idx
    ON public.trade_products (workspace_id, shop_key, product_id, destination_key, business_version_no DESC)
    WHERE product_id IS NOT NULL;

ALTER TABLE public.calculation_snapshots
    ADD COLUMN workspace_id uuid,
    ADD COLUMN product_id uuid,
    ADD COLUMN product_version_id bigint,
    ADD COLUMN source_snapshot_id uuid,
    ADD COLUMN source_relation text,
    ADD CONSTRAINT trade_snapshot_link_complete CHECK (
        (workspace_id IS NULL AND product_id IS NULL AND product_version_id IS NULL)
        OR (workspace_id IS NOT NULL AND product_id IS NOT NULL AND product_version_id IS NOT NULL)),
    ADD CONSTRAINT trade_snapshot_source_pair CHECK (
        (source_snapshot_id IS NULL AND source_relation IS NULL)
        OR (source_snapshot_id IS NOT NULL AND source_relation IS NOT NULL
            AND btrim(source_relation) <> '' AND workspace_id IS NOT NULL AND source_snapshot_id <> id)),
    ADD CONSTRAINT trade_snapshot_version_fk FOREIGN KEY (workspace_id, product_id, product_version_id)
        REFERENCES public.trade_products (workspace_id, product_id, version),
    ADD CONSTRAINT trade_snapshot_workspace_target UNIQUE (workspace_id, id),
    ADD CONSTRAINT trade_snapshot_source_fk FOREIGN KEY (workspace_id, source_snapshot_id)
        REFERENCES public.calculation_snapshots (workspace_id, id);

CREATE INDEX trade_snapshots_product_idx
    ON public.calculation_snapshots (workspace_id, product_id, created_at DESC)
    WHERE product_id IS NOT NULL;

-- Linked rows are append-only even when the pilot uses a table owner.
CREATE FUNCTION public.haven_preserve_linked_record() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.product_id IS NOT NULL THEN
        RAISE EXCEPTION 'linked product versions and snapshots are immutable' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trade_product_immutable BEFORE UPDATE OR DELETE ON public.trade_products
    FOR EACH ROW EXECUTE FUNCTION public.haven_preserve_linked_record();
CREATE TRIGGER trade_snapshot_immutable BEFORE UPDATE OR DELETE ON public.calculation_snapshots
    FOR EACH ROW EXECUTE FUNCTION public.haven_preserve_linked_record();

ALTER TABLE public.trade_product_identities ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.trade_import_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.trade_import_batch_keys ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.trade_product_identities, public.trade_import_batches, public.trade_import_batch_keys FROM PUBLIC;
DO $$
DECLARE api_role text;
BEGIN
    FOR api_role IN SELECT rolname FROM pg_roles
        WHERE rolname IN ('anon', 'authenticated', 'service_role', 'haven_trade_app')
    LOOP
        EXECUTE format('REVOKE ALL ON public.trade_product_identities, public.trade_import_batches, public.trade_import_batch_keys FROM %I', api_role);
    END LOOP;
END;
$$;
-- Deliberately no new grants under 006's permissive policies. This pilot uses
-- a dedicated local owner. Authentication/workspace RLS need a separate rollout.
COMMIT;
