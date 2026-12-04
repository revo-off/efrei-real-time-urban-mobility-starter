"""Enveloppe d'erreur unique : {"error": {"code", "message", "details"?}}."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(HTTPException):
    """Erreur métier : code machine stable + message lisible."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(status_code=status_code, detail=message)
        self.code = code


def _response(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body)


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed", 422: "validation_error"}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return _response(exc.status_code, exc.code, str(exc.detail))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return _response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]), "message": e["msg"]}
            for e in exc.errors()
        ]
        return _response(422, "validation_error", "Paramètres de requête invalides.", details)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        # Pannes de base : 503 (réessayable) ; tout le reste : 500 sans fuite de détails internes.
        module = type(exc).__module__
        if module.startswith(("psycopg2", "cassandra")):
            return _response(503, "database_unavailable", "Base de données indisponible.")
        return _response(500, "internal_error", "Erreur interne du serveur.")
