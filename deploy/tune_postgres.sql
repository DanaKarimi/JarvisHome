-- ============================================================================
-- Jarvis PostgreSQL + pgvector Tuning Script for 4GB RAM + HDD Ubuntu Server
-- Run via: sudo -u postgres psql -f ~/jarvis/deploy/tune_postgres.sql
-- followed by: sudo systemctl reload postgresql
-- ============================================================================

ALTER SYSTEM SET shared_buffers = '512MB';
ALTER SYSTEM SET effective_cache_size = '1536MB';
ALTER SYSTEM SET work_mem = '8MB';
ALTER SYSTEM SET maintenance_work_mem = '128MB';
ALTER SYSTEM SET random_page_cost = 4.0;
ALTER SYSTEM SET checkpoint_completion_target = 0.9;
ALTER SYSTEM SET wal_buffers = '16MB';
ALTER SYSTEM SET max_connections = 50;

SELECT pg_reload_conf();
