BEGIN;

CREATE TABLE public.ledger_accounts (
  id text PRIMARY KEY,
  tenant_id text NOT NULL,
  asset text NOT NULL,
  balance_minor bigint NOT NULL,
  CONSTRAINT ledger_accounts_balance_check CHECK (balance_minor >= 0)
);

CREATE TABLE public.ledger_batches (
  id text PRIMARY KEY,
  tenant_id text NOT NULL,
  idempotency_key text NOT NULL
);

CREATE TABLE public.ledger_postings (
  id text PRIMARY KEY,
  tenant_id text NOT NULL,
  idempotency_key text NOT NULL,
  batch_id text NOT NULL,
  account_id text NOT NULL,
  amount_minor bigint NOT NULL,
  CONSTRAINT ledger_postings_amount_positive CHECK (amount_minor > 0),
  CONSTRAINT ledger_postings_batch_fk FOREIGN KEY (batch_id) REFERENCES public.ledger_batches(id),
  CONSTRAINT ledger_postings_account_fk FOREIGN KEY (account_id) REFERENCES public.ledger_accounts(id)
);

CREATE TABLE public.ledger_holds (
  id text PRIMARY KEY,
  tenant_id text NOT NULL,
  account_id text NOT NULL,
  amount_minor bigint NOT NULL,
  state text NOT NULL,
  CONSTRAINT ledger_holds_amount_positive CHECK (amount_minor > 0),
  CONSTRAINT ledger_holds_account_fk FOREIGN KEY (account_id) REFERENCES public.ledger_accounts(id)
);

CREATE UNIQUE INDEX ledger_postings_idempotency_uq
  ON public.ledger_postings (tenant_id, idempotency_key);

CREATE FUNCTION public.x2b_post_ledger(
  p_tenant_id text,
  p_batch_id text,
  p_idempotency_key text,
  p_amount_minor bigint
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
BEGIN
  RETURN 'ok';
END
$fn$;

CREATE FUNCTION public.x2b_writer_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
  RETURN NEW;
END
$guard$;

CREATE TRIGGER ledger_postings_writer_guard
  BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.ledger_postings
  FOR EACH STATEMENT EXECUTE FUNCTION public.x2b_writer_guard();

CREATE TRIGGER ledger_holds_writer_guard
  BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.ledger_holds
  FOR EACH STATEMENT EXECUTE FUNCTION public.x2b_writer_guard();

ALTER TABLE public.ledger_postings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ledger_holds ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.ledger_accounts, public.ledger_batches, public.ledger_postings, public.ledger_holds
  FROM PUBLIC, x2b_financial_app;
GRANT SELECT ON TABLE public.ledger_postings TO x2b_financial_app;
REVOKE ALL ON FUNCTION public.x2b_post_ledger(text,text,text,bigint) FROM PUBLIC, x2b_financial_app;
GRANT EXECUTE ON FUNCTION public.x2b_post_ledger(text,text,text,bigint) TO x2b_financial_app;

COMMIT;
