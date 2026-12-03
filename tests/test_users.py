from datetime import UTC, datetime, timedelta

import jwt
import pytest
from flask import Flask
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models import Papers, Roles, User, UserFavorites, UserRoles
from app.users import bp

URL = "/api/users"
SECRET = "test-secret-key-that-is-long-enough"


def login_as(user_id):
    """Headers with a real login token for this user, like the frontend sends."""
    exp = datetime.now(tz=UTC) + timedelta(hours=1)
    token = jwt.encode({"sub": str(user_id), "exp": exp}, SECRET, "HS256")
    return {"Authorization": f"Bearer {token}"}

ADMIN = login_as(1)
ALICE = login_as(2)
BOB = login_as(3)

# hashing is deliberately slow, so do it once rather than in every test
HASHED = generate_password_hash("Password!1")


@pytest.fixture
def app():
    # a fresh app and empty in-memory database for every test:
    # user 1 is an admin, users 2 and 3 are normal users
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    app.config["SECRET_KEY"] = SECRET
    db.init_app(app)
    app.register_blueprint(bp)
    with app.app_context():
        db.create_all()
        db.session.add(Roles(id=1, role_name="user"))
        db.session.add(Roles(id=2, role_name="admin"))
        for user_id, name, role_id in [(1, "admin", 2), (2, "alice", 1), (3, "bob", 1)]:
            db.session.add(
                User(
                    id=user_id,
                    username=name,
                    email=f"{name}@example.com",
                    password=HASHED,
                )
            )
            db.session.add(UserRoles(user_id=user_id, role_id=role_id))
        db.session.commit()
        yield app


@pytest.fixture
def client(app):
    return app.test_client()


# --- listing users ---------------------------------------------------------


def test_admin_lists_users(client):
    r = client.get(URL, headers=ADMIN)
    assert r.status_code == 200
    assert r.json["total"] == 3
    assert r.json["items"][0] == {
        "id": 1,
        "username": "admin",
        "email": "admin@example.com",
        "role": "admin",
    }


def test_password_never_sent_back(client):
    for user in client.get(URL, headers=ADMIN).json["items"]:
        assert "password" not in user


def test_normal_user_cannot_list_users(client):
    assert client.get(URL, headers=ALICE).status_code == 403


def test_not_logged_in(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL + "/2").status_code == 401
    assert client.put(URL + "/2", json={}).status_code == 401
    assert client.delete(URL + "/2").status_code == 401


# --- viewing one user ------------------------------------------------------


def test_user_sees_own_account(client):
    r = client.get(URL + "/2", headers=ALICE)
    assert r.status_code == 200
    assert r.json["username"] == "alice"
    assert r.json["role"] == "user"


def test_user_cannot_see_someone_else(client):
    assert client.get(URL + "/3", headers=ALICE).status_code == 403


def test_admin_sees_anyone(client):
    assert client.get(URL + "/3", headers=ADMIN).json["username"] == "bob"


def test_unknown_user(client):
    assert client.get(URL + "/99", headers=ADMIN).status_code == 404


# --- updating --------------------------------------------------------------


def test_user_updates_own_details(client):
    r = client.put(URL + "/2", json={"username": "alice2", "email": "new@example.com"}, headers=ALICE)
    assert r.status_code == 200
    assert r.json == {"id": 2, "username": "alice2", "email": "new@example.com", "role": "user"}


def test_user_cannot_update_someone_else(client):
    assert client.put(URL + "/3", json={"username": "hacked"}, headers=ALICE).status_code == 403


def test_user_cannot_make_themselves_admin(client):
    r = client.put(URL + "/2", json={"role": "admin"}, headers=ALICE)
    assert r.status_code == 403


def test_admin_changes_role(client):
    r = client.put(URL + "/2", json={"role": "admin"}, headers=ADMIN)
    assert r.status_code == 200
    assert r.json["role"] == "admin"
    # alice is now an admin, so she can list users
    assert client.get(URL, headers=ALICE).status_code == 200


def test_bad_role(client):
    assert client.put(URL + "/2", json={"role": "boss"}, headers=ADMIN).status_code == 400


def test_username_taken(client):
    r = client.put(URL + "/2", json={"username": "bob"}, headers=ALICE)
    assert r.status_code == 409


def test_email_taken(client):
    r = client.put(URL + "/2", json={"email": "bob@example.com"}, headers=ALICE)
    assert r.status_code == 409


def test_bad_username_and_email(client):
    assert client.put(URL + "/2", json={"username": "1abc"}, headers=ALICE).status_code == 400
    assert client.put(URL + "/2", json={"email": "not-an-email"}, headers=ALICE).status_code == 400


def test_change_own_password(client):
    body = {"current_password": "Password!1", "password": "NewPass!23"}
    assert client.put(URL + "/2", json=body, headers=ALICE).status_code == 200
    assert check_password_hash(db.session.get(User, 2).password, "NewPass!23")


def test_change_own_password_needs_current_one(client):
    assert client.put(URL + "/2", json={"password": "NewPass!23"}, headers=ALICE).status_code == 400
    body = {"current_password": "wrong", "password": "NewPass!23"}
    assert client.put(URL + "/2", json=body, headers=ALICE).status_code == 400


def test_weak_password(client):
    body = {"current_password": "Password!1", "password": "short"}
    assert client.put(URL + "/2", json=body, headers=ALICE).status_code == 400


def test_admin_resets_someone_elses_password(client):
    # no current_password needed when an admin resets another user's password
    assert client.put(URL + "/2", json={"password": "Reset!234"}, headers=ADMIN).status_code == 200
    assert check_password_hash(db.session.get(User, 2).password, "Reset!234")


# --- deleting --------------------------------------------------------------


def test_admin_deletes_user_and_their_favourites(client):
    db.session.add(Papers(id=1, s2_paper_id="abc123", title="A paper"))
    db.session.add(UserFavorites(user_id=2, paper_id=1))
    db.session.commit()

    assert client.delete(URL + "/2", headers=ADMIN).status_code == 204
    assert client.get(URL + "/2", headers=ADMIN).status_code == 404
    assert UserFavorites.query.count() == 0
    assert Papers.query.count() == 1  # the paper itself stays for other users


def test_normal_user_cannot_delete(client):
    assert client.delete(URL + "/3", headers=ALICE).status_code == 403


def test_admin_cannot_delete_themselves(client):
    assert client.delete(URL + "/1", headers=ADMIN).status_code == 400


def test_delete_unknown_user(client):
    assert client.delete(URL + "/99", headers=ADMIN).status_code == 404
