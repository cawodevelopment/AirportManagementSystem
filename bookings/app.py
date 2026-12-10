from __future__ import annotations
import os
import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation
from flasgger import Swagger
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import ForeignKey, Numeric, String, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    booking_reference: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    booking_date: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(), nullable=False)
    passengers: Mapped[int] = mapped_column("number_of_passengers", nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="CONFIRMED", server_default=text("'CONFIRMED'"), nullable=False)
    passenger_slots: Mapped[list["BookingPassenger"]] = relationship(back_populates="booking", order_by="BookingPassenger.id")

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "booking_reference": self.booking_reference,
            "booking_date": self.booking_date.isoformat(),
            "passengers": self.passengers,
            "total_price": str(self.total_price),
            "status": self.status,
            "flight_ids": sorted({
                assignment.flight_id
                for slot in self.passenger_slots
                for assignment in slot.flights
            }),
        }

class BookingPassenger(Base):
    __tablename__ = "booking_passengers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, index=True)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255))
    booking: Mapped[Booking] = relationship(back_populates="passenger_slots")
    flights: Mapped[list["PassengerFlight"]] = relationship(back_populates="passenger", order_by="PassengerFlight.id")

class PassengerFlight(Base):
    __tablename__ = "passenger_flights"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    passenger_id: Mapped[int] = mapped_column(ForeignKey("booking_passengers.id", ondelete="CASCADE"), nullable=False, index=True)
    flight_id: Mapped[int] = mapped_column(nullable=False, index=True)
    passenger: Mapped[BookingPassenger] = relationship(back_populates="flights")
    check_in: Mapped["CheckIn | None"] = relationship(back_populates="passenger_flight", uselist=False)

class CheckIn(Base):
    __tablename__ = "booking_check_ins"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    passenger_flight_id: Mapped[int] = mapped_column(ForeignKey("passenger_flights.id", ondelete="CASCADE"), unique=True, nullable=False)
    seat_number: Mapped[str | None] = mapped_column(String(10))
    boarding_pass_number: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="CHECKED_IN", server_default=text("'CHECKED_IN'"), nullable=False)
    check_in_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(), nullable=False)
    passenger_flight: Mapped[PassengerFlight] = relationship(back_populates="check_in")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
    SWAGGER={
        "title": "Airport Management Bookings API",
        "uiversion": 3,
        "securityDefinitions": {
            "cookieAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": "access_token_cookie",
            }
        }
    }
)

engine = create_engine(os.environ["DATABASE_URL"])
Booking.__table__.create(engine, checkfirst=True)
BookingPassenger.__table__.create(engine, checkfirst=True)
PassengerFlight.__table__.create(engine, checkfirst=True)
CheckIn.__table__.create(engine, checkfirst=True)
session_factory = sessionmaker(bind=engine, expire_on_commit=False)

JWTManager(app)
Swagger(app)

@app.get("/")
@jwt_filter
def get_bookings():
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    response_type = request.accept_mimetypes.best_match(["application/json", "text/html"])
    if response_type == "text/html":
        return render_template("index.html")

    with session_factory() as session:
        bookings = session.scalars(select(Booking).where(Booking.user_id == user_id).order_by(Booking.booking_date.desc())).all()
        return jsonify(bookings=[booking.to_dict() for booking in bookings]), 200

@app.post("/")
@jwt_filter
def create_booking():
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400
    if set(payload) != {"passengers", "flight_ids", "total_price"}:
        return jsonify(error="passengers, flight_ids, and total_price are required; unsupported fields are not allowed"), 400

    passenger_count = payload["passengers"]
    if not isinstance(passenger_count, int) or isinstance(passenger_count, bool) or passenger_count < 1:
        return jsonify(error="passengers must be a positive integer"), 400

    flight_ids = payload["flight_ids"]
    if not isinstance(flight_ids, list) or not flight_ids:
        return jsonify(error="flight_ids must be a non-empty list"), 400
    if any(not isinstance(flight_id, int) or isinstance(flight_id, bool) or flight_id < 1 for flight_id in flight_ids):
        return jsonify(error="flight_ids must contain positive integers"), 400
    if len(set(flight_ids)) != len(flight_ids):
        return jsonify(error="flight_ids must not contain duplicates"), 400

    try:
        total_price = Decimal(str(payload["total_price"])).quantize(Decimal("0.01"))
        if not total_price.is_finite() or total_price < 0:
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        return jsonify(error="total_price must be a non-negative number"), 400

    passenger_slots = [BookingPassenger(flights=[PassengerFlight(flight_id=flight_id) for flight_id in flight_ids]) for _ in range(passenger_count)]

    with session_factory() as session:
        booking = Booking(
            user_id=user_id,
            booking_reference=secrets.token_hex(8).upper(),
            passengers=passenger_count,
            total_price=total_price,
            status="CONFIRMED",
            passenger_slots=passenger_slots,
        )

        try:
            session.add(booking)
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="Could not create booking"), 409

        return jsonify(booking=booking.to_dict()), 201

@app.get("/<int:booking_id>")
@jwt_filter
def get_booking(booking_id: int):
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    with session_factory() as session:
        booking = session.scalar(select(Booking).where(Booking.id == booking_id, Booking.user_id == user_id))
        if booking is None:
            return jsonify(error="Booking not found"), 404
        return jsonify(booking=booking.to_dict()), 200

@app.put("/<int:booking_id>")
@jwt_filter
def update_booking(booking_id: int):
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object"), 400
    if set(payload) != {"total_price"}:
        return jsonify(error="total_price is required; unsupported fields are not allowed"), 400

    try:
        total_price = Decimal(str(payload["total_price"])).quantize(Decimal("0.01"))
        if not total_price.is_finite() or total_price < 0:
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        return jsonify(error="total_price must be a non-negative number"), 400

    with session_factory() as session:
        booking = session.scalar(select(Booking).where(Booking.id == booking_id, Booking.user_id == user_id))
        if booking is None:
            return jsonify(error="Booking not found"), 404
        if booking.status == "CANCELLED":
            return jsonify(error="Cancelled bookings cannot be updated"), 409

        booking.total_price = total_price
        session.commit()
        return jsonify(booking=booking.to_dict()), 200

@app.delete("/<int:booking_id>")
@jwt_filter
def cancel_booking(booking_id: int):
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return jsonify(error="Invalid user identity"), 401

    with session_factory() as session:
        booking = session.scalar(select(Booking).where(Booking.id == booking_id, Booking.user_id == user_id))
        if booking is None:
            return jsonify(error="Booking not found"), 404

        if booking.status == "CANCELLED":
            return jsonify(error="Booking is already cancelled"), 409

        booking.status = "CANCELLED"
        session.commit()
        return jsonify(booking=booking.to_dict()), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5007)