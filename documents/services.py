import mimetypes
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from flask import current_app
from sqlalchemy import select
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename
from extensions import db
from models import Document, DocumentCategory

class StorageError(ValueError):
    pass

@dataclass(frozen=True)
class StoredFile:
    storage_key: str
    original_filename: str
    file_size: int
    content_type: str

def _upload_dir() -> Path:
    return Path(current_app.config["UPLOAD_FOLDER"]).resolve()

def _extension(filename: str) -> str:
    return filename.rsplit(".", 1)[1].lower() if "." in filename else ""

def save_upload(file: FileStorage | None) -> StoredFile:
    if file is None or not file.filename:
        raise StorageError("A file is required")

    original = secure_filename(file.filename)
    extension = _extension(original)
    if not original or extension not in current_app.config["ALLOWED_EXTENSIONS"]:
        allowed = ", ".join(sorted(current_app.config["ALLOWED_EXTENSIONS"]))
        raise StorageError(f"File type not allowed. Allowed types: {allowed}")

    storage_key = f"{uuid4().hex}.{extension}"
    destination = _upload_dir() / storage_key
    file.save(destination)

    size = destination.stat().st_size
    if size == 0:
        destination.unlink()
        raise StorageError("The file is empty")

    content_type = mimetypes.guess_type(original)[0] or "application/octet-stream"
    return StoredFile(storage_key, original, size, content_type)

def get_path(storage_key: str) -> Path:
    upload_dir = _upload_dir()
    path = (upload_dir / storage_key).resolve()
    if path.parent != upload_dir:
        raise StorageError("Invalid storage key")
    return path

def delete_file(storage_key: str) -> None:
    get_path(storage_key).unlink(missing_ok=True)

def create_document(user_id: int, file: FileStorage, category: DocumentCategory, description: str | None,) -> Document:
    stored = save_upload(file)
    document = Document(
        user_id=user_id,
        category=category,
        original_filename=stored.original_filename,
        description=(description or "").strip() or None,
        storage_key=stored.storage_key,
        file_size=stored.file_size,
        content_type=stored.content_type,
    )
    db.session.add(document)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        delete_file(stored.storage_key)
        raise
    return document

def list_documents(user_id: int, category: DocumentCategory | None = None) -> list[Document]:
    query = select(Document).where(Document.user_id == user_id)
    if category is not None:
        query = query.where(Document.category == category)
    query = query.order_by(Document.created_at.desc(), Document.id.desc())
    return list(db.session.scalars(query))

def get_owned_document(document_id: int, user_id: int) -> Document | None:
    return db.session.scalar(select(Document).where(Document.id == document_id, Document.user_id == user_id))

def update_document(document: Document, changes: dict) -> Document:
    if "category" in changes:
        document.category = changes["category"]
    if "description" in changes:
        document.description = (changes["description"] or "").strip() or None
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return document

def delete_document(document: Document) -> None:
    storage_key = document.storage_key
    try:
        db.session.delete(document)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    delete_file(storage_key)