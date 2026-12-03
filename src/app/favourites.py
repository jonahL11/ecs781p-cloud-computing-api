"""Saving favourite papers (the "library" page in the frontend).

    GET    /api/favorites             list my saved papers -> {"items": [...], "total": n}
    PUT    /api/favorites             save a paper (body below) -> 201, or 200 if already saved
    DELETE /api/favorites/<paperId>   remove a saved paper -> 204

A paper looks like this, both when the frontend sends it and when we send it back:

    {"paperId": "649def34...", "title": "...", "authors": ["A. Name", ...],
     "year": 2004, "venue": "OSDI", "citationCount": 25000, "url": "https://..."}

paperId is Semantic Scholar's ID. Papers come from search results, so the first
time anyone saves a paper we also store it in the papers table.
"""

from flask import Blueprint, jsonify, request

from .auth import needs_token
from .extensions import db
from .models import Authors, Papers, PapersAuthors, UserFavorites

bp = Blueprint("favourites", __name__)


def paper_to_json(paper):
    """Turn a Papers row into the JSON shape the frontend expects."""
    links = sorted(paper.papers_authors, key=lambda link: link.author_order)
    return {
        "paperId": paper.s2_paper_id,
        "title": paper.title,
        "authors": [link.authors.author_name for link in links],
        "year": paper.year,
        "venue": paper.venue,
        "citationCount": paper.citation_count,
        "url": paper.url,
    }


def find_or_create_paper(data):
    """Return the paper with this Semantic Scholar ID, storing it first if it's new."""
    paper = Papers.query.filter_by(s2_paper_id=data["paperId"]).first()
    if paper is not None:
        return paper

    paper = Papers(
        s2_paper_id=data["paperId"],
        title=data["title"],
        year=data.get("year"),
        venue=data.get("venue"),
        citation_count=data.get("citationCount"),
        url=data.get("url"),
    )
    db.session.add(paper)

    # Authors are shared between papers so reuse an author if we already have them.
    added = set()
    for order, name in enumerate(data.get("authors", [])):
        # Two co authors can share a name (e.g. two "Cristiano Ronaldo"s) but the link table can only hold each author once per paper so skip repeats.
        if name in added:
            continue
        added.add(name)
        author = Authors.query.filter_by(author_name=name).first()
        if author is None:
            author = Authors(author_name=name)
            db.session.add(author)
        db.session.add(PapersAuthors(papers=paper, authors=author, author_order=order))

    return paper


@bp.get("/api/favorites")
@needs_token
def list_favourites(user):
    user_id = user.id

    favourites = UserFavorites.query.filter_by(user_id=user_id).all()
    items = [paper_to_json(f.papers) for f in favourites]
    return jsonify(items=items, total=len(items))


@bp.put("/api/favorites")
@needs_token
def add_favourite(user):
    """Save a paper: 201 if newly saved, 200 if it was already saved (one copy is kept)."""
    user_id = user.id

    data = request.get_json(silent=True) or {}
    if not data.get("paperId") or not data.get("title"):
        return jsonify(error="A paper needs a paperId and a title."), 400

    paper = find_or_create_paper(data)
    db.session.flush()  # saves the paper so it gets an id without committing yet

    already_saved = UserFavorites.query.filter_by(user_id=user_id, paper_id=paper.id).first()
    if already_saved is not None:
        return jsonify(paper_to_json(paper)), 200  # nothing new was created

    db.session.add(UserFavorites(user_id=user_id, paper_id=paper.id))
    db.session.commit()
    return jsonify(paper_to_json(paper)), 201  # newly saved


@bp.delete("/api/favorites/<paper_id>")
@needs_token
def delete_favourite(user, paper_id):
    """Remove a saved paper. Also 204 if it wasn't saved: either way, it's gone."""
    user_id = user.id

    favourite = (
        UserFavorites.query.join(Papers)
        .filter(UserFavorites.user_id == user_id, Papers.s2_paper_id == paper_id)
        .first()
    )
    if favourite is not None:
        db.session.delete(favourite)
        db.session.commit()
    return "", 204
