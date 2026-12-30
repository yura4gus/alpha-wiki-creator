BEGIN;

ALTER TABLE public.notes DROP COLUMN legacy_note;

COMMIT;
