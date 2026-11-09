from __future__ import annotations
import os
from pathlib import Path
from flasgger import Swagger
from flask import Flask, redirect, render_template
from flask_jwt_extended import JWTManager
from flask_jwt_extended import get_jwt, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTExtendedException
from extensions import db
from models import Document
from routes import app as routes_app

def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value

def create_app() -> Flask:
    app = Flask(__name__, static_url_path="/documents/static")
    upload_folder = Path(os.getenv("UPLOAD_FOLDER", "/app/uploads"))
    upload_folder.mkdir(parents=True, exist_ok=True)

    app.config.update(
        SQLALCHEMY_DATABASE_URI=_required_env("DATABASE_URL"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        JWT_SECRET_KEY=_required_env("JWT_SECRET_KEY"),
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
        JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
        JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower() == "true",
        SWAGGER={
            "title": "Airport Management Documents API",
            "uiversion": 3,
            "specs_route": "/apidocs/",
            "securityDefinitions": {
                "cookieAuth": {
                    "type": "apiKey",
                    "in": "cookie",
                    "name": "access_token_cookie",
                }
            },
        },
        UPLOAD_FOLDER=str(upload_folder),
        ALLOWED_EXTENSIONS={"pdf", "png", "jpg", "jpeg", "txt", "docx"},
    )

    db.init_app(app)
    JWTManager(app)
    Swagger(app)
    app.register_blueprint(routes_app)

    with app.app_context():
        db.create_all()

    @app.get("/documents/")
    def documents_page():
        try:
            verify_jwt_in_request()
        except JWTExtendedException:
            return redirect("/auth/login")
        if get_jwt().get("role") != "PASSENGER":
            return redirect("/")
        return render_template("index.html")

    return app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5001")))