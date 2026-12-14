"""Monitoring counterparties, alerts, and append-only batch upload log.

Revision ID: 0002_monitoring_and_batch
Revises: 0001_initial_canary
Create Date: 2026-12-14
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0002_monitoring_and_batch"
down_revision: Union[str, Sequence[str], None] = "0001_initial_canary"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "saved_counterparties",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("query_type", sa.Text(), server_default=sa.text("'organisation'"), nullable=False),
        sa.Column("identifiers_json", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("review_date", sa.Text(), nullable=False),
        sa.Column("last_tier", sa.Text(), server_default=sa.text("'NO_MATCH'"), nullable=False),
        sa.Column("last_record_id", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("last_score", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )

    op.create_table(
        "monitoring_alerts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("counterparty_id", sa.BigInteger(), nullable=False),
        sa.Column("counterparty_name", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("list_change_id", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("previous_tier", sa.Text(), nullable=False),
        sa.Column("new_tier", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False, unique=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'OPEN'"), nullable=False),
    )

    op.create_table(
        "batch_upload_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("batch_id", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )

    op.execute(
        """
        CREATE TRIGGER trg_batch_upload_log_no_update_delete
        BEFORE UPDATE OR DELETE ON batch_upload_log
        FOR EACH ROW
        EXECUTE FUNCTION canary_reject_append_only_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_batch_upload_log_no_update_delete ON batch_upload_log;")
    op.drop_table("batch_upload_log")
    op.drop_table("monitoring_alerts")
    op.drop_table("saved_counterparties")
