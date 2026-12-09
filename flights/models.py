from extensions import db

airlines_table = db.Table(
    "airlines",
    db.metadata,
    db.Column("id", db.Integer, primary_key=True),
    db.Column("name", db.String(255), nullable=False, unique=True),
    db.Column("iata_code", db.String(2), nullable=False, unique=True),
    db.Column("icao_code", db.String(3), unique=True),
    db.Column("country", db.String(100)),
    db.Column("website", db.String(255)),
    db.Column("created_at", db.DateTime(timezone=True), nullable=False, server_default=db.func.now()),
    extend_existing=True
)

users_table = db.Table(
    "users",
    db.metadata,
    db.Column("id", db.Integer, primary_key=True),
    db.Column("role", db.String(20), nullable=False),
    extend_existing=True
)

FLIGHT_STATUSES = ("scheduled", "delayed", "boarding", "departed", "arrived", "cancelled")

class Aircraft(db.Model):
    __tablename__ = "aircrafts"

    id = db.Column(db.Integer, primary_key=True)
    airline_id = db.Column(db.Integer, db.ForeignKey("airlines.id", ondelete="RESTRICT"), nullable=False)
    registration_number = db.Column(db.String(10), nullable=False)
    manufacturer = db.Column(db.String(50), nullable=False)
    model = db.Column(db.String(50), nullable=False)
    passenger_capacity = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(15), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "airline_id": self.airline_id,
            "registration_number": self.registration_number,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "passenger_capacity": self.passenger_capacity,
            "status": self.status,
            "created_at": self.created_at.isoformat()
        }

class Flight(db.Model):
    __tablename__ = "flights"

    id = db.Column(db.Integer, primary_key=True)
    airline_id = db.Column(db.Integer, db.ForeignKey("airlines.id", ondelete="RESTRICT"), nullable=False, index=True)
    aircraft_id = db.Column(db.Integer, db.ForeignKey("aircrafts.id", ondelete="RESTRICT"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    flight_number = db.Column(db.String(8), nullable=False)
    departure_airport = db.Column(db.String(3), nullable=False)
    arrival_airport = db.Column(db.String(3), nullable=False)
    departure_gate = db.Column(db.String(10))
    arrival_gate = db.Column(db.String(10))
    departure_time = db.Column(db.DateTime(timezone=True), nullable=False)
    arrival_time = db.Column(db.DateTime(timezone=True), nullable=False)
    status = db.Column(db.String(15), nullable=False, default="scheduled", server_default="scheduled")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    aircraft = db.relationship("Aircraft")

    def to_dict(self):
        return {
            "id": self.id,
            "airline_id": self.airline_id,
            "aircraft_id": self.aircraft_id,
            "user_id": self.user_id,
            "flight_number": self.flight_number,
            "departure_airport": self.departure_airport,
            "arrival_airport": self.arrival_airport,
            "departure_gate": self.departure_gate,
            "arrival_gate": self.arrival_gate,
            "departure_time": self.departure_time.isoformat(),
            "arrival_time": self.arrival_time.isoformat(),
            "status": self.status,
            "created_at": self.created_at.isoformat()
        }

    __table_args__ = (
        db.UniqueConstraint("flight_number", "departure_time", name="uq_flight_number_departure"),
        db.CheckConstraint("departure_airport <> arrival_airport", name="ck_flight_airports"),
        db.CheckConstraint("arrival_time > departure_time", name="ck_flight_times"),
        db.CheckConstraint("status IN ('scheduled','delayed','boarding','departed','arrived','cancelled')", name="ck_flight_status"),
        db.Index("ix_flights_search", "departure_airport", "arrival_airport", "departure_time")
    )