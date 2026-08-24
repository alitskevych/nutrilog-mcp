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

    if args.date:
        return _read_stage(args)

    parser.error("nothing to do yet: pass --doctor or --date. The full loop lands with T30.")
    return 2


def _read_stage(args) -> int:
    """Stage one of the run, and the only place the abort rule can be demonstrated.

    Every failure of the approved server surfaces here as a typed message and a distinct
    exit code — never a traceback, and never a partial verdict. The remaining stages land
    with T30 on top of exactly this.
    """
    import asyncio as _asyncio

    from agent.connections import HttpTrace, obsidian_spec, open_session
    from agent.failures import AgentAborted, classify, describe, leaves, render as render_failure
    from agent.read_day import read_day, render as render_inputs

    env = _env()
    # Owned here, not inside open_session: a refused key fails during negotiation, and the
    # status has to outlive the context manager to be classifiable.
    trace = HttpTrace()

    async def go() -> int:
        try:
            async with open_session(obsidian_spec(env), trace) as (session, _):
                inputs = await read_day(session, args.date, profile_note=args.profile_note, trace=trace)
        except BaseException as error:  # noqa: BLE001 — a traceback is not an answer
            # A typed abort raised inside the session is wrapped by anyio's task group, so
            # `except AgentAborted` never sees it. Look for one among the leaves instead:
            # it already knows its class and its stage, and re-classifying the wrapper would
            # lose both.
            aborted = next(
                (leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None
            )
            if aborted is not None:
                print(render_failure(
                    aborted.spec, aborted.detail, stage=f"reading inputs for {args.date}"
                ))
                return aborted.spec.exit_code
            spec = classify(error, hint=trace.hint())
            print(render_failure(spec, describe(error), stage="opening the Obsidian connection"))
            return spec.exit_code

        print(render_inputs(inputs))
        print()
        print("stage one complete. Resolution, the energy model, the supplement check and the")
        print("verdict write land with T30 — they run against exactly these inputs.")
        return 0

    return _asyncio.run(go())


if __name__ == "__main__":
    sys.exit(main())
