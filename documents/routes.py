from flask import Blueprint, jsonify, redirect, render_template, request, send_file
from flask_jwt_extended import get_jwt, get_jwt_identity
from marshmallow import ValidationError
from jwt_filter import jwt_filter
from schemas import DocumentListQuerySchema, DocumentSchema, DocumentUpdateSchema, DocumentUploadFileSchema, DocumentUploadFormSchema
import services

app = Blueprint("documents", __name__)

@app.get("/")
@jwt_filter
def list_documents():
    if get_jwt().get("role") != "PASSENGER":
        return redirect("/")

    if request.accept_mimetypes["text/html"] > request.accept_mimetypes["application/json"]:
        return render_template("index.html")

    try:
        args = DocumentListQuerySchema().load(request.args)
    except ValidationError as error:
        return jsonify(error="Validation failed", details=error.messages), 422

    documents = services.list_documents(int(get_jwt_identity()), category=args.get("category"))

    return jsonify(DocumentSchema(many=True).dump(documents))

@app.post("/")
@jwt_filter
def upload_document():
    if get_jwt().get("role") != "PASSENGER":
        return redirect("/")
    try:
        form = DocumentUploadFormSchema().load(request.form)
        files = DocumentUploadFileSchema().load({"file": request.files.get("file")})
    except ValidationError as error:
        return jsonify(error="Validation failed", details=error.messages), 422
    try:
        document = services.create_document(user_id=int(get_jwt_identity()), file=files["file"], category=form["category"], description=form.get("description"))
    except services.StorageError as error:
        return jsonify(error=str(error)), 400
    return jsonify(DocumentSchema().dump(document)), 201

@app.get("/<int:document_id>")
@jwt_filter
def get_document(document_id):
    if get_jwt().get("role") != "PASSENGER":
        return redirect("/")
    document = services.get_owned_document(document_id, int(get_jwt_identity()))
    if document is None:
        return jsonify(error="Document not found"), 404
    path = services.get_path(document.storage_key)
    if not path.is_file():
        return jsonify(error="Document content not found"), 404
    return send_file(path, mimetype=document.content_type, download_name=document.original_filename, as_attachment=False)

@app.put("/<int:document_id>")
@jwt_filter
def update_document(document_id):
    if get_jwt().get("role") != "PASSENGER":
        return redirect("/")
    
    document = services.get_owned_document(document_id, int(get_jwt_identity()))

    if document is None:
        return jsonify(error="Document not found"), 404
    try:
        changes = DocumentUpdateSchema().load(request.get_json(silent=True) or {})
    except ValidationError as error:
        return jsonify(error="Validation failed", details=error.messages), 422

    document = services.update_document(document, changes)
    return jsonify(DocumentSchema().dump(document))

@app.delete("/<int:document_id>")
@jwt_filter
def delete_document(document_id):
    if get_jwt().get("role") != "PASSENGER":
        return redirect("/")

    document = services.get_owned_document(document_id, int(get_jwt_identity()))

    if document is None:
        return jsonify(error="Document not found"), 404
    services.delete_document(document)

    return "", 204