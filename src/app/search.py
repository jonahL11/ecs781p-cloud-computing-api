"""
search.py - Paper search through external REST services.

This is the app's "external REST service": the dashboard asks OUR API, and
our server forwards the question to Semantic Scholar, then passes the results
back.

    GET /api/search?q=<text>&limit=<1-50>
      200 {"items": [...], "total": n, "source": "semanticscholar" | "openalex"}
      400 if q is missing or limit isn't a number
      401 if the user isn't logged in (checked by needs_token)
      502 if both services fail
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Blueprint, current_app, jsonify, request

from .auth import needs_token

bp_search = Blueprint("search", __name__)

SEMANTIC_SCHOLAR_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
SEMANTIC_SCHOLAR_FIELDS = "paperId,title,authors,year,venue,citationCount,url"
TIMEOUT_SECONDS = 8

# Small in-memory cache: the same search within 10 minutes doesn't call the
# external API again. Each Kubernetes pod has its own cache, which is fine.
CACHE_SECONDS = 600
_cache = {}


def fetch_json(url, headers=None):
    """GET a URL and parse the JSON response. Raises on HTTP or network errors."""
    req = urllib.request.Request(url, headers={"User-Agent": "PaperQuery/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


def search_semantic_scholar(query, limit):
    """Search Semantic Scholar. Uses SEMANTIC_SCHOLAR_API_KEY if set (higher rate limit)."""
    url = SEMANTIC_SCHOLAR_URL + "?" + urllib.parse.urlencode(
        {"query": query, "limit": limit, "fields": SEMANTIC_SCHOLAR_FIELDS}
    )
    api_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    data = fetch_json(url, {"x-api-key": api_key} if api_key else None)
    items = data.get("data") or []
    return items, data.get("total", len(items))


@bp_search.get("/api/search")
@needs_token
def search_papers(user):
    """Search for papers matching ?q= and return them as JSON."""
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify(error="query parameter 'q' is required"), 400
    try:
        limit = min(max(int(request.args.get("limit", 20)), 1), 50)
    except ValueError:
        return jsonify(error="'limit' must be a number"), 400

    key = (query.lower(), limit)
    cached = _cache.get(key)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return jsonify(cached[1]), 200

    try:
        items, total = search_semantic_scholar(query, limit)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        current_app.logger.error(f"Semantic Scholar search failed: {e}")
        return jsonify(error="Semantic Scholar search failed"), 502
    body = {"items": items, "total": total, "source": "semanticscholar"}
    _cache[key] = (time.time(), body)
    return jsonify(body), 200
