BEGIN;

ALTER TABLE public.accounts ADD COLUMN display_name text;
CREATE INDEX accounts_display_name_idx ON public.accounts (display_name);

COMMIT;
