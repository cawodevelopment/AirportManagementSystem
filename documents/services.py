import mimetypes
from pathlib import Path
from uuid import uuid4
from flask import current_app
from werkzeug.utils import secure_filename
from extensions import db
from models import Document

class StorageError(ValueError):
    pass

def get_path(storage_key):
    upload_folder = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    file_path = (upload_folder / storage_key).resolve()

    if file_path.parent != upload_folder:
        raise StorageError("Invalid storage key")

    return file_path

def save_upload(file):
    if file is None or not file.filename:
        raise StorageError("A file is required")

    original_filename = secure_filename(file.filename)

    if "." in original_filename:
        extension = original_filename.rsplit(".", 1)[1].lower()
    else:
        extension = ""

    if (not original_filename or extension not in current_app.config["ALLOWED_EXTENSIONS"]):
        allowed = ", ".join(sorted(current_app.config["ALLOWED_EXTENSIONS"]))
        raise StorageError(f"File type not allowed. Allowed types: {allowed}")

    storage_key = f"{uuid4().hex}.{extension}"
    upload_folder = Path(current_app.config["UPLOAD_FOLDER"])
    destination = upload_folder / storage_key

    file.save(destination)

    file_size = destination.stat().st_size

    if file_size == 0:
        destination.unlink()
        raise StorageError("The file is empty")

    content_type = (mimetypes.guess_type(original_filename)[0] or "application/octet-stream")

    return {
        "storage_key": storage_key,
        "original_filename": original_filename,
        "file_size": file_size,
        "content_type": content_type
    }

def create_document(user_id, file, category, description):
    stored_file = save_upload(file)

    document = Document(
        user_id=user_id,
        category=category,
        original_filename=stored_file["original_filename"],
        description=(description or "").strip() or None,
        storage_key=stored_file["storage_key"],
        file_size=stored_file["file_size"],
        content_type=stored_file["content_type"],
    )
    db.session.add(document)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()

        get_path(stored_file["storage_key"]).unlink(missing_ok=True)
        raise

    return document

def list_documents(user_id, category=None):
    query = Document.query.filter_by(user_id=user_id)

    if category is not None:
        query = query.filter_by(category=category)

    return query.order_by(Document.created_at.desc(), Document.id.desc()).all()

def get_owned_document(document_id, user_id):
    return Document.query.filter_by(id=document_id, user_id=user_id).first()

def update_document(document, changes):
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

def delete_document(document):
    file_path = get_path(document.storage_key)

    try:
        db.session.delete(document)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    file_path.unlink(missing_ok=True)