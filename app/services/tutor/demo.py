"""Demo mode: the fixture database's Conversations as a recording, and the
User's side of one as a playback script (spec "Demo mode", ADR-0002).

Playback runs a recorded Conversation again from its start in a new
Conversation: the replay ``ModelClient`` streams the recorded responses and
recorded tools return their stored results. The script holds what the User
did, so the UI can pre-fill each message and each Quiz answer; an option
answer is still graded by the real answer-key code.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.models.conversation import Message
from app.repositories.agent_runs import AgentRunRepository
from app.repositories.conversations import ConversationRepository
from app.services.agent.recording import Recording, Transcript
from app.services.agent.usage import to_json
from app.services.tutor.context import CONTEXT_ROLE
from app.services.tutor.conversations import api_messages, request_metadata
from app.services.tutor.quiz import ASK_QUIZ

type QuizAnswerStep = int | str
type PlaybackKind = Literal["message", "quiz"]


@dataclass(frozen=True, slots=True)
class PlaybackStep:
    """``message``: send ``text``. ``quiz``: answer with ``answers``
    (``None`` = skipped)."""

    kind: PlaybackKind
    text: str | None = None
    answers: list[QuizAnswerStep] | None = None


@dataclass(frozen=True, slots=True)
class Playback:
    conversation_id: str
    steps: list[PlaybackStep]


class DemoService:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._recording: Recording | None = None

    async def recording(self) -> Recording:
        """Every stored Conversation and agent run, read once."""
        if self._recording is None:
            transcripts: list[Transcript] = []
            async with self._database.unit_of_work() as session:
                conversations = ConversationRepository(session)
                runs = AgentRunRepository(session)
                for row in await conversations.list_newest_first():
                    transcripts.append(
                        [
                            _recorded(m)
                            for m in await conversations.messages(row.id)
                            if m.role != CONTEXT_ROLE
                        ]
                    )
                    transcripts.extend(
                        r.messages for r in await runs.for_conversation(row.id)
                    )
            self._recording = Recording.of(transcripts)
        return self._recording

    async def playback(self, conversation_id: str) -> Playback:
        """A new, empty Conversation to play ``conversation_id`` into, and the
        User's steps from the recording."""
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            recorded = await repository.get(conversation_id)
            if recorded is None:
                raise ConversationNotFoundError(conversation_id)
            steps = script(api_messages(await repository.messages(conversation_id)))
            row = await repository.add(str(uuid.uuid7()), recorded.title)
            return Playback(row.id, steps)


def script(messages: list[dict[str, Any]]) -> list[PlaybackStep]:
    """The User's messages and Quiz answers, in order."""
    quizzes: dict[str, dict[str, Any]] = {}
    steps: list[PlaybackStep] = []
    for message in messages:
        for block in message["content"]:
            kind = block.get("type")
            if kind == "tool_use" and block.get("name") == ASK_QUIZ:
                quizzes[block["id"]] = block.get("input") or {}
            elif kind == "tool_result" and block.get("tool_use_id") in quizzes:
                quiz = quizzes[block["tool_use_id"]]
                result = json.loads(block["content"][0]["text"])
                steps.append(PlaybackStep("quiz", answers=_answers(quiz, result)))
            elif kind == "text" and message["role"] == "user":
                # Context messages have CONTEXT_ROLE: user-role text is the User's.
                steps.append(PlaybackStep("message", text=block["text"]))
    return steps


def _answers(
    quiz: dict[str, Any], result: dict[str, Any]
) -> list[QuizAnswerStep] | None:
    if result.get("skipped"):
        return None
    answers: list[QuizAnswerStep] = []
    for question, graded in zip(quiz["questions"], result["questions"], strict=True):
        options: list[str] = question["options"]
        answer: str = graded["answer"]
        # The result names the option chosen; free text is the answer itself.
        if graded.get("evidence") is None and answer in options:
            answers.append(options.index(answer))
        else:
            answers.append(answer)
    return answers


def _recorded(row: Message) -> dict[str, Any]:
    """A stored message as the replay reads it, with its request's facts."""
    request = request_metadata(row)
    message: dict[str, Any] = {"role": row.role, "content": row.content}
    return message | ({"request": to_json(request)} if request else {})
