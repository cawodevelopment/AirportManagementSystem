from marshmallow import Schema, ValidationError, fields, validate, validates_schema
from models import DocumentCategory

class DocumentUploadFormSchema(Schema):
    category = fields.Enum(
        DocumentCategory,
        by_value=True,
        required=True,
        metadata={"description": "Document category"},
    )
    description = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=2000),
        metadata={"description": "Optional description (max 2000 characters)"},
    )

class DocumentUploadFileSchema(Schema):
    file = fields.Raw(
        required=True,
        metadata={
            "type": "string",
            "format": "binary",
            "description": "The file to upload (pdf, png, jpg, jpeg, txt, docx; max 10 MB)",
        },
    )

class DocumentSchema(Schema):
    id = fields.Int()
    user_id = fields.Int()
    category = fields.Enum(DocumentCategory, by_value=True)
    original_filename = fields.String()
    description = fields.String(allow_none=True)
    file_size = fields.Int(metadata={"description": "Size in bytes"})
    content_type = fields.String()
    created_at = fields.DateTime()

class DocumentListQuerySchema(Schema):
    category = fields.Enum(
        DocumentCategory,
        by_value=True,
        metadata={"description": "Only return documents in this category"},
    )

class DocumentUpdateSchema(Schema):
    category = fields.Enum(
        DocumentCategory,
        by_value=True,
        metadata={"description": "New category"},
    )
    description = fields.String(
        allow_none=True,
        validate=validate.Length(max=2000),
        metadata={"description": "New description (empty or null clears it)"},
    )

    @validates_schema
    def at_least_one_field(self, data, **kwargs):
        if not data:
            raise ValidationError("Provide category and/or description to update")