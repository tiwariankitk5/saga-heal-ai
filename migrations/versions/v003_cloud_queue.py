"""Grant only the permissions required for persistent cloud recovery jobs."""
from alembic import op

revision = "003_cloud_queue"
down_revision = "002_grants"


def upgrade():
    database = op.get_bind().exec_driver_sql("SELECT current_database()").scalar_one()
    if database == "svc_control":
        op.execute("GRANT INSERT, UPDATE (state,data) ON recovery_attempts TO svc_control")
    elif database not in {"svc_order", "svc_payment", "svc_inventory", "svc_shipping"}:
        raise RuntimeError("unexpected database")


def downgrade():
    database = op.get_bind().exec_driver_sql("SELECT current_database()").scalar_one()
    if database == "svc_control":
        op.execute("REVOKE INSERT, UPDATE (state,data) ON recovery_attempts FROM svc_control")
