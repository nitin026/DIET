"""Validation errors without echoing the request back."""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def invalid_request(_: Request, exc: Exception) -> JSONResponse:
    # The default response repeats the input: health data, and NaN/Infinity cannot be serialised.
    assert isinstance(exc, RequestValidationError)
    errors = [{k: error[k] for k in ("type", "loc", "msg")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})
