"""Agent entry point.

Started as its own command, in its own terminal, against servers that are already
listening:

    make server                 # terminal 1
    make doctor                 # terminal 2 — both connections plus the model path
    make agent DAY=2026-08-23   # terminal 2 — one run

Only `--doctor` is implemented so far; the run loop lands with T30.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dotenv import dotenv_values


def _env() -> dict[str, str]:
    """`.env` first, then the real environment, so a shell override still wins."""
    merged = {k: v for k, v in dotenv_values(".env").items() if v is not None}
    merged.update({k: v for k, v in os.environ.items() if k in merged or k.startswith(("OBSIDIAN_", "NUTRILOG_", "OPENROUTER_", "LLM_", "OFF_", "WHOOP_", "SSL_"))})
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="report both MCP connections and the model path, then exit",
    )
    parser.add_argument(
        "--list-tools",
        dest="doctor",
        action="store_true",
        help="alias for --doctor, the name used in the spec's demo checklist",
    )
    parser.add_argument("--date", help="day to run, YYYY-MM-DD (T30)")
    parser.add_argument(
        "--profile-note",
        default="profile.md",
        help="which profile note to read; profile-incomplete.md forces PROFILE_INCOMPLETE without editing a note mid-take",
    )
    args = parser.parse_args(argv)

    if args.doctor:
        from agent.doctor import run

        text, code = asyncio.run(run(_env()))
        print(text)
        return code

    parser.error("nothing to do yet: pass --doctor. The run loop lands with T30.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
