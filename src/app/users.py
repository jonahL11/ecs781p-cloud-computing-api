"""Managing user accounts (the "My account" page, and the admin "Users" page).

    GET    /api/users        list every user (admins only) -> {"items": [...], "total": n}
    GET    /api/users/<id>   one user: yourself, or anyone if you're an admin
    PUT    /api/users/<id>   update yourself, or anyone if you're an admin
    DELETE /api/users/<id>   delete a user and their saved papers (admins only) -> 204

A user looks like this (the password is never sent back):

    {"id": 1, "username": "admin", "email": "admin@example.com", "role": "admin"}

PUT takes any of: username, email, password, current_password, role.
Anything left out stays the same.
"""

import re

from flask import Blueprint, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from .auth import needs_token
from .extensions import db
from .models import Roles, User, UserFavorites, UserRoles

bp = Blueprint("users", __name__)

ROLES = ("user", "admin")


# Helpers


def error(message, status):
    return jsonify(error=message), status


def role_of(user):
    """A user's role name. Someone with no role assigned counts as a normal user."""
    return user.user_roles[0].roles.role_name if user.user_roles else "user"


def set_role(user, role_name):
    """Give the user this role, creating the role row first if it doesn't exist yet."""
    role = Roles.query.filter_by(role_name=role_name).first()
    if role is None:
        role = Roles(role_name=role_name)
        db.session.add(role)
    if user.user_roles:
        user.user_roles[0].roles = role
    else:
        db.session.add(UserRoles(users=user, roles=role))


def user_to_json(user):
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": role_of(user),
    }


# Same rules as signup. Messages start with the field name, because the frontend uses that to show the error under the right box.
def check_username(username):
    # 3-20 characters: a letter first, then letters, numbers, "_" or "."
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{2,19}", username):
        return "Username must be 3-20 letters, numbers, _ or . and start with a letter."
    return None


def check_email(email):
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return "Email address doesn't look right."
    return None


def check_password(password):
    has_capital = any(c.isupper() for c in password)
    has_special = any(not c.isalnum() for c in password)
    if len(password) < 8 or not has_capital or not has_special:
        return "Password needs 8+ characters, a capital letter and a special character."
    return None


def taken_by_someone_else(column, value, user_id):
    """True if another user already has this username or email."""
    return User.query.filter(column == value, User.id != user_id).first() is not None



# Routes



@bp.get("/api/users")
@needs_token
def list_users(me):
    if role_of(me) != "admin":
        return error("Admins only.", 403)

    users = [user_to_json(u) for u in User.query.order_by(User.id).all()]
    return jsonify(items=users, total=len(users))


@bp.get("/api/users/<int:user_id>")
@needs_token
def get_user(me, user_id):
    if me.id != user_id and role_of(me) != "admin":
        return error("You can only view your own account.", 403)

    user = db.session.get(User, user_id)
    if user is None:
        return error("User not found.", 404)
    return jsonify(user_to_json(user))


@bp.put("/api/users/<int:user_id>")
@needs_token
def update_user(me, user_id):
    i_am_admin = role_of(me) == "admin"
    if me.id != user_id and not i_am_admin:
        return error("You can only update your own account.", 403)

    user = db.session.get(User, user_id)
    if user is None:
        return error("User not found.", 404)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    username = str(data.get("username") or user.username).strip()
    email = str(data.get("email") or user.email).strip()
    password = str(data.get("password") or "")
    current_password = str(data.get("current_password") or "")
    role = data.get("role") or role_of(user)

    # Changing your own password needs your current one.
    # An admin resetting someone else's password doesn't need it. 
    #400 not 401, the frontend logs you out on 401.
    if password and user_id == me.id:
        if not current_password:
            return error("Please enter your current password.", 400)
        if not check_password_hash(user.password, current_password):
            return error("Your current password is incorrect.", 400)
        if check_password_hash(user.password, password):
            return error("Your new password must be different from your current one.", 400)

    problem = (
        check_username(username)
        or check_email(email)
        or (check_password(password) if password else None)
    )
    if problem:
        return error(problem, 400)
    if taken_by_someone_else(User.username, username, user_id):
        return error("That username is already taken.", 409)
    if taken_by_someone_else(User.email, email, user_id):
        return error("That email is already in use.", 409)
    if role not in ROLES:
        return error("Role must be 'user' or 'admin'.", 400)
    if role != role_of(user) and not i_am_admin:
        return error("Only admins can change roles.", 403)

    user.username = username
    user.email = email
    if password:
        user.password = generate_password_hash(password)
    if role != role_of(user):
        set_role(user, role)
    db.session.commit()
    return jsonify(user_to_json(user))


@bp.delete("/api/users/<int:user_id>")
@needs_token
def delete_user(me, user_id):
    if role_of(me) != "admin":
        return error("Admins only.", 403)
    if user_id == me.id:
        return error("You can't delete your own admin account.", 400)

    user = db.session.get(User, user_id)
    if user is None:
        return error("User not found.", 404)

    # Remove the rows that point at this user first, then the user.
    UserFavorites.query.filter_by(user_id=user_id).delete()
    UserRoles.query.filter_by(user_id=user_id).delete()
    db.session.delete(user)
    db.session.commit()
    return "", 204
