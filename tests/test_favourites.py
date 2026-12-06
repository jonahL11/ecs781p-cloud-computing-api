from datetime import UTC, datetime, timedelta

import jwt
import pytest
from flask import Flask

from app.extensions import db
from app.favourites import bp
from app.models import Authors, Papers, User

URL = "/api/favorites"
SECRET = "test-secret-key-that-is-long-enough"


def login_as(user_id):
    """Headers with a real login token for this user, like the frontend sends."""
    exp = datetime.now(tz=UTC) + timedelta(hours=1)
    token = jwt.encode({"sub": str(user_id), "exp": exp}, SECRET, "HS256")
    return {"Authorization": f"Bearer {token}"}

USER_1 = login_as(1)
USER_2 = login_as(2)

# A paper as the frontend sends it (taken from a Semantic Scholar search result)
PAPER = {
    "paperId": "abc123",
    "title": "MapReduce",
    "authors": ["J. Dean", "S. Ghemawat"],
    "year": 2004,
    "venue": "OSDI",
    "citationCount": 25000,
    "url": "https://example.com/mapreduce",
}


@pytest.fixture
def app():
    # a fresh app and empty in-memory database for every test
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    app.config["SECRET_KEY"] = SECRET
    db.init_app(app)
    app.register_blueprint(bp)
    with app.app_context():
        db.create_all()
        db.session.add(User(id=1, email="a@example.com", username="a", password="X"))
        db.session.add(User(id=2, email="b@example.com", username="b", password="X"))
        db.session.commit()
        yield app


@pytest.fixture
def client(app):
    return app.test_client()


def test_empty_list(client):
    r = client.get(URL, headers=USER_1)
    assert r.status_code == 200
    assert r.json == {"items": [], "total": 0}


def test_add_and_list(client):
    r = client.put(URL, json=PAPER, headers=USER_1)
    assert r.status_code == 201
    assert r.json == PAPER

    r = client.get(URL, headers=USER_1)
    assert r.json == {"items": [PAPER], "total": 1}


def test_add_twice_keeps_one_copy(client):
    client.put(URL, json=PAPER, headers=USER_1)
    r = client.put(URL, json=PAPER, headers=USER_1)
    assert r.status_code == 200
    assert client.get(URL, headers=USER_1).json["total"] == 1


def test_two_users_share_one_paper_row(client):
    client.put(URL, json=PAPER, headers=USER_1)
    client.put(URL, json=PAPER, headers=USER_2)
    assert Papers.query.count() == 1
    assert Authors.query.count() == 2


def test_same_author_name_twice(client):
    # two co-authors with the same name shouldn't stop the paper being saved
    paper = {"paperId": "x2", "title": "Two Wangs", "authors": ["J. Wang", "J. Wang"]}
    r = client.put(URL, json=paper, headers=USER_1)
    assert r.status_code == 201
    assert r.json["authors"] == ["J. Wang"]


def test_only_paper_id_and_title_needed(client):
    r = client.put(URL, json={"paperId": "x1", "title": "Short paper"}, headers=USER_1)
    assert r.status_code == 201
    assert r.json["authors"] == []
    assert r.json["year"] is None


def test_delete(client):
    client.put(URL, json=PAPER, headers=USER_1)
    r = client.delete(URL + "/abc123", headers=USER_1)
    assert r.status_code == 204
    assert client.get(URL, headers=USER_1).json["items"] == []


def test_delete_not_saved(client):
    # deleting is idempotent, so removing something not saved is still a 204
    r = client.delete(URL + "/abc123", headers=USER_1)
    assert r.status_code == 204


def test_users_only_see_their_own(client):
    client.put(URL, json=PAPER, headers=USER_1)
    assert client.get(URL, headers=USER_2).json["items"] == []


def test_delete_only_removes_my_copy(client):
    client.put(URL, json=PAPER, headers=USER_1)
    client.put(URL, json=PAPER, headers=USER_2)
    client.delete(URL + "/abc123", headers=USER_1)
    assert client.get(URL, headers=USER_2).json["total"] == 1


def test_missing_paper_id(client):
    r = client.put(URL, json={"title": "No id"}, headers=USER_1)
    assert r.status_code == 400


def test_missing_title(client):
    r = client.put(URL, json={"paperId": "abc123"}, headers=USER_1)
    assert r.status_code == 400


def test_no_body(client):
    r = client.put(URL, headers=USER_1)
    assert r.status_code == 400


def test_not_logged_in(client):
    assert client.get(URL).status_code == 401
    assert client.put(URL, json=PAPER).status_code == 401
    assert client.delete(URL + "/abc123").status_code == 401
