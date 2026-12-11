import os
import re
import secrets
from datetime import datetime
from decimal import Decimal
from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import JWTManager, get_jwt, get_jwt_identity
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, create_engine, event, func, inspect, select, text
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
    status: Mapped[str] = mapped_column(String(32), nullable=False)

class Baggage(Base):
    __tablename__ = "baggage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False)
    baggage_tag: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    baggage_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="REGISTERED", server_default=text("'REGISTERED'"))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("weight_kg > 0", name="ck_baggage_weight"),
        Index("idx_baggage_booking", "booking_id"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "booking_id": self.booking_id,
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

def migrate_baggage_relationship():
    inspector = inspect(engine)
    if not inspector.has_table("baggage"):
        Baggage.__table__.create(engine)
        return

    columns = {column["name"] for column in inspector.get_columns("baggage")}
    if "booking_id" in columns and "check_in_id" not in columns:
        return
    if "booking_id" not in columns and "check_in_id" not in columns:
        raise RuntimeError("The baggage table has an unsupported schema.")
    if engine.dialect.name != "sqlite":
        raise RuntimeError("Migrating baggage from check-ins to bookings requires SQLite.")

    has_checkins = inspector.has_table("checkins")
    if "booking_id" not in columns and not has_checkins:
        raise RuntimeError("Cannot migrate baggage because its check-ins table is missing.")
    if inspector.has_table("baggage_migration"):
        raise RuntimeError("Cannot migrate baggage because the temporary migration table already exists.")

    with engine.begin() as connection:
        if "booking_id" in columns:
            missing_booking = connection.scalar(
                text("SELECT COUNT(*) FROM baggage b LEFT JOIN bookings k ON k.id = b.booking_id WHERE k.id IS NULL")
            )
        else:
            missing_booking = connection.scalar(
                text(
                    """
                    SELECT COUNT(*)
                    FROM baggage b
                    LEFT JOIN checkins c ON c.id = b.check_in_id
                    LEFT JOIN bookings k ON CAST(k.id AS TEXT) = c.booking_id
                    WHERE k.id IS NULL
                    """
                )
            )
        if missing_booking:
            raise RuntimeError(
                f"Cannot migrate baggage: {missing_booking} record(s) do not resolve to an existing booking."
            )

        connection.exec_driver_sql(
            """
            CREATE TABLE baggage_migration (
                id INTEGER NOT NULL PRIMARY KEY,
                booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
                baggage_tag VARCHAR(20) NOT NULL UNIQUE,
                weight_kg NUMERIC(5, 2) NOT NULL CHECK (weight_kg > 0),
                baggage_type VARCHAR(20) NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'REGISTERED',
                registered_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        if "booking_id" in columns:
            select_bookings = "SELECT b.id, b.booking_id"
        else:
            select_bookings = "SELECT b.id, k.id"
        connection.exec_driver_sql(
            f"""
            INSERT INTO baggage_migration
                (id, booking_id, baggage_tag, weight_kg, baggage_type, status, registered_at)
            {select_bookings}, b.baggage_tag, b.weight_kg, b.baggage_type, b.status, b.registered_at
            FROM baggage b
            {"JOIN bookings k ON k.id = b.booking_id" if "booking_id" in columns else "JOIN checkins c ON c.id = b.check_in_id JOIN bookings k ON CAST(k.id AS TEXT) = c.booking_id"}
            """
        )
        connection.exec_driver_sql("DROP TABLE baggage")
        connection.exec_driver_sql("ALTER TABLE baggage_migration RENAME TO baggage")


migrate_baggage_relationship()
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

    booking_id = request.args.get("booking_id")
    if booking_id:
        if not booking_id.isdigit():
            return jsonify(error="booking_id must be a whole number."), 400
        filters.append(Baggage.booking_id == int(booking_id))

    tag = request.args.get("tag", "").upper()
    if tag:
        filters.append(Baggage.baggage_tag.like(f"%{tag}%"))

    stmt = select(Baggage)
    if filters:
        stmt = stmt.where(*filters)
    if user_id is not None:
        stmt = stmt.join(Booking, Booking.id == Baggage.booking_id).where(Booking.user_id == user_id)

    with session_factory() as session:
        items = session.scalars(stmt.order_by(Baggage.registered_at.desc()).limit(500)).all()
        return jsonify([item.to_dict() for item in items])

@app.get("/options")
@jwt_filter
def baggage_options():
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

    with session_factory() as session:
        if role == "PASSENGER":
            rows = session.execute(
                text(
                    """
                    SELECT id, booking_reference, status
                    FROM bookings
                    WHERE user_id = :user_id
                    ORDER BY id DESC
                    """
                ),
                {"user_id": user_id},
            ).mappings()
            return jsonify(
                bookings=[
                    {
                        "id": row["id"],
                        "booking_reference": row["booking_reference"],
                        "status": row["status"],
                    }
                    for row in rows
                ]
            )

        rows = session.execute(
            text(
                """
                SELECT bookings.id, bookings.booking_reference, bookings.user_id, bookings.status,
                       users.first_name, users.last_name
                FROM bookings
                LEFT JOIN users ON users.id = bookings.user_id
                ORDER BY bookings.id DESC
                """
            )
        ).mappings()
        bookings = []
        for row in rows:
            passenger_name = " ".join(
                part for part in (row["first_name"], row["last_name"]) if part
            ).strip() or f"Account {row['user_id']}"
            bookings.append(
                {
                    "id": row["id"],
                    "booking_reference": row["booking_reference"],
                    "user_id": row["user_id"],
                    "status": row["status"],
                    "passenger_name": passenger_name,
                }
            )
        return jsonify(bookings=bookings)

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

    booking_filter = request.args.get("booking_id")
    if booking_filter:
        if not booking_filter.isdigit():
            return jsonify(error="booking_id must be a whole number."), 400
        filters.append(Baggage.booking_id == int(booking_filter))

    tag = request.args.get("tag", "").upper()
    if tag:
        filters.append(Baggage.baggage_tag.like(f"%{tag}%"))

    with session_factory() as session:
        if session.scalar(booking_stmt) is None:
            return jsonify(error="Booking not found."), 404

        stmt = select(Baggage).where(Baggage.booking_id == booking_id)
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

    booking_id = payload.get("booking_id")
    if isinstance(booking_id, bool) or not isinstance(booking_id, int) or booking_id < 1:
        return jsonify(error="booking_id must be a positive whole number."), 400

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
        booking = session.get(Booking, booking_id)
        if booking is None:
            return jsonify(error="Booking not found."), 404
        if booking.status == "CANCELLED":
            return jsonify(error="Baggage cannot be registered to a cancelled booking."), 409

        for attempt in range(5):
            baggage = Baggage(
                booking_id=booking_id,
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
        stmt = stmt.join(Booking, Booking.id == Baggage.booking_id).where(Booking.user_id == user_id)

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
    if "booking_id" in payload:
        booking_id = payload["booking_id"]
        if isinstance(booking_id, bool) or not isinstance(booking_id, int) or booking_id < 1:
            return jsonify(error="booking_id must be a positive whole number."), 400
        changes["booking_id"] = booking_id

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

        if "booking_id" in changes:
            booking = session.get(Booking, changes["booking_id"])
            if booking is None:
                return jsonify(error="Booking not found."), 404
            if booking.status == "CANCELLED" and baggage.booking_id != booking.id:
                return jsonify(error="Baggage cannot be assigned to a cancelled booking."), 409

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