BEGIN;
-- PostgreSQL SELECT FOR UPDATE needs UPDATE on at least one column.
-- Linked product rows remain immutable under the existing trigger.
GRANT UPDATE(version) ON public.trade_products TO haven_workspace_runtime;
COMMIT;
