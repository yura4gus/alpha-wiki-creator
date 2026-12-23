BEGIN;

ALTER TABLE public.ledger_holds ADD COLUMN expires_at timestamptz;
CREATE INDEX ledger_holds_expires_idx ON public.ledger_holds (expires_at);

COMMIT;
