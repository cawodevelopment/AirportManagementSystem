from sqlalchemy import bindparam, text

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


def get_airline(airline_id):
    row = db.session.execute(
        text(
            "SELECT id, name, iata_code, icao_code, country, website, created_at "
            "FROM airlines WHERE id = :id"
        ),
        {"id": airline_id},
    ).first()
    return (
        {
            "id": row[0],
            "name": row[1],
            "iata_code": row[2],
            "icao_code": row[3],
            "country": row[4],
            "website": row[5],
            "created_at": row[6].isoformat() if row[6] else None,
        }
        if row
        else None
    )


def seats_taken(flight_ids):
    if not BOOKINGS_READY or not flight_ids:
        return {}
    statement = text(
        """
        SELECT flight_id, COALESCE(SUM(number_of_passengers), 0)
        FROM bookings
        WHERE flight_id IN :ids AND status <> 'cancelled'
        GROUP BY flight_id
        """
    ).bindparams(bindparam("ids", expanding=True))
    rows = db.session.execute(statement, {"ids": list(flight_ids)})
    return {flight_id: int(passengers) for flight_id, passengers in rows}


def cancel_bookings_for_flight(flight_id):
    if BOOKINGS_READY:
        db.session.execute(
            text(
                "UPDATE bookings SET status = 'cancelled' "
                "WHERE flight_id = :flight_id AND status <> 'cancelled'"
            ),
            {"flight_id": flight_id},
        )