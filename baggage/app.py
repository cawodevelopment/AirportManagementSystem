import os
import re
import secrets
from datetime import datetime
from decimal import Decimal
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import CheckConstraint, DateTime, Index, Integer, Numeric, String, create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

class Base(DeclarativeBase):
    pass

class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

class BookingPassenger(Base):
    __tablename__ = "booking_passengers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

class PassengerFlight(Base):
    __tablename__ = "passenger_flights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    passenger_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    flight_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

class BookingCheckIn(Base):
    __tablename__ = "booking_check_ins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    passenger_flight_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)

class Baggage(Base):
    __tablename__ = "baggage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    check_in_id: Mapped[int] = mapped_column(Integer, nullable=False)
    baggage_tag: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    baggage_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="REGISTERED", server_default=text("'REGISTERED'"))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("weight_kg > 0", name="ck_baggage_weight"),
        Index("idx_baggage_check_in", "check_in_id"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "check_in_id": self.check_in_id,
            "baggage_tag": self.baggage_tag,
            "weight_kg": float(self.weight_kg),
            "baggage_type": self.baggage_type,
            "status": self.status,
            "registered_at": self.registered_at.isoformat(),
        }

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)
app.config.update(
    JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_CSRF_PROTECT=True,
    JWT_COOKIE_SECURE=False,
)
JWTManager(app)

engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

Baggage.__table__.create(engine, checkfirst=True)
for index in Baggage.__table__.indexes:
    index.create(engine, checkfirst=True)
session_factory = sessionmaker(bind=engine, expire_on_commit=False)

@app.get("/")
@jwt_filter
def list_baggage():
    role = get_jwt().get("role")
    if role not in ("ADMIN", "CHECK_IN_AGENT", "PASSENGER"):
        return jsonify(error="Your role cannot do this."), 403

    user_id = None
    if role == "PASSENGER":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity."), 401
        if user_id < 1:
            return jsonify(error="Invalid user identity."), 401

    response_type = request.accept_mimetypes.best_match(["application/json", "text/html"])
    if response_type == "text/html":
        return render_template("index.html", role=role)

    filters = []
    status = request.args.get("status", "").upper()
    if status:
        if status not in ("REGISTERED", "SCREENING", "CLEARED", "FLAGGED", "LOADED", "CLAIMED"):
            return jsonify(error="Unknown status filter."), 400
        filters.append(Baggage.status == status)

    check_in = request.args.get("check_in_id")
    if check_in:
        if not check_in.isdigit():
            return jsonify(error="check_in_id must be a whole number."), 400
        filters.append(Baggage.check_in_id == int(check_in))

    tag = request.args.get("tag", "").upper()
    if tag:
        filters.append(Baggage.baggage_tag.like(f"%{tag}%"))

    stmt = select(Baggage)
    if filters:
        stmt = stmt.where(*filters)
    if user_id is not None:
        passenger_check_ins = (
            select(BookingCheckIn.id)
            .join(PassengerFlight, PassengerFlight.id == BookingCheckIn.passenger_flight_id)
            .join(BookingPassenger, BookingPassenger.id == PassengerFlight.passenger_id)
            .join(Booking, Booking.id == BookingPassenger.booking_id)
            .where(Booking.user_id == user_id)
        )
        stmt = stmt.where(Baggage.check_in_id.in_(passenger_check_ins))

    with session_factory() as session:
        items = session.scalars(stmt.order_by(Baggage.registered_at.desc()).limit(500)).all()
        return jsonify([item.to_dict() for item in items])

@app.get("/booking/<int:booking_id>")
@jwt_filter
def baggage_for_booking(booking_id):
    role = get_jwt().get("role")
    if role not in ("ADMIN", "CHECK_IN_AGENT", "PASSENGER"):
        return jsonify(error="Your role cannot do this."), 403

    booking_stmt = select(Booking.id).where(Booking.id == booking_id)
    if role == "PASSENGER":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity."), 401
        if user_id < 1:
            return jsonify(error="Invalid user identity."), 401
        booking_stmt = booking_stmt.where(Booking.user_id == user_id)

    filters = []
    status = request.args.get("status", "").upper()
    if status:
        if status not in ("REGISTERED", "SCREENING", "CLEARED", "FLAGGED", "LOADED", "CLAIMED"):
            return jsonify(error="Unknown status filter."), 400
        filters.append(Baggage.status == status)

    check_in = request.args.get("check_in_id")
    if check_in:
        if not check_in.isdigit():
            return jsonify(error="check_in_id must be a whole number."), 400
        filters.append(Baggage.check_in_id == int(check_in))

    tag = request.args.get("tag", "").upper()
    if tag:
        filters.append(Baggage.baggage_tag.like(f"%{tag}%"))

    with session_factory() as session:
        if session.scalar(booking_stmt) is None:
            return jsonify(error="Booking not found."), 404

        stmt = (
            select(Baggage)
            .join(BookingCheckIn, BookingCheckIn.id == Baggage.check_in_id)
            .join(PassengerFlight, PassengerFlight.id == BookingCheckIn.passenger_flight_id)
            .join(BookingPassenger, BookingPassenger.id == PassengerFlight.passenger_id)
            .join(Booking, Booking.id == BookingPassenger.booking_id)
            .where(Booking.id == booking_id)
        )
        if filters:
            stmt = stmt.where(*filters)
        items = session.scalars(stmt.order_by(Baggage.registered_at.desc())).all()
        return jsonify([item.to_dict() for item in items])

@app.post("/")
@jwt_filter
def create_baggage():
    role = get_jwt().get("role")
    if role not in ("ADMIN", "CHECK_IN_AGENT"):
        return jsonify(error="Your role cannot do this."), 403

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object."), 400

    check_in_id = payload.get("check_in_id")
    if isinstance(check_in_id, bool) or not isinstance(check_in_id, int) or check_in_id < 1:
        return jsonify(error="check_in_id must be a positive whole number."), 400

    try:
        weight_kg = round(float(payload.get("weight_kg")), 2)
    except (TypeError, ValueError):
        return jsonify(error="weight_kg must be a number."), 400
    if not 0 < weight_kg <= 50:
        return jsonify(error="weight_kg must be above 0 and at most 50."), 400

    baggage_type = str(payload.get("baggage_type", "")).upper()
    if baggage_type not in ("CHECKED", "CARRY_ON", "OVERSIZED", "SPECIAL"):
        return jsonify(error="baggage_type must be CHECKED, CARRY_ON, OVERSIZED, or SPECIAL."), 400

    baggage_tag = None
    if payload.get("baggage_tag"):
        baggage_tag = str(payload["baggage_tag"]).upper()
        if not re.fullmatch(r"^[A-Z0-9-]{6,20}$", baggage_tag):
            return jsonify(error="baggage_tag must be 6-20 characters: letters, numbers or hyphens."), 400

    with session_factory() as session:
        for attempt in range(5):
            baggage = Baggage(
                check_in_id=check_in_id,
                baggage_tag=baggage_tag or "BG" + secrets.token_hex(4).upper(),
                weight_kg=weight_kg,
                baggage_type=baggage_type,
                status="REGISTERED",
            )
            session.add(baggage)
            try:
                session.commit()
                session.refresh(baggage)
                return jsonify(baggage.to_dict()), 201
            except IntegrityError:
                session.rollback()
                if baggage_tag:
                    return jsonify(error="That baggage tag is already registered."), 409
                if attempt == 4:
                    return jsonify(error="Could not generate a unique tag. Try again."), 500

@app.get("/<int:bag_id>")
@jwt_filter
def get_baggage(bag_id):
    role = get_jwt().get("role")
    if role not in ("ADMIN", "CHECK_IN_AGENT", "PASSENGER"):
        return jsonify(error="Your role cannot do this."), 403

    stmt = select(Baggage).where(Baggage.id == bag_id)
    if role == "PASSENGER":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity."), 401
        if user_id < 1:
            return jsonify(error="Invalid user identity."), 401
        passenger_check_ins = (
            select(BookingCheckIn.id)
            .join(PassengerFlight, PassengerFlight.id == BookingCheckIn.passenger_flight_id)
            .join(BookingPassenger, BookingPassenger.id == PassengerFlight.passenger_id)
            .join(Booking, Booking.id == BookingPassenger.booking_id)
            .where(Booking.user_id == user_id)
        )
        stmt = stmt.where(Baggage.check_in_id.in_(passenger_check_ins))

    with session_factory() as session:
        baggage = session.scalar(stmt)
        if baggage is None:
            return jsonify(error="Baggage not found."), 404
        return jsonify(baggage.to_dict())

@app.put("/<int:bag_id>")
@jwt_filter
def update_baggage(bag_id):
    role = get_jwt().get("role")
    if role not in ("ADMIN", "CHECK_IN_AGENT"):
        return jsonify(error="Your role cannot do this."), 403

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object."), 400

    changes = {}
    if "check_in_id" in payload:
        check_in_id = payload["check_in_id"]
        if isinstance(check_in_id, bool) or not isinstance(check_in_id, int) or check_in_id < 1:
            return jsonify(error="check_in_id must be a positive whole number."), 400
        changes["check_in_id"] = check_in_id

    if "weight_kg" in payload:
        try:
            weight_kg = round(float(payload["weight_kg"]), 2)
        except (TypeError, ValueError):
            return jsonify(error="weight_kg must be a number."), 400
        if not 0 < weight_kg <= 50:
            return jsonify(error="weight_kg must be above 0 and at most 50."), 400
        changes["weight_kg"] = weight_kg

    if "baggage_type" in payload:
        baggage_type = str(payload["baggage_type"]).upper()
        if baggage_type not in ("CHECKED", "CARRY_ON", "OVERSIZED", "SPECIAL"):
            return jsonify(error="baggage_type must be CHECKED, CARRY_ON, OVERSIZED, or SPECIAL."), 400
        changes["baggage_type"] = baggage_type

    if payload.get("baggage_tag"):
        baggage_tag = str(payload["baggage_tag"]).upper()
        if not re.fullmatch(r"^[A-Z0-9-]{6,20}$", baggage_tag):
            return jsonify(error="baggage_tag must be 6-20 characters: letters, numbers or hyphens."), 400
        changes["baggage_tag"] = baggage_tag

    if not changes:
        return jsonify(error="Nothing to update."), 400

    with session_factory() as session:
        baggage = session.get(Baggage, bag_id)
        if baggage is None:
            return jsonify(error="Baggage not found."), 404

        for field, value in changes.items():
            setattr(baggage, field, value)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="That baggage tag is already registered."), 409

        session.refresh(baggage)
        return jsonify(baggage.to_dict())

@app.delete("/<int:bag_id>")
@jwt_filter
def delete_baggage(bag_id):
    if get_jwt().get("role") not in ("ADMIN", "CHECK_IN_AGENT"):
        return jsonify(error="Your role cannot do this."), 403

    with session_factory() as session:
        baggage = session.get(Baggage, bag_id)
        if baggage is None:
            return jsonify(error="Baggage not found."), 404
        session.delete(baggage)
        session.commit()
        return "", 204

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5008)