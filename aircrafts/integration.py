from sqlalchemy import text

from extensions import db

BOOKINGS_READY = False


def normalise_role(role):
    return str(role).strip().lower().replace("-", "_").replace(" ", "_")


def get_user_role(user_id):
    row = db.session.execute(
        text("SELECT role FROM users WHERE id = :id"), {"id": user_id}
    ).first()
    return normalise_role(row[0]) if row else None


def get_staff_airline_id(user_id):
    row = db.session.execute(
        text("SELECT airline_id FROM airline_staff WHERE user_id = :id LIMIT 1"),
        {"id": user_id},
    ).first()
    return row[0] if row else None


def airline_exists(airline_id):
    return db.session.execute(
        text("SELECT 1 FROM airlines WHERE id = :id"), {"id": airline_id}
    ).first() is not None


def max_seats_taken_on_future_flights(aircraft_id, now):
    if not BOOKINGS_READY:
        return 0
    result = db.session.execute(
        text(
            """
            SELECT COALESCE(MAX(taken), 0) FROM (
                SELECT COALESCE(SUM(b.number_of_passengers), 0) AS taken
                FROM flights f
                LEFT JOIN bookings b
                  ON b.flight_id = f.id AND b.status <> 'cancelled'
                WHERE f.aircraft_id = :aircraft_id
                  AND f.status IN ('scheduled', 'delayed', 'boarding')
                  AND f.arrival_time > :now
                GROUP BY f.id
            ) future_flights
            """
        ),
        {"aircraft_id": aircraft_id, "now": now},
    )
    return int(result.scalar() or 0)