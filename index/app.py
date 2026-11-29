import os
from flask import Flask, render_template
from flask_jwt_extended import JWTManager, get_jwt
from flasgger import Swagger
from jwt_filter import jwt_filter

app = Flask(__name__)

app.config["JWT_SECRET_KEY"] = os.getenv("JWT_SECRET_KEY")
app.config["JWT_TOKEN_LOCATION"] = ["cookies"]

JWTManager(app)
Swagger(app)

@app.get("/")
@jwt_filter
def home():
    role = get_jwt().get("role")
    return render_template("index.html", role=role)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)