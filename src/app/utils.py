from .models import User


def taken_by_someone_else(column, value, user_id, on_signup: bool = False):
    """True if another user already has this username or email."""
    if not on_signup:
        return (
            User.query.filter(column == value, User.id != user_id).first() is not None
        )
    else:
        # on signup we can't use a user_id as it doesn't exist yet, any occurrence blocks
        return User.query.filter(column == value).first() is not None
