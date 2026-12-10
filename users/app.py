import os
from datetime import datetime
from pathlib import Path
import bcrypt
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity, unset_jwt_cookies
from sqlalchemy import String, create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from jwt_filter import jwt_filter
from werkzeug.middleware.proxy_fix import ProxyFix

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    first_name: Mapped[str] = mapped_column(String(255), nullable=False)
    last_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="PASSENGER", server_default=text("'PASSENGER'"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "email": self.email,
            "role": self.role,
            "created_at": self.created_at
        }

class AirlineAssignment(Base):
    __tablename__ = "airline_assignments"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(unique=True, nullable=False, index=True)
    airline_id: Mapped[int] = mapped_column(nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "airline_id": self.airline_id
        }

class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "storage_key": self.storage_key
        }

engine = create_engine(os.getenv("DATABASE_URL"))
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

AirlineAssignment.__table__.create(engine, checkfirst=True)
session_factory = sessionmaker(bind=engine, expire_on_commit=False)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
)

JWTManager(app)

@app.get("/")
@jwt_filter
def account_page():
    return render_template("index.html", is_admin=get_jwt().get("role") == "ADMIN")

@app.get("/me")
@jwt_filter
def get_current_account():
    if get_jwt().get("role") == "ADMIN":
        return jsonify(error="This role cannot use the /me endpoint"), 403

    with session_factory() as session:
        user = session.get(User, int(get_jwt_identity()))

        if user is None:
            return jsonify(error="User account not found"), 404

        return jsonify(user=user.to_dict()), 200

@app.put("/me")
@jwt_filter
def update_current_account():
    current_role = get_jwt().get("role")

    if get_jwt().get("role") == "ADMIN":
        return jsonify(error="This role cannot use the /me endpoint"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    allowed_fields = {"first_name", "last_name", "email", "password", "role"}

    if set(payload) - allowed_fields:
        return jsonify(error="Unsupported account field"), 400

    if not payload:
        return jsonify(error="At least one account field is required"), 400

    changes = {}

    for field in ("first_name", "last_name"):
        if field in payload:
            value = payload[field]

            if not isinstance(value, str) or not value.strip():
                return jsonify(error=f"{field} must be a non-empty string"), 400

            changes[field] = value.strip()

    if "email" in payload:
        email = payload["email"]

        if not isinstance(email, str) or not email.strip() or "@" not in email:
            return jsonify(error="email must be a valid email address"), 400

        changes["email"] = email.strip().lower()

    if "password" in payload:
        password = payload["password"]

        if not isinstance(password, str) or len(password.strip()) < 8:
            return jsonify(error="password must be at least 8 characters"), 400

        changes["password_hash"] = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    if "role" in payload:
        if current_role != "ADMIN":
            return jsonify(error="Only admins can change roles"), 403

        role = payload["role"]

        if not isinstance(role, str) or role not in ("ADMIN", "PASSENGER", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT"):
            return jsonify(error="role must be ADMIN, PASSENGER, AIRLINE_STAFF, PILOT, or CHECK_IN_AGENT"), 400

        changes["role"] = role

    with session_factory() as session:
        user = session.get(User, int(get_jwt_identity()))

        if user is None:
            return jsonify(error="User account not found"), 404

        for field, value in changes.items():
            setattr(user, field, value)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409

        return jsonify(user=user.to_dict()), 200

@app.get("/api/users")
@jwt_filter
def list_users():
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    try:
        admin_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    with session_factory() as session:
        users = session.scalars(
            select(User)
            .where(User.id != admin_id, User.role != "ADMIN")
            .order_by(User.id)
        ).all()
        return jsonify(users=[user.to_dict() for user in users]), 200

@app.delete("/me")
@jwt_filter
def delete_current_account():
    if get_jwt().get("role") == "ADMIN":
        return jsonify(error="This role cannot use the /me endpoint"), 403

    with session_factory() as session:
        user = session.get(User, int(get_jwt_identity()))

        if user is None:
            return jsonify(error="User account not found"), 404

        upload_dir = Path(os.getenv("UPLOAD_FOLDER", "/app/uploads")).resolve()

        documents = session.query(Document).filter_by(user_id=user.id).all()

        for document in documents:
            path = (upload_dir / document.storage_key).resolve()

            if path.parent != upload_dir:
                return jsonify(error="Invalid document storage key"), 400

            path.unlink(missing_ok=True)
            session.delete(document)

        session.delete(user)
        session.commit()

    response = app.response_class(status=204)
    unset_jwt_cookies(response)

    return response, 204

@app.get("/<int:user_id>")
@jwt_filter
def get_user(user_id: int):
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    if user_id == int(get_jwt_identity()):
        return jsonify(error="Admins cannot manage their own account here"), 403

    with session_factory() as session:
        user = session.get(User, user_id)

        if user is None:
            return jsonify(error="User account not found"), 404

        if user.role == "ADMIN":
            return jsonify(error="Admins cannot access admin accounts"), 403

        return jsonify(user=user.to_dict()), 200

@app.put("/<int:user_id>")
@jwt_filter
def update_user(user_id: int):
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    if user_id == int(get_jwt_identity()):
        return jsonify(error="Admins cannot manage their own account here"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    allowed_fields = {"first_name", "last_name", "email", "password", "role"}

    if set(payload) - allowed_fields:
        return jsonify(error="Unsupported account field"), 400

    if not payload:
        return jsonify(error="At least one account field is required"), 400

    changes = {}

    for field in ("first_name", "last_name"):
        if field in payload:
            value = payload[field]

            if not isinstance(value, str) or not value.strip():
                return jsonify(error=f"{field} must be a non-empty string"), 400

            changes[field] = value.strip()

    if "email" in payload:
        email = payload["email"]

        if not isinstance(email, str) or not email.strip() or "@" not in email:
            return jsonify(error="email must be a valid email address"), 400

        changes["email"] = email.strip().lower()

    if "password" in payload:
        password = payload["password"]

        if not isinstance(password, str) or len(password.strip()) < 8:
            return jsonify(error="password must be at least 8 characters"), 400

        changes["password_hash"] = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    if "role" in payload:
        role = payload["role"]

        if not isinstance(role, str) or role not in ("PASSENGER", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT"):
            return jsonify(error="role must be PASSENGER, AIRLINE_STAFF, PILOT, or CHECK_IN_AGENT"), 400

        changes["role"] = role

    with session_factory() as session:
        user = session.get(User, user_id)

        if user is None:
            return jsonify(error="User account not found"), 404

        if user.role == "ADMIN":
            return jsonify(error="Admins cannot modify admin accounts"), 403

        for field, value in changes.items():
            setattr(user, field, value)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409

        return jsonify(user=user.to_dict()), 200

@app.delete("/<int:user_id>")
@jwt_filter
def delete_user(user_id: int):
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    if user_id == int(get_jwt_identity()):
        return jsonify(error="Admins cannot manage their own account here"), 403

    with session_factory() as session:
        user = session.get(User, user_id)

        if user is None:
            return jsonify(error="User account not found"), 404

        if user.role == "ADMIN":
            return jsonify(error="Admins cannot delete admin accounts"), 403

        upload_dir = Path(os.getenv("UPLOAD_FOLDER", "/app/uploads")).resolve()

        documents = session.query(Document).filter_by(user_id=user.id).all()

        for document in documents:
            path = (upload_dir / document.storage_key).resolve()

            if path.parent != upload_dir:
                return jsonify(error="Invalid document storage key"), 400

            path.unlink(missing_ok=True)
            session.delete(document)

        session.delete(user)
        session.commit()

    return "", 204

@app.post("/")
@jwt_filter
def create_user():
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    allowed_fields = {"first_name", "last_name", "email", "password", "role"}

    if set(payload) - allowed_fields:
        return jsonify(error="Unsupported account field"), 400

    required_fields = ("first_name", "last_name", "email", "password")

    for field in required_fields:
        value = payload.get(field)

        if not isinstance(value, str) or not value.strip():
            return jsonify(error="first_name, last_name, email, and password are required"), 400

    first_name = payload["first_name"].strip()
    last_name = payload["last_name"].strip()
    email = payload["email"].strip().lower()
    password = payload["password"]

    if "@" not in email:
        return jsonify(error="email must be a valid email address"), 400

    if len(password.strip()) < 8:
        return jsonify(error="password must be at least 8 characters"), 400

    role = payload.get("role", "PASSENGER")

    if not isinstance(role, str) or role not in ("PASSENGER", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT"):
        return jsonify(error="role must be PASSENGER, AIRLINE_STAFF, PILOT, or CHECK_IN_AGENT"), 400

    user = User(
        first_name=first_name,
        last_name=last_name,
        email=email,
        password_hash=bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8"),
        role=role
    )

    with session_factory() as session:
        session.add(user)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409

        return jsonify(user=user.to_dict()), 201

@app.post("/airline")
@jwt_filter
def assign_airline():
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    user_id = payload.get("user_id")
    airline_id = payload.get("airline_id")

    if (
        not isinstance(user_id, int)
        or isinstance(user_id, bool)
        or user_id < 1
        or not isinstance(airline_id, int)
        or isinstance(airline_id, bool)
        or airline_id < 1
    ):
        return jsonify(error="user_id and airline_id must be positive integers"), 400

    with session_factory() as session:
        user = session.get(User, user_id)

        if user is None:
            return jsonify(error="User account not found"), 404

        if user.role not in ("PILOT", "AIRLINE_STAFF"):
            return jsonify(error="Only PILOT or AIRLINE_STAFF users can be assigned to an airline"), 400

        existing_assignment = session.query(AirlineAssignment).filter_by(user_id=user_id).first()

        if existing_assignment:
            return jsonify(error="User is already assigned to an airline"), 409

        assignment = AirlineAssignment(user_id=user_id,airline_id=airline_id)

        session.add(assignment)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="User is already assigned to an airline"), 409

        return jsonify(assignment=assignment.to_dict()), 201

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5003)