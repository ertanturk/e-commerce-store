from datetime import datetime

from sqlalchemy import CheckConstraint, Index, PrimaryKeyConstraint, func
from sqlalchemy.dialects.mssql import BIGINT, DATETIME2, NVARCHAR, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Log(Base):
    __tablename__ = "Log"

    log_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
        server_default=func.sysutcdatetime(),
    )
    level: Mapped[str] = mapped_column(VARCHAR(10), nullable=False)
    module: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    message: Mapped[str] = mapped_column(NVARCHAR(None), nullable=False)
    extra_context: Mapped[str | None] = mapped_column(NVARCHAR(None), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("log_id", name="PK_Log"),
        CheckConstraint(
            "level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')",
            name="CHK_Level",
        ),
        CheckConstraint(
            "extra_context IS NULL OR ISJSON(extra_context) = 1",
            name="CHK_Log_ExtraContext_JSON",
        ),
        Index("IX_Log_Timestamp_Level", timestamp.desc(), "level"),
    )
