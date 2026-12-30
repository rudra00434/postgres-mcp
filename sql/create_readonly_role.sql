-- The role is the real security boundary. Run as a superuser, once per database:
--   psql -d mydb -v password='use-a-long-random-password' -f sql/create_readonly_role.sql

CREATE ROLE mcp_readonly LOGIN PASSWORD :'password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 5;

ALTER ROLE mcp_readonly SET default_transaction_read_only = on;
ALTER ROLE mcp_readonly SET statement_timeout = '10s';
ALTER ROLE mcp_readonly SET temp_file_limit = '256MB';  -- needs superuser

SELECT format('GRANT CONNECT ON DATABASE %I TO mcp_readonly', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO mcp_readonly;

-- Grant only what Claude should see. Replace with per-table grants for sensitive data.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO mcp_readonly;
-- Covers only future tables created by the user running this line.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO mcp_readonly;
