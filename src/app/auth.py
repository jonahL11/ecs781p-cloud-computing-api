import string

from flask import Blueprint, current_app, jsonify, request
from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from .extensions import db
from .models import Roles, User, UserRoles


def authenticate(username, password):
    pass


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
def get_signup():
    # body provided by frontend
    # username
    # email
    # password
    # We need to provide a session token. frontend waits for it ONLY on 201
    # We need to add password validation (defined initially in validate.js)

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
    role_id = db.select(Roles.id).where(Roles.role_name == "user")
    try:
        db.session.add(UserRoles(user_id=user_id, role_id=role_id))
    except IntegrityError:
        current_app.logger.error("user already has role assignment during signup")
        return jsonify(
            error="user already has a role assignment, contact admin",
            details="contact support/admin",
        ), 400

    db.session.commit()
    # TODO implement session token handling!!!
    return jsonify(
        token="abc",
        user={
            "id": user_id,
            "username": username,
            "email": email,
        },
    ), 201
