import os
import bcrypt
from datetime import datetime
from flasgger import Swagger
from flask import Flask, jsonify, redirect, render_template, request, url_for
from flask_jwt_extended import JWTManager, create_access_token, set_access_cookies
from sqlalchemy import String, create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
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
    role: Mapped[str] = mapped_column(String(20), default="PASSENGER", nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(), nullable=False)

engine = create_engine(os.getenv("DATABASE_URL"))
Base.metadata.create_all(engine)
session_factory = sessionmaker(bind=engine, expire_on_commit=False)

def json_user(user):
    return {
        "id": user.id,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "role": user.role,
        "created_at": user.created_at.isoformat()
    }

def set_user_cookie(response, user):
    token = create_access_token(
        identity=str(user.id),
        additional_claims={
            "user_id": user.id,
            "role": user.role
        }
    )
    set_access_cookies(response, token)
    return response


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
    JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
    JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower() == "true",
    SWAGGER={
        "title": "Airport Management Authentication API",
        "uiversion": 3,
        "specs_route": "/apidocs/",
        "securityDefinitions": {
            "cookieAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": "access_token_cookie"
            }
        }
    }
)

JWTManager(app)
Swagger(app)

@app.get("/")
def auth_root():
    return redirect(url_for("login"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    fields = ("first_name", "last_name", "email", "password")

    if any(not isinstance(data.get(field), str) or not data[field].strip() for field in fields):
        return jsonify(error="first_name, last_name, email, and password are required"), 400

    email = data["email"].strip().lower()
    password = data["password"]

    if "@" not in email or len(password) < 8:
        return jsonify(error="A valid email and password of at least 8 characters are required"), 400

    user = User(first_name=data["first_name"].strip(), last_name=data["last_name"].strip(), email=email, password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode())

    with session_factory() as session:
        session.add(user)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="A user with that email already exists"), 409

    response = jsonify(user=json_user(user))
    set_user_cookie(response, user)

    return response, 201

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    username = data.get("username")
    password = data.get("password")

    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify(error="username and password are required"), 400

    with session_factory() as session:
        user = session.scalar(
            select(User).where(User.email == username.strip().lower())
        )

    if user is None or not bcrypt.checkpw(password.encode(), user.password_hash.encode()):
        return jsonify(error="Invalid username or password"), 401

    response = jsonify(message="Login successful", user=json_user(user))
    set_user_cookie(response, user)

    return response, 200

@app.post("/logout")
def logout():
    response = redirect(url_for("login"))
    response.delete_cookie("access_token_cookie")
    response.delete_cookie("csrf_access_token")
    return response

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)