import os
from pathlib import Path
from flasgger import Swagger
from flask import Flask
from flask_jwt_extended import JWTManager
from extensions import db
from routes import app as routes_app
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

upload_folder = Path(os.getenv("UPLOAD_FOLDER", "/app/uploads"))
upload_folder.mkdir(parents=True, exist_ok=True)

app.config.update(
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL"),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
    SWAGGER={
        "title": "Airport Management Documents API",
        "uiversion": 3,
        "specs_route": "/apidocs/",
        "securityDefinitions": {
            "cookieAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": "access_token_cookie"
            }
        }
    },
    UPLOAD_FOLDER=str(upload_folder),
    ALLOWED_EXTENSIONS={"pdf", "png", "jpg", "jpeg", "txt", "docx"}
)

db.init_app(app)
JWTManager(app)
Swagger(app)

app.register_blueprint(routes_app)

with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)