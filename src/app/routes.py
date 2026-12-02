from flask import render_template


def get_index():
    return render_template("signup.html")


def register_routes(app):
    app.add_url_rule("/", view_func=get_index, methods=["GET"])
