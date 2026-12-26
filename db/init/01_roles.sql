-- Runs once on first container initialization.
-- Creates the separate read-only role used to execute submitted SELECT queries.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qtb_readonly') THEN
        CREATE ROLE qtb_readonly LOGIN PASSWORD 'readonly_pass';
    END IF;
END
$$;

ALTER ROLE qtb_readonly SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE timebomb TO qtb_readonly;
GRANT USAGE ON SCHEMA public TO qtb_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO qtb_readonly;
