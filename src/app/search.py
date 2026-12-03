import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

from flask import Blueprint, jsonify, request

from .auth import needs_token

bp_search = Blueprint("search", __name__)

SEMANTIC_SCHOLAR_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
FIELDS = "paperId,title,authors,year,venue,citationCount,url"
TIMEOUT_SECONDS = 8


@bp_search.get("/api/search")
@needs_token
def search_papers(user):
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify(error="query parameter 'q' is required"), 400

    try:
        limit = min(max(int(request.args.get("limit", 20)), 1), 50)
    except ValueError:
        return jsonify(error="'limit' must be a number"), 400

    url = SEMANTIC_SCHOLAR_URL + "?" + urllib.parse.urlencode(
        {"query": query, "limit": limit, "fields": FIELDS}
    )
    outgoing = urllib.request.Request(url)
    api_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    if api_key:
        outgoing.add_header("x-api-key", api_key)

    try:
        with urllib.request.urlopen(outgoing, timeout=TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except urllib.error.HTTPError as err:
        if err.code == 429:
            return jsonify(error="Search is busy right now, please try again in a moment"), 503
        return jsonify(error=f"Semantic Scholar returned an error ({err.code})"), 502
    except (TimeoutError, socket.timeout):
        return jsonify(error="Semantic Scholar took too long to respond"), 504
    except (urllib.error.URLError, json.JSONDecodeError):
        return jsonify(error="Could not reach Semantic Scholar"), 502

    items = data.get("data") or []
    return jsonify(
        items=items,
        total=data.get("total", len(items)),
        source="semanticscholar",
    ), 200