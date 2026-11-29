from __future__ import annotations

import os
import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, TypeAlias

from flasgger import Swagger
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import ForeignKey, Numeric, String, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from werkzeug.middleware.proxy_fix import ProxyFix

from jwt_filter import jwt_filter

JsonResponse: TypeAlias = tuple[Any, int]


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
    number_of_passengers: Mapped[int] = mapped_column(nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="CONFIRMED", server_default=text("'CONFIRMED'"), nullable=False)


class BookingPassenger(Base):
    __tablename__ = "booking_passengers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(255), nullable=False)
    last_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))


class PassengerFlight(Base):
    __tablename__ = "passenger_flights"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    passenger_id: Mapped[int] = mapped_column(ForeignKey("booking_passengers.id", ondelete="CASCADE"), nullable=False, index=True)
    flight_id: Mapped[int] = mapped_column(nullable=False, index=True)


class CheckIn(Base):
    __tablename__ = "booking_check_ins"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    passenger_flight_id: Mapped[int] = mapped_column(ForeignKey("passenger_flights.id", ondelete="CASCADE"), unique=True, nullable=False)
    seat_number: Mapped[str | None] = mapped_column(String(10))
    boarding_pass_number: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="CHECKED_IN", server_default=text("'CHECKED_IN'"), nullable=False)
    check_in_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp(), nullable=False)


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set before starting the service")
    return value


def _create_session_factory() -> sessionmaker[Session]:
    engine = create_engine(_required_env("DATABASE_URL"))
    Base.metadata.create_all(engine, tables=[Booking.__table__, BookingPassenger.__table__, PassengerFlight.__table__, CheckIn.__table__])
    return sessionmaker(bind=engine, expire_on_commit=False)


def _current_user_id() -> int:
    try:
        return int(get_jwt_identity())
    except (TypeError, ValueError):
        raise ValueError("Invalid user identity") from None


def _request_payload() -> tuple[dict[str, Any] | None, JsonResponse | None]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify(error="Request body must be a JSON object"), 400)
    return payload, None


def _valid_text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _booking_json(session: Session, booking: Booking) -> dict[str, Any]:
    passengers = session.scalars(select(BookingPassenger).where(BookingPassenger.booking_id == booking.id).order_by(BookingPassenger.id)).all()
    passenger_items = []

    for passenger in passengers:
        assignments = session.scalars(select(PassengerFlight).where(PassengerFlight.passenger_id == passenger.id).order_by(PassengerFlight.id)).all()
        flight_items = []

        for assignment in assignments:
            check_in = session.scalar(select(CheckIn).where(CheckIn.passenger_flight_id == assignment.id))
            flight_items.append({
                "flight_id": assignment.flight_id,
                "check_in": {
                    "seat_number": check_in.seat_number,
                    "boarding_pass_number": check_in.boarding_pass_number,
                    "status": check_in.status,
                    "check_in_at": check_in.check_in_at.isoformat(),
                } if check_in else None,
            })

        passenger_items.append({
            "id": passenger.id,
            "first_name": passenger.first_name,
            "last_name": passenger.last_name,
            "email": passenger.email,
            "flights": flight_items,
        })

    return {
        "id": booking.id,
        "user_id": booking.user_id,
        "booking_reference": booking.booking_reference,
        "booking_date": booking.booking_date.isoformat(),
        "number_of_passengers": booking.number_of_passengers,
        "total_price": str(booking.total_price),
        "status": booking.status,
        "passengers": passenger_items,
    }


def _get_owned_booking(session: Session, booking_id: int, user_id: int) -> Booking | None:
    return session.scalar(select(Booking).where(Booking.id == booking_id, Booking.user_id == user_id))


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=_required_env("JWT_SECRET_KEY"),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=os.getenv("JWT_COOKIE_SECURE", "false").lower() == "true",
    JWT_COOKIE_SAMESITE=os.getenv("JWT_COOKIE_SAMESITE", "Lax"),
    JWT_COOKIE_CSRF_PROTECT=os.getenv("JWT_COOKIE_CSRF_PROTECT", "true").lower() == "true",
    SWAGGER={
        "title": "Airport Management Bookings API",
        "uiversion": 3,
        "securityDefinitions": {
            "cookieAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": "access_token_cookie",
            }
        },
    },
)

session_factory = _create_session_factory()
JWTManager(app)
Swagger(app)


@app.route("/", methods=["GET", "POST"])
@jwt_filter
def bookings() -> JsonResponse:
    response_type = request.accept_mimetypes.best_match(
        ["application/json", "text/html"]
    )
    is_html_request = request.method == "GET" and response_type == "text/html"
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403

    try:
        user_id = _current_user_id()
    except ValueError:
        return jsonify(error="Invalid user identity"), 401

    if request.method == "GET":
        if is_html_request:
            return render_template("index.html")
        with session_factory() as session:
            results = session.scalars(select(Booking).where(Booking.user_id == user_id).order_by(Booking.booking_date.desc())).all()
            return jsonify(bookings=[_booking_json(session, booking) for booking in results]), 200

    payload, error = _request_payload()
    if error:
        return error

    if set(payload) != {"passengers", "total_price"}:
        return jsonify(error="passengers and total_price are required; unsupported fields are not allowed"), 400

    passengers_data = payload.get("passengers")
    if not isinstance(passengers_data, list) or not passengers_data:
        return jsonify(error="passengers must be a non-empty list"), 400

    try:
        total_price = Decimal(str(payload["total_price"])).quantize(Decimal("0.01"))
        if not total_price.is_finite() or total_price < 0:
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        return jsonify(error="total_price must be a non-negative number"), 400

    validated_passengers = []

    for index, item in enumerate(passengers_data):
        if not isinstance(item, dict):
            return jsonify(error=f"passengers[{index}] must be an object"), 400

        if set(item) - {"first_name", "last_name", "email", "flight_ids"}:
            return jsonify(error=f"passengers[{index}] contains unsupported fields"), 400

        first_name = _valid_text(item.get("first_name"))
        last_name = _valid_text(item.get("last_name"))
        email = item.get("email")
        flight_ids = item.get("flight_ids")

        if first_name is None or last_name is None:
            return jsonify(error=f"passengers[{index}] requires first_name and last_name"), 400

        if email is not None and (not isinstance(email, str) or not email.strip() or "@" not in email):
            return jsonify(error=f"passengers[{index}].email must be a valid email address"), 400

        if not isinstance(flight_ids, list) or not flight_ids:
            return jsonify(error=f"passengers[{index}].flight_ids must be a non-empty list"), 400

        if any(not isinstance(flight_id, int) or isinstance(flight_id, bool) or flight_id < 1 for flight_id in flight_ids):
            return jsonify(error=f"passengers[{index}].flight_ids must contain positive integers"), 400

        if len(set(flight_ids)) != len(flight_ids):
            return jsonify(error=f"passengers[{index}].flight_ids must not contain duplicates"), 400

        validated_passengers.append({
            "first_name": first_name,
            "last_name": last_name,
            "email": email.strip().lower() if isinstance(email, str) else None,
            "flight_ids": flight_ids,
        })

    with session_factory() as session:
        booking = Booking(
            user_id=user_id,
            booking_reference=secrets.token_hex(8).upper(),
            number_of_passengers=len(validated_passengers),
            total_price=total_price,
            status="CONFIRMED",
        )
        session.add(booking)

        try:
            session.flush()

            for item in validated_passengers:
                passenger = BookingPassenger(
                    booking_id=booking.id,
                    first_name=item["first_name"],
                    last_name=item["last_name"],
                    email=item["email"],
                )
                session.add(passenger)
                session.flush()

                for flight_id in item["flight_ids"]:
                    session.add(PassengerFlight(passenger_id=passenger.id, flight_id=flight_id))

            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="Could not create booking"), 409

        return jsonify(booking=_booking_json(session, booking)), 201


@app.get("/<int:booking_id>")
@jwt_filter
def get_booking(booking_id: int) -> JsonResponse:
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403

    try:
        user_id = _current_user_id()
    except ValueError:
        return jsonify(error="Invalid user identity"), 401

    with session_factory() as session:
        booking = _get_owned_booking(session, booking_id, user_id)
        if booking is None:
            return jsonify(error="Booking not found"), 404
        return jsonify(booking=_booking_json(session, booking)), 200


@app.delete("/<int:booking_id>")
@jwt_filter
def cancel_booking(booking_id: int) -> JsonResponse:
    if get_jwt().get("role") != "PASSENGER":
        return jsonify(error="Passenger access required"), 403

    try:
        user_id = _current_user_id()
    except ValueError:
        return jsonify(error="Invalid user identity"), 401

    with session_factory() as session:
        booking = _get_owned_booking(session, booking_id, user_id)
        if booking is None:
            return jsonify(error="Booking not found"), 404

        if booking.status == "CANCELLED":
            return jsonify(error="Booking is already cancelled"), 409

        booking.status = "CANCELLED"
        session.commit()
        return jsonify(booking=_booking_json(session, booking)), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5007")))