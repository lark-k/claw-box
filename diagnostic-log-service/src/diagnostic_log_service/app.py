from contextlib import asynccontextmanager
from base64 import urlsafe_b64encode
import hashlib
import json
import logging
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from starlette.requests import ClientDisconnect
from starlette.exceptions import HTTPException

from .admin import install_admin_routes
from .config import Identity, Settings
from .contract import InvalidBatch, MAX_BODY_BYTES, validate_batch
from .storage import MongoLogStore, UnconfirmedWrite


LOGGER = logging.getLogger(__name__)
ROUTE = "/api/v1/diagnostics/logs"
BEARER = re.compile(r"Bearer +([A-Za-z0-9._~+/-]+=*)", re.IGNORECASE | re.ASCII)


def problem(status, code, event_index=None, headers=None):
    body = {"status": status, "code": code}
    if event_index is not None:
        body["eventIndex"] = event_index
    return JSONResponse(body, status_code=status, media_type="application/problem+json", headers=headers)


def strict_json_object(pairs):
    result = dict(pairs)
    # Keep a duplicate member's containing event available for indexed validation.
    return result if len(result) == len(pairs) else None


def reject_json_constant(_value):
    raise ValueError("Invalid JSON constant")


def create_app(settings=None, store=None):
    @asynccontextmanager
    async def lifespan(app):
        config = settings if settings is not None else Settings.from_environment()
        try:
            repository = store if store is not None else MongoLogStore(config.mongo_uri)
        except (ValueError, PyMongoError):
            raise RuntimeError("Invalid diagnostics MongoDB configuration") from None
        try:
            try:
                await repository.initialize()
            except PyMongoError:
                raise RuntimeError("Could not connect to diagnostics MongoDB or initialize indexes") from None
            app.state.settings = config
            app.state.store = repository
            yield
        finally:
            await repository.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.router.redirect_slashes = False
    install_admin_routes(app)

    @app.exception_handler(HTTPException)
    async def http_error(_request, error):
        return problem(error.status_code, "http_error", headers=error.headers)

    @app.post(ROUTE)
    async def upload(request: Request):
        config = app.state.settings
        authorization = request.headers.getlist("authorization")
        bearer = BEARER.fullmatch(authorization[0]) if len(authorization) == 1 else None
        identity = None
        if bearer:
            digest = hashlib.sha256(bearer[1].encode("ascii")).digest()
            identity = config.credentials.get(digest)
            if identity is None:
                try:
                    serial = await app.state.store.box_serial_for_token(digest)
                except PyMongoError:
                    LOGGER.warning("MongoDB could not look up a diagnostics credential")
                    return problem(503, "storage_unavailable")
                if serial is not None:
                    identity = Identity("box", serial)
        if identity is None:
            return problem(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return problem(400, "invalid_content_type")

        payload = bytearray()
        try:
            async for chunk in request.stream():
                if len(payload) + len(chunk) > MAX_BODY_BYTES:
                    return problem(413, "body_too_large")
                payload.extend(chunk)
            body = json.loads(payload.decode("utf-8"), object_pairs_hook=strict_json_object,
                              parse_constant=reject_json_constant)
        except ClientDisconnect:
            return problem(408, "request_incomplete")
        except (ValueError, RecursionError):
            return problem(400, "invalid_json")
        try:
            reported_serial, desktop_id, events = validate_batch(body, identity.source)
        except InvalidBatch as error:
            return problem(400, "invalid_batch", error.event_index)
        if events:
            if desktop_id is not None:
                serial = identity.source_id
                scope = urlsafe_b64encode(serial.encode("utf-8")).decode("ascii").rstrip("=")
                identity = Identity("desktop", f"box:{scope}.{desktop_id}", serial, desktop_id)
            try:
                await app.state.store.store(identity, reported_serial, events)
            except (PyMongoError, UnconfirmedWrite):
                LOGGER.warning("MongoDB did not confirm a diagnostics batch")
                return problem(503, "storage_unavailable")
        return {"policy": config.policy}

    return app


app = create_app()
