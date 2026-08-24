"""Agent entry point.

Started as its own command, in its own terminal, against servers that are already
listening:

    make server                    # terminal 1
    make doctor                    # terminal 2 — both connections, the model path, the install
    make read-day DAY=2026-08-23   # terminal 2 — stage one alone, the Obsidian side in isolation
    make agent DAY=2026-08-23      # terminal 2 — one full run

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
        "--read-day",
        action="store_true",
        help="stage one only: gather the day's inputs through the Obsidian connection and print "
        "what came from which note, then stop. Touches neither the custom server nor the vault.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the verdict diff instead of writing it — the honest answer to 'identify a side effect'",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="also print the raw tool output for each stage"
    )
    parser.add_argument(
        "--confirm",
        action="append",
        metavar="RAW=ID",
        default=[],
        help="confirm an ambiguous entry, e.g. --confirm 'мигдаль жменя=usda:170567'. Repeatable. "
        "Seeds the first resolve pass and persists the alias, so the next run resolves that "
        "phrase at confidence 1.0 without asking. This is the user's half of the resolution "
        "loop: where candidates score within a hair of each other the model declines to choose",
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

    if args.date and args.read_day:
        return _read_only(args)

    if args.date:
        return _run(args)

    parser.error(
        "nothing to do: pass --doctor to check the connections, or --date to run a day "
        "(add --read-day to stop after gathering the inputs)."
    )
    return 2


def _read_only(args) -> int:
    """Stage one on its own, so «what did the approved server actually give us» is answerable.

    Worth its own entry point during a defence: it is the only command that shows the
    Obsidian side in isolation, with nothing from the custom server mixed into the output.
    """
    import asyncio as _asyncio

    from agent.connections import HttpTrace, obsidian_spec, open_session
    from agent.failures import AgentAborted, classify, describe, leaves, render as render_failure
    from agent.read_day import read_day, render

    async def gather() -> int:
        trace = HttpTrace()
        try:
            async with open_session(obsidian_spec(_env()), trace) as (obsidian, _):
                inputs = await read_day(
                    obsidian, args.date, profile_note=args.profile_note, trace=trace
                )
        except BaseException as error:  # noqa: BLE001 — a traceback is not an answer
            aborted = next(
                (leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None
            )
            spec = aborted.spec if aborted else classify(error, hint=trace.hint())
            detail = aborted.detail if aborted else describe(error)
            print(render_failure(spec, detail, stage=f"reading inputs for {args.date}"))
            return spec.exit_code
        print(render(inputs))
        return 0

    return _asyncio.run(gather())


def _confirmations(pairs: list[str]) -> list[dict]:
    """`RAW=ID` on the command line into the shape the tool's `confirmations` takes.

    Split on the LAST `=`: a resolved id never contains one, and a journal phrase might.
    """
    out = []
    for pair in pairs:
        raw, sep, resolved = pair.rpartition("=")
        if not sep or not raw.strip() or not resolved.strip():
            raise SystemExit(
                f"--confirm expects RAW=ID, got {pair!r}. Example: "
                "--confirm 'мигдаль жменя=usda:170567'"
            )
        out.append({"raw_text": raw.strip(), "resolved_id": resolved.strip()})
    return out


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
            confirmations=_confirmations(args.confirm),
        )
    )
    return outcome.exit_code


if __name__ == "__main__":
    sys.exit(main())
