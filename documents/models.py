from datetime import datetime
from enum import Enum
from sqlalchemy import BigInteger, DateTime, Enum as SqlEnum, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from extensions import db

class DocumentCategory(str, Enum):
    IDENTIFICATION = "identification"
    TICKET = "ticket"
    CONTRACT = "contract"
    INVOICE = "invoice"
    REPORT = "report"
    CERTIFICATE = "certificate"
    OTHER = "other"

class Document(db.Model):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    category: Mapped[DocumentCategory] = mapped_column(
        SqlEnum(
            DocumentCategory,
            native_enum=False,
            create_constraint=False,
            length=50,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<Document {self.id} {self.original_filename!r} user={self.user_id}>"