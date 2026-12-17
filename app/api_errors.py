"""Map only errors explicitly expected at a route boundary."""

from contextlib import contextmanager

from fastapi import HTTPException


@contextmanager
def api_errors(*, invalid: int | None = None, missing: str | None = None):
    try:
        yield
    except ValueError as error:
        if invalid is None:
            raise
        raise HTTPException(invalid, str(error)) from error
    except KeyError as error:
        if missing is None:
            raise
        raise HTTPException(404, missing) from error
