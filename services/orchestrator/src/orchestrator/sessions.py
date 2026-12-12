import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Session:
    session_id: str
    customer_id: str
    turns: deque[tuple[str, str]] = field(default_factory=deque)

    def history(self) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for user, assistant in self.turns:
            messages.append({"role": "user", "content": user})
            messages.append({"role": "assistant", "content": assistant})
        return messages


class SessionStore:
    """In-process memory keyed by session ID; keeps the last N turns per session."""

    def __init__(self, max_turns: int) -> None:
        self.max_turns = max_turns
        self._sessions: dict[str, Session] = {}

    def create(self, customer_id: str) -> Session:
        session = Session(uuid.uuid4().hex, customer_id, deque(maxlen=self.max_turns))
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def record(self, session_id: str, user: str, assistant: str) -> None:
        if session := self._sessions.get(session_id):
            session.turns.append((user, assistant))
