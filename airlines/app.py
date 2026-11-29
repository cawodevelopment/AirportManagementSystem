import os
import re
from functools import wraps

from flask import Flask, jsonify, redirect, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTExtendedException
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
app.config["JWT_SECRET_KEY"] = os.environ["JWT_SECRET_KEY"]
app.config["JWT_TOKEN_LOCATION"] = ["cookies"]

db = SQLAlchemy(app)
JWTManager(app)

AIRLINE_FIELDS = {"name", "iata_code"}
REQUIRED_FIELDS = AIRLINE_FIELDS


class Airline(db.Model):
    __tablename__ = "airlines"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    iata_code = db.Column(db.String(2), nullable=False)
    is_active = db.Column(
        db.Boolean, nullable=False, default=True, server_default=text("true")
    )

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "iata_code": self.iata_code,
            "is_active": self.is_active,
        }


with app.app_context():
    db.create_all()
    columns = {
        column["name"] for column in inspect(db.engine).get_columns("airlines")
    }
    with db.engine.begin() as connection:
        if "is_active" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE airlines "
                    "ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"
                )
            )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_airlines_name "
                "ON airlines (name)"
            )
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_airlines_iata_code "
                "ON airlines (iata_code)"
            )
        )


def admin_required(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if get_jwt().get("role") != "ADMIN":
            return jsonify(error="Admin access required"), 403
        return function(*args, **kwargs)

    return wrapped


def read_airline_fields(payload, partial=False):
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object"

    unknown_fields = set(payload) - AIRLINE_FIELDS
    if unknown_fields:
        return None, "Unsupported airline field"

    if partial:
        if not payload:
            return None, "At least one airline field is required"
    else:
        missing_fields = REQUIRED_FIELDS - set(payload)
        if missing_fields:
            return (
                None,
                "Missing required airline fields: "
                + ", ".join(sorted(missing_fields)),
            )

    fields = {}
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or not name.strip():
            return None, "name must be a non-empty string"
        name = name.strip()
        if len(name) > 255:
            return None, "name must be at most 255 characters"
        fields["name"] = name

    if "iata_code" in payload:
        iata_code = payload["iata_code"]
        if not isinstance(iata_code, str) or not re.fullmatch(
            r"[A-Za-z]{2}", iata_code.strip()
        ):
            return None, "iata_code must be a 2-letter code"
        fields["iata_code"] = iata_code.strip().upper()

    return fields, None


def active_airline(airline_id):
    return Airline.query.filter_by(id=airline_id, is_active=True).first()


def duplicate_airline_response():
    db.session.rollback()
    return jsonify(error="An airline with that name or code already exists"), 409


@jwt_filter
def list_airlines():
    airlines = (
        Airline.query.filter_by(is_active=True)
        .order_by(Airline.name)
        .all()
    )
    return jsonify([airline.to_dict() for airline in airlines])


@app.get("/")
def airlines_root():
    response_type = request.accept_mimetypes.best_match(
        ["application/json", "text/html"]
    )
    if response_type == "application/json":
        return list_airlines()

    try:
        verify_jwt_in_request()
    except JWTExtendedException:
        return redirect("/auth/login")
    return render_template(
        "index.html",
        can_modify=get_jwt().get("role") == "ADMIN",
    )


@app.get("/<int:airline_id>")
@jwt_filter
def get_airline(airline_id):
    airline = active_airline(airline_id)
    if airline is None:
        return jsonify(error="Airline not found"), 404
    return jsonify(airline.to_dict())


@app.post("/")
@jwt_filter
@admin_required
def create_airline():
    payload = request.get_json(silent=True)
    fields, error = read_airline_fields(payload)
    if error:
        return jsonify(error=error), 400

    airline = Airline(**fields)
    db.session.add(airline)
    try:
        db.session.commit()
    except IntegrityError:
        return duplicate_airline_response()
    return jsonify(airline.to_dict()), 201


@app.put("/<int:airline_id>")
@jwt_filter
@admin_required
def update_airline(airline_id):
    airline = active_airline(airline_id)
    if airline is None:
        return jsonify(error="Airline not found"), 404

    payload = request.get_json(silent=True)
    fields, error = read_airline_fields(payload, partial=True)
    if error:
        return jsonify(error=error), 400

    for field, value in fields.items():
        setattr(airline, field, value)
    try:
        db.session.commit()
    except IntegrityError:
        return duplicate_airline_response()
    return jsonify(airline.to_dict())


@app.delete("/<int:airline_id>/remove")
@jwt_filter
@admin_required
def remove_airline(airline_id):
    airline = active_airline(airline_id)
    if airline is None:
        return jsonify(error="Airline not found"), 404

    airline.is_active = False
    db.session.commit()
    return jsonify(airline.to_dict())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5006")))
