"""Small helpers shared by the services."""
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..actor import Invalid


def flush_unique(db: Session, obj, errors: dict[str, str]) -> None:
    """Flush inside a savepoint; a unique-constraint clash becomes a form error, not a 500."""
    try:
        with db.begin_nested():
            if obj is not None:
                db.add(obj)
            db.flush()
    except IntegrityError as e:
        if "unique" in str(e.orig).lower() or "duplicate" in str(e.orig).lower():
            if obj is not None:
                db.expunge(obj) if obj in db else None
            raise Invalid(errors) from None
        raise
