"""The AppError hierarchy. Pure Python, so services can raise these without
importing FastAPI; ``core/exception_handlers.py`` maps them to JSON responses.
"""


class AppError(Exception):
    """Base for every expected failure. ``code`` is stable for clients."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConversationNotFoundError(NotFoundError):
    code = "conversation_not_found"

    def __init__(self, conversation_id: str) -> None:
        super().__init__(f"Conversation {conversation_id!r} does not exist.")
