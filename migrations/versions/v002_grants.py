"""Keep immutable recovery bindings and revocations in the database that owns the effect."""
from alembic import op

revision = "002_grants"
down_revision = "001_scope"


def upgrade():
    db = op.get_bind()
    role = db.exec_driver_sql("SELECT current_database()").scalar_one()
    if role == "svc_control":
        op.execute("ALTER TABLE sagas DROP CONSTRAINT sagas_pkey")
        op.execute("ALTER TABLE sagas ADD PRIMARY KEY(tenant_id,id)")
        return
    if role not in {"svc_order","svc_payment","svc_inventory","svc_shipping"}:
        raise RuntimeError("unexpected database")
    op.execute("CREATE TABLE recovery_grants(tenant_id uuid NOT NULL, plan_id uuid NOT NULL, operation_id uuid NOT NULL, "
               "plan_hash text NOT NULL, proposal jsonb NOT NULL, approver jsonb NOT NULL, expires_at timestamptz NOT NULL, "
               "revoked_at timestamptz, PRIMARY KEY(tenant_id,plan_id), UNIQUE(tenant_id,operation_id))")
    op.execute("ALTER TABLE recovery_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE recovery_grants FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_scope ON recovery_grants USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)")
    op.execute(f"GRANT SELECT,INSERT,UPDATE(revoked_at) ON recovery_grants TO {role}")
    op.execute(f"GRANT UPDATE(state,version,data) ON records TO {role}")


def downgrade():
    raise RuntimeError("Restore the verified pre-migration backup.")
