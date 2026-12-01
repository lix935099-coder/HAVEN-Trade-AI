BEGIN;
CREATE TABLE IF NOT EXISTS public.trade_local_reviews (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    product_id uuid NOT NULL,
    product_version_id bigint NOT NULL,
    snapshot_id uuid NOT NULL UNIQUE,
    policy_fingerprint text NOT NULL,
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','NEEDS_MORE_INFO','RECORDED','REOPENED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (workspace_id, product_id, product_version_id)
        REFERENCES public.trade_products(workspace_id, product_id, version),
    FOREIGN KEY (workspace_id, snapshot_id)
        REFERENCES public.calculation_snapshots(workspace_id, id)
);
CREATE TABLE IF NOT EXISTS public.trade_local_review_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    review_id uuid NOT NULL REFERENCES public.trade_local_reviews(id),
    actor text NOT NULL CHECK (actor = 'local-operator'),
    status text NOT NULL CHECK (status IN ('OPEN','NEEDS_MORE_INFO','RECORDED','REOPENED')),
    note text NOT NULL CHECK (btrim(note) <> ''),
    source_refs jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(source_refs) = 'array'),
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON public.trade_local_reviews, public.trade_local_review_events FROM PUBLIC;
COMMIT;
