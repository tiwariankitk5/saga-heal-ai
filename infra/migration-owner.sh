#!/bin/bash
# A one-time administrative step for databases bootstrapped before Alembic.
set -euo pipefail
admin=(psql -X -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}")
"${admin[@]}" -d postgres -v pw="$MIGRATION_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE saga_migrator LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='saga_migrator') \gexec
SQL
for svc in control order payment inventory shipping; do
  "${admin[@]}" -d "svc_$svc" -v name="svc_$svc" <<'SQL'
GRANT CONNECT ON DATABASE :"name" TO saga_migrator;
GRANT USAGE, CREATE ON SCHEMA public TO saga_migrator;
SELECT format('ALTER TABLE public.%I OWNER TO saga_migrator',tab.relname)
FROM pg_class tab JOIN pg_namespace ns ON ns.oid=tab.relnamespace
WHERE ns.nspname='public' AND tab.relkind='r' AND tab.relowner='postgres'::regrole \gexec
SQL
done
