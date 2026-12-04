"""Files: upload intents (spec), signed upload and authorised download (proposed)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from gbo_api.config import DeliverySettings
from gbo_api.modules.files import service as svc
from gbo_api.modules.files.schemas import UploadIntent, UploadIntentCreate
from gbo_api.modules.identity.dependencies import CurrentPrincipal
from gbo_api.modules.sales.router import _out
from gbo_api.shared.database import DbSession
from gbo_api.shared.errors import ApiError

router = APIRouter()


def _settings(request: Request) -> DeliverySettings:
    return request.app.state.settings  # type: ignore[no-any-return]


Settings = Annotated[DeliverySettings, Depends(_settings)]


@router.post(
    "/files/upload-intents",
    tags=["Files"],
    status_code=201,
    response_model=UploadIntent,
    summary="Create secure file-upload intent",
)
def create_upload_intent(
    request: Request,
    body: UploadIntentCreate,
    session: DbSession,
    principal: CurrentPrincipal,
    settings: Settings,
) -> JSONResponse:
    obj, path, expires = svc.create_intent(session, principal, settings, body)
    svc.intent_audit(session, principal, obj)
    session.commit()
    base = str(request.base_url).rstrip("/")
    intent = UploadIntent(
        file_id=obj.id,
        upload_url=f"{base}{path}",
        expires_at=expires,
        required_headers={"Content-Type": obj.mime_type or ""},
    )
    return JSONResponse(_out(intent), status_code=201)


@router.put(
    "/files/{file_id}/content",
    tags=["Files"],
    status_code=204,
    summary="Upload the bytes for an upload intent; the signed URL is the credential (proposed)",
)
async def upload_content(
    file_id: uuid.UUID,
    request: Request,
    session: DbSession,
    settings: Settings,
    expires: Annotated[int, Query()],
    signature: Annotated[str, Query(max_length=100)],
) -> Response:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > settings.max_upload_bytes:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "The file is too large.")
    data = await request.body()
    if len(data) > settings.max_upload_bytes:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "The file is too large.")
    content_type = request.headers.get("content-type", "")

    def store() -> None:
        svc.receive_upload(session, settings, file_id, expires, signature, content_type, data)
        session.commit()

    await run_in_threadpool(store)
    return Response(status_code=204)


@router.get(
    "/files/{file_id}/content",
    tags=["Files"],
    summary="Download a stored file you are allowed to see (proposed)",
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def download_content(
    file_id: uuid.UUID, session: DbSession, principal: CurrentPrincipal, settings: Settings
) -> Response:
    obj, data = svc.download(session, principal, settings, file_id)
    return Response(
        content=data,
        media_type=obj.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{obj.original_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        },
    )
