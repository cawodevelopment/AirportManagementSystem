import os
import re
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request, url_for
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from extensions import db
from models import Aircraft
from jwt_filter import jwt_filter

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
app.url_map.strict_slashes = False
app.config.update(
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL"),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
)

db.init_app(app)
JWTManager(app)

def lock_aircraft_flights(aircraft_id):
    if db.engine.dialect.name == "sqlite":
        db.session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.session.execute(
            text("SELECT id FROM aircrafts WHERE id = :aircraft_id FOR UPDATE"),
            {"aircraft_id": aircraft_id},
        ).first()
        db.session.execute(
            text("SELECT id FROM flights WHERE aircraft_id = :aircraft_id FOR UPDATE"),
            {"aircraft_id": aircraft_id},
        ).all()

def has_active_or_future_flights(aircraft_id):
    flights = db.session.execute(
        text("SELECT status, departure_time FROM flights WHERE aircraft_id = :aircraft_id"),
        {"aircraft_id": aircraft_id},
    ).all()
    now = datetime.now(timezone.utc)
    for flight in flights:
        status = flight.status
        if status in ("cancelled", "arrived"):
            continue
        departure_time = flight.departure_time
        if isinstance(departure_time, str):
            departure_time = datetime.fromisoformat(departure_time.replace("Z", "+00:00"))
        if departure_time.tzinfo is None:
            departure_time = departure_time.replace(tzinfo=timezone.utc)
        if status in ("scheduled", "delayed", "boarding", "departed") or departure_time > now:
            return True
    return False

with app.app_context():
    if db.engine.dialect.name == "sqlite":
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    db.metadata.create_all(bind=db.engine, tables=[Aircraft.__table__])

@app.get("/")
@jwt_filter
def get_aircrafts():
    response_type = request.accept_mimetypes.best_match(["application/json", "text/html"])

    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF", "PILOT"):
        return jsonify(error="Your role cannot view aircraft"), 403

    aircrafts = Aircraft.query.order_by(Aircraft.id).all()
    if response_type == "application/json":
        return jsonify([aircraft.to_dict() for aircraft in aircrafts]), 200

    airline_id = None
    if role == "AIRLINE_STAFF":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401
        airline_id = db.session.execute(
            text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar()

    return render_template(
        "aircraft.html",
        aircrafts=aircrafts,
        can_modify=role in ("ADMIN", "AIRLINE_STAFF"),
        is_admin=role == "ADMIN",
        airline_id=airline_id,
        aircraft_url=url_for("get_aircrafts"),
    )

@app.get("/<int:aircraft_id>")
@jwt_filter
def get_aircraft(aircraft_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF", "PILOT"):
        return jsonify(error="Your role cannot view aircraft"), 403

    aircraft = db.session.get(Aircraft, aircraft_id)
    if aircraft is None:
        return jsonify(error="Aircraft not found"), 404

    return jsonify(aircraft.to_dict()), 200

@app.post("/")
@jwt_filter
def create_aircraft():
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot add aircraft"), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    required_fields = ("registration_number", "manufacturer", "model", "passenger_capacity")
    missing_fields = [field for field in required_fields if field not in data]
    if missing_fields:
        message = "Missing required fields: " + ", ".join(missing_fields)
        return jsonify(error=message), 400

    registration_number = data["registration_number"]
    if not isinstance(registration_number, str):
        return jsonify(error="registration_number must be a string"), 400
    registration_number = registration_number.strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{2,10}", registration_number):
        return jsonify(error="Registration must be 2-10 letters, numbers, or hyphens"), 400

    for field in ("manufacturer", "model"):
        if not isinstance(data[field], str) or not data[field].strip():
            return jsonify(error=f"{field} must be a non-empty string"), 400
        if len(data[field].strip()) > 50:
            return jsonify(error=f"{field} must be at most 50 characters"), 400

    passenger_capacity = data["passenger_capacity"]
    if type(passenger_capacity) is not int or passenger_capacity < 1:
        return jsonify(error="passenger_capacity must be a positive whole number"), 400

    if role == "ADMIN":
        airline_id = data.get("airline_id")
        if type(airline_id) is not int or airline_id < 1:
            return jsonify(error="airline_id must be a positive whole number"), 400
    else:
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401

        airline_id = db.session.execute(text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"), {"user_id": user_id}).scalar()

        if airline_id is None:
            return jsonify(error="Your account is not linked to an airline"), 403
        if "airline_id" in data and data["airline_id"] != airline_id:
            return jsonify(error="You can only add aircraft for your own airline"), 403

    airline_exists = db.session.execute(text("SELECT 1 FROM airlines WHERE id = :airline_id"), {"airline_id": airline_id}).first()
    if airline_exists is None:
        return jsonify(error="Airline not found"), 404

    aircraft = Aircraft(
        airline_id=airline_id,
        registration_number=registration_number,
        manufacturer=data["manufacturer"].strip(),
        model=data["model"].strip(),
        passenger_capacity=passenger_capacity,
        status="active"
    )

    db.session.add(aircraft)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="That registration number is already in use"), 409

    return jsonify(aircraft.to_dict()), 201

@app.put("/<int:aircraft_id>")
@jwt_filter
def update_aircraft(aircraft_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot edit aircraft"), 403

    aircraft = db.session.get(Aircraft, aircraft_id)
    if aircraft is None:
        return jsonify(error="Aircraft not found"), 404

    if role == "AIRLINE_STAFF":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401

        airline_id = db.session.execute(
            text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar()
        if airline_id != aircraft.airline_id:
            return jsonify(error="You can only edit aircraft for your own airline"), 403

    if aircraft.status == "retired":
        return jsonify(error="A retired aircraft cannot be edited"), 409

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    allowed_fields = {"registration_number", "manufacturer", "model", "passenger_capacity", "status"}
    if not data or set(data) - allowed_fields:
        return jsonify(error="Send valid aircraft fields to update"), 400
    if "passenger_capacity" in data:
        capacity = data["passenger_capacity"]
        if type(capacity) is not int or capacity < 1:
            return jsonify(error="passenger_capacity must be a positive whole number"), 400
    if "status" in data and data["status"] not in ("active", "maintenance"):
        return jsonify(error="status must be active or maintenance"), 400
    if "registration_number" in data:
        registration_number = data["registration_number"]
        if not isinstance(registration_number, str):
            return jsonify(error="registration_number must be a string"), 400
        registration_number = registration_number.strip().upper()
        if not re.fullmatch(r"[A-Z0-9-]{2,10}", registration_number):
            return jsonify(
                error="Registration must be 2-10 letters, numbers, or hyphens"
            ), 400
        aircraft.registration_number = registration_number

    for field in ("manufacturer", "model"):
        if field in data:
            value = data[field]
            if not isinstance(value, str) or not value.strip():
                return jsonify(error=f"{field} must be a non-empty string"), 400
            if len(value.strip()) > 50:
                return jsonify(error=f"{field} must be at most 50 characters"), 400
            setattr(aircraft, field, value.strip())

    if "passenger_capacity" in data or data.get("status") == "maintenance":
        lock_aircraft_flights(aircraft.id)

    if "passenger_capacity" in data:
        overbooked_flight = db.session.execute(
            text(
                """
                SELECT flights.id
                FROM flights
                JOIN passenger_flights ON passenger_flights.flight_id = flights.id
                JOIN booking_passengers ON booking_passengers.id = passenger_flights.passenger_id
                JOIN bookings ON bookings.id = booking_passengers.booking_id
                WHERE flights.aircraft_id = :aircraft_id
                  AND bookings.status <> 'CANCELLED'
                GROUP BY flights.id
                HAVING COUNT(passenger_flights.id) > :capacity
                LIMIT 1
                """
            ),
            {"aircraft_id": aircraft.id, "capacity": capacity},
        ).first()
        if overbooked_flight is not None:
            return jsonify(error="Capacity cannot be reduced below passengers already booked on a flight"), 409
        aircraft.passenger_capacity = capacity

    if "status" in data:
        status = data["status"]
        if status == "maintenance" and has_active_or_future_flights(aircraft.id):
            return jsonify(error="Aircraft cannot enter maintenance while it has active or future flights"), 409
        aircraft.status = status

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="That registration number is already in use"), 409

    return jsonify(aircraft.to_dict()), 200

@app.delete("/<int:aircraft_id>")
@jwt_filter
def delete_aircraft(aircraft_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot delete aircraft"), 403

    aircraft = db.session.get(Aircraft, aircraft_id)
    if aircraft is None:
        return jsonify(error="Aircraft not found"), 404

    if role == "AIRLINE_STAFF":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401

        airline_id = db.session.execute(text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"), {"user_id": user_id},).scalar()

        if airline_id != aircraft.airline_id:
            return jsonify(error="You can only delete aircraft for your own airline"), 403

    lock_aircraft_flights(aircraft.id)
    if has_active_or_future_flights(aircraft.id):
        return jsonify(error="Aircraft cannot be retired while it has active or future flights"), 409

    aircraft.status = "retired"
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="Could not retire aircraft"), 409

    return "", 204

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5004")))