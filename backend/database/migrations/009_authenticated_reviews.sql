BEGIN;
CREATE TABLE IF NOT EXISTS public.trade_review_users (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, username text NOT NULL,
 display_name text NOT NULL, role text NOT NULL CHECK(role IN ('admin','reviewer','viewer')),
 password_hash text NOT NULL, active boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,username), UNIQUE(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_review_sessions (
 token_hash text PRIMARY KEY, workspace_id uuid NOT NULL, user_id uuid NOT NULL,
 expires_at timestamptz NOT NULL, revoked_at timestamptz,
 FOREIGN KEY(workspace_id,user_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_review_login_limits (
 workspace_id uuid NOT NULL, bucket text NOT NULL, failures integer NOT NULL DEFAULT 0,
 window_start timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(workspace_id,bucket)
);
CREATE TABLE IF NOT EXISTS public.trade_review_tasks (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, product_id uuid NOT NULL, product_version_id bigint NOT NULL,
 snapshot_id uuid NOT NULL, question text NOT NULL CHECK(btrim(question)<>''), problem_codes jsonb NOT NULL,
 policy_fingerprint text NOT NULL, status text NOT NULL DEFAULT 'OPEN'
 CHECK(status IN ('OPEN','ASSIGNED','IN_REVIEW','NEEDS_MORE_INFO','RESOLVED','REOPENED','SUPERSEDED')),
 assignee_id uuid, revision integer NOT NULL DEFAULT 1 CHECK(revision>0), created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,product_id,product_version_id) REFERENCES public.trade_products(workspace_id,product_id,version),
 FOREIGN KEY(workspace_id,snapshot_id) REFERENCES public.calculation_snapshots(workspace_id,id),
 FOREIGN KEY(workspace_id,assignee_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_review_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, task_id uuid NOT NULL REFERENCES public.trade_review_tasks(id),
 actor_id uuid NOT NULL REFERENCES public.trade_review_users(id), actor_name text NOT NULL,
 event_type text NOT NULL CHECK(event_type IN ('CREATED','ASSIGNED','STATUS_CHANGED')),
 status text NOT NULL, note text NOT NULL CHECK(btrim(note)<>''), materials jsonb NOT NULL DEFAULT '[]',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE FUNCTION public.haven_review_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Review events are immutable'; END; $$;
DROP TRIGGER IF EXISTS review_event_immutable ON public.trade_review_events;
CREATE TRIGGER review_event_immutable BEFORE UPDATE OR DELETE ON public.trade_review_events
 FOR EACH ROW EXECUTE FUNCTION public.haven_review_event_immutable();
CREATE OR REPLACE FUNCTION public.haven_review_scope_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.workspace_id,NEW.product_id,NEW.product_version_id,NEW.snapshot_id,NEW.policy_fingerprint,NEW.question,NEW.problem_codes)
 IS DISTINCT FROM ROW(OLD.workspace_id,OLD.product_id,OLD.product_version_id,OLD.snapshot_id,OLD.policy_fingerprint,OLD.question,OLD.problem_codes)
 THEN RAISE EXCEPTION 'Review scope is immutable'; END IF;
 RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS review_scope_immutable ON public.trade_review_tasks;
CREATE TRIGGER review_scope_immutable BEFORE UPDATE ON public.trade_review_tasks
 FOR EACH ROW EXECUTE FUNCTION public.haven_review_scope_immutable();
CREATE INDEX IF NOT EXISTS review_tasks_scope_assignee ON public.trade_review_tasks(workspace_id,assignee_id,created_at);
REVOKE ALL ON public.trade_review_users,public.trade_review_sessions,public.trade_review_login_limits,
 public.trade_review_tasks,public.trade_review_events FROM PUBLIC;
COMMIT;
