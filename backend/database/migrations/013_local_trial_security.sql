BEGIN;
CREATE TABLE public.trade_security_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id uuid NOT NULL, actor_id uuid NOT NULL, target_id uuid NOT NULL,
 event_type text NOT NULL CHECK(event_type IN ('PASSWORD_CHANGED','PASSWORD_RESET','ACCOUNT_DISABLED','ACCOUNT_ENABLED')),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,actor_id) REFERENCES public.trade_review_users(workspace_id,id),
 FOREIGN KEY(workspace_id,target_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE TRIGGER trade_security_events_immutable BEFORE UPDATE OR DELETE ON public.trade_security_events
 FOR EACH ROW EXECUTE FUNCTION public.haven_review_event_immutable();
CREATE INDEX trade_security_events_scope ON public.trade_security_events(workspace_id,id DESC);
REVOKE ALL ON public.trade_security_events FROM PUBLIC;

DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='haven_workspace_runtime') THEN
  CREATE ROLE haven_workspace_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 END IF;
END; $$;
GRANT USAGE ON SCHEMA public TO haven_workspace_runtime;

DO $$
DECLARE target_table text; sequence_name text;
BEGIN
 FOREACH target_table IN ARRAY ARRAY[
  'trade_product_identities','trade_products','trade_import_batches','trade_import_batch_keys',
  'calculation_snapshots','trade_local_reviews','trade_review_users','trade_review_sessions',
  'trade_review_login_limits','trade_review_tasks','trade_policy_documents','trade_policy_candidates',
  'trade_policy_source_attempts','trade_policy_candidate_events','trade_policy_packages',
  'trade_policy_package_events','trade_ai_runs','trade_security_events']
 LOOP
  EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',target_table);
  EXECUTE format('CREATE POLICY haven_local_runtime ON public.%I TO haven_workspace_runtime USING (workspace_id=''00000000-0000-0000-0000-000000000001''::uuid) WITH CHECK (workspace_id=''00000000-0000-0000-0000-000000000001''::uuid)',target_table);
  -- Restrictive guard survives accidental membership in another permissive role.
  EXECUTE format('CREATE POLICY haven_local_runtime_boundary ON public.%I AS RESTRICTIVE TO haven_workspace_runtime USING (workspace_id=''00000000-0000-0000-0000-000000000001''::uuid) WITH CHECK (workspace_id=''00000000-0000-0000-0000-000000000001''::uuid)',target_table);
  EXECUTE format('GRANT SELECT,INSERT ON public.%I TO haven_workspace_runtime',target_table);
  IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=target_table AND column_name=CASE WHEN target_table='trade_products' THEN 'version' ELSE 'id' END) THEN
   sequence_name := pg_get_serial_sequence('public.'||target_table,CASE WHEN target_table='trade_products' THEN 'version' ELSE 'id' END);
   IF sequence_name IS NOT NULL THEN
    EXECUTE format('GRANT USAGE,SELECT ON SEQUENCE %s TO haven_workspace_runtime',sequence_name);
   END IF;
  END IF;
 END LOOP;
END; $$;

-- Event scope is inherited from its parent; these two historical tables lack workspace_id.
ALTER TABLE public.trade_review_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY haven_local_runtime ON public.trade_review_events TO haven_workspace_runtime
 USING (EXISTS(SELECT 1 FROM public.trade_review_tasks t WHERE t.id=task_id))
 WITH CHECK (EXISTS(SELECT 1 FROM public.trade_review_tasks t WHERE t.id=task_id));
ALTER TABLE public.trade_local_review_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY haven_local_runtime ON public.trade_local_review_events TO haven_workspace_runtime
 USING (EXISTS(SELECT 1 FROM public.trade_local_reviews r WHERE r.id=review_id))
 WITH CHECK (EXISTS(SELECT 1 FROM public.trade_local_reviews r WHERE r.id=review_id));
GRANT SELECT,INSERT ON public.trade_review_events,public.trade_local_review_events TO haven_workspace_runtime;
GRANT USAGE,SELECT ON SEQUENCE public.trade_review_events_id_seq,public.trade_local_review_events_id_seq TO haven_workspace_runtime;
GRANT UPDATE ON public.trade_import_batches,public.trade_local_reviews,public.trade_review_users,
 public.trade_review_sessions,public.trade_review_login_limits,public.trade_review_tasks,
 public.trade_policy_candidates,public.trade_policy_packages,public.trade_ai_runs TO haven_workspace_runtime;
COMMIT;
