from datetime import datetime, timezone
import os
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import DateTime, Integer, String, event, select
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
        return render_template("index.html", user_id=user_id, role=role, can_modify=role in {"CHECK_IN_AGENT", "ADMIN"})

    stmt = select(CheckIn).order_by(CheckIn.id.desc())
    if role == "PASSENGER":
        stmt = stmt.where(CheckIn.passenger_id == user_id)

    items = db.session.scalars(stmt).all()
    return jsonify({"checkins": [item.to_dict() for item in items]}), 200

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
    return jsonify({"booking_id": booking_id, "checkins": [item.to_dict() for item in items]}), 200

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

    return jsonify({"checkin": checkin.to_dict()}), 200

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

    booking_id = booking_id.strip()
    passenger_id = passenger_id.strip()
    if not booking_id or not passenger_id:
        return jsonify({"error": "booking_id and passenger_id are required"}), 400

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
        booking_id = booking_id.strip()
        if not booking_id:
            return jsonify({"error": "booking_id cannot be empty"}), 400
        checkin.booking_id = booking_id

    if "passenger_id" in payload:
        passenger_id = payload["passenger_id"]
        if not isinstance(passenger_id, str):
            return jsonify({"error": "passenger_id must be a string"}), 400
        passenger_id = passenger_id.strip()
        if not passenger_id:
            return jsonify({"error": "passenger_id cannot be empty"}), 400
        checkin.passenger_id = passenger_id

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