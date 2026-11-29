import os
import re
import secrets
import time
from functools import wraps
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
app.config["JWT_SECRET_KEY"] = os.environ["JWT_SECRET_KEY"]
app.config["JWT_TOKEN_LOCATION"] = ["cookies"]
app.config["JWT_COOKIE_CSRF_PROTECT"] = True
app.config["JWT_COOKIE_SECURE"] = False
JWTManager(app)

engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

BAGGAGE_TYPES = {"CHECKED", "CARRY_ON", "OVERSIZED", "SPECIAL"}
STATUSES = ["REGISTERED", "SCREENING", "CLEARED", "FLAGGED", "LOADED", "CLAIMED"]
MAX_WEIGHT_KG = 50
TAG_RE = re.compile(r"^[A-Z0-9-]{6,20}$")

READ_ROLES = ("ADMIN", "AIRLINE_STAFF", "PILOT", "CHECK_IN_AGENT", "PASSENGER")
WRITE_ROLES = ("ADMIN", "CHECK_IN_AGENT")

STATUS_ROLES = {
    "REGISTERED": {"ADMIN", "CHECK_IN_AGENT"},
    "SCREENING": {"ADMIN", "AIRLINE_STAFF"},
    "CLEARED": {"ADMIN", "AIRLINE_STAFF"},
    "FLAGGED": {"ADMIN", "AIRLINE_STAFF"},
    "LOADED": {"ADMIN", "AIRLINE_STAFF", "PILOT"},
    "CLAIMED": {"ADMIN", "AIRLINE_STAFF"},
}

COLUMNS = "id, check_in_id, baggage_tag, weight_kg, baggage_type, status, registered_at"
QUALIFIED_COLUMNS = ", ".join(f"baggage.{column}" for column in COLUMNS.split(", "))
PASSENGER_SCOPE = """
    baggage.check_in_id IN (
        SELECT checkin.id
        FROM booking_check_ins AS checkin
        JOIN passenger_flights AS passenger_flight
            ON passenger_flight.id = checkin.passenger_flight_id
        JOIN booking_passengers AS booking_passenger
            ON booking_passenger.id = passenger_flight.passenger_id
        JOIN bookings AS booking
            ON booking.id = booking_passenger.booking_id
        WHERE booking.user_id = :user_id
    )
"""

def init_db():
    for attempt in range(15):
        try:
            with engine.begin() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS baggage (
                        id            SERIAL PRIMARY KEY,
                        check_in_id   INTEGER      NOT NULL,
                        baggage_tag   VARCHAR(20)  NOT NULL UNIQUE,
                        weight_kg     NUMERIC(5,2) NOT NULL CHECK (weight_kg > 0),
                        baggage_type  VARCHAR(20)  NOT NULL,
                        status        VARCHAR(20)  NOT NULL DEFAULT 'REGISTERED',
                        registered_at TIMESTAMPTZ  NOT NULL DEFAULT NOW()
                    )
                """))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_baggage_check_in ON baggage (check_in_id)"
                ))
            return
        except OperationalError:
            time.sleep(2)
    raise RuntimeError("Could not connect to the database")


def to_dict(row):
    d = dict(row._mapping)
    d["weight_kg"] = float(d["weight_kg"])
    d["registered_at"] = d["registered_at"].isoformat()
    return d

def roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if get_jwt().get("role") not in roles:
                return jsonify(error="Your role cannot do this."), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def error(message, code=400):
    return jsonify(error=message), code


def _current_user_id():
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return None
    return user_id if user_id > 0 else None


def _list_filters():
    where, params = [], {}
    status = request.args.get("status", "").upper()
    if status:
        if status not in STATUSES:
            return None, None, error("Unknown status filter.")
        where.append("baggage.status = :status")
        params["status"] = status
    check_in = request.args.get("check_in_id")
    if check_in:
        if not check_in.isdigit():
            return None, None, error("check_in_id must be a whole number.")
        where.append("baggage.check_in_id = :check_in_id")
        params["check_in_id"] = int(check_in)
    tag = request.args.get("tag", "").upper()
    if tag:
        where.append("baggage.baggage_tag LIKE :tag")
        params["tag"] = f"%{tag}%"
    return where, params, None


def validate(data, require_all):
    clean = {}

    if require_all or "check_in_id" in data:
        v = data.get("check_in_id")
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            return None, "check_in_id must be a positive whole number."
        clean["check_in_id"] = v

    if require_all or "weight_kg" in data:
        try:
            w = round(float(data.get("weight_kg")), 2)
        except (TypeError, ValueError):
            return None, "weight_kg must be a number."
        if not 0 < w <= MAX_WEIGHT_KG:
            return None, f"weight_kg must be above 0 and at most {MAX_WEIGHT_KG}."
        clean["weight_kg"] = w

    if require_all or "baggage_type" in data:
        t = str(data.get("baggage_type", "")).upper()
        if t not in BAGGAGE_TYPES:
            return None, f"baggage_type must be one of: {', '.join(sorted(BAGGAGE_TYPES))}."
        clean["baggage_type"] = t

    if "baggage_tag" in data and data["baggage_tag"]:
        tag = str(data["baggage_tag"]).upper()
        if not TAG_RE.match(tag):
            return None, "baggage_tag must be 6-20 characters: letters, numbers or hyphens."
        clean["baggage_tag"] = tag

    return clean, None

@app.get("/")
@jwt_filter
@roles_required(*READ_ROLES)
def list_baggage():
    role = get_jwt().get("role")
    user_id = _current_user_id() if role == "PASSENGER" else None
    if role == "PASSENGER" and user_id is None:
        return error("Invalid user identity.", 401)

    response_type = request.accept_mimetypes.best_match(
        ["application/json", "text/html"]
    )
    if response_type == "text/html":
        return render_template(
            "index.html",
            can_write=role in WRITE_ROLES,
            can_delete=role == "ADMIN",
        )

    where, params, filter_error = _list_filters()
    if filter_error:
        return filter_error
    if user_id is not None:
        where.append(PASSENGER_SCOPE)
        params["user_id"] = user_id

    sql = f"SELECT {COLUMNS} FROM baggage"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY registered_at DESC LIMIT 500"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return jsonify([to_dict(r) for r in rows])


@app.get("/booking/<int:booking_id>")
@jwt_filter
@roles_required(*READ_ROLES)
def baggage_for_booking(booking_id):
    role = get_jwt().get("role")
    booking_params = {"booking_id": booking_id}
    booking_sql = "SELECT id FROM bookings WHERE id = :booking_id"
    if role == "PASSENGER":
        user_id = _current_user_id()
        if user_id is None:
            return error("Invalid user identity.", 401)
        booking_sql += " AND user_id = :user_id"
        booking_params["user_id"] = user_id

    where, filter_params, filter_error = _list_filters()
    if filter_error:
        return filter_error
    params = {**booking_params, **filter_params}
    where.append("booking.id = :booking_id")

    sql = f"""SELECT {QUALIFIED_COLUMNS}
              FROM baggage
              JOIN booking_check_ins AS checkin
                  ON checkin.id = baggage.check_in_id
              JOIN passenger_flights AS passenger_flight
                  ON passenger_flight.id = checkin.passenger_flight_id
              JOIN booking_passengers AS booking_passenger
                  ON booking_passenger.id = passenger_flight.passenger_id
              JOIN bookings AS booking
                  ON booking.id = booking_passenger.booking_id
              WHERE {" AND ".join(where)}
              ORDER BY baggage.registered_at DESC"""
    with engine.connect() as conn:
        if conn.execute(text(booking_sql), booking_params).first() is None:
            return error("Booking not found.", 404)
        rows = conn.execute(text(sql), params).fetchall()
    return jsonify([to_dict(row) for row in rows])


@app.post("/")
@jwt_filter
@roles_required(*WRITE_ROLES)
def create_baggage():
    clean, err = validate(request.get_json(silent=True) or {}, require_all=True)
    if err:
        return error(err)
    for _ in range(5):
        tag = clean.get("baggage_tag") or "BG" + secrets.token_hex(4).upper()
        try:
            with engine.begin() as conn:
                row = conn.execute(
                    text(f"""INSERT INTO baggage
                             (check_in_id, baggage_tag, weight_kg, baggage_type)
                             VALUES (:check_in_id, :tag, :weight_kg, :baggage_type)
                             RETURNING {COLUMNS}"""),
                    {**clean, "tag": tag},
                ).one()
            return jsonify(to_dict(row)), 201
        except IntegrityError:
            if "baggage_tag" in clean:
                return error("That baggage tag is already registered.", 409)
    return error("Could not generate a unique tag. Try again.", 500)


@app.get("/<int:bag_id>")
@jwt_filter
@roles_required(*READ_ROLES)
def get_baggage(bag_id):
    params = {"id": bag_id}
    where = ["id = :id"]
    if get_jwt().get("role") == "PASSENGER":
        user_id = _current_user_id()
        if user_id is None:
            return error("Invalid user identity.", 401)
        where.append(PASSENGER_SCOPE)
        params["user_id"] = user_id
    with engine.connect() as conn:
        row = conn.execute(
            text(f"SELECT {COLUMNS} FROM baggage WHERE {' AND '.join(where)}"), params
        ).first()
    return jsonify(to_dict(row)) if row else error("Baggage not found.", 404)


@app.put("/<int:bag_id>")
@jwt_filter
@roles_required(*WRITE_ROLES)
def update_baggage(bag_id):
    clean, err = validate(request.get_json(silent=True) or {}, require_all=False)
    if err:
        return error(err)
    if not clean:
        return error("Nothing to update.")
    sets = ", ".join(f"{k} = :{k}" for k in clean)
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text(f"UPDATE baggage SET {sets} WHERE id = :id RETURNING {COLUMNS}"),
                {**clean, "id": bag_id},
            ).first()
    except IntegrityError:
        return error("That baggage tag is already registered.", 409)
    return jsonify(to_dict(row)) if row else error("Baggage not found.", 404)


@app.delete("/<int:bag_id>")
@jwt_filter
@roles_required("ADMIN")
def delete_baggage(bag_id):
    with engine.begin() as conn:
        n = conn.execute(text("DELETE FROM baggage WHERE id = :id"), {"id": bag_id}).rowcount
    return ("", 204) if n else error("Baggage not found.", 404)

init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5008")))