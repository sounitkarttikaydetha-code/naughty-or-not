"""Append-only light case handling tables and triggers.

Revision ID: 0003_cases
Revises: 0002_monitoring_and_batch
Create Date: 2026-12-14
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0003_cases"
down_revision: Union[str, Sequence[str], None] = "0002_monitoring_and_batch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPEND_ONLY_CASE_TABLES = ("cases", "case_history", "case_attachments")


def upgrade() -> None:
    op.create_table(
        "cases",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("opened_by", sa.Text(), nullable=False),
        sa.Column("origin_type", sa.Text(), nullable=False),
        sa.Column("alert_id", sa.BigInteger(), nullable=True),
        sa.Column("screening_log_id", sa.BigInteger(), nullable=True),
        sa.Column("subject_name", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("record_id", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("hit_tier", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("notes", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    op.create_table(
        "case_history",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("disposition", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("details_json", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
    )

    op.create_table(
        "case_attachments",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Text(), nullable=False),
        sa.Column("attachment_id", sa.Text(), nullable=False, unique=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("uploaded_by", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), server_default=sa.text("'application/octet-stream'"), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    op.create_index("idx_case_history_case_id", "case_history", ["case_id", "id"])
    op.create_index("idx_case_attachments_case_id", "case_attachments", ["case_id", "id"])

    for tbl in APPEND_ONLY_CASE_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{tbl}_no_update_delete
            BEFORE UPDATE OR DELETE ON {tbl}
            FOR EACH ROW
            EXECUTE FUNCTION canary_reject_append_only_mutation();
            """
        )
        op.execute(
            f"""
            DO $$
            BEGIN
                GRANT SELECT, INSERT ON TABLE {tbl} TO canary_app;
                REVOKE UPDATE, DELETE ON TABLE {tbl} FROM canary_app;
            EXCEPTION WHEN undefined_object OR insufficient_privilege THEN
                NULL;
            END
            $$;
            """
        )
    op.execute(
        """
        DO $$
        BEGIN
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO canary_app;
        EXCEPTION WHEN undefined_object OR insufficient_privilege THEN
            NULL;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in reversed(APPEND_ONLY_CASE_TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_update_delete ON {tbl};")
    op.drop_index("idx_case_attachments_case_id", table_name="case_attachments")
    op.drop_index("idx_case_history_case_id", table_name="case_history")
    for tbl in reversed(APPEND_ONLY_CASE_TABLES):
        op.drop_table(tbl)
