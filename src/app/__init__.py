import logging

from flask import Flask

from app import models as models
from app import routes
from config import Config

from .auth import bp_auth
from .extensions import db
from .favourites import bp as favourites_bp
from .seed import register_seed_cli
from .users import bp as users_bp


def create_app() -> Flask:
    """
    Creates the flask app. Loads a config for context variables.
    Handles database connections, and HTTP route registration.
    :return: Flask application object
    """
    app = Flask(__name__)
    app.config.from_object(Config)
    # uses SQLAlchemy method init_app not the one in database.py
    db.init_app(app)
    app.logger.setLevel(logging.INFO)
    with app.app_context():
        register_seed_cli()
        routes.register_routes(app)
        app.register_blueprint(bp_auth)
        app.register_blueprint(favourites_bp)
        app.register_blueprint(users_bp)

    return app
