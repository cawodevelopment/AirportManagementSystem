from flask import Blueprint, jsonify, redirect, render_template, request, send_file
from flask_jwt_extended import get_jwt, get_jwt_identity
from marshmallow import ValidationError
from jwt_filter import jwt_filter
from schemas import DocumentListQuerySchema, DocumentSchema, DocumentUpdateSchema, DocumentUploadFileSchema, DocumentUploadFormSchema
import services

app = Blueprint("documents", __name__)

def require_user_role():
        if get_jwt().get("role") != "PASSENGER":
                return redirect("/")
        return None

def current_user_id() -> int:
        return int(get_jwt_identity())

def validation_error_response(error: ValidationError):
        return jsonify(error="Validation failed", details=error.messages), 422

@app.get("/")
@jwt_filter
def list_documents():
    if request.accept_mimetypes["text/html"] > request.accept_mimetypes["application/json"]:
        role_redirect = require_user_role()
        if role_redirect:
            return role_redirect
        return render_template("index.html")
    role_redirect = require_user_role()
    if role_redirect:
            return role_redirect
    try:
            args = DocumentListQuerySchema().load(request.args)
    except ValidationError as error:
            return validation_error_response(error)
    documents = services.list_documents(current_user_id(), category=args.get("category"))
    return jsonify(DocumentSchema(many=True).dump(documents))

@app.post("/")
@jwt_filter
def upload_document():
    role_redirect = require_user_role()
    if role_redirect:
            return role_redirect
    try:
            form = DocumentUploadFormSchema().load(request.form)
            files = DocumentUploadFileSchema().load({"file": request.files.get("file")})
    except ValidationError as error:
            return validation_error_response(error)

    try:
            document = services.create_document(
                    user_id=current_user_id(),
                    file=files["file"],
                    category=form["category"],
                    description=form.get("description"),
            )
    except services.StorageError as error:
            return jsonify(error=str(error)), 400
    return jsonify(DocumentSchema().dump(document)), 201

@app.get("/<int:document_id>")
@jwt_filter
def get_document(document_id: int):
    role_redirect = require_user_role()
    if role_redirect:
            return role_redirect
    document, error = get_owned_document(document_id)
    if error:
            return error
    path = services.get_path(document.storage_key)
    if not path.is_file():
            return jsonify(error="Document content not found"), 404
    return send_file(
            path,
            mimetype=document.content_type,
            download_name=document.original_filename,
            as_attachment=False,
    )

@app.put("/<int:document_id>")
@jwt_filter
def update_document(document_id: int):
    role_redirect = require_user_role()
    if role_redirect:
            return role_redirect
    document, error = get_owned_document(document_id)
    if error:
            return error
    try:
            changes = DocumentUpdateSchema().load(request.get_json(silent=True) or {})
    except ValidationError as error:
            return validation_error_response(error)
    return jsonify(DocumentSchema().dump(services.update_document(document, changes)))

@app.delete("/<int:document_id>")
@jwt_filter
def delete_document(document_id: int):
    role_redirect = require_user_role()
    if role_redirect:
            return role_redirect
    document, error = get_owned_document(document_id)
    if error:
            return error
    services.delete_document(document)
    return "", 204

def get_owned_document(document_id: int):
    document = services.get_owned_document(document_id, current_user_id())
    if document is None:
            return None, (jsonify(error="Document not found"), 404)
    return document, None