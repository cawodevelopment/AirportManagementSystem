from datetime import datetime, timezone
import os
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import DateTime, Integer, String, event, select, text
from sqlalchemy.orm import Mapped, mapped_column
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
app.config.update(
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL"),
)

JWTManager(app)
db = SQLAlchemy(app)

class CheckIn(db.Model):
    __tablename__ = "checkins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    passenger_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    seat_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    baggage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CHECKED_IN")
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "booking_id": self.booking_id,
            "passenger_id": self.passenger_id,
            "seat_number": self.seat_number,
            "baggage_count": self.baggage_count,
            "status": self.status,
            "checked_in_at": self.checked_in_at.isoformat() if self.checked_in_at else None,
        }

def normalized_id(value: str) -> str | None:
    try:
        parsed = int(value.strip())
    except ValueError:
        return None
    return str(parsed) if parsed > 0 else None

def serialize_checkin(checkin: CheckIn, include_passenger: bool = True) -> dict:
    result = checkin.to_dict()
    if not include_passenger:
        result.pop("passenger_id", None)
    return result

def booking_details(booking_id: str):
    return db.session.execute(
        text("SELECT user_id, status FROM bookings WHERE id = :booking_id"),
        {"booking_id": int(booking_id)},
    ).first()

def validate_booking_owner(booking_id: str, passenger_id: str):
    booking = booking_details(booking_id)
    if booking is None:
        return jsonify({"error": "Booking not found"}), 404
    if booking.status == "CANCELLED":
        return jsonify({"error": "Cancelled bookings cannot be checked in"}), 409
    if str(booking.user_id) != passenger_id:
        return jsonify({"error": "Passenger ID must match the booking owner's account"}), 400
    return None

with app.app_context():
    if db.engine.dialect.name == "sqlite":
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    db.create_all()

@app.get("/")
@jwt_filter
def get_checkins():
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("PASSENGER", "CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    user_id = str(get_jwt_identity())
    response_type = request.accept_mimetypes.best_match(["application/json", "text/html"])
    if response_type == "text/html":
        return render_template("index.html", role=role, can_modify=role in {"CHECK_IN_AGENT", "ADMIN"})

    stmt = select(CheckIn).order_by(CheckIn.id.desc())
    if role == "PASSENGER":
        stmt = stmt.where(CheckIn.passenger_id == user_id)

    items = db.session.scalars(stmt).all()
    return jsonify(
        {"checkins": [serialize_checkin(item, include_passenger=role != "PASSENGER") for item in items]}
    ), 200

@app.get("/booking/<string:booking_id>")
@jwt_filter
def get_checkins_by_booking_id(booking_id: str):
    user_id = str(get_jwt_identity())
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("PASSENGER", "CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    stmt = select(CheckIn).where(CheckIn.booking_id == booking_id).order_by(CheckIn.id.desc())
    if role == "PASSENGER":
        stmt = stmt.where(CheckIn.passenger_id == user_id)

    items = db.session.scalars(stmt).all()
    return jsonify(
        {
            "booking_id": booking_id,
            "checkins": [
                serialize_checkin(item, include_passenger=role != "PASSENGER")
                for item in items
            ],
        }
    ), 200

@app.get("/options")
@jwt_filter
def get_checkin_options():
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("PASSENGER", "CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    user_id = None
    if role == "PASSENGER":
        user_id = normalized_id(str(get_jwt_identity()))
        if user_id is None:
            return jsonify({"error": "Invalid user identity"}), 401

        booking_rows = db.session.execute(
            text(
                """
                SELECT id, booking_reference, status
                FROM bookings
                WHERE user_id = :user_id
                ORDER BY id DESC
                """
            ),
            {"user_id": int(user_id)},
        ).mappings()
        bookings = [
            {
                "id": row["id"],
                "booking_reference": row["booking_reference"],
                "status": row["status"],
            }
            for row in booking_rows
        ]

        checkin_rows = db.session.execute(
            text(
                """
                SELECT checkins.id, checkins.booking_id, checkins.seat_number,
                       checkins.status, bookings.booking_reference
                FROM checkins
                LEFT JOIN bookings ON CAST(bookings.id AS TEXT) = checkins.booking_id
                WHERE checkins.passenger_id = :user_id
                ORDER BY checkins.id DESC
                """
            ),
            {"user_id": user_id},
        ).mappings()
        checkins = [
            {
                "id": row["id"],
                "booking_id": row["booking_id"],
                "seat_number": row["seat_number"],
                "status": row["status"],
                "booking_reference": row["booking_reference"],
            }
            for row in checkin_rows
        ]
        return jsonify({"bookings": bookings, "checkins": checkins}), 200

    booking_rows = db.session.execute(
        text(
            """
            SELECT bookings.id, bookings.booking_reference, bookings.user_id, bookings.status,
                   users.first_name, users.last_name, users.email
            FROM bookings
            LEFT JOIN users ON users.id = bookings.user_id
            WHERE (:user_id IS NULL OR bookings.user_id = :user_id)
            ORDER BY bookings.id DESC
            """
        ),
        {"user_id": int(user_id) if user_id is not None else None},
    ).mappings()
    bookings = []
    for row in booking_rows:
        booking = {
            "id": row["id"],
            "booking_reference": row["booking_reference"],
            "status": row["status"],
        }
        passenger_name = " ".join(
            part for part in (row["first_name"], row["last_name"]) if part
        ).strip() or f"Account {row['user_id']}"
        booking.update(
            {
                "user_id": row["user_id"],
                "passenger_name": passenger_name,
                "passenger_email": row["email"],
            }
        )
        bookings.append(booking)

    checkin_rows = db.session.execute(
        text(
            """
            SELECT checkins.id, checkins.booking_id, checkins.passenger_id,
                   checkins.seat_number, checkins.status, bookings.booking_reference,
                   users.first_name, users.last_name, users.email
            FROM checkins
            LEFT JOIN bookings ON CAST(bookings.id AS TEXT) = checkins.booking_id
            LEFT JOIN users ON users.id = CAST(checkins.passenger_id AS INTEGER)
            WHERE (:user_id IS NULL OR checkins.passenger_id = :user_id)
            ORDER BY checkins.id DESC
            """
        ),
        {"user_id": user_id},
    ).mappings()
    checkins = []
    for row in checkin_rows:
        checkin = {
            "id": row["id"],
            "booking_id": row["booking_id"],
            "seat_number": row["seat_number"],
            "status": row["status"],
            "booking_reference": row["booking_reference"],
        }
        passenger_name = " ".join(
            part for part in (row["first_name"], row["last_name"]) if part
        ).strip() or f"Account {row['passenger_id']}"
        checkin.update(
            {
                "passenger_id": row["passenger_id"],
                "passenger_name": passenger_name,
                "passenger_email": row["email"],
            }
        )
        checkins.append(checkin)

    return jsonify({"bookings": bookings, "checkins": checkins}), 200

@app.get("/<int:checkin_id>")
@jwt_filter
def get_checkin(checkin_id: int):
    user_id = str(get_jwt_identity())
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("PASSENGER", "CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    checkin = db.session.get(CheckIn, checkin_id)
    if checkin is None:
        return jsonify({"error": "Check-in not found"}), 404
    if role == "PASSENGER" and checkin.passenger_id != user_id:
        return jsonify({"error": "Forbidden"}), 403

    return jsonify(
        {"checkin": serialize_checkin(checkin, include_passenger=role != "PASSENGER")}
    ), 200

@app.post("/")
@jwt_filter
def create_checkin():
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    booking_id = payload.get("booking_id")
    passenger_id = payload.get("passenger_id")
    if not isinstance(booking_id, str) or not isinstance(passenger_id, str):
        return jsonify({"error": "booking_id and passenger_id are required"}), 400

    booking_id = normalized_id(booking_id)
    passenger_id = normalized_id(passenger_id)
    if booking_id is None or passenger_id is None:
        return jsonify({"error": "booking_id and passenger_id must be positive whole numbers"}), 400
    validation_error = validate_booking_owner(booking_id, passenger_id)
    if validation_error is not None:
        return validation_error

    seat_number = payload.get("seat_number")
    if seat_number is not None and not isinstance(seat_number, str):
        return jsonify({"error": "seat_number must be a string or null"}), 400

    baggage_count = payload.get("baggage_count", 0)
    if isinstance(baggage_count, bool) or not isinstance(baggage_count, int):
        return jsonify({"error": "baggage_count must be an integer"}), 400
    if baggage_count < 0:
        return jsonify({"error": "baggage_count must be a non-negative integer"}), 400

    checkin = CheckIn(
        booking_id=booking_id,
        passenger_id=passenger_id,
        seat_number=seat_number.strip() if seat_number else None,
        baggage_count=baggage_count,
        status="CHECKED_IN",
        checked_in_at=datetime.now(timezone.utc),
    )

    db.session.add(checkin)
    db.session.commit()
    db.session.refresh(checkin)
    return jsonify({"checkin": checkin.to_dict()}), 201

@app.put("/<int:checkin_id>")
@jwt_filter
def update_checkin(checkin_id: int):
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    checkin = db.session.get(CheckIn, checkin_id)
    if checkin is None:
        return jsonify({"error": "Check-in not found"}), 404

    if "booking_id" in payload:
        booking_id = payload["booking_id"]
        if not isinstance(booking_id, str):
            return jsonify({"error": "booking_id must be a string"}), 400
        booking_id = normalized_id(booking_id)
        if booking_id is None:
            return jsonify({"error": "booking_id must be a positive whole number"}), 400
        checkin.booking_id = booking_id

    if "passenger_id" in payload:
        passenger_id = payload["passenger_id"]
        if not isinstance(passenger_id, str):
            return jsonify({"error": "passenger_id must be a string"}), 400
        passenger_id = normalized_id(passenger_id)
        if passenger_id is None:
            return jsonify({"error": "passenger_id must be a positive whole number"}), 400
        checkin.passenger_id = passenger_id

    validation_error = validate_booking_owner(checkin.booking_id, checkin.passenger_id)
    if validation_error is not None:
        return validation_error

    if "seat_number" in payload:
        seat_number = payload["seat_number"]
        if seat_number is not None and not isinstance(seat_number, str):
            return jsonify({"error": "seat_number must be a string or null"}), 400
        checkin.seat_number = seat_number.strip() if seat_number else None

    if "baggage_count" in payload:
        baggage_count = payload["baggage_count"]
        if isinstance(baggage_count, bool) or not isinstance(baggage_count, int):
            return jsonify({"error": "baggage_count must be an integer"}), 400
        if baggage_count < 0:
            return jsonify({"error": "baggage_count must be a non-negative integer"}), 400
        checkin.baggage_count = baggage_count

    if "status" in payload:
        status = payload["status"]
        if not isinstance(status, str):
            return jsonify({"error": "status must be a string"}), 400
        status = status.strip().upper()
        if status not in {"CHECKED_IN", "CANCELLED"}:
            return jsonify({"error": "Invalid status"}), 400
        checkin.status = status

    db.session.commit()
    db.session.refresh(checkin)
    return jsonify({"checkin": checkin.to_dict()}), 200

@app.delete("/<int:checkin_id>")
@jwt_filter
def cancel_checkin(checkin_id: int):
    role = str((get_jwt() or {}).get("role", "")).upper()
    if role not in ("CHECK_IN_AGENT", "ADMIN"):
        return jsonify({"error": "Forbidden: insufficient role permissions"}), 403

    checkin = db.session.get(CheckIn, checkin_id)
    if checkin is None:
        return jsonify({"error": "Check-in not found"}), 404

    checkin.status = "CANCELLED"
    db.session.commit()
    db.session.refresh(checkin)
    return jsonify({"message": "Check-in cancelled", "checkin": checkin.to_dict()}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5009)