"""Demo mode: whether it is on, and starting a playback."""

from fastapi import APIRouter, status

from app.api.deps import ContainerDep
from app.core.exceptions import DemoModeOffError
from app.schemas.demo import DemoStatusOut, PlaybackOut

router = APIRouter(prefix="/demo", tags=["demo"])


@router.get("", response_model=DemoStatusOut, status_code=status.HTTP_200_OK)
async def demo_status(container: ContainerDep) -> DemoStatusOut:
    return DemoStatusOut(enabled=container.demo is not None)


@router.post(
    "/conversations/{conversation_id}/playback",
    response_model=PlaybackOut,
    status_code=status.HTTP_201_CREATED,
)
async def start_playback(conversation_id: str, container: ContainerDep) -> PlaybackOut:
    """A new Conversation to play the recorded one into, and the User's
    recorded steps to pre-fill. Unknown Conversation: 404."""
    if container.demo is None:
        raise DemoModeOffError()
    playback = await container.demo.playback(conversation_id)
    return PlaybackOut.model_validate(playback)
