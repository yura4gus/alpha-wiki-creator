-- Fixture SQL schema, migration and function.
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    status TEXT NOT NULL
);

CREATE OR REPLACE FUNCTION order_count()
RETURNS INTEGER
LANGUAGE SQL
AS $$ SELECT COUNT(*)::INTEGER FROM orders $$;
