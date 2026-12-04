#!/bin/bash
set -euo pipefail
for svc in control order payment inventory shipping; do
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -v name="svc_$svc" -v pw="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE :"name" LOGIN PASSWORD :'pw' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE :"name";
REVOKE CONNECT ON DATABASE :"name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"name" TO :"name";
SQL
  schema=/schemas/schema.sql
  [ "$svc" != control ] || schema=/schemas/control.sql
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "svc_$svc" -f "$schema"
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "svc_$svc" -v role="svc_$svc" <<'SQL'
GRANT USAGE ON SCHEMA public TO :"role";
SELECT format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY; ALTER TABLE %I FORCE ROW LEVEL SECURITY; CREATE POLICY tenant_scope ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),)::uuid) WITH CHECK (tenant_id = nullif(current_setting(app.tenant_id,true),)::uuid); GRANT SELECT,INSERT,UPDATE ON %I TO %I;', table_name,table_name,table_name,table_name, :'role') FROM information_schema.columns WHERE table_schema='public' AND column_name='tenant_id' \gexec
SQL
done
