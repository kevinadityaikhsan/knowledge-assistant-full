"""API errors and the JSON error envelope: {"error": {"code", "message", "details"}}."""

import logging

import botocore.exceptions
import httpx
import neo4j.exceptions
import openai
import pymongo.errors
import redis.exceptions
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)
# What the clients of the databases, storage and internal services raise when one is down.
UNREACHABLE = (
    redis.exceptions.ConnectionError,
    redis.exceptions.TimeoutError,
    pymongo.errors.ConnectionFailure,
    neo4j.exceptions.ServiceUnavailable,
    botocore.exceptions.ConnectionError,
    botocore.exceptions.HTTPClientError,
    httpx.TransportError,
    openai.APIConnectionError,
    TimeoutError,
)

HTTP_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "BAD_REQUEST",
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def not_found() -> ApiError:
    return ApiError(404, "NOT_FOUND", "Not found.")


def error_body(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message, exc.details), exc.status, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"field": ".".join(str(part) for part in err["loc"][1:]), "message": err["msg"]}
            for err in exc.errors()
        ]
        return JSONResponse(
            error_body("VALIDATION_ERROR", "Invalid fields.", {"fields": fields}), 422
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = HTTP_CODES.get(exc.status_code, "BAD_REQUEST")
        return JSONResponse(error_body(code, str(exc.detail)), exc.status_code, exc.headers)

    async def unreachable(_: Request, exc: Exception) -> JSONResponse:
        logger.error("A service could not be reached", exc_info=exc)
        message = "The app cannot reach one of its services. Try again in a moment."
        return JSONResponse(error_body("SERVICE_UNAVAILABLE", message), 503, {"Retry-After": "5"})

    for kind in UNREACHABLE:
        app.add_exception_handler(kind, unreachable)

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error", exc_info=exc)
        return JSONResponse(error_body("INTERNAL_ERROR", "Something went wrong."), 500)
