BEGIN;
CREATE TABLE public.trade_ai_runs (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, request_id uuid NOT NULL,
 actor_id uuid NOT NULL, actor_name text NOT NULL, mode text NOT NULL CHECK(mode IN ('offline','model')),
 provider_model text, prompt_version text NOT NULL, input_fingerprint text NOT NULL, inputs jsonb NOT NULL,
 source_context jsonb NOT NULL, status text NOT NULL DEFAULT 'RUNNING' CHECK(status IN ('RUNNING','COMPLETED','FAILED')),
 result jsonb, error_code text, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 UNIQUE(workspace_id,request_id), FOREIGN KEY(workspace_id,actor_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE OR REPLACE FUNCTION public.haven_trade_ai_run_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.status<>'RUNNING' OR ROW(NEW.id,NEW.workspace_id,NEW.request_id,NEW.actor_id,NEW.actor_name,NEW.mode,
 NEW.provider_model,NEW.prompt_version,NEW.input_fingerprint,NEW.inputs,NEW.source_context,NEW.started_at)
 IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.request_id,OLD.actor_id,OLD.actor_name,OLD.mode,
 OLD.provider_model,OLD.prompt_version,OLD.input_fingerprint,OLD.inputs,OLD.source_context,OLD.started_at)
 THEN RAISE EXCEPTION 'AI input and terminal results are immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER trade_ai_run_immutable BEFORE UPDATE ON public.trade_ai_runs
 FOR EACH ROW EXECUTE FUNCTION public.haven_trade_ai_run_immutable();
CREATE TRIGGER trade_ai_run_no_delete BEFORE DELETE ON public.trade_ai_runs
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE INDEX trade_ai_scope_actor ON public.trade_ai_runs(workspace_id,actor_id,started_at DESC);
REVOKE ALL ON public.trade_ai_runs FROM PUBLIC;
COMMIT;
