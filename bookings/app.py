from __future__ import annotations
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import ForeignKey, Numeric, String, create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from werkzeug.middleware.proxy_fix import ProxyFix
from jwt_filter import jwt_filter

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(255))
    last_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))

class Aircraft(Base):
    __tablename__ = "aircrafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    passenger_capacity: Mapped[int]

class Flight(Base):
    __tablename__ = "flights"

    id: Mapped[int] = mapped_column(primary_key=True)
    aircraft_id: Mapped[int]
    flight_number: Mapped[str]
    departure_airport: Mapped[str]
    arrival_airport: Mapped[str]
    departure_time: Mapped[datetime]
    arrival_time: Mapped[datetime]
    status: Mapped[str]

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
            })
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

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_prefix=1, x_proto=1)

app.config.update(
    JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=False,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_COOKIE_CSRF_PROTECT=True,
)

engine = create_engine(os.environ["DATABASE_URL"])
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

Booking.__table__.create(engine, checkfirst=True)
BookingPassenger.__table__.create(engine, checkfirst=True)
PassengerFlight.__table__.create(engine, checkfirst=True)
session_factory = sessionmaker(bind=engine, expire_on_commit=False)
TICKET_PRICE = Decimal("100.00")
TICKET_CURRENCY = "GBP"

def booking_with_details(session, booking, include_passenger=True):
    result = booking.to_dict()

    if include_passenger:
        passenger = session.get(User, booking.user_id)
        if passenger is None:
            passenger_name = f"Account {booking.user_id}"
            passenger_email = None
        else:
            passenger_name = " ".join(
                part for part in (passenger.first_name, passenger.last_name) if part
            ).strip() or f"Account {booking.user_id}"
            passenger_email = passenger.email

        result["passenger"] = {
            "id": booking.user_id,
            "name": passenger_name,
            "email": passenger_email,
        }
    else:
        result.pop("user_id", None)
    result["currency"] = TICKET_CURRENCY

    flight_ids = result["flight_ids"]
    flights = session.scalars(select(Flight).where(Flight.id.in_(flight_ids))).all() if flight_ids else []
    flights_by_id = {flight.id: flight for flight in flights}

    def format_datetime(value):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    result["flights"] = [
        {
            "id": flight.id,
            "flight_number": flight.flight_number,
            "departure_airport": flight.departure_airport,
            "arrival_airport": flight.arrival_airport,
            "departure_time": format_datetime(flight.departure_time),
            "arrival_time": format_datetime(flight.arrival_time),
            "status": flight.status,
        }
        for flight_id in flight_ids
        if (flight := flights_by_id.get(flight_id)) is not None
    ]
    return result

JWTManager(app)

@app.get("/")
@jwt_filter
def get_bookings():
    role = get_jwt().get("role")
    if role not in ("ADMIN", "PASSENGER"):
        return jsonify(error="Your role cannot view bookings"), 403

    user_id = None
    if role == "PASSENGER":
        try:
            user_id = int(get_jwt_identity())
        except (TypeError, ValueError):
            return jsonify(error="Invalid user identity"), 401

    response_type = request.accept_mimetypes.best_match(["application/json", "text/html"])
    if response_type == "text/html":
        return render_template("index.html", is_admin=role == "ADMIN")

    with session_factory() as session:
        query = select(Booking)
        if user_id is not None:
            query = query.where(Booking.user_id == user_id)
        bookings = session.scalars(query.order_by(Booking.booking_date.desc())).all()
        return jsonify(
            bookings=[
                booking_with_details(session, booking, include_passenger=role == "ADMIN")
                for booking in bookings
            ]
        ), 200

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
    if set(payload) != {"passengers", "flight_ids"}:
        return jsonify(error="passengers and flight_ids are required; unsupported fields are not allowed"), 400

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
    if len(flight_ids) != 1:
        return jsonify(error="Each booking must be for exactly one flight"), 400

    with session_factory() as session:
        if engine.dialect.name == "sqlite":
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")

        flights = session.execute(
            select(
                Flight.id,
                Flight.status,
                Flight.departure_time,
                Aircraft.passenger_capacity,
            )
            .join(Aircraft, Aircraft.id == Flight.aircraft_id)
            .where(Flight.id.in_(flight_ids))
            .with_for_update()
        ).all()

        flights_by_id = {flight.id: flight for flight in flights}
        missing_flight_ids = sorted(set(flight_ids) - flights_by_id.keys())
        if missing_flight_ids:
            return jsonify(error=f"Flight(s) not found: {', '.join(map(str, missing_flight_ids))}"), 404

        now = datetime.now(timezone.utc)
        unavailable_flight_ids = []
        for flight in flights:
            departure_time = flight.departure_time
            if departure_time.tzinfo is None:
                departure_time = departure_time.replace(tzinfo=timezone.utc)
            if flight.status not in ("scheduled", "delayed") or departure_time <= now:
                unavailable_flight_ids.append(flight.id)
        if unavailable_flight_ids:
            return jsonify(error=f"Flight(s) cannot be booked: {', '.join(map(str, sorted(unavailable_flight_ids)))}"), 409

        existing_passengers = dict(
            session.execute(
                select(PassengerFlight.flight_id, func.count(PassengerFlight.id))
                .join(BookingPassenger, BookingPassenger.id == PassengerFlight.passenger_id)
                .join(Booking, Booking.id == BookingPassenger.booking_id)
                .where(
                    PassengerFlight.flight_id.in_(flight_ids),
                    Booking.status != "CANCELLED",
                )
                .group_by(PassengerFlight.flight_id)
            ).all()
        )
        over_capacity = [
            flight_id
            for flight_id, flight in flights_by_id.items()
            if existing_passengers.get(flight_id, 0) + passenger_count > flight.passenger_capacity
        ]
        if over_capacity:
            return jsonify(error=f"Not enough seats on flight(s): {', '.join(map(str, sorted(over_capacity)))}"), 409

        passenger_slots = [
            BookingPassenger(flights=[PassengerFlight(flight_id=flight_id) for flight_id in flight_ids])
            for _ in range(passenger_count)
        ]
        booking = Booking(
            user_id=user_id,
            booking_reference=secrets.token_hex(8).upper(),
            passengers=passenger_count,
            total_price=TICKET_PRICE * passenger_count,
            status="CONFIRMED",
            passenger_slots=passenger_slots
        )

        try:
            session.add(booking)
            session.commit()
        except IntegrityError:
            session.rollback()
            return jsonify(error="Could not create booking"), 409

        return jsonify(booking=booking_with_details(session, booking, include_passenger=False)), 201

@app.get("/<int:booking_id>")
@jwt_filter
def get_booking(booking_id: int):
    role = get_jwt().get("role")
    if role not in ("ADMIN", "PASSENGER"):
        return jsonify(error="Your role cannot view bookings"), 403

    with session_factory() as session:
        query = select(Booking).where(Booking.id == booking_id)
        if role == "PASSENGER":
            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                return jsonify(error="Invalid user identity"), 401
            query = query.where(Booking.user_id == user_id)
        booking = session.scalar(query)
        if booking is None:
            return jsonify(error="Booking not found"), 404
        return jsonify(
            booking=booking_with_details(session, booking, include_passenger=role == "ADMIN")
        ), 200

@app.put("/<int:booking_id>")
@jwt_filter
def update_booking(booking_id: int):
    if get_jwt().get("role") not in ("ADMIN", "PASSENGER"):
        return jsonify(error="Your role cannot modify bookings"), 403
    response = jsonify(error="Booking prices cannot be updated")
    response.headers["Allow"] = "GET, DELETE, HEAD, OPTIONS"
    return response, 405

@app.delete("/<int:booking_id>")
@jwt_filter
def cancel_booking(booking_id: int):
    role = get_jwt().get("role")
    if role not in ("ADMIN", "PASSENGER"):
        return jsonify(error="Your role cannot cancel bookings"), 403

    with session_factory() as session:
        query = select(Booking).where(Booking.id == booking_id)
        if role == "PASSENGER":
            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                return jsonify(error="Invalid user identity"), 401
            query = query.where(Booking.user_id == user_id)
        booking = session.scalar(query)
        if booking is None:
            return jsonify(error="Booking not found"), 404

        if booking.status == "CANCELLED":
            return jsonify(error="Booking is already cancelled"), 409

        now = datetime.now(timezone.utc)
        flight_states = session.execute(
            select(Flight.status, Flight.departure_time)
            .select_from(PassengerFlight)
            .join(BookingPassenger, BookingPassenger.id == PassengerFlight.passenger_id)
            .join(Flight, Flight.id == PassengerFlight.flight_id)
            .where(BookingPassenger.booking_id == booking.id)
        ).all()

        has_departed = any(
            flight.status in ("departed", "arrived")
            or (
                flight.departure_time.replace(tzinfo=timezone.utc)
                if flight.departure_time.tzinfo is None
                else flight.departure_time
            ) <= now
            for flight in flight_states
        )
        if has_departed:
            return jsonify(error="Bookings cannot be cancelled after departure"), 409

        booking.status = "CANCELLED"
        session.execute(
            text("UPDATE checkins SET status = 'CANCELLED' WHERE booking_id = :booking_id"),
            {"booking_id": str(booking.id)},
        )
        session.commit()
        return jsonify(
            booking=booking_with_details(session, booking, include_passenger=role == "ADMIN")
        ), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5007)