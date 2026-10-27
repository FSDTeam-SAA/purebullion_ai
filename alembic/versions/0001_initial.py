"""initial schema: conversations, append-only messages, content items, knowledge base

Revision ID: 0001_initial
Revises:
Create Date: 2026-10-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ai"
EMBEDDING_DIMENSIONS = 1536


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", sa.String(128), nullable=False),
        _created_at(),
        schema=SCHEMA,
    )
    op.create_index("ix_conversations_user_id", "conversations", ["user_id"], schema=SCHEMA)

    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.conversations.id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("model_output", sa.Text),
        sa.Column("tool_calls", postgresql.JSONB),
        sa.Column("tool_results", postgresql.JSONB),
        sa.Column("model", sa.String(128)),
        sa.Column("prompt_name", sa.String(64)),
        sa.Column("prompt_version", sa.String(32)),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.Column("guardrail_flags", postgresql.JSONB),
        sa.Column("disclaimer_version", sa.String(64)),
        _created_at(),
        schema=SCHEMA,
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"], schema=SCHEMA)

    # Audit log is append-only (AGENTS.md §6.6): reject UPDATE / DELETE / TRUNCATE at the DB level.
    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.messages_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ai.messages is append-only';
        END;
        $$;
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER messages_no_update_delete
        BEFORE UPDATE OR DELETE ON {SCHEMA}.messages
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.messages_append_only();
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER messages_no_truncate
        BEFORE TRUNCATE ON {SCHEMA}.messages
        FOR EACH STATEMENT EXECUTE FUNCTION {SCHEMA}.messages_append_only();
        """
    )

    op.create_table(
        "content_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("subtype", sa.String(32)),
        sa.Column("reference_id", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("input_data", postgresql.JSONB, nullable=False),
        sa.Column("output_data", postgresql.JSONB),
        sa.Column("model", sa.String(128)),
        sa.Column("prompt_name", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.Column("guardrail_flags", postgresql.JSONB),
        sa.Column("disclaimer_version", sa.String(64)),
        _created_at(),
        schema=SCHEMA,
    )
    op.create_index("ix_content_items_kind", "content_items", ["kind"], schema=SCHEMA)
    op.create_index(
        "ix_content_items_reference_id", "content_items", ["reference_id"], schema=SCHEMA
    )

    op.create_table(
        "knowledge_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_id", sa.String(128), nullable=False, unique=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("url", sa.String(1000)),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.knowledge_documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIMENSIONS), nullable=False),
        _created_at(),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_knowledge_chunks_document_id", "knowledge_chunks", ["document_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_knowledge_chunks_embedding_hnsw",
        "knowledge_chunks",
        ["embedding"],
        schema=SCHEMA,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_table("knowledge_chunks", schema=SCHEMA)
    op.drop_table("knowledge_documents", schema=SCHEMA)
    op.drop_table("content_items", schema=SCHEMA)
    op.execute(f"DROP TRIGGER IF EXISTS messages_no_truncate ON {SCHEMA}.messages")
    op.execute(f"DROP TRIGGER IF EXISTS messages_no_update_delete ON {SCHEMA}.messages")
    op.drop_table("messages", schema=SCHEMA)
    op.execute(f"DROP FUNCTION IF EXISTS {SCHEMA}.messages_append_only()")
    op.drop_table("conversations", schema=SCHEMA)
