#!/bin/bash
set -euo pipefail
admin=(psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER")
for svc in control order payment inventory shipping; do
  pw_var="${svc^^}_DB_PASSWORD"
  role="svc_$svc"
  "${admin[@]}" -d postgres -v name="$role" -v pw="${!pw_var}" <<'SQL'
CREATE ROLE :"name" LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE :"name";
REVOKE ALL ON DATABASE :"name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"name" TO :"name";
SQL
  schema=/schemas/schema.sql
  [ "$svc" != control ] || schema=/schemas/control.sql
  "${admin[@]}" -d "$role" -f "$schema"
  "${admin[@]}" -d "$role" -v role="$role" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"role";
SELECT format($ddl$
 ALTER TABLE %1$I ENABLE ROW LEVEL SECURITY;
 ALTER TABLE %1$I FORCE ROW LEVEL SECURITY;
 CREATE POLICY tenant_scope ON %1$I
 USING (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid);
$ddl$, table_name)
FROM information_schema.columns WHERE table_schema='public' AND column_name='tenant_id' \gexec
SQL
  if [ "$svc" = control ]; then
    "${admin[@]}" -d "$role" <<'SQL'
GRANT SELECT ON ALL TABLES IN SCHEMA public TO svc_control;
GRANT INSERT ON audit, investigations, documents, chunks TO svc_control;
GRANT DELETE ON documents TO svc_control;
SQL
  else
    "${admin[@]}" -d "$role" -v role="$role" <<'SQL'
GRANT SELECT, INSERT ON records, operations, outbox, inbox TO :"role";
GRANT UPDATE (sent_at) ON outbox TO :"role";
GRANT SELECT, UPDATE (available) ON stock TO :"role";
SQL
    "${admin[@]}" -d svc_control -v role="$role" <<'SQL'
GRANT CONNECT ON DATABASE svc_control TO :"role";
GRANT USAGE ON SCHEMA public TO :"role";
GRANT SELECT ON memberships TO :"role";
SQL
  fi
done
"${admin[@]}" -d postgres -v pw="$TEMPORAL_PASSWORD" <<'SQL'
CREATE ROLE temporal LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE temporal OWNER temporal;
CREATE DATABASE temporal_visibility OWNER temporal;
REVOKE ALL ON DATABASE temporal, temporal_visibility FROM PUBLIC;
SQL

bash /schemas/migration-owner.sh
