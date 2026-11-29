from datetime import datetime, timezone
from functools import wraps

from flask import g, jsonify, redirect, request
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTExtendedException
from werkzeug.exceptions import HTTPException

from extensions import db
from integration import get_staff_airline_id, get_user_role

PASSENGER = "passenger"
AIRLINE_STAFF = "airline_staff"
PILOT = "pilot"
CHECK_IN_AGENT = "check_in_agent"
ADMIN = "admin"
ALL_ROLES = (PASSENGER, AIRLINE_STAFF, PILOT, CHECK_IN_AGENT, ADMIN)


class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def error_response(status, code, message, details=None):
    return jsonify(
        error={
            "status": status,
            "code": code,
            "message": message,
            "details": details or {},
        }
    ), status


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def handle_api_error(error):
        return error_response(
            error.status, error.code, error.message, error.details
        )

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        status = error.code or 500
        if status >= 500:
            db.session.rollback()
            app.logger.exception("Unhandled HTTP error: %s", error)
            return error_response(
                500, "INTERNAL_ERROR", "Something went wrong on the server"
            )
        names = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            415: "UNSUPPORTED_MEDIA_TYPE",
        }
        return error_response(status, names.get(status, "HTTP_ERROR"), error.description)

class CurrentUser:
    def __init__(self, user_id, role, airline_id=None):
        self.id = user_id
        self.role = role
        self.airline_id = airline_id


def roles_required(*roles):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            verify_jwt_in_request()
            try:
                user_id = int(get_jwt_identity())
            except (TypeError, ValueError):
                raise ApiError(401, "INVALID_TOKEN", "Token is not valid")
            role = get_user_role(user_id)
            if role is None:
                raise ApiError(401, "INVALID_TOKEN", "This account no longer exists")
            airline_id = (
                get_staff_airline_id(user_id) if role == AIRLINE_STAFF else None
            )
            user = CurrentUser(user_id, role, airline_id)
            if role not in roles:
                raise ApiError(403, "FORBIDDEN", "Your role isn't allowed to do this")
            g.current_user = user
            return function(*args, **kwargs)

        return wrapped

    return decorate


def dashboard_required(*roles):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            try:
                verify_jwt_in_request()
                user_id = int(get_jwt_identity())
            except (JWTExtendedException, TypeError, ValueError):
                return redirect("/auth/login")
            role = get_user_role(user_id)
            if role is None:
                return redirect("/auth/login")
            if role not in roles:
                return redirect("/")
            return function(*args, **kwargs)

        return wrapped

    return decorate


def require_airline_access(user, airline_id):
    if user.role == ADMIN:
        return
    if user.airline_id is None:
        raise ApiError(403, "NO_AIRLINE", "Your account isn't linked to an airline")
    if user.airline_id != airline_id:
        raise ApiError(403, "WRONG_AIRLINE", "You can only manage your own airline's records")


def airline_for_write(user, requested_airline_id):
    if user.role == ADMIN:
        if requested_airline_id is None:
            raise ApiError(
                400,
                "MISSING_FIELD",
                "airline_id is required",
                {"missing": ["airline_id"]},
            )
        return requested_airline_id
    require_airline_access(
        user, requested_airline_id if requested_airline_id is not None else user.airline_id
    )
    return user.airline_id


def utcnow():
    return datetime.now(timezone.utc)


def iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bad_field(field, message):
    return ApiError(400, "INVALID_FIELD", message, {"field": field})


def get_json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    return data


def require_fields(data, fields):
    missing = [field for field in fields if field not in data or data[field] is None]
    if missing:
        raise ApiError(
            400,
            "MISSING_FIELD",
            "Missing required field(s): " + ", ".join(missing),
            {"missing": missing},
        )


def as_int(data, field):
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise bad_field(field, f"{field} must be an integer")
    return value


def as_str(data, field, max_len):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise bad_field(field, f"{field} must be a non-empty string")
    value = value.strip()
    if len(value) > max_len:
        raise bad_field(field, f"{field} must be at most {max_len} characters")
    return value


def arg_int(name):
    raw = request.args.get(name)
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except ValueError:
        raise bad_field(name, f"{name} must be an integer")


def get_pagination():
    try:
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 20))
    except ValueError:
        raise ApiError(400, "INVALID_PAGINATION", "page and per_page must be integers")
    if page < 1 or not 1 <= per_page <= 100:
        raise ApiError(
            400,
            "INVALID_PAGINATION",
            "page must be 1 or more and per_page must be between 1 and 100",
        )
    return page, per_page


def page_response(items, page, per_page, total):
    return {"items": items, "page": page, "per_page": per_page, "total": total}


def register_jwt_handlers(jwt):
    @jwt.unauthorized_loader
    def missing_token(_reason):
        return error_response(
            401, "UNAUTHORIZED", "Missing or malformed authentication token"
        )

    @jwt.invalid_token_loader
    def invalid_token(_reason):
        return error_response(401, "INVALID_TOKEN", "Token is not valid")

    @jwt.expired_token_loader
    def expired_token(_jwt_header, _jwt_payload):
        return error_response(401, "TOKEN_EXPIRED", "Token has expired")

    @jwt.revoked_token_loader
    def revoked_token(_jwt_header, _jwt_payload):
        return error_response(401, "TOKEN_REVOKED", "Token has been revoked")