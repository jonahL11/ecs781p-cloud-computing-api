import string
from datetime import UTC, datetime, timedelta
from functools import wraps

import jwt
from flask import Blueprint, current_app, jsonify, render_template, request
from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .models import Roles, User, UserRoles

ENCRYPTION_ALGO = "HS256"
JWT_EXPIRATION_DELTA_HRS = 2


# jwt secret keys can be gotten from app config app.config['SECRET_KEY']
def create_token(user: str) -> str:
    """
    Generate a token. Can be passed to user for session management.
    :param user: user id in db
    :return: symmetric jwt token encoded with HS256
    """
    time_now = datetime.now(tz=UTC)
    payload = {
        "sub": user,  # subject claim
        # 2 hours of time to use app before requiring new authentication
        "exp": time_now + timedelta(hours=JWT_EXPIRATION_DELTA_HRS),  # expiration claim
        "iat": time_now,  # creation timestamp claim
    }
    key = current_app.config["SECRET_KEY"]
    algorithm = ENCRYPTION_ALGO
    token = jwt.encode(payload, key, algorithm)
    return token


def needs_token(f):
    """
    Decorator for views that checks that the token is valid. Adapted from https://www.geeksforgeeks.org/python/using-jwt-for-user-authentication-in-flask/
    Decorates normal BPs and routes that require initial check.
    :param f: function
    """

    @wraps(f)
    def decorated(*args, **kwargs):
        """
        :param args: *args
        :param kwargs: **kwargs
        :return: current authenticated user, *args, **kwargs
        """
        # frontend used authorization HTTP header with bearer token
        auth_header = request.headers["Authorization"]
        if not auth_header:
            return jsonify({"message": "no authorization header"}), 401
        try:
            token = auth_header.split(" ")[1]
        except IndexError:
            return jsonify({"message": "token required"}), 401
        if not token:
            return jsonify({"message": "token required"}), 401
        try:
            payload = jwt.decode(
                token,
                current_app.config["SECRET_KEY"],
                algorithms=[ENCRYPTION_ALGO],
                options={"require": ["exp", "sub"], "verify_exp": True},
            )
            user = payload["sub"]
            auth_user = User.query.filter_by(id=user).first()
        except jwt.ExpiredSignatureError:
            return jsonify({"message": "token expired"}), 401
        except jwt.InvalidTokenError:
            return jsonify({"message": "invalid token"}), 401
        return f(auth_user, *args, **kwargs)

    # needs token needs to return function to call on decoration
    return decorated


class AuthValidator(BaseModel):
    username: str = Field(
        min_length=3, max_length=20, pattern=R"^[A-Za-z][A-Za-z0-9_.]*"
    )
    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("email", "password", "username")
    @classmethod
    def strip(cls, value):
        return value.strip()

    @field_validator("username")
    @classmethod
    def validate_username(cls, username):
        username = username.strip()
        if username[0] not in string.ascii_letters:
            raise ValueError("username must start with a letter")
        if (".." in username) | (username.endswith(".")):
            raise ValueError("username can't contain two consecutive . or end with a .")
        return username

    @field_validator("password")
    @classmethod
    def validate_password(cls, password):
        password = str(password)
        if not any(char.isupper() for char in password):
            raise ValueError("Password must contain at least one uppercase letter")
        if not any(not char.isalnum() for char in password):
            raise ValueError("Password must contain at least one special character")
        return password


bp_auth = Blueprint("auth", __name__)


@bp_auth.post("/api/signup")
def post_signup():
    # When a user wants to signup they need to add their info
    # username, email, password
    # We then have to add a new user if all reequirements are met
    # password strength, email formatting, ... (frontend checks too, but pure API calls circumvent)
    # frontend expects session token, which is then used in Authorization Header

    # First step, validate and extract body variables
    try:
        body = AuthValidator.model_validate(request.get_json())
    except ValidationError as err:
        current_app.logger.error("validation error during signup")
        return jsonify(
            error="signup/login validation failed",
            details=err.errors(
                include_url=False, include_context=False, include_input=False
            ),
        ), 400

    username = body.username
    password = body.password
    email = body.email

    # hash password for further use

    hashed_password = generate_password_hash(password)

    # write user and catch error if they already exist, i.e. pk constraint fails
    user = User(username=username, email=email, password=hashed_password)
    try:
        db.session.add(user)
    except IntegrityError:
        current_app.logger.error("user already exists during signup")
        return jsonify(
            error="user already exists",
            details="this email already has an account",
        ), 400
    # we don't commit transaction yet, as they crucially need a role assigned
    # they also need an entry in the roles section as a user
    # for that we need to lookup first the user ID and then also the role id for users
    db.session.flush()
    user_id = user.id
    role_id = db.select(Roles.id).where(Roles.role_name == "user").scalar_subquery()
    try:
        db.session.add(UserRoles(user_id=user_id, role_id=role_id))
    except IntegrityError:
        current_app.logger.error("user already has role assignment during signup")
        return jsonify(
            error="user already has a role assignment, contact admin",
            details="contact support/admin",
        ), 400

    db.session.commit()
    token = create_token(str(user_id))
    # no need to render dashboard template, JS handles that
    return jsonify(
        token=token,
        user={
            "id": user_id,
            "username": username,
            "email": email,
        },
    ), 201


@bp_auth.get("/api/signup")
def get_signup():
    return render_template("signup.html")


@bp_auth.post("/api/login")
def post_login():
    json_payload = request.get_json()
    try:
        email = json_payload["email"]
        password = json_payload["password"]
    except KeyError:
        return jsonify({"message": "login credentials required"}), 401

    # get user by email, if not there return early
    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({"message": "login credentials invalid"}), 401
    # if password doesnt match return early
    user_hash_password = user.password
    if not check_password_hash(user_hash_password, password):
        return jsonify({"message": "login credentials invalid"}), 401

    # user there and password correct
    user_id = user.id
    token = create_token(user.id)

    return jsonify(
        token=token,
        user={
            "id": user_id,
            # "username": username,
            "email": email,
        },
    ), 200


@bp_auth.get("/api/login")
def get_login():
    return render_template("login.html")
