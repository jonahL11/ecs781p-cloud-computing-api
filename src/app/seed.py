import os
import time

import click
from flask import current_app
from flask.cli import with_appcontext
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import generate_password_hash

from .auth import AuthValidator
from .extensions import db
from .models import Roles, User, UserRoles

ROLE_NAMES = ["user", "admin"]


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
    """Responsible for seeding the database with admin users and roles"""
    admin_email = os.environ.get("ADMIN_SEED_EMAIL")
    admin_password = os.environ.get("ADMIN_SEED_PASSWORD")
    admin_username = str(admin_email).split("@")[0]

    if not admin_email or not admin_password:
        raise click.ClickException("Must set all admin credentials")

    wait_for_db(db)
    seed_roles()
    seed_admins(admin_email, admin_password, admin_username)
    click.echo("Successfully seeded database")


def register_seed_cli():
    current_app.cli.add_command(seed_db)
