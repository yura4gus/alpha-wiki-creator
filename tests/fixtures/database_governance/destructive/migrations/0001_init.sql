BEGIN;

CREATE TABLE public.notes (
  id text PRIMARY KEY,
  account_id text NOT NULL,
  legacy_note text
);

COMMIT;
