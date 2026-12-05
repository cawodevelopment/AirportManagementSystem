from extensions import db
from common import iso

airlines_table = db.Table(
    "airlines",
    db.metadata,
    db.Column("id", db.Integer, primary_key=True),
    db.Column("name", db.String(255), nullable=False, unique=True),
    db.Column("iata_code", db.String(2), nullable=False, unique=True),
    db.Column("icao_code", db.String(3), unique=True),
    db.Column("country", db.String(100)),
    db.Column("website", db.String(255)),
    db.Column(
        "created_at",
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
    ),
    extend_existing=True,
)

AIRCRAFT_STATUSES = ("active", "maintenance", "retired")

flights_table = db.Table(
    "flights",
    db.metadata,
    db.Column("id", db.Integer, primary_key=True),
    db.Column("aircraft_id", db.Integer, nullable=False),
    db.Column("status", db.String(15), nullable=False),
    db.Column("arrival_time", db.DateTime(timezone=True), nullable=False),
    extend_existing=True,
)


class Aircraft(db.Model):
    __tablename__ = "aircrafts"

    id = db.Column(db.Integer, primary_key=True)
    airline_id = db.Column(
        db.Integer,
        db.ForeignKey("airlines.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    registration_number = db.Column(db.String(10), unique=True, nullable=False)
    manufacturer = db.Column(db.String(50), nullable=False)
    model = db.Column(db.String(50), nullable=False)
    passenger_capacity = db.Column(db.Integer, nullable=False)
    status = db.Column(
        db.String(15), nullable=False, default="active", server_default="active"
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=db.func.now()
    )

    __table_args__ = (
        db.CheckConstraint("passenger_capacity > 0", name="ck_aircraft_capacity"),
        db.CheckConstraint(
            "status IN ('active','maintenance','retired')",
            name="ck_aircraft_status",
        ),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "airline_id": self.airline_id,
            "registration_number": self.registration_number,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "passenger_capacity": self.passenger_capacity,
            "status": self.status,
            "created_at": iso(self.created_at),
        }