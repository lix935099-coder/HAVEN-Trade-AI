BEGIN;

ALTER TABLE public.trade_ai_runs
 DROP CONSTRAINT trade_ai_runs_status_check,
 ADD CONSTRAINT trade_ai_runs_status_check CHECK(status IN ('QUEUED','RUNNING','COMPLETED','FAILED')),
 ALTER COLUMN status SET DEFAULT 'QUEUED',
 ADD COLUMN phase text CHECK(phase IN ('PREPARING','ANALYZING')),
 ADD COLUMN run_deadline timestamptz;

CREATE OR REPLACE FUNCTION public.haven_trade_ai_run_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.id,NEW.workspace_id,NEW.request_id,NEW.actor_id,NEW.actor_name,NEW.mode,
        NEW.provider_model,NEW.prompt_version,NEW.input_fingerprint,NEW.inputs,NEW.started_at)
    IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.request_id,OLD.actor_id,OLD.actor_name,OLD.mode,
        OLD.provider_model,OLD.prompt_version,OLD.input_fingerprint,OLD.inputs,OLD.started_at)
 OR NOT ((OLD.status='QUEUED' AND NEW.status IN ('RUNNING','FAILED'))
     OR (OLD.status='RUNNING' AND NEW.status IN ('RUNNING','COMPLETED','FAILED')))
 OR (OLD.status='RUNNING' AND NEW.run_deadline IS DISTINCT FROM OLD.run_deadline)
 OR (NEW.source_context IS DISTINCT FROM OLD.source_context AND
     NOT (OLD.status='RUNNING' AND OLD.phase IS NOT DISTINCT FROM 'PREPARING'
         AND NEW.phase IS NOT DISTINCT FROM 'ANALYZING' AND NEW.status='RUNNING'))
 THEN RAISE EXCEPTION 'AI input and terminal results are immutable'; END IF;
 RETURN NEW;
END; $$;

CREATE INDEX trade_ai_queue_order ON public.trade_ai_runs(workspace_id,started_at,id)
 WHERE status='QUEUED';
CREATE INDEX trade_ai_running_deadline ON public.trade_ai_runs(workspace_id,run_deadline)
 WHERE status='RUNNING';
COMMIT;
