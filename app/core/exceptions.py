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


class QuizPendingError(AppError):
    """A Quiz is waiting: the Conversation takes no new message or retry until
    it is answered or skipped."""

    status_code = 409
    code = "quiz_pending"

    def __init__(self) -> None:
        super().__init__("Answer or skip the pending Quiz first.")


class NothingToRetryError(AppError):
    """The last turn finished, so a retry would re-send a history that ends in
    the Tutor's reply. Only an unfinished turn can be retried."""

    status_code = 409
    code = "nothing_to_retry"

    def __init__(self) -> None:
        super().__init__("The last turn finished; there is nothing to retry.")


class NoPendingQuizError(AppError):
    status_code = 409
    code = "no_pending_quiz"

    def __init__(self) -> None:
        super().__init__("There is no pending Quiz with that id.")


class InvalidQuizAnswerError(AppError):
    status_code = 422
    code = "invalid_quiz_answer"


class ExtractionError(AppError):
    """A file could not be read. Ingestion records ``message`` on the Source."""

    status_code = 422
    code = "extraction_failed"


class SourceNotFoundError(NotFoundError):
    code = "source_not_found"

    def __init__(self, source_id: str) -> None:
        super().__init__(f"Source {source_id!r} does not exist.")


class NotAPdfError(AppError):
    status_code = 415
    code = "not_a_pdf"

    def __init__(self, filename: str) -> None:
        super().__init__(f"{filename!r} is not a PDF.")


class UploadTooLargeError(AppError):
    status_code = 413
    code = "upload_too_large"

    def __init__(self, limit: int) -> None:
        super().__init__(f"Uploads are limited to {limit} bytes.")


class EmbeddingError(AppError):
    """The embedding provider could not be reached or refused the request."""

    status_code = 502
    code = "embedding_failed"


class VectorStoreError(AppError):
    """The vector store could not be reached or refused the request."""

    status_code = 502
    code = "vector_store_failed"


class DemoModeOffError(NotFoundError):
    """Playback exists only in demo mode (``python -m app demo``)."""

    code = "demo_mode_off"

    def __init__(self) -> None:
        super().__init__("Demo mode is off.")


class DemoReadOnlyError(AppError):
    """Demo mode never writes the Library: demo chunk ids would collide with
    real ones in the shared vector namespace and overwrite their vectors."""

    status_code = 403
    code = "demo_read_only"

    def __init__(self) -> None:
        super().__init__("Demo mode is read-only: uploads and reindex are off.")
