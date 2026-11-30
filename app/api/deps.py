"""``Depends()`` providers: services from the container on ``app.state``."""

from typing import Annotated, cast

from fastapi import Depends, Request

from app.core.config import Settings
from app.core.container import Container
from app.core.exceptions import DemoModeOffError, DemoReadOnlyError
from app.services.rag.ingestion import IngestionService
from app.services.tutor.conversations import ConversationService
from app.services.tutor.demo import DemoService
from app.services.tutor.turn import TutorTurn


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


def get_conversations(container: ContainerDep) -> ConversationService:
    return container.conversations


def get_tutor_turn(container: ContainerDep) -> TutorTurn:
    return container.tutor_turn


def get_ingestion(container: ContainerDep) -> IngestionService:
    return container.ingestion


def get_writable_ingestion(container: ContainerDep) -> IngestionService:
    """Ingestion for a route that adds to the Library; ``DemoReadOnlyError``
    (403) in demo mode, so nothing is stored or reaches the vector store."""
    if container.demo is not None:
        raise DemoReadOnlyError()
    return container.ingestion


def get_demo(container: ContainerDep) -> DemoService:
    """The demo service; ``DemoModeOffError`` (404) when demo mode is off."""
    if container.demo is None:
        raise DemoModeOffError()
    return container.demo


def get_settings_from_container(container: ContainerDep) -> Settings:
    return container.settings


ConversationsDep = Annotated[ConversationService, Depends(get_conversations)]
TutorTurnDep = Annotated[TutorTurn, Depends(get_tutor_turn)]
IngestionDep = Annotated[IngestionService, Depends(get_ingestion)]
WritableIngestionDep = Annotated[IngestionService, Depends(get_writable_ingestion)]
DemoDep = Annotated[DemoService, Depends(get_demo)]
SettingsDep = Annotated[Settings, Depends(get_settings_from_container)]
