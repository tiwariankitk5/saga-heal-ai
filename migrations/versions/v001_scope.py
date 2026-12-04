"""Adopt and check the shipped bootstrap schema, then add immutable event receipts."""
from alembic import op
import sqlalchemy as sa

revision = "001_scope"
down_revision = None


def upgrade():
    db = op.get_bind()
    service = db.exec_driver_sql("SELECT current_database()").scalar_one()
    required = {"tenants", "memberships", "sagas", "incidents", "evidence", "plans", "approvals", "audit",
                "investigations", "evaluations", "recovery_attempts", "chunks", "documents"} if service == "svc_control" else {
                "records", "operations", "stock", "inbox", "outbox"}
    existing = set(sa.inspect(db).get_table_names())
    if required - existing:
        raise RuntimeError("Bootstrap schema missing tables: "+str(sorted(required-existing)))
    if service == "svc_control":
        op.execute("GRANT UPDATE (state,data) ON documents TO svc_control")
        op.execute("GRANT INSERT, UPDATE (state,data) ON sagas, incidents TO svc_control")
        op.execute("GRANT INSERT ON evidence, plans, approvals TO svc_control")
        op.execute("CREATE TABLE event_receipts (tenant_id uuid NOT NULL REFERENCES tenants(id), id uuid NOT NULL, "
                   "saga_id uuid NOT NULL, body jsonb NOT NULL, PRIMARY KEY(tenant_id,id))")
        op.execute("ALTER TABLE event_receipts ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE event_receipts FORCE ROW LEVEL SECURITY")
        op.execute("CREATE POLICY tenant_scope ON event_receipts USING "
                   "(tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)")
        op.execute("GRANT SELECT, INSERT ON event_receipts TO svc_control")
        op.execute("ALTER TABLE documents ADD CONSTRAINT document_tenant_id UNIQUE(tenant_id,id)")
        op.execute("ALTER TABLE chunks ADD FOREIGN KEY(tenant_id,document_id) REFERENCES documents(tenant_id,id) ON DELETE CASCADE")
        op.execute("CREATE INDEX receipts_saga ON event_receipts(tenant_id,saga_id)")
        for role in ["svc_order","svc_payment","svc_inventory","svc_shipping"]:
            op.execute(f"GRANT SELECT(id) ON tenants TO {role}")


def downgrade():
    raise RuntimeError("Restore the verified database backup before reverting this migration.")
