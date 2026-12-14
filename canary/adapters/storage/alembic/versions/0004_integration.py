"""SAP/Ariba Group middleware integration tables.

Revision ID: 0004_integration
Revises: 0003_cases
Create Date: 2026-12-14
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0004_integration"
down_revision: Union[str, Sequence[str], None] = "0003_cases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "integration_idempotency",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False, unique=True),
        sa.Column("source_system", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("vendor_id", sa.Text(), nullable=False),
        sa.Column("payload_sha256", sa.Text(), nullable=False),
        sa.Column("response_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )

    op.create_table(
        "integration_vendor_status",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("vendor_id", sa.Text(), nullable=False, unique=True),
        sa.Column("vendor_name", sa.Text(), nullable=False),
        sa.Column("source_system", sa.Text(), nullable=False),
        sa.Column("last_event_id", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("last_event_type", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("screening_status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("hit_tier", sa.Text(), server_default=sa.text("'NO_MATCH'"), nullable=False),
        sa.Column("case_reference", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )

    op.create_table(
        "integration_dlq",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("dlq_id", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("source_system", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("vendor_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'DEAD_LETTER'"), nullable=False),
        sa.Column("replayed_at", sa.Text(), nullable=True),
    )

    op.create_table(
        "integration_events_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("source_system", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("vendor_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("delivery_status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("case_reference", sa.Text(), nullable=True),
        sa.Column("details_json", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
    )

    op.execute(
        """
        CREATE TRIGGER trg_integration_events_log_no_update_delete
        BEFORE UPDATE OR DELETE ON integration_events_log
        FOR EACH ROW
        EXECUTE FUNCTION canary_reject_append_only_mutation();
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            GRANT SELECT, INSERT ON TABLE integration_events_log TO canary_app;
            REVOKE UPDATE, DELETE ON TABLE integration_events_log FROM canary_app;
            GRANT SELECT, INSERT ON TABLE integration_idempotency TO canary_app;
            GRANT SELECT, INSERT, UPDATE ON TABLE integration_vendor_status TO canary_app;
            GRANT SELECT, INSERT, UPDATE ON TABLE integration_dlq TO canary_app;
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO canary_app;
        EXCEPTION WHEN undefined_object OR insufficient_privilege THEN
            NULL;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_integration_events_log_no_update_delete ON integration_events_log;")
    op.drop_table("integration_events_log")
    op.drop_table("integration_dlq")
    op.drop_table("integration_vendor_status")
    op.drop_table("integration_idempotency")
