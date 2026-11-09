from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any, TypeAlias

import bcrypt
from flasgger import Swagger
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import (
    JWTManager,
    get_jwt,
    get_jwt_identity,
    unset_jwt_cookies,
)
from sqlalchemy import String, create_engine, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from jwt_filter import jwt_filter

JsonResponse: TypeAlias = tuple[Any, int]
SELF_SERVICE_ROLES = {"PASSENGER", "CABIN_CREW", "PILOT"}
ROLES = SELF_SERVICE_ROLES | {"ADMIN"}


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    first_name: Mapped[str] = mapped_column(String(255), nullable=False)
    last_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(20), default="PASSENGER", server_default=text("'PASSENGER'"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp(), nullable=False
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value


def _create_session_factory() -> sessionmaker[Session]:
    engine = create_engine(_required_env("DATABASE_URL"))
    return sessionmaker(bind=engine, expire_on_commit=False)


def _json_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "role": user.role,
        "created_at": user.created_at.isoformat(),
    }


def _current_user_id() -> int:
    return int(get_jwt_identity())


def _is_admin() -> bool:
    return get_jwt().get("role") == "ADMIN"


def _document_path(storage_key: str) -> Path:
    upload_dir = Path(os.getenv("UPLOAD_FOLDER", "/app/uploads")).resolve()
    path = (upload_dir / storage_key).resolve()
    if path.parent != upload_dir:
        raise RuntimeError("Invalid document storage key")
    return path


def _delete_user_documents(session: Session, user_id: int) -> None:
    documents = session.query(Document).filter(Document.user_id == user_id).all()
    paths = [_document_path(document.storage_key) for document in documents]
    for document in documents:
        session.delete(document)
    session.flush()
    for path in paths:
        path.unlink(missing_ok=True)


def _request_payload() -> tuple[dict[str, Any] | None, JsonResponse | None]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify(error="Request body must be a JSON object"), 400)
    return payload, None


def _validate_text(payload: dict[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


app = Flask(__name__)
app.config.update(
    JWT_SECRET_KEY=_required_env("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
    JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
    JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower() == "true",
    SWAGGER={
        "title": "Airport Management Users API",
        "uiversion": 3,
        "securityDefinitions": {
            "cookieAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": "access_token_cookie",
            }
        },
    },
)
session_factory = _create_session_factory()
JWTManager(app)
Swagger(app)


@app.get("/")
@jwt_filter
def account_page():
    return render_template("index.html", is_admin=_is_admin())


@app.route("/me", methods=["GET", "PUT", "DELETE"])
@jwt_filter
def current_account() -> JsonResponse:
    if get_jwt().get("role") not in SELF_SERVICE_ROLES:
        return jsonify(error="This role cannot use the /me endpoint"), 403

    if request.method == "GET":
        with session_factory() as session:
            user = session.get(User, _current_user_id())
            if user is None:
                return jsonify(error="User account not found"), 404
            return jsonify(user=_json_user(user)), 200

    if request.method == "DELETE":
        with session_factory() as session:
            user = session.get(User, _current_user_id())
            if user is None:
                return jsonify(error="User account not found"), 404
            _delete_user_documents(session, user.id)
            session.delete(user)
            session.commit()

        response = app.response_class(status=204)
        unset_jwt_cookies(response)
        return response, 204

    payload, error = _request_payload()
    if error is not None:
        return error
    assert payload is not None

    allowed_fields = {"first_name", "last_name", "email", "password"}
    unknown_fields = set(payload) - allowed_fields
    if unknown_fields:
        return jsonify(error="Unsupported account field"), 400
    if not payload:
        return jsonify(error="At least one account field is required"), 400

    changes: dict[str, str] = {}
    for field in ("first_name", "last_name"):
        if field in payload:
            value = _validate_text(payload, field)
            if value is None:
                return jsonify(error=f"{field} must be a non-empty string"), 400
            changes[field] = value

    if "email" in payload:
        email = _validate_text(payload, "email")
        if email is None or "@" not in email:
            return jsonify(error="email must be a valid email address"), 400
        changes["email"] = email.lower()

    if "password" in payload:
        password = _validate_text(payload, "password")
        if password is None or len(password) < 8:
            return jsonify(error="password must be at least 8 characters"), 400
        changes["password_hash"] = bcrypt.hashpw(
            password.encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")
    with session_factory() as session:
        user = session.get(User, _current_user_id())
        if user is None:
            return jsonify(error="User account not found"), 404
        for field, value in changes.items():
            setattr(user, field, value)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409

        response = jsonify(user=_json_user(user))
        return response, 200


@app.route("/<int:user_id>", methods=["GET", "PUT", "DELETE"])
@jwt_filter
def admin_account(user_id: int) -> JsonResponse:
    if not _is_admin():
        return jsonify(error="Admin access required"), 403
    if user_id == _current_user_id():
        return jsonify(error="Admins cannot manage their own account here"), 403

    if request.method == "GET":
        with session_factory() as session:
            user = session.get(User, user_id)
            if user is None:
                return jsonify(error="User account not found"), 404
            return jsonify(user=_json_user(user)), 200

    if request.method == "DELETE":
        with session_factory() as session:
            user = session.get(User, user_id)
            if user is None:
                return jsonify(error="User account not found"), 404
            _delete_user_documents(session, user.id)
            session.delete(user)
            session.commit()
        return "", 204

    payload, error = _request_payload()
    if error is not None:
        return error
    assert payload is not None

    allowed_fields = {"first_name", "last_name", "email", "password", "role"}
    unknown_fields = set(payload) - allowed_fields
    if unknown_fields:
        return jsonify(error="Unsupported account field"), 400
    if not payload:
        return jsonify(error="At least one account field is required"), 400

    changes: dict[str, str] = {}
    for field in ("first_name", "last_name"):
        if field in payload:
            value = _validate_text(payload, field)
            if value is None:
                return jsonify(error=f"{field} must be a non-empty string"), 400
            changes[field] = value

    if "email" in payload:
        email = _validate_text(payload, "email")
        if email is None or "@" not in email:
            return jsonify(error="email must be a valid email address"), 400
        changes["email"] = email.lower()

    if "password" in payload:
        password = _validate_text(payload, "password")
        if password is None or len(password) < 8:
            return jsonify(error="password must be at least 8 characters"), 400
        changes["password_hash"] = bcrypt.hashpw(
            password.encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")
    if "role" in payload:
        role = _validate_text(payload, "role")
        if role not in ROLES:
            return jsonify(error="role must be ADMIN, PASSENGER, CABIN_CREW, or PILOT"), 400
        changes["role"] = role

    with session_factory() as session:
        user = session.get(User, user_id)
        if user is None:
            return jsonify(error="User account not found"), 404
        for field, value in changes.items():
            setattr(user, field, value)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409
        return jsonify(user=_json_user(user)), 200


@app.get("/api/users")
@jwt_filter
def list_users() -> JsonResponse:
    if not _is_admin():
        return jsonify(error="Admin access required"), 403
    with session_factory() as session:
        users = (
            session.query(User)
            .filter(User.id != _current_user_id())
            .order_by(User.id)
            .all()
        )
        return jsonify(users=[_json_user(user) for user in users]), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5003")))