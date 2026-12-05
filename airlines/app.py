import os
import re
from datetime import datetime
from flasgger import Swagger
from flask import Flask, jsonify, redirect, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTExtendedException
from sqlalchemy import DateTime, String, create_engine, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from jwt_filter import jwt_filter
from werkzeug.middleware.proxy_fix import ProxyFix

class Base(DeclarativeBase):
    pass

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
    SWAGGER={
        "title": "Airport Management Airlines API",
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
)

JWTManager(app)
Swagger(app)

class Airline(Base):
    __tablename__ = "airlines"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    iata_code: Mapped[str] = mapped_column(String(2), unique=True, nullable=False)
    icao_code: Mapped[str | None] = mapped_column(String(3), unique=True)
    country: Mapped[str | None] = mapped_column(String(100))
    website: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "iata_code": self.iata_code,
            "icao_code": self.icao_code,
            "country": self.country,
            "website": self.website,
            "created_at": self.created_at,
        }

engine = create_engine(os.getenv("DATABASE_URL"))
Airline.__table__.create(engine, checkfirst=True)
with engine.begin() as connection:
    connection.execute(
        text("ALTER TABLE airlines ADD COLUMN IF NOT EXISTS icao_code VARCHAR(3)")
    )
    connection.execute(
        text("ALTER TABLE airlines ADD COLUMN IF NOT EXISTS country VARCHAR(100)")
    )
    connection.execute(
        text("ALTER TABLE airlines ADD COLUMN IF NOT EXISTS website VARCHAR(255)")
    )
    connection.execute(
        text(
            "ALTER TABLE airlines ADD COLUMN IF NOT EXISTS created_at "
            "TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP"
        )
    )
    connection.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_airlines_icao_code "
            "ON airlines (icao_code)"
        )
    )
session_factory = sessionmaker(bind=engine, expire_on_commit=False)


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

    return render_template("index.html", can_modify=get_jwt().get("role") == "ADMIN")


@jwt_filter
def list_airlines():
    with session_factory() as session:
        airlines = session.query(Airline).order_by(Airline.name).all()

        return jsonify(airlines=[airline.to_dict() for airline in airlines]), 200


@app.get("/<int:airline_id>")
@jwt_filter
def get_airline(airline_id: int):
    with session_factory() as session:
        airline = session.get(Airline, airline_id)

        if airline is None:
            return jsonify(error="Airline not found"), 404

        return jsonify(airline=airline.to_dict()), 200


@app.post("/")
@jwt_filter
def create_airline():
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    if set(payload) - {"name", "iata_code", "icao_code", "country", "website"}:
        return jsonify(error="Unsupported airline field"), 400

    required_fields = {"name", "iata_code", "icao_code", "country"}
    if required_fields - set(payload):
        return jsonify(
            error="Missing required airline fields: "
            + ", ".join(sorted(required_fields - set(payload)))
        ), 400

    name = payload["name"]
    iata_code = payload["iata_code"]
    icao_code = payload["icao_code"]
    country = payload["country"]
    website = payload.get("website")

    if not isinstance(name, str) or not name.strip():
        return jsonify(error="name must be a non-empty string"), 400

    name = name.strip()

    if len(name) > 255:
        return jsonify(error="name must be at most 255 characters"), 400

    if not isinstance(iata_code, str) or not re.fullmatch(r"[A-Za-z]{2}", iata_code.strip()):
        return jsonify(error="iata_code must be a 2-letter code"), 400

    iata_code = iata_code.strip().upper()

    if not isinstance(icao_code, str) or not re.fullmatch(
        r"[A-Za-z0-9]{3}", icao_code.strip()
    ):
        return jsonify(error="icao_code must be a 3-character code"), 400

    icao_code = icao_code.strip().upper()

    if not isinstance(country, str) or not country.strip():
        return jsonify(error="country must be a non-empty string"), 400

    country = country.strip()

    if len(country) > 100:
        return jsonify(error="country must be at most 100 characters"), 400

    if website is not None:
        if not isinstance(website, str):
            return jsonify(error="website must be a string or null"), 400
        website = website.strip() or None
        if website is not None and len(website) > 255:
            return jsonify(error="website must be at most 255 characters"), 400

    with session_factory() as session:
        airline = Airline(
            name=name,
            iata_code=iata_code,
            icao_code=icao_code,
            country=country,
            website=website,
        )
        session.add(airline)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(
                error="An airline with that name or code already exists"
            ), 409

        return jsonify(airline=airline.to_dict()), 201


@app.put("/<int:airline_id>")
@jwt_filter
def update_airline(airline_id: int):
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    if set(payload) - {"name", "iata_code", "icao_code", "country", "website"}:
        return jsonify(error="Unsupported airline field"), 400

    if not payload:
        return jsonify(error="At least one airline field is required"), 400

    with session_factory() as session:
        airline = session.get(Airline, airline_id)

        if airline is None:
            return jsonify(error="Airline not found"), 404

        if "name" in payload:
            name = payload["name"]

            if not isinstance(name, str) or not name.strip():
                return jsonify(error="name must be a non-empty string"), 400

            name = name.strip()

            if len(name) > 255:
                return jsonify(error="name must be at most 255 characters"), 400

            airline.name = name

        if "iata_code" in payload:
            iata_code = payload["iata_code"]

            if not isinstance(iata_code, str) or not re.fullmatch(r"[A-Za-z]{2}", iata_code.strip()):
                return jsonify(error="iata_code must be a 2-letter code"), 400

            airline.iata_code = iata_code.strip().upper()

        if "icao_code" in payload:
            icao_code = payload["icao_code"]

            if not isinstance(icao_code, str) or not re.fullmatch(
                r"[A-Za-z0-9]{3}", icao_code.strip()
            ):
                return jsonify(error="icao_code must be a 3-character code"), 400

            airline.icao_code = icao_code.strip().upper()

        if "country" in payload:
            country = payload["country"]

            if not isinstance(country, str) or not country.strip():
                return jsonify(error="country must be a non-empty string"), 400

            country = country.strip()

            if len(country) > 100:
                return jsonify(error="country must be at most 100 characters"), 400

            airline.country = country

        if "website" in payload:
            website = payload["website"]

            if website is not None and not isinstance(website, str):
                return jsonify(error="website must be a string or null"), 400

            if isinstance(website, str):
                website = website.strip() or None

            if website is not None and len(website) > 255:
                return jsonify(error="website must be at most 255 characters"), 400

            airline.website = website

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(
                error="An airline with that name or code already exists"
            ), 409

        return jsonify(airline=airline.to_dict()), 200


@app.delete("/<int:airline_id>")
@jwt_filter
def delete_airline(airline_id: int):
    if get_jwt().get("role") != "ADMIN":
        return jsonify(error="Admin access required"), 403

    with session_factory() as session:
        airline = session.get(Airline, airline_id)

        if airline is None:
            return jsonify(error="Airline not found"), 404

        session.delete(airline)
        session.commit()

        return "", 204

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5006)