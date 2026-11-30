"""ORM entities. Importing this package registers every table on ``Base``."""

from app.models.conversation import Conversation, Message

__all__ = ["Conversation", "Message"]
