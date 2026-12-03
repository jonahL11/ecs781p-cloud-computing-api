import socket

from flask import jsonify, render_template


def get_index():
    return render_template("signup.html")


def get_health():
    return jsonify({"status": "ok", "served_by": socket.gethostname()})


def register_routes(app):
    app.add_url_rule("/", view_func=get_index, methods=["GET"])
    app.add_url_rule("/signup", view_func=get_signup_page, methods=["GET"])
    app.add_url_rule("/login", view_func=get_login_page, methods=["GET"])
    app.add_url_rule("/dashboard", view_func=get_dashboard_page, methods=["GET"])
    app.add_url_rule("/api/health", view_func=get_health, methods=["GET"])

def get_signup_page():
    return render_template("signup.html")


def get_login_page():
    return render_template("login.html")


def get_dashboard_page():
    return render_template("app_dashboard.html")