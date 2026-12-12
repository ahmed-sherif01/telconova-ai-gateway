"""Thin client for the orchestrator. The UI talks to nothing else."""

import json
from collections.abc import Iterator
from typing import Any

import httpx


class OrchestratorError(Exception):
    pass


class SessionExpired(OrchestratorError):
    """The orchestrator no longer knows the session (for example after a restart)."""


class OrchestratorClient:
    def __init__(
        self, base_url: str, timeout_s: float = 120.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)

    def _get_json(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise OrchestratorError(str(exc)) from exc
        return response.json()

    def customers(self) -> list[dict[str, str]]:
        result: list[dict[str, str]] = self._get_json("GET", "/customers")
        return result

    def new_session(self, customer_id: str) -> str:
        body = self._get_json("POST", "/sessions", json={"customer_id": customer_id})
        session_id: str = body["session_id"]
        return session_id

    def stream_chat(self, session_id: str, message: str, done: dict[str, Any]) -> Iterator[str]:
        """Yield reply tokens; fill `done` with the final reply and debug info at the end."""
        payload = {"session_id": session_id, "message": message}
        try:
            with self._client.stream("POST", "/chat/stream", json=payload) as response:
                if response.status_code == 404:
                    raise SessionExpired("unknown session")
                if response.status_code != 200:
                    raise OrchestratorError(f"orchestrator returned {response.status_code}")
                event = ""
                for line in response.iter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                        if event == "token":
                            yield data["token"]
                        elif event == "done":
                            done.update(data)
        except httpx.HTTPError as exc:
            raise OrchestratorError(str(exc)) from exc
