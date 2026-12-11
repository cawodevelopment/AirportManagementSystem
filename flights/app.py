import os
import re
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request, url_for
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.middleware.proxy_fix import ProxyFix
from extensions import db
from jwt_filter import jwt_filter
from models import Aircraft, Flight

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

def lock_aircraft(aircraft_id):
    if db.engine.dialect.name == "sqlite":
        db.session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.session.execute(
            text("SELECT id FROM aircrafts WHERE id = :aircraft_id FOR UPDATE"),
            {"aircraft_id": aircraft_id},
        ).first()

def flight_seats_left(flight):
    booked_passengers = db.session.execute(
        text(
            """
            SELECT COUNT(passenger_flights.id)
            FROM passenger_flights
            JOIN booking_passengers
              ON booking_passengers.id = passenger_flights.passenger_id
            JOIN bookings ON bookings.id = booking_passengers.booking_id
            WHERE passenger_flights.flight_id = :flight_id
              AND bookings.status <> 'CANCELLED'
            """
        ),
        {"flight_id": flight.id},
    ).scalar_one()
    return max(0, flight.aircraft.passenger_capacity - booked_passengers)

def flight_with_details(flight, role, current_user_id=None):
    result = flight.to_dict()
    if role == "PILOT":
        result["assigned_to_current_pilot"] = (
            flight.user_id is not None
            and current_user_id is not None
            and str(flight.user_id) == str(current_user_id)
        )
    if role in ("PILOT", "PASSENGER"):
        result.pop("user_id", None)
    result["aircraft"] = flight.aircraft.to_dict()
    result["seats_left"] = flight_seats_left(flight)
    return result

with app.app_context():
    if db.engine.dialect.name == "sqlite":
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    db.metadata.create_all(bind=db.engine, tables=[Flight.__table__])

@app.get("/")
@jwt_filter
def get_flights():
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT", "PASSENGER"):
        return jsonify(error="Your role cannot view flights"), 403

    current_user_id = get_jwt_identity() if role == "PILOT" else None
    query = Flight.query.options(joinedload(Flight.aircraft))
    status = request.args.get("status")
    if status:
        if status not in ("scheduled", "delayed", "boarding", "departed", "arrived", "cancelled"):
            return jsonify(error="Unknown flight status"), 400
        query = query.filter(Flight.status == status)

    flights = query.order_by(Flight.departure_time, Flight.id).all()
    if request.accept_mimetypes.best_match(["application/json", "text/html"]) == "application/json":
        return jsonify(
            [flight_with_details(flight, role, current_user_id) for flight in flights]
        ), 200

    return render_template(
        "index.html",
        can_modify=role in ("ADMIN", "AIRLINE_STAFF"),
        role=role,
        flights_url=url_for("get_flights"),
    )

@app.get("/<int:flight_id>")
@jwt_filter
def get_flight(flight_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT", "PASSENGER"):
        return jsonify(error="Your role cannot view flights"), 403

    flight = (Flight.query.options(joinedload(Flight.aircraft)).filter_by(id=flight_id).first())
    if flight is None:
        return jsonify(error="Flight not found"), 404

    current_user_id = get_jwt_identity() if role == "PILOT" else None
    return jsonify(flight_with_details(flight, role, current_user_id)), 200

@app.post("/")
@jwt_filter
def create_flight():
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot schedule flights"), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    for field in data:
        if field not in ("airline_id", "aircraft_id", "flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time", "departure_gate", "arrival_gate", "user_id"):
            return jsonify(error="Unsupported flight field"), 400

    missing_fields = [field for field in ("aircraft_id", "flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time") if field not in data]
    if missing_fields:
        return jsonify(error="Missing required fields: " + ", ".join(missing_fields)), 400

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
            return jsonify(error="You can only schedule for your own airline"), 403

    if db.session.execute(text("SELECT 1 FROM airlines WHERE id = :airline_id"), {"airline_id": airline_id}).first() is None:
        return jsonify(error="Airline not found"), 404

    aircraft_id = data["aircraft_id"]
    if type(aircraft_id) is not int or aircraft_id < 1:
        return jsonify(error="aircraft_id must be a positive whole number"), 400
    lock_aircraft(aircraft_id)
    aircraft = db.session.get(Aircraft, aircraft_id)
    if aircraft is None:
        return jsonify(error="Aircraft not found"), 404
    if aircraft.airline_id != airline_id:
        return jsonify(error="Aircraft and flight must use the same airline"), 400
    if aircraft.status != "active":
        return jsonify(error="Aircraft is not active"), 409

    flight_number = data["flight_number"]
    if not isinstance(flight_number, str):
        return jsonify(error="flight_number must be a string"), 400
    flight_number = flight_number.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{2,8}", flight_number):
        return jsonify(error="flight_number must be 2-8 letters or numbers"), 400

    airports = {}
    for field in ("departure_airport", "arrival_airport"):
        value = data[field]
        if not isinstance(value, str):
            return jsonify(error=f"{field} must be a 3-letter airport code"), 400
        value = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", value):
            return jsonify(error=f"{field} must be a 3-letter airport code"), 400
        airports[field] = value
    if airports["departure_airport"] == airports["arrival_airport"]:
        return jsonify(error="Departure and arrival airports must differ"), 400

    times = {}
    for field in ("departure_time", "arrival_time"):
        value = data[field]
        if not isinstance(value, str) or "T" not in value:
            return jsonify(error=f"{field} must be an ISO 8601 date-time"), 400
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return jsonify(error=f"{field} must be an ISO 8601 date-time"), 400
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        times[field] = value.astimezone(timezone.utc).replace(microsecond=0)

    departure_time = times["departure_time"]
    arrival_time = times["arrival_time"]
    if departure_time <= datetime.now(timezone.utc):
        return jsonify(error="departure_time must be in the future"), 400
    if arrival_time <= departure_time:
        return jsonify(error="arrival_time must be after departure_time"), 400

    pilot_id = data.get("user_id")
    if pilot_id is not None:
        if type(pilot_id) is not int or pilot_id < 1:
            return jsonify(error="user_id must be a positive whole number"), 400
        pilot_role = db.session.execute(
            text("SELECT role FROM users WHERE id = :user_id"),
            {"user_id": pilot_id},
        ).scalar()
        if pilot_role is None:
            return jsonify(error="Pilot not found"), 404
        if str(pilot_role).upper() != "PILOT":
            return jsonify(error="Only a pilot can be assigned to a flight"), 400

    gates = {}
    for field in ("departure_gate", "arrival_gate"):
        value = data.get(field)
        if value is not None:
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > 10:
                return jsonify(error=f"{field} must be 1-10 characters or null"), 400
            value = value.strip()
        gates[field] = value

    aircraft_busy = Flight.query.filter(Flight.aircraft_id == aircraft_id, Flight.status != "cancelled", Flight.departure_time < arrival_time, Flight.arrival_time > departure_time).first()
    if aircraft_busy is not None:
        return jsonify(error="Aircraft is already scheduled for that time"), 409

    flight = Flight(
        airline_id=airline_id,
        aircraft_id=aircraft_id,
        user_id=pilot_id,
        flight_number=flight_number,
        departure_airport=airports["departure_airport"],
        arrival_airport=airports["arrival_airport"],
        departure_time=departure_time,
        arrival_time=arrival_time,
        departure_gate=gates["departure_gate"],
        arrival_gate=gates["arrival_gate"],
        status="scheduled",
    )
    db.session.add(flight)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="A flight with that number and departure time exists"), 409

    return jsonify(flight.to_dict()), 201

@app.put("/<int:flight_id>")
@jwt_filter
def update_flight(flight_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot edit flights"), 403

    flight = db.session.get(Flight, flight_id)
    if flight is None:
        return jsonify(error="Flight not found"), 404

    if role == "AIRLINE_STAFF":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401
        airline_id = db.session.execute(text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"), {"user_id": user_id}).scalar()
        if airline_id != flight.airline_id:
            return jsonify(error="You can only edit flights for your own airline"), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object"), 400

    if not data:
        return jsonify(error="Send valid flight fields to update"), 400
    for field in data:
        if field not in ("flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time", "departure_gate", "arrival_gate", "user_id", "status",):
            return jsonify(error="Send valid flight fields to update"), 400

    if flight.status in ("arrived", "cancelled"):
        return jsonify(error="This flight can no longer be changed"), 409
    if set(data) - {"status"} and flight.status not in ("scheduled", "delayed"):
        return jsonify(error="Only scheduled or delayed flights can be edited"), 409

    changes = {}
    if "flight_number" in data:
        value = data["flight_number"]
        if not isinstance(value, str):
            return jsonify(error="flight_number must be a string"), 400
        value = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,8}", value):
            return jsonify(error="flight_number must be 2-8 letters or numbers"), 400
        changes["flight_number"] = value

    for field in ("departure_airport", "arrival_airport"):
        if field in data:
            value = data[field]
            if not isinstance(value, str):
                return jsonify(error=f"{field} must be a 3-letter airport code"), 400
            value = value.strip().upper()
            if not re.fullmatch(r"[A-Z]{3}", value):
                return jsonify(error=f"{field} must be a 3-letter airport code"), 400
            changes[field] = value

    for field in ("departure_time", "arrival_time"):
        if field in data:
            value = data[field]
            if not isinstance(value, str) or "T" not in value:
                return jsonify(error=f"{field} must be an ISO 8601 date-time"), 400
            try:
                value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError:
                return jsonify(error=f"{field} must be an ISO 8601 date-time"), 400
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            changes[field] = value.astimezone(timezone.utc).replace(microsecond=0)

    for field in ("departure_gate", "arrival_gate"):
        if field in data:
            value = data[field]
            if value is not None:
                if not isinstance(value, str) or not value.strip() or len(value.strip()) > 10:
                    return jsonify(error=f"{field} must be 1-10 characters or null"), 400
                value = value.strip()
            changes[field] = value

    if "user_id" in data:
        pilot_id = data["user_id"]
        if pilot_id is not None:
            if type(pilot_id) is not int or pilot_id < 1:
                return jsonify(error="user_id must be a positive whole number or null"), 400
            pilot_role = db.session.execute(text("SELECT role FROM users WHERE id = :user_id"), {"user_id": pilot_id}).scalar()
            if pilot_role is None:
                return jsonify(error="Pilot not found"), 404
            if str(pilot_role).upper() != "PILOT":
                return jsonify(error="Only a pilot can be assigned to a flight"), 400
        changes["user_id"] = pilot_id

    aircraft_id = flight.aircraft_id
    departure_airport = changes.get("departure_airport", flight.departure_airport)
    arrival_airport = changes.get("arrival_airport", flight.arrival_airport)
    departure_time = changes.get("departure_time", flight.departure_time)
    arrival_time = changes.get("arrival_time", flight.arrival_time)

    if departure_time.tzinfo is None:
        departure_time = departure_time.replace(tzinfo=timezone.utc)
    if arrival_time.tzinfo is None:
        arrival_time = arrival_time.replace(tzinfo=timezone.utc)
    if departure_airport == arrival_airport:
        return jsonify(error="Departure and arrival airports must differ"), 400
    if arrival_time <= departure_time:
        return jsonify(error="arrival_time must be after departure_time"), 400
    if "departure_time" in changes and departure_time <= datetime.now(timezone.utc):
        return jsonify(error="departure_time must be in the future"), 400

    if "departure_time" in changes or "arrival_time" in changes:
        aircraft_busy = Flight.query.filter(Flight.aircraft_id == aircraft_id, Flight.id != flight.id, Flight.status != "cancelled", Flight.departure_time < arrival_time, Flight.arrival_time > departure_time).first()
        if aircraft_busy is not None:
            return jsonify(error="Aircraft is already scheduled for that time"), 409

    flight_number = changes.get("flight_number", flight.flight_number)
    if "flight_number" in changes or "departure_time" in changes:
        duplicate = Flight.query.filter(Flight.id != flight.id, Flight.flight_number == flight_number, Flight.departure_time == departure_time,).first()
        if duplicate is not None:
            return jsonify(error="A flight with that number and departure time exists"), 409

    new_status = flight.status
    if "status" in data:
        new_status = data["status"]
        if not isinstance(new_status, str) or new_status not in ("scheduled", "delayed", "boarding", "departed", "arrived", "cancelled"):
            return jsonify(error="Unknown flight status"), 400
        if new_status == "cancelled":
            return jsonify(error="Use DELETE /flights/<id> to cancel a flight"), 400
        if new_status != flight.status:
            if (flight.status == "scheduled" and new_status not in ("delayed", "boarding")):
                return jsonify(error=f"A {flight.status} flight cannot become {new_status}"), 409
            if flight.status == "delayed" and new_status != "boarding":
                return jsonify(error=f"A {flight.status} flight cannot become {new_status}"), 409
            if flight.status == "boarding" and new_status != "departed":
                return jsonify(error=f"A {flight.status} flight cannot become {new_status}"), 409
            if flight.status == "departed" and new_status != "arrived":
                return jsonify(error=f"A {flight.status} flight cannot become {new_status}"), 409
    else:
        original_departure_time = flight.departure_time
        if original_departure_time.tzinfo is None:
            original_departure_time = original_departure_time.replace(tzinfo=timezone.utc)
        if (flight.status == "scheduled" and "departure_time" in changes and departure_time > original_departure_time):
            new_status = "delayed"

    for field, value in changes.items():
        setattr(flight, field, value)
    flight.status = new_status

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="A flight with that number and departure time exists"), 409

    return jsonify(flight.to_dict()), 200


@app.delete("/<int:flight_id>")
@jwt_filter
def cancel_flight(flight_id):
    role = str(get_jwt().get("role", "")).upper()
    if role not in ("ADMIN", "AIRLINE_STAFF"):
        return jsonify(error="Your role cannot cancel flights"), 403

    flight = Flight.query.filter_by(id=flight_id).with_for_update().first()
    if flight is None:
        return jsonify(error="Flight not found"), 404

    if role == "AIRLINE_STAFF":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401
        airline_id = db.session.execute(text("SELECT airline_id FROM airline_assignments WHERE user_id = :user_id"), {"user_id": user_id}).scalar()
        if airline_id != flight.airline_id:
            return jsonify(error="You can only cancel flights for your own airline"), 403

    if flight.status == "cancelled":
        return jsonify(error="Flight is already cancelled"), 409
    if flight.status not in ("scheduled", "delayed"):
        return jsonify(error="Only scheduled or delayed flights can be cancelled"), 409

    db.session.execute(
        text(
            """
            UPDATE checkins
            SET status = 'CANCELLED'
            WHERE booking_id IN (
                SELECT CAST(booking_passengers.booking_id AS TEXT)
                FROM booking_passengers
                JOIN passenger_flights
                  ON passenger_flights.passenger_id = booking_passengers.id
                WHERE passenger_flights.flight_id = :flight_id
            )
            """
        ),
        {"flight_id": flight.id},
    )
    db.session.execute(
        text(
            """
            UPDATE bookings
            SET status = 'CANCELLED'
            WHERE status <> 'CANCELLED'
              AND id IN (
                  SELECT DISTINCT booking_passengers.booking_id
                  FROM booking_passengers
                  JOIN passenger_flights
                    ON passenger_flights.passenger_id = booking_passengers.id
                  WHERE passenger_flights.flight_id = :flight_id
              )
            """
        ),
        {"flight_id": flight.id},
    )
    flight.status = "cancelled"
    db.session.commit()
    return jsonify(flight.to_dict()), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5005")))