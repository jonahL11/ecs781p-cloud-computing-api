import os
import time

import click
from flask import current_app
from flask.cli import with_appcontext
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import generate_password_hash

from .auth import AuthValidator
from .extensions import db
from .models import Roles, User, UserRoles

ROLE_NAMES = ["user", "admin"]
SCHEMA_LOCK_NAME = "paperquery_schema_init"
SCHEMA_LOCK_TIMEOUT_S = 60


def wait_for_db(db, retries: int = 15, wait_seconds: float = 1.0) -> None:
    """Test if cloud sql proxy is available and connectable"""
    for attempt in range(1, retries + 1):
        try:
            with db.engine.connect():
                return
        except OperationalError:
            if attempt == retries:
                raise
            time.sleep(wait_seconds)


def init_schema():
    """
    Initializes schema using a lock. k8s replicas on startup may try to simultaneously execute DDL.
    The lock ensures, that the truly first process, gets to execute DDL first.
    No need to lock for sqlite connections
    """
    with db.engine.connect() as conn:
        # sqlite has no locks, but also not required in dev
        if conn.dialect.name == "sqlite":
            db.metadata.create_all(bind=conn)
            conn.commit()
            return
        # lock db for some time to execute DDL in isolation
        lock_flag = conn.execute(
            text("SELECT GET_LOCK(:name, :timeout)"),
            {"name": SCHEMA_LOCK_NAME, "timeout": SCHEMA_LOCK_TIMEOUT_S},
        ).scalar()
        if lock_flag != 1:
            raise RuntimeError("Could not acquire schema init lock")
        try:
            db.metadata.create_all(bind=conn)
        finally:
            # the lock can be released, as DDL has either failed or succeeded
            conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": SCHEMA_LOCK_NAME})
            conn.commit()


def create_app_user(
    app_user_username: str, app_user_password: str, app_user_host: str, db_name: str
):
    """
    Creates a least privilege database user for the app's pod replicas to use. Can't alter any tables.
    Config is created dynamically on provision using TF injected environment variables.
    """
    with db.engine.begin() as conn:
        if conn.dialect.name == "mysql":
            parameters = {
                "username": app_user_username,
                "password": app_user_password,
                "host": app_user_host,
            }
            conn.execute(
                text(
                    "CREATE USER IF NOT EXISTS :username@:host IDENTIFIED BY :password"
                ),
                parameters,
            )
            # when password changes on terraform apply
            conn.execute(
                text("ALTER USER :username@:host IDENTIFIED BY :password"), parameters
            )
            # strip of any remaining priviliges
            conn.execute(
                text("REVOKE ALL PRIVILEGES, GRANT OPTION FROM :username@:host"),
                parameters,
            )
            # reassign limited privileges on all app tables
            conn.execute(
                text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{db_name}`.* TO :username@:host"
                ),
                parameters,
            )
    current_app.logger.info(f"SEED: App User {app_user_username} created")


def seed_roles():
    """Seeds the database with core roles"""
    existing = {
        role.role_name
        for role in db.session.query(Roles).filter(Roles.role_name.in_(ROLE_NAMES))
    }

    for role_name in ROLE_NAMES:
        if role_name in existing:
            # if the role already exists it just means its been seeded before
            current_app.logger.info(f"SEED: Role {role_name} already exists")
            continue

        db.session.add(Roles(role_name=role_name))
        current_app.logger.info(f"SEED: Role {role_name} created")

    db.session.commit()


def seed_admins(admin_email, admin_password, admin_username="admin"):
    """Seeds the database with admin users"""
    # admin creds still need to be safe
    try:
        AuthValidator.model_validate(
            {
                "username": admin_username,
                "email": admin_email,
                "password": admin_password,
            }
        )
    except ValidationError:
        raise click.ClickException("validation error during seeding")
    # check if admin already exists
    existing = db.session.query(User).filter(User.email == admin_email).all()
    if existing:
        current_app.logger.info(f"SEED: Admin {admin_email} already exists")
        return
    admin_password = generate_password_hash(admin_password)
    admin = User(email=admin_email, username=admin_username, password=admin_password)
    db.session.add(admin)
    db.session.flush()
    # assign admin their correct role
    admin_id = admin.id
    role_id = db.select(Roles.id).where(Roles.role_name == "admin")
    try:
        db.session.add(UserRoles(user_id=admin_id, role_id=role_id))
    except IntegrityError:
        current_app.logger.info(
            f"SEED: Admin {admin_email} role assignment already exists"
        )
        raise click.ClickException(
            "admin already has role assignment during fresh seed"
        )
    db.session.commit()
    return


# This command is used to seed the database on infra provisioning in a k8s job found in /infra/
@click.command("seed")
@with_appcontext
def seed_db():
    """
    Responsible for seeding the database. Includes schema creation, seeding admins and roles, and enforcing role policies.
    """
    api_admin_email = os.environ.get("ADMIN_SEED_EMAIL")
    api_admin_password = os.environ.get("ADMIN_SEED_PASSWORD")
    api_admin_username = str(api_admin_email).split("@")[0]

    if not api_admin_email or not api_admin_password:
        raise click.ClickException("Must set all api admin credentials")

    app_user_username = os.environ.get("DB_SERVICE_USER_NAME")
    app_user_password = os.environ.get("DB_SERVICE_USER_PASSWORD")
    app_user_host = "cloudsqlproxy~%"
    db_name = os.environ.get("DB_NAME")
    if not app_user_username or not app_user_password:
        raise click.ClickException("Must set all database app user credentials")

    wait_for_db(db)
    create_app_user(app_user_username, app_user_password, app_user_host, db_name)
    init_schema()
    seed_roles()
    seed_admins(api_admin_email, api_admin_password, api_admin_username)
    click.echo("Successfully seeded database")


def register_seed_cli():
    current_app.cli.add_command(seed_db)
