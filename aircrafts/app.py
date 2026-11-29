import os
import re

from flask import Flask, g, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt_identity
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix

from common import (
    ADMIN,
    AIRLINE_STAFF,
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
    get_user_role,
    max_seats_taken_on_future_flights,
)
from models import AIRCRAFT_STATUSES, Aircraft, flights_table

REGISTRATION_RE = re.compile(r"^[A-Z0-9-]{2,10}$")
WRITABLE_STATUSES = ("active", "maintenance")


def _required_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value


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
        db.metadata.create_all(bind=db.engine, tables=[Aircraft.__table__])

    def get_aircraft_or_404(aircraft_id, lock=False):
        query = Aircraft.query.filter_by(id=aircraft_id)
        if lock:
            query = query.with_for_update()
        aircraft = query.first()
        if aircraft is None:
            raise ApiError(
                404, "AIRCRAFT_NOT_FOUND", f"Aircraft {aircraft_id} not found"
            )
        return aircraft

    def read_fields(data, creating):
        if creating:
            require_fields(
                data,
                [
                    "registration_number",
                    "manufacturer",
                    "model",
                    "passenger_capacity",
                ],
            )
        fields = {}
        if "airline_id" in data:
            fields["airline_id"] = as_int(data, "airline_id")
        if "registration_number" in data:
            registration = as_str(data, "registration_number", 10).upper()
            if not REGISTRATION_RE.fullmatch(registration):
                raise bad_field(
                    "registration_number",
                    "registration_number may only contain letters, digits and hyphens",
                )
            fields["registration_number"] = registration
        if "manufacturer" in data:
            fields["manufacturer"] = as_str(data, "manufacturer", 50)
        if "model" in data:
            fields["model"] = as_str(data, "model", 50)
        if "passenger_capacity" in data:
            capacity = as_int(data, "passenger_capacity")
            if capacity <= 0:
                raise ApiError(
                    422,
                    "INVALID_CAPACITY",
                    "passenger_capacity must be greater than 0",
                    {"field": "passenger_capacity"},
                )
            fields["passenger_capacity"] = capacity
        if "status" in data:
            status = data["status"]
            if status == "retired":
                raise ApiError(
                    422,
                    "USE_RETIRE_ENDPOINT",
                    "Use PUT /aircrafts/<id>/retire to retire an aircraft",
                )
            if not isinstance(status, str) or status not in WRITABLE_STATUSES:
                raise ApiError(
                    422,
                    "INVALID_STATUS",
                    "status must be one of: " + ", ".join(WRITABLE_STATUSES),
                    {"field": "status"},
                )
            fields["status"] = status
        return fields

    def paginated_aircrafts():
        page, per_page = get_pagination()
        query = Aircraft.query
        airline_id = arg_int("airline_id")
        if airline_id is not None:
            query = query.filter(Aircraft.airline_id == airline_id)
        status = request.args.get("status")
        if status:
            if status not in AIRCRAFT_STATUSES:
                raise bad_field(
                    "status", "status must be one of: " + ", ".join(AIRCRAFT_STATUSES)
                )
            query = query.filter(Aircraft.status == status)
        result = query.order_by(Aircraft.id).paginate(
            page=page, per_page=per_page, error_out=False
        )
        return page, per_page, result

    def aircraft_dashboard():
        _, _, result = paginated_aircrafts()
        role = get_user_role(int(get_jwt_identity()))
        can_modify = role in (ADMIN, AIRLINE_STAFF)
        return render_template(
            "aircraft.html",
            aircrafts=result.items,
            selected_status=request.args.get("status", ""),
            total=result.total,
            can_modify=can_modify,
        )

    def list_aircrafts():
        page, per_page, result = paginated_aircrafts()
        body = page_response(
            [aircraft.to_dict() for aircraft in result.items],
            page,
            per_page,
            result.total,
        )
        return jsonify(body), 200

    protected_dashboard = dashboard_required(
        ADMIN, AIRLINE_STAFF, PILOT
    )(aircraft_dashboard)
    protected_aircraft_list = roles_required(
        ADMIN, AIRLINE_STAFF, PILOT
    )(list_aircrafts)

    @app.get("/")
    def aircraft_root():
        response_type = request.accept_mimetypes.best_match(
            ["application/json", "text/html"]
        )
        if response_type == "application/json":
            return protected_aircraft_list()
        return protected_dashboard()

    @app.get("/<int:aircraft_id>")
    @roles_required(ADMIN, AIRLINE_STAFF, PILOT)
    def get_aircraft(aircraft_id):
        return jsonify(get_aircraft_or_404(aircraft_id).to_dict()), 200

    @app.post("/")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def create_aircraft():
        user = g.current_user
        fields = read_fields(get_json_body(), creating=True)
        airline_id = airline_for_write(user, fields.get("airline_id"))
        if not airline_exists(airline_id):
            raise ApiError(404, "AIRLINE_NOT_FOUND", f"Airline {airline_id} not found")
        if Aircraft.query.filter_by(
            registration_number=fields["registration_number"]
        ).first():
            raise ApiError(
                409,
                "REGISTRATION_TAKEN",
                f"Registration {fields['registration_number']} already exists",
            )
        values = {key: value for key, value in fields.items() if key != "airline_id"}
        values.setdefault("status", "active")
        aircraft = Aircraft(airline_id=airline_id, **values)
        db.session.add(aircraft)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise ApiError(
                409,
                "REGISTRATION_TAKEN",
                f"Registration {fields['registration_number']} already exists",
            )
        return jsonify(aircraft.to_dict()), 201

    @app.put("/<int:aircraft_id>")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def update_aircraft(aircraft_id):
        user = g.current_user
        aircraft = get_aircraft_or_404(aircraft_id, lock=True)
        require_airline_access(user, aircraft.airline_id)
        if aircraft.status == "retired":
            raise ApiError(409, "AIRCRAFT_RETIRED", "A retired aircraft can't be edited")
        fields = read_fields(get_json_body(), creating=False)
        if "airline_id" in fields and fields["airline_id"] != aircraft.airline_id:
            raise ApiError(
                422,
                "AIRLINE_CHANGE_NOT_ALLOWED",
                "An aircraft can't be moved to a different airline",
            )
        fields.pop("airline_id", None)
        if not fields:
            raise ApiError(400, "NO_FIELDS", "Send at least one field to update")

        registration = fields.get("registration_number")
        if registration and registration != aircraft.registration_number:
            conflict = Aircraft.query.filter(
                Aircraft.registration_number == registration,
                Aircraft.id != aircraft.id,
            ).first()
            if conflict:
                raise ApiError(
                    409,
                    "REGISTRATION_TAKEN",
                    f"Registration {registration} already exists",
                )

        new_capacity = fields.get("passenger_capacity")
        if new_capacity is not None and new_capacity < aircraft.passenger_capacity:
            passengers_taken = max_seats_taken_on_future_flights(
                aircraft.id, utcnow()
            )
            if new_capacity < passengers_taken:
                raise ApiError(
                    409,
                    "CAPACITY_TOO_LOW",
                    f"A future flight already has {passengers_taken} passengers booked",
                    {
                        "passengers_booked": passengers_taken,
                        "requested_capacity": new_capacity,
                    },
                )

        for key, value in fields.items():
            setattr(aircraft, key, value)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise ApiError(409, "REGISTRATION_TAKEN", "That registration already exists")
        return jsonify(aircraft.to_dict()), 200

    @app.put("/<int:aircraft_id>/retire")
    @roles_required(ADMIN, AIRLINE_STAFF)
    def retire_aircraft(aircraft_id):
        aircraft = get_aircraft_or_404(aircraft_id, lock=True)
        require_airline_access(g.current_user, aircraft.airline_id)
        if aircraft.status == "retired":
            raise ApiError(409, "ALREADY_RETIRED", "This aircraft is already retired")
        upcoming = db.session.execute(
            select(flights_table.c.id)
            .where(
                flights_table.c.aircraft_id == aircraft.id,
                flights_table.c.status.in_(
                    ("scheduled", "delayed", "boarding", "departed")
                ),
                flights_table.c.arrival_time > utcnow(),
            )
            .limit(1)
        ).first()
        if upcoming:
            raise ApiError(
                409,
                "HAS_UPCOMING_FLIGHTS",
                "This aircraft still has upcoming flights. Cancel or reassign them first.",
            )
        aircraft.status = "retired"
        db.session.commit()
        return jsonify(aircraft.to_dict()), 200

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5004")))