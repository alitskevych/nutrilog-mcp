"""One agent run: read the vault, walk the graph, write the verdict back.

The three stages are deliberately separate. Reading owns the abort rule — if the vault cannot
be read the run stops before the custom server is touched, because a verdict computed from a
failed read looks complete. The graph owns the decisions. Writing owns the only mutation in
the project, scoped to one heading and conditional on the version read moments earlier.

Both MCP sessions are open for the whole run rather than reopened per call: the Obsidian
plugin is session-based, and re-negotiating for every read would be four handshakes to answer
one question.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from agent.connections import HttpTrace, nutrilog_spec, obsidian_spec, open_session
from agent.failures import AgentAborted, classify, describe, leaves, render as render_failure
from agent.graph import ToolCaller, build_graph
from agent.model import Model, from_env
from agent.read_day import read_day
from agent.verdict_writer import VerdictWriteRefused, plan_write


@dataclass
class RunOutcome:
    exit_code: int
    verdict: str = ""
    trace: tuple[str, ...] = ()


def _pantry_candidates(inputs) -> list[dict]:
    """Resolve the pantry note's items into planner candidates.

    The note names foods and portion bounds; the composition comes from the committed USDA
    subset. Reading the numbers from the note instead would put a nutrition table in a
    hand-written file, which is the thing the whole resolution cascade exists to avoid.
    """
    from server.sources import loaders

    wanted = [
        ("Сир кисломолочний", "Cheese, cottage, lowfat, 2% milkfat", 50, 400, 25),
        ("Вівсянка", "Oats", 25, 200, 25),
        ("Мигдаль", "Nuts, almonds", 25, 100, 25),
        ("Банан", "Bananas, raw", 50, 200, 25),
        ("Оливкова олія", "Oil, olive", 5, 30, 5),
        ("Мед", "Honey", 10, 60, 10),
    ]
    note = inputs.pantry_raw
    candidates: list[dict] = []
    for label, prefix, low, high, step in wanted:
        if label not in note:
            continue  # the pantry note is the authority on what is actually in the house
        matches = [
            (fdc_id, food["description"])
            for fdc_id, food in loaders.usda_foods().items()
            if food["description"].startswith(prefix)
        ]
        if not matches:
            continue
        fdc_id, description = sorted(matches, key=lambda row: len(row[1]))[0]
        amount = lambda key: loaders.usda_nutrient(fdc_id, key) or 0.0  # noqa: E731
        candidates.append(
            {
                "id": f"usda:{fdc_id}",
                "name": description[:40],
                "source": "usda_local",
                "kcal_per_100g": amount("kcal"),
                "protein_g_per_100g": amount("protein_g"),
                "fat_g_per_100g": amount("fat_g"),
                "carb_g_per_100g": amount("carb_g"),
                "fiber_g_per_100g": amount("fiber_g"),
                "min_g": low,
                "max_g": high,
                "step_g": step,
            }
        )
    return candidates


async def run_day(
    date: str,
    env: dict[str, str],
    *,
    model: Model | None = None,
    profile_note: str = "profile.md",
    apply_write: bool = True,
    verbose: bool = False,
) -> RunOutcome:
    """Read, decide, write. Returns the exit code the CLI should use."""
    model = model or from_env(env)
    trace_http = HttpTrace()

    try:
        async with open_session(obsidian_spec(env), trace_http) as (obsidian, _):
            inputs = await read_day(obsidian, date, profile_note=profile_note, trace=trace_http)
    except BaseException as error:  # noqa: BLE001 — a traceback is not an answer
        aborted = next((leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None)
        spec = aborted.spec if aborted else classify(error, hint=trace_http.hint())
        detail = aborted.detail if aborted else describe(error)
        print(render_failure(spec, detail, stage=f"reading inputs for {date}"))
        return RunOutcome(spec.exit_code)

    print(f"read {inputs.note_path}: {len(inputs.journal)} journal lines, "
          f"{len(inputs.policy)} policy fields, {len(inputs.supplement_stack)} supplements")
    print(f"model: {model.name}\n")

    try:
        async with open_session(nutrilog_spec(env)) as (server, _):
            graph = build_graph(ToolCaller(server), model, _pantry_candidates(inputs))
            state = await graph.ainvoke(
                {
                    "date": date,
                    "inputs": {
                        "profile": inputs.profile,
                        "policy": inputs.policy,
                        "weight_series": inputs.weight_series,
                        "supplement_stack": inputs.supplement_stack,
                        "pantry_raw": inputs.pantry_raw,
                    },
                    "entries": inputs.journal,
                }
            )
    except BaseException as error:  # noqa: BLE001
        # A tool refusing mid-graph is still a refusal, and it has to arrive typed. The
        # custom server's own error codes travel in the message, so they are surfaced rather
        # than reclassified: `PROFILE_INCOMPLETE` is more useful than "the server failed".
        detail = describe(error)
        spec = classify(error)
        print(render_failure(spec, detail, stage=f"running the flow for {date}"))
        print("  note   no verdict was written; the tool that refused is named above")
        return RunOutcome(spec.exit_code)

    for line in state.get("trace") or []:
        print(f"  {line}")
    if verbose:
        print("\nraw tool output:")
        for key in ("resolved", "energy", "supplements", "plan"):
            if state.get(key):
                import json

                print(f"\n--- {key} ---")
                print(json.dumps(state[key], indent=2, ensure_ascii=False)[:1400])

    verdict = state.get("verdict") or ""
    print(f"\nverdict ({len(verdict.splitlines())} lines):\n{verdict}")

    try:
        async with open_session(obsidian_spec(env)) as (obsidian, _):
            plan = await plan_write(obsidian, inputs.note_path, verdict)
            if not apply_write:
                print(plan.diff())
                print("\n--dry-run: nothing was written")
                return RunOutcome(0, verdict, tuple(state.get("trace") or ()))
            from agent.verdict_writer import apply_write as write_verdict

            print(await write_verdict(obsidian, plan))
    except VerdictWriteRefused as refused:
        print(f"\nwrite refused: {refused}", file=sys.stderr)
        return RunOutcome(14, verdict, tuple(state.get("trace") or ()))
    except BaseException as error:  # noqa: BLE001
        spec = classify(error)
        print(render_failure(spec, describe(error), stage="writing the verdict"))
        return RunOutcome(spec.exit_code, verdict, tuple(state.get("trace") or ()))

    return RunOutcome(0, verdict, tuple(state.get("trace") or ()))
