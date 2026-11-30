"""Demo mode: whether it is on, and starting a playback."""

from fastapi import APIRouter, status

from app.api.deps import ContainerDep, DemoDep
from app.schemas.demo import DemoStatusOut, PlaybackOut

router = APIRouter(prefix="/demo", tags=["demo"])


@router.get("", response_model=DemoStatusOut, status_code=status.HTTP_200_OK)
async def demo_status(container: ContainerDep) -> DemoStatusOut:
    """Whether the app runs in demo mode, so the UI can offer playback."""
    return DemoStatusOut(enabled=container.demo is not None)


@router.post(
    "/conversations/{conversation_id}/playback",
    response_model=PlaybackOut,
    status_code=status.HTTP_201_CREATED,
)
async def start_playback(conversation_id: str, demo: DemoDep) -> PlaybackOut:
    """A new Conversation to play the recorded one into, and the User's
    recorded steps to pre-fill. Demo mode off or unknown Conversation: 404."""
    playback = await demo.playback(conversation_id)
    return PlaybackOut.model_validate(playback)
