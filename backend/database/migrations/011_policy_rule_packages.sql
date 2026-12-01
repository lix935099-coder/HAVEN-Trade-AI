BEGIN;
CREATE TABLE public.trade_policy_packages (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, author_id uuid NOT NULL, author_name text NOT NULL,
 payload jsonb NOT NULL, source_bindings jsonb NOT NULL, content_sha256 text NOT NULL,
 status text NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','IN_REVIEW','PUBLISHED','REJECTED','WITHDRAWN')),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>0), created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id), FOREIGN KEY(workspace_id,author_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE TABLE public.trade_policy_package_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id uuid NOT NULL, package_id uuid NOT NULL,
 actor_id uuid NOT NULL, actor_name text NOT NULL, status text NOT NULL, revision integer NOT NULL,
 note text NOT NULL CHECK(btrim(note)<>''), created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,package_id) REFERENCES public.trade_policy_packages(workspace_id,id),
 FOREIGN KEY(workspace_id,actor_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE OR REPLACE FUNCTION public.haven_policy_package_content_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.id,NEW.workspace_id,NEW.author_id,NEW.author_name,NEW.payload,NEW.source_bindings,NEW.content_sha256,NEW.created_at)
 IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.author_id,OLD.author_name,OLD.payload,OLD.source_bindings,OLD.content_sha256,OLD.created_at)
 THEN RAISE EXCEPTION 'Rule package content is immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER policy_package_content_immutable BEFORE UPDATE ON public.trade_policy_packages
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_package_content_immutable();
CREATE TRIGGER policy_package_no_delete BEFORE DELETE ON public.trade_policy_packages
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE TRIGGER policy_package_events_immutable BEFORE UPDATE OR DELETE ON public.trade_policy_package_events
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
REVOKE ALL ON public.trade_policy_packages,public.trade_policy_package_events FROM PUBLIC;
COMMIT;
