"""Write a .env from .env.example, with a fresh random value for every <placeholder>.

Usage: uv run python scripts/gen_env.py [--output .env] [--force]

Fine for local runs and CI, where the stack uses the mock models. For real vLLM, also set
TRUSTED_*/EXTERNAL_* to your servers. Keys keep their prefixes (`sk-`, `pk-lf-`), and
GATEWAY_CLIENT_KEY_HASHES is rebuilt from the raw client keys, so the two always match.
"""

import argparse
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = re.compile(r"<([^>]+)>")
# Hex secrets with a required length (Langfuse checks these).
HEX_LENGTHS = {"LANGFUSE_SALT": 32, "LANGFUSE_ENCRYPTION_KEY": 64, "LANGFUSE_NEXTAUTH_SECRET": 32}
CLIENT_KEYS = {"chat-app": "CHAT_APP_API_KEY", "ci-tests": "CI_TESTS_API_KEY"}


def fill(key: str, value: str) -> str:
    if key in HEX_LENGTHS:
        return secrets.token_hex(HEX_LENGTHS[key] // 2)
    return PLACEHOLDER.sub(lambda _: secrets.token_urlsafe(24), value)


def render(example: str) -> str:
    values: dict[str, str] = {}
    lines: list[str] = []
    for line in example.splitlines():
        key, sep, value = line.partition("=")
        if line.startswith("#") or not sep or not PLACEHOLDER.search(value):
            lines.append(line)
            continue
        if key == "GATEWAY_CLIENT_KEY_HASHES":
            lines.append(line)  # filled in below, once the raw keys exist
            continue
        values[key] = fill(key, value)
        lines.append(f"{key}={values[key]}")

    hashes = {
        client: hashlib.sha256(values[env].encode()).hexdigest()
        for client, env in CLIENT_KEYS.items()
    }
    rendered = "\n".join(
        f"GATEWAY_CLIENT_KEY_HASHES={json.dumps(hashes, separators=(',', ':'))}"
        if line.startswith("GATEWAY_CLIENT_KEY_HASHES=")
        else line
        for line in lines
    )
    return rendered + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / ".env")
    parser.add_argument("--force", action="store_true", help="overwrite an existing file")
    args = parser.parse_args()
    if args.output.exists() and not args.force:
        print(f"{args.output} exists; pass --force to replace it", file=sys.stderr)
        return 1
    args.output.write_text(render((ROOT / ".env.example").read_text()))
    args.output.chmod(0o600)
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
