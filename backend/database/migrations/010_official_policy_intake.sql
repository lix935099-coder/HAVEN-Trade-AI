BEGIN;
CREATE TABLE IF NOT EXISTS public.trade_policy_documents (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, source_id text NOT NULL,
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'), filename text NOT NULL,
 final_url text NOT NULL, content_type text NOT NULL, byte_length integer NOT NULL CHECK(byte_length>=0),
 retrieved_at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,source_id,sha256), UNIQUE(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_policy_candidates (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, document_id uuid NOT NULL,
 candidate_key text NOT NULL, parser_version text NOT NULL, payload jsonb NOT NULL,
 review_status text NOT NULL DEFAULT 'DRAFT' CHECK(review_status IN ('DRAFT','SOURCE_CHECKED','REJECTED')),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>0), created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,document_id) REFERENCES public.trade_policy_documents(workspace_id,id),
 UNIQUE(document_id,parser_version,candidate_key), UNIQUE(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_policy_source_attempts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id uuid NOT NULL, source_id text NOT NULL,
 status text NOT NULL CHECK(status IN ('CAPTURED','PARSE_FAILED','UNAVAILABLE')),
 document_id uuid, error_code text, retrieved_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,document_id) REFERENCES public.trade_policy_documents(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS public.trade_policy_candidate_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id uuid NOT NULL, candidate_id uuid NOT NULL,
 actor_id uuid NOT NULL, actor_name text NOT NULL, status text NOT NULL CHECK(status IN ('SOURCE_CHECKED','REJECTED')),
 revision integer NOT NULL, document_sha256 text NOT NULL, note text NOT NULL CHECK(btrim(note)<>''),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,candidate_id) REFERENCES public.trade_policy_candidates(workspace_id,id),
 FOREIGN KEY(workspace_id,actor_id) REFERENCES public.trade_review_users(workspace_id,id)
);
CREATE OR REPLACE FUNCTION public.haven_policy_source_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Official source history is immutable'; END; $$;
CREATE TRIGGER policy_document_immutable BEFORE UPDATE OR DELETE ON public.trade_policy_documents
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE TRIGGER policy_attempt_immutable BEFORE UPDATE OR DELETE ON public.trade_policy_source_attempts
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE TRIGGER policy_event_immutable BEFORE UPDATE OR DELETE ON public.trade_policy_candidate_events
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE OR REPLACE FUNCTION public.haven_policy_candidate_scope_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.id,NEW.workspace_id,NEW.document_id,NEW.candidate_key,NEW.parser_version,NEW.payload,NEW.created_at)
 IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.document_id,OLD.candidate_key,OLD.parser_version,OLD.payload,OLD.created_at)
 THEN RAISE EXCEPTION 'Policy candidate content is immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER policy_candidate_scope_immutable BEFORE UPDATE ON public.trade_policy_candidates
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_candidate_scope_immutable();
CREATE TRIGGER policy_candidate_no_delete BEFORE DELETE ON public.trade_policy_candidates
 FOR EACH ROW EXECUTE FUNCTION public.haven_policy_source_immutable();
CREATE INDEX IF NOT EXISTS policy_attempt_source ON public.trade_policy_source_attempts(workspace_id,source_id,id DESC);
REVOKE ALL ON public.trade_policy_documents,public.trade_policy_candidates,public.trade_policy_source_attempts,
 public.trade_policy_candidate_events FROM PUBLIC;
COMMIT;
