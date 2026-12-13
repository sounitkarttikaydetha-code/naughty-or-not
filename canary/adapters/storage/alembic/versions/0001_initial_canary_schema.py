"""Initial Canary v2 PostgreSQL schema with append-only roles and triggers.

Revision ID: 0001_initial_canary
Revises:
Create Date: 2026-12-13
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_canary"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPEND_ONLY_TABLES = (
    "screening_log",
    "screening_hits",
    "ownership_checks",
    "ownership_parties",
    "ownership_audit_log",
    "source_events",
    "manual_checks",
)


def upgrade() -> None:
    op.create_table(
        "screening_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("auth_provider", sa.Text(), server_default=sa.text("'oidc'"), nullable=False),
        sa.Column("mode", sa.Text(), server_default=sa.text("'screened'"), nullable=False),
        sa.Column("search_type", sa.Text(), server_default=sa.text("'organisation'"), nullable=False),
        sa.Column("inputs", sa.Text(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("list_dates_json", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
    )

    op.create_table(
        "screening_hits",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("log_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("tier", sa.Text(), server_default=sa.text("'NO_MATCH'"), nullable=False),
        sa.Column("score", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("matched_name", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("primary_name", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("reason_code", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("is_top_hit", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )

    op.create_table(
        "ownership_checks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("target_name", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'Prepared'"), nullable=False),
        sa.Column("prepared_by", sa.Text(), nullable=False),
        sa.Column("prepared_at", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("prepared_record", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("ofac_verdict", sa.Text(), nullable=True),
        sa.Column("holdings_json", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
    )

    op.create_table(
        "ownership_parties",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("check_id", sa.BigInteger(), nullable=False),
        sa.Column("party_name", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), server_default=sa.text("'company'"), nullable=False),
        sa.Column("direct_pct", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("effective_pct", sa.Float(), server_default=sa.text("0.0"), nullable=False),
        sa.Column("is_blocked", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("blocked_source", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("disposition", sa.Text(), server_default=sa.text("'Unresolved'"), nullable=False),
    )

    op.create_table(
        "ownership_audit_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("check_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("from_status", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("to_status", sa.Text(), nullable=False),
        sa.Column("comment", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    op.create_table(
        "source_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("content_hash", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    op.create_table(
        "manual_checks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("entity_name", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("comment", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("report_file_name", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    op.create_table(
        "batch_screening_log",
        sa.Column("batch_id", sa.Text(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'COMPLETED'"), nullable=False),
        sa.Column("total_items", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("results_json", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
    )

    op.create_table(
        "records",
        sa.Column("source_id", sa.Text(), primary_key=True),
        sa.Column("record_id", sa.Text(), primary_key=True),
        sa.Column("primary_name", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("payload_json", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("updated_at", sa.Text(), server_default=sa.text("''"), nullable=False),
    )

    # Append-only trigger function (PostgreSQL)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION canary_reject_append_only_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'append-only: % cannot be updated or deleted', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    for tbl in APPEND_ONLY_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{tbl}_no_update_delete
            BEFORE UPDATE OR DELETE ON {tbl}
            FOR EACH ROW
            EXECUTE FUNCTION canary_reject_append_only_mutation();
            """
        )

    # Create non-privileged app role if permitted and revoke UPDATE/DELETE on append-only tables
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'canary_app') THEN
                CREATE ROLE canary_app NOLOGIN;
            END IF;
        EXCEPTION WHEN insufficient_privilege THEN
            NULL;
        END
        $$;
        """
    )
    for tbl in APPEND_ONLY_TABLES:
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
            GRANT SELECT, INSERT, UPDATE ON TABLE batch_screening_log TO canary_app;
            GRANT SELECT, INSERT, UPDATE ON TABLE records TO canary_app;
        EXCEPTION WHEN undefined_object OR insufficient_privilege THEN
            NULL;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in reversed(APPEND_ONLY_TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_update_delete ON {tbl};")
    op.execute("DROP FUNCTION IF EXISTS canary_reject_append_only_mutation();")
    op.drop_table("records")
    op.drop_table("batch_screening_log")
    for tbl in reversed(APPEND_ONLY_TABLES):
        op.drop_table(tbl)
