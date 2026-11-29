import os
import re
from datetime import datetime, timedelta, timezone
from flask import Flask, g, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt_identity
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.middleware.proxy_fix import ProxyFix

from common import (
    ADMIN,
    AIRLINE_STAFF,
    ALL_ROLES,
    PILOT,
    ApiError,
    airline_for_write,
    arg_int,
    as_int,
    as_str,
    bad_field,
    dashboard_required,
    get_json_body,
    get_pagination,
    iso,
    page_response,
    register_error_handlers,
    register_jwt_handlers,
    require_airline_access,
    require_fields,
    roles_required,
    utcnow,
)
from extensions import db
from integration import (
    airline_exists,
    cancel_bookings_for_flight,
    get_airline,
    get_user_role,
    seats_taken,
)
from models import Aircraft, Flight, FLIGHT_STATUSES

FLIGHT_NUMBER_RE = re.compile(r"^[A-Z0-9]{2,8}$")
AIRPORT_RE = re.compile(r"^[A-Za-z]{3}$")
EDITABLE = ("scheduled", "delayed")
TRANSITIONS = {
    "scheduled": {"delayed", "boarding", "cancelled"},
    "delayed": {"boarding", "cancelled"},
    "boarding": {"departed"},
    "departed": {"arrived"},
    "arrived": set(),
    "cancelled": set(),
}


def _required_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value


def _parse_airport(value, field):
    if not isinstance(value, str) or not AIRPORT_RE.fullmatch(value.strip()):
        raise bad_field(field, f"{field} must be a 3-letter airport code, e.g. LHR")
    return value.strip().upper()


def _parse_datetime(value, field):
    message = (
        f"{field} must be an ISO 8601 date-time such as 2026-12-01T09:30:00Z"
    )
    if not isinstance(value, str) or "T" not in value:
        raise bad_field(field, message)
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise bad_field(field, message)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _parse_date(value, field):
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        raise bad_field(field, f"{field} must be a date such as 2026-12-01")


def _flight_to_dict(flight, taken=None, detail=False):
    data = {
        "id": flight.id,
        "airline_id": flight.airline_id,
        "aircraft_id": flight.aircraft_id,
        "user_id": flight.user_id,
        "flight_number": flight.flight_number,
        "departure_airport": flight.departure_airport,
        "arrival_airport": flight.arrival_airport,
        "departure_gate": flight.departure_gate,
        "arrival_gate": flight.arrival_gate,
        "departure_time": iso(flight.departure_time),
        "arrival_time": iso(flight.arrival_time),
        "status": flight.status,
        "created_at": iso(flight.created_at),
    }
    if taken is not None:
        data["seats_left"] = max(flight.aircraft.passenger_capacity - taken, 0)
    if detail:
        data["aircraft"] = flight.aircraft.to_dict()
        data["airline"] = get_airline(flight.airline_id)
    return data


def _read_fields(data, creating):
    if creating:
        require_fields(
            data,
            [
                "flight_number",
                "aircraft_id",
                "departure_airport",
                "arrival_airport",
                "departure_time",
                "arrival_time",
            ],
        )
    fields = {}
    if "airline_id" in data:
        fields["airline_id"] = as_int(data, "airline_id")
    if "aircraft_id" in data:
        fields["aircraft_id"] = as_int(data, "aircraft_id")
    if "flight_number" in data:
        number = as_str(data, "flight_number", 8).upper()
        if not FLIGHT_NUMBER_RE.fullmatch(number):
            raise bad_field(
                "flight_number",
                "flight_number must be 2-8 letters or digits, e.g. BA117",
            )
        fields["flight_number"] = number
    if "departure_airport" in data:
        fields["departure_airport"] = _parse_airport(
            data["departure_airport"], "departure_airport"
        )
    if "arrival_airport" in data:
        fields["arrival_airport"] = _parse_airport(
            data["arrival_airport"], "arrival_airport"
        )
    for field in ("departure_time", "arrival_time"):
        if field in data:
            fields[field] = _parse_datetime(data[field], field)
    for gate in ("departure_gate", "arrival_gate"):
        if gate in data:
            fields[gate] = None if data[gate] is None else as_str(data, gate, 10)
    if "user_id" in data:
        fields["user_id"] = None if data["user_id"] is None else as_int(data, "user_id")
    if "status" in data:
        status = data["status"]
        if not isinstance(status, str) or status not in FLIGHT_STATUSES:
            raise ApiError(
                422,
                "INVALID_STATUS",
                "status must be one of: " + ", ".join(FLIGHT_STATUSES),
                {"field": "status"},
            )
        fields["status"] = status
    return fields


def _check_airports_and_times(departure_airport, arrival_airport, departure, arrival):
    if departure_airport == arrival_airport:
        raise ApiError(
            422,
            "SAME_AIRPORT",
            "departure_airport and arrival_airport must differ",
        )
    if arrival <= departure:
        raise ApiError(422, "INVALID_TIMES", "arrival_time must be after departure_time")


def _lock_aircraft(aircraft_id):
    aircraft = Aircraft.query.filter_by(id=aircraft_id).with_for_update().first()
    if aircraft is None:
        raise ApiError(404, "AIRCRAFT_NOT_FOUND", f"Aircraft {aircraft_id} not found")
    return aircraft


def _check_aircraft_usable(aircraft, airline_id):
    if aircraft.airline_id != airline_id:
        raise ApiError(
            422,
            "AIRCRAFT_AIRLINE_MISMATCH",
            "That aircraft belongs to a different airline",
        )
    if aircraft.status != "active":
        raise ApiError(
            409,
            "AIRCRAFT_UNAVAILABLE",
            f"Aircraft {aircraft.registration_number} is {aircraft.status}",
        )


def _aircraft_busy(aircraft_id, departure, arrival, exclude_id=None):
    query = Flight.query.filter(
        Flight.aircraft_id == aircraft_id,
        Flight.status != "cancelled",
        Flight.departure_time < arrival,
        Flight.arrival_time > departure,
    )
    if exclude_id is not None:
        query = query.filter(Flight.id != exclude_id)
    return db.session.query(query.exists()).scalar()


def _check_pilot(user_id):
    if user_id is None:
        return
    role = get_user_role(user_id)
    if role is None:
        raise ApiError(404, "USER_NOT_FOUND", f"User {user_id} not found")
    if role != PILOT:
        raise ApiError(422, "NOT_A_PILOT", "Only a user with the pilot role can be assigned")


def _duplicate_exists(number, departure, exclude_id=None):
    query = Flight.query.filter_by(flight_number=number, departure_time=departure)
    if exclude_id is not None:
        query = query.filter(Flight.id != exclude_id)
    return query.first() is not None


def create_app():
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
    app.url_map.strict_slashes = False
    app.config.update(
        SQLALCHEMY_DATABASE_URI=_required_env("DATABASE_URL"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        JWT_SECRET_KEY=_required_env("JWT_SECRET_KEY"),
        JWT_TOKEN_LOCATION=["cookies"],
        JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
        JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
        JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower()
        == "true",
    )
    db.init_app(app)
    jwt = JWTManager(app)
    register_error_handlers(app)
    register_jwt_handlers(jwt)

    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=[Flight.__table__])

    def get_flight_or_404(flight_id, lock=False):
        query = Flight.query.filter_by(id=flight_id)
        if lock:
            query = query.with_for_update()
        flight = query.first()
        if flight is None:
            raise ApiError(404, "FLIGHT_NOT_FOUND", f"Flight {flight_id} not found")
        return flight

    def one_flight_json(flight, detail=False):
        taken = seats_taken([flight.id]).get(flight.id, 0)
        return _flight_to_dict(flight, taken, detail)

    def flights_dashboard():
        role = get_user_role(int(get_jwt_identity()))
        return render_template(
            "index.html",
            can_modify=role in (ADMIN, AIRLINE_STAFF),
        )

    def list_flights():
        page, per_page = get_pagination()
        query = Flight.query.options(joinedload(Flight.aircraft))
        departure_airport = request.args.get("departure_airport")
        if departure_airport:
            query = query.filter(
                Flight.departure_airport
                == _parse_airport(departure_airport, "departure_airport")
            )
        arrival_airport = request.args.get("arrival_airport")
        if arrival_airport:
            query = query.filter(
                Flight.arrival_airport
                == _parse_airport(arrival_airport, "arrival_airport")
            )
        date = request.args.get("date")
        if date:
            start = _parse_date(date, "date")
            query = query.filter(
                Flight.departure_time >= start,
                Flight.departure_time < start + timedelta(days=1),
            )
        status = request.args.get("status")
        if status:
            if status not in FLIGHT_STATUSES:
                raise bad_field(
                    "status", "status must be one of: " + ", ".join(FLIGHT_STATUSES)
                )
            query = query.filter(Flight.status == status)
        airline_id = arg_int("airline_id")
        if airline_id is not None:
            query = query.filter(Flight.airline_id == airline_id)
        if request.args.get("assigned_to_me", "").lower() == "true":
            query = query.filter(Flight.user_id == g.current_user.id)

        result = query.order_by(Flight.departure_time, Flight.id).paginate(
            page=page, per_page=per_page, error_out=False
        )
        taken = seats_taken([flight.id for flight in result.items])
        items = [
            _flight_to_dict(flight, taken.get(flight.id, 0))
            for flight in result.items
        ]
        return jsonify(page_response(items, page, per_page, result.total)), 200

    protected_dashboard = dashboard_required(*ALL_ROLES)(flights_dashboard)
    protected_flight_list = roles_required(*ALL_ROLES)(list_flights)

    @app.get("/")
    def flights_root():
        response_type = request.accept_mimetypes.best_match(
            ["application/json", "text/html"]
        )
        if response_type == "application/json":
            return protected_flight_list()
        return protected_dashboard()

    @app.get("/<int:flight_id>")
    @roles_required(*ALL_ROLES)
    def get_flight(flight_id):
        flight = (
            Flight.query.options(joinedload(Flight.aircraft))
            .filter_by(id=flight_id)
            .first()
        )
        if flight is None:
            raise ApiError(404, "FLIGHT_NOT_FOUND", f"Flight {flight_id} not found")
        return jsonify(one_flight_json(flight, detail=True)), 200

    @app.post("/")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def create_flight():
        user = g.current_user
        fields = _read_fields(get_json_body(), creating=True)
        fields.pop("status", None)
        fields["airline_id"] = airline_for_write(user, fields.get("airline_id"))
        _check_airports_and_times(
            fields["departure_airport"],
            fields["arrival_airport"],
            fields["departure_time"],
            fields["arrival_time"],
        )
        if fields["departure_time"] <= utcnow():
            raise ApiError(422, "PAST_DATE", "departure_time must be in the future")
        if not airline_exists(fields["airline_id"]):
            raise ApiError(
                404, "AIRLINE_NOT_FOUND", f"Airline {fields['airline_id']} not found"
            )

        aircraft = _lock_aircraft(fields["aircraft_id"])
        _check_aircraft_usable(aircraft, fields["airline_id"])
        _check_pilot(fields.get("user_id"))
        if _aircraft_busy(
            aircraft.id, fields["departure_time"], fields["arrival_time"]
        ):
            raise ApiError(
                409,
                "AIRCRAFT_BUSY",
                f"Aircraft {aircraft.registration_number} is already flying at that time",
            )
        if _duplicate_exists(fields["flight_number"], fields["departure_time"]):
            raise ApiError(
                409,
                "FLIGHT_EXISTS",
                f"Flight {fields['flight_number']} already departs at that time",
            )

        flight = Flight(status="scheduled", **fields)
        db.session.add(flight)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise ApiError(
                409,
                "FLIGHT_EXISTS",
                f"Flight {fields['flight_number']} already departs at that time",
            )
        return jsonify(one_flight_json(flight)), 201

    @app.put("/<int:flight_id>")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def update_flight(flight_id):
        user = g.current_user
        flight = get_flight_or_404(flight_id, lock=True)
        require_airline_access(user, flight.airline_id)
        if flight.status in ("arrived", "cancelled"):
            raise ApiError(
                409, "FLIGHT_LOCKED", f"A {flight.status} flight can't be changed"
            )
        fields = _read_fields(get_json_body(), creating=False)
        if "airline_id" in fields and fields["airline_id"] != flight.airline_id:
            raise ApiError(
                422,
                "AIRLINE_CHANGE_NOT_ALLOWED",
                "A flight can't be moved to a different airline",
            )
        fields.pop("airline_id", None)
        new_status = fields.pop("status", None)
        if not fields and new_status is None:
            raise ApiError(400, "NO_FIELDS", "Send at least one field to update")
        if fields and flight.status not in EDITABLE:
            raise ApiError(
                409,
                "FLIGHT_LOCKED",
                "Only scheduled or delayed flights can have their details edited",
            )

        if new_status is not None and new_status != flight.status:
            if new_status == "cancelled":
                raise ApiError(
                    409,
                    "USE_CANCEL_ENDPOINT",
                    "Use PUT /flights/<id>/cancel to cancel a flight",
                )
            if new_status not in TRANSITIONS[flight.status]:
                raise ApiError(
                    409,
                    "INVALID_TRANSITION",
                    f"A {flight.status} flight can't become {new_status}",
                    {
                        "from": flight.status,
                        "to": new_status,
                        "allowed": sorted(
                            TRANSITIONS[flight.status] - {"cancelled"}
                        ),
                    },
                )

        if fields:
            merged = {
                key: fields.get(key, getattr(flight, key))
                for key in (
                    "flight_number",
                    "aircraft_id",
                    "departure_airport",
                    "arrival_airport",
                    "departure_time",
                    "arrival_time",
                )
            }
            _check_airports_and_times(
                merged["departure_airport"],
                merged["arrival_airport"],
                merged["departure_time"],
                merged["arrival_time"],
            )
            if (
                merged["departure_time"] != flight.departure_time
                and merged["departure_time"] <= utcnow()
            ):
                raise ApiError(
                    422, "PAST_DATE", "departure_time must be in the future"
                )
            aircraft = _lock_aircraft(merged["aircraft_id"])
            aircraft_changed = merged["aircraft_id"] != flight.aircraft_id
            times_changed = (
                merged["departure_time"] != flight.departure_time
                or merged["arrival_time"] != flight.arrival_time
            )
            if aircraft_changed:
                _check_aircraft_usable(aircraft, flight.airline_id)
                passengers_taken = seats_taken([flight.id]).get(flight.id, 0)
                if passengers_taken > aircraft.passenger_capacity:
                    raise ApiError(
                        409,
                        "CAPACITY_TOO_LOW",
                        f"This flight has {passengers_taken} passengers booked, but "
                        f"the aircraft seats {aircraft.passenger_capacity}",
                    )
            if (aircraft_changed or times_changed) and _aircraft_busy(
                aircraft.id,
                merged["departure_time"],
                merged["arrival_time"],
                exclude_id=flight.id,
            ):
                raise ApiError(
                    409,
                    "AIRCRAFT_BUSY",
                    f"Aircraft {aircraft.registration_number} is already flying at that time",
                )
            if "user_id" in fields:
                _check_pilot(fields["user_id"])
            if (
                "flight_number" in fields or "departure_time" in fields
            ) and _duplicate_exists(
                merged["flight_number"],
                merged["departure_time"],
                exclude_id=flight.id,
            ):
                raise ApiError(
                    409,
                    "FLIGHT_EXISTS",
                    f"Flight {merged['flight_number']} already departs at that time",
                )
            if (
                new_status is None
                and flight.status == "scheduled"
                and merged["departure_time"] > flight.departure_time
            ):
                new_status = "delayed"

        for key, value in fields.items():
            setattr(flight, key, value)
        if new_status is not None and new_status != flight.status:
            flight.status = new_status
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise ApiError(
                409,
                "FLIGHT_EXISTS",
                "Another flight already has that number and departure time",
            )
        return jsonify(one_flight_json(flight)), 200

    @app.put("/<int:flight_id>/cancel")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def cancel_flight(flight_id):
        user = g.current_user
        flight = get_flight_or_404(flight_id, lock=True)
        require_airline_access(user, flight.airline_id)
        if flight.status == "cancelled":
            raise ApiError(409, "ALREADY_CANCELLED", "This flight is already cancelled")
        if flight.status not in EDITABLE:
            raise ApiError(
                409, "CANNOT_CANCEL", f"A {flight.status} flight can't be cancelled"
            )
        flight.status = "cancelled"
        cancel_bookings_for_flight(flight.id)
        db.session.commit()
        return jsonify(one_flight_json(flight)), 200

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5005")))