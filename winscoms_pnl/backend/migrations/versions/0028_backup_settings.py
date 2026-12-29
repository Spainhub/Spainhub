"""Настройки внешнего хранилища резервных копий (заглушка: хранит настройки, отправку подключим позже).

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "backup_settings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),            # s3 | sftp | rsync
        sa.Column("endpoint", sa.String(300), nullable=False),
        sa.Column("bucket", sa.String(200), nullable=True),
        sa.Column("path", sa.String(300), nullable=True),
        sa.Column("access_key_enc", sa.LargeBinary, nullable=True),
        sa.Column("secret_key_enc", sa.LargeBinary, nullable=True),
        sa.Column("key_hint", sa.String(8), nullable=True),
        sa.Column("encrypt_backups", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("updated_by", sa.UUID, nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_backup_singleton"),
        sa.CheckConstraint("kind in ('s3','sftp','rsync')", name="ck_backup_kind"),
    )


def downgrade() -> None:
    op.drop_table("backup_settings")
