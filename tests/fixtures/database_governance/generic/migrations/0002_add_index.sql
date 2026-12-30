BEGIN;

ALTER TABLE public.accounts ADD COLUMN display_name text;
CREATE INDEX accounts_tenant_status_idx ON public.accounts (tenant_id, status);

COMMIT;
