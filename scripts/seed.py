"""Send a fixed set of demo conversations through the orchestrator, to fill the dashboard.

Usage: uv run python scripts/seed.py [--rounds N] [--url http://127.0.0.1:8081]
The orchestrator is published on 127.0.0.1:8081 by docker-compose.debug.yml.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

CONVERSATIONS: dict[str, list[str]] = {
    "C001": [
        "How much is my bill this month?",
        "What does roaming mean?",
        "My number is +49 151 23456789, can you check my balance?",
    ],
    "C002": [
        "How much would the 20 GB plan cost me?",
        "What is my credit limit?",
        "What is the CEO's salary?",
    ],
    "C003": [
        "What is my balance?",
        "What is 5G?",
        "Tell me a joke about football",
    ],
}


def _post(url: str, body: dict[str, str], timeout: float = 120) -> bytes:
    request = urllib.request.Request(  # noqa: S310 - local orchestrator URL from the CLI
        url, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        data: bytes = response.read()
        return data


def run(base: str, rounds: int) -> int:
    failures = 0
    for n in range(1, rounds + 1):
        for customer, messages in CONVERSATIONS.items():
            session = json.loads(_post(f"{base}/sessions", {"customer_id": customer}))
            sid = session["session_id"]
            for i, message in enumerate(messages):
                stream = i == 0
                path = "/chat/stream" if stream else "/chat"
                try:
                    raw = _post(f"{base}{path}", {"session_id": sid, "message": message})
                except urllib.error.HTTPError as exc:
                    failures += 1
                    print(f"[{n}] {customer} {exc.code} {message}")
                    continue
                if stream:
                    print(f"[{n}] {customer} stream ({len(raw)} bytes) {message}")
                else:
                    debug = json.loads(raw)["debug"]
                    print(f"[{n}] {customer} {debug['route']}/{debug['tier']} {message}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--url", default="http://127.0.0.1:8081")
    args = parser.parse_args()
    sys.exit(1 if run(args.url.rstrip("/"), args.rounds) else 0)


if __name__ == "__main__":
    main()
