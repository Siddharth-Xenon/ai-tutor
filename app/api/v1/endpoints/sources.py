"""Source endpoints: upload a PDF (202, ingested in the background) and list."""

from fastapi import APIRouter, BackgroundTasks, UploadFile, status

from app.api.deps import ContainerDep, IngestionDep, SettingsDep
from app.core.exceptions import DemoReadOnlyError, UploadTooLargeError
from app.schemas.source import SourceOut

router = APIRouter(prefix="/sources", tags=["sources"])


@router.post("", response_model=SourceOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_source(
    file: UploadFile,
    background: BackgroundTasks,
    ingestion: IngestionDep,
    settings: SettingsDep,
    container: ContainerDep,
) -> SourceOut:
    """Register the upload and return at once; ingestion runs after the response.

    Re-uploading known content returns the existing Source; a ``failed`` one
    is retried in place. Demo mode: 403, nothing is stored.
    """
    if container.demo is not None:
        raise DemoReadOnlyError()
    data = await file.read(settings.upload_max_bytes + 1)
    if len(data) > settings.upload_max_bytes:
        raise UploadTooLargeError(settings.upload_max_bytes)
    result = await ingestion.upload(file.filename or "upload.pdf", data)
    if result.needs_ingestion:
        background.add_task(ingestion.ingest, result.source.id)
    return SourceOut.model_validate(result.source)


@router.get("", response_model=list[SourceOut], status_code=status.HTTP_200_OK)
async def list_sources(ingestion: IngestionDep) -> list[SourceOut]:
    """Every uploaded Source with its ingestion status, for the Library."""
    return [SourceOut.model_validate(s) for s in await ingestion.list_all()]
