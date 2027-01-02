-- First boot of this dedicated Compose volume only. The schema owner runs
-- the installer later, so grants apply to future objects in this schema.
\getenv runner_password FLOWPILOT_PG_PASSWORD
BEGIN;
CREATE ROLE job_runner LOGIN PASSWORD :'runner_password';
CREATE SCHEMA leasequeue;
GRANT USAGE ON SCHEMA leasequeue TO job_runner;
ALTER DEFAULT PRIVILEGES IN SCHEMA leasequeue GRANT SELECT, INSERT, UPDATE ON TABLES TO job_runner;
ALTER DEFAULT PRIVILEGES IN SCHEMA leasequeue GRANT USAGE ON SEQUENCES TO job_runner;
COMMIT;
