BEGIN;

CREATE TABLE public.accounts (
  id text PRIMARY KEY,
  tenant_id text NOT NULL,
  email text NOT NULL,
  status text NOT NULL CHECK (status = 'active' OR status = 'disabled')
);

COMMIT;
