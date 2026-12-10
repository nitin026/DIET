"""Users, profiles, plans, chat messages and food logs."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _owner() -> sa.Column:
    return sa.Column(
        "user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )


def _created(name: str = "created_at") -> sa.Column:
    return sa.Column(name, sa.DateTime, nullable=False)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("token_version", sa.Integer, nullable=False),
        _created("consented_at"),
        _created(),
    )
    op.create_table(
        "profiles",
        sa.Column(
            "user_id",
            sa.Integer,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("data", sa.JSON, nullable=False),
        _created("updated_at"),
    )
    op.create_table(
        "plans",
        sa.Column("id", sa.Integer, primary_key=True),
        _owner(),
        sa.Column("profile_key", sa.String(64), nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        _created(),
    )
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Integer, primary_key=True),
        _owner(),
        sa.Column("profile_key", sa.String(64), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        _created(),
    )
    op.create_table(
        "food_logs",
        sa.Column("id", sa.Integer, primary_key=True),
        _owner(),
        sa.Column("logged_on", sa.Date, nullable=False),
        sa.Column("meal", sa.String(20), nullable=False),
        sa.Column("text", sa.String(200), nullable=False),
        _created(),
    )
    for table in ("plans", "chat_messages", "food_logs"):
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])


def downgrade() -> None:
    for table in ("food_logs", "chat_messages", "plans", "profiles", "users"):
        op.drop_table(table)
