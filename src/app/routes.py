"""
routes.py - Page routes that don't belong to a blueprint, and the health check.

Pages return HTML; everything under /api returns JSON.
/login and /signup live in auth.py, next to the API routes they post to.
"""

import socket

from flask import jsonify, render_template


def get_index():
    """GET / - the landing page. Kubernetes also calls this to check the app is alive."""
    return render_template("signup.html")


def get_dashboard_page():
    """
    GET /dashboard - the main app after logging in.
    If the user has no valid token, the page's JavaScript sends them to /login.
    """
    return render_template("app_dashboard.html")


def get_health():
    """GET /api/health - which server (Kubernetes pod) answered, for the load-balancing demo."""
    return jsonify({"status": "ok", "served_by": socket.gethostname()})


def register_routes(app):
    app.add_url_rule("/", view_func=get_index, methods=["GET"])
    app.add_url_rule("/dashboard", view_func=get_dashboard_page, methods=["GET"])
    app.add_url_rule("/api/health", view_func=get_health, methods=["GET"])