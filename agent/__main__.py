"""Agent entry point.

Started as its own command, in its own terminal, against servers that are already
listening:

    make server                 # terminal 1
    make doctor                 # terminal 2 — both connections plus the model path
    make agent DAY=2026-08-23   # terminal 2 — one run

Branches in the run are conditional edges on tool output, not model decisions — see
`agent/graph.py`. With no model configured the graph runs against a deterministic stand-in,
so the flow is exercisable before a provider key exists.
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
    parser.add_argument("--date", help="day to run, YYYY-MM-DD")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the verdict diff instead of writing it — the honest answer to 'identify a side effect'",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="also print the raw tool output for each stage"
    )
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

    if args.date:
        return _run(args)

    parser.error("nothing to do: pass --doctor to check the connections, or --date to run a day.")
    return 2


def _run(args) -> int:
    """A full agent run: read the vault, walk the graph, write the verdict back."""
    import asyncio as _asyncio

    from agent.run import run_day

    outcome = _asyncio.run(
        run_day(
            args.date,
            _env(),
            profile_note=args.profile_note,
            apply_write=not args.dry_run,
            verbose=args.verbose,
        )
    )
    return outcome.exit_code


if __name__ == "__main__":
    sys.exit(main())
