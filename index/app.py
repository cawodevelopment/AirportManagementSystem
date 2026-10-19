import os
from flasgger import Swagger
from flask import Flask, redirect, render_template
from flask_jwt_extended import get_jwt
from flask_jwt_extended import JWTManager
from jwt_filter import jwt_filter

def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value

app = Flask(__name__)
app.config.update(
    JWT_SECRET_KEY=_required_env("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
    JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
    JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower() == "true",
    SWAGGER={
        "title": "Airport Management Index API",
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

JWTManager(app)
Swagger(app)

@app.get("/")
@jwt_filter
def home():
    role = get_jwt().get("role")
    return render_template("index.html", role=role)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5002")))