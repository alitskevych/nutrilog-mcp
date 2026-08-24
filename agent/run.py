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
from agent.failures import (
    AgentAborted,
    FailureClass,
    classify,
    describe,
    leaves,
    render as render_failure,
)
from agent.graph import ToolCaller, build_graph
from agent.model import Model, from_env
from agent.read_day import read_day
from agent.verdict_writer import VerdictWriteRefused, plan_write


def render_write_refusal(detail: str) -> str:
    """The write refusal, in the same shape as every other typed failure.

    It is not a `FailureClass`: the taxonomy describes a connection or a tool saying no, and
    this is the agent declining to write — the one place the agent itself refuses. Same
    shape, because a reader should not have to learn a second format for the same news, and
    the last line is the one that matters here too.
    """
    return "\n".join([
        "FAILED  VERDICT_WRITE_REFUSED  (exit 14)",
        "  what   the agent refused to write the verdict",
        "  when   writing the verdict",
        f"  cause  {detail}",
        "  fix    the note needs a `Вердикт` heading, and must not change between the read "
        "and the write. Both refusals are deliberate: the agent writes into that one section "
        "or not at all.",
        "  state  the run was aborted; no verdict was written to any note",
    ])


# How much of each raw payload `--verbose` prints. Large enough that the interesting blocks
# arrive whole, and when it does cut, it says so — see the note at the call site.
VERBOSE_CHARS = 4000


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
    confirmations: list[dict] | None = None,
) -> RunOutcome:
    """Read, decide, write. Returns the exit code the CLI should use."""
    model = model or from_env(env)
    trace_http = HttpTrace()

    try:
        async with open_session(obsidian_spec(env), trace_http) as (obsidian, _):
            inputs = await read_day(obsidian, date, profile_note=profile_note, trace=trace_http)
    except BaseException as error:  # noqa: BLE001 — a traceback is not an answer
        aborted = next((leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None)
        spec = aborted.spec if aborted else classify(
            error, hint=trace_http.hint(), connection="obsidian"
        )
        detail = aborted.detail if aborted else describe(error)
        print(render_failure(spec, detail, stage=f"reading inputs for {date}"))
        return RunOutcome(spec.exit_code)

    print(f"read {inputs.note_path}: {len(inputs.journal)} journal lines, "
          f"{len(inputs.policy)} policy fields, {len(inputs.supplement_stack)} supplements")
    print(f"model: {model.name}\n")

    try:
        async with open_session(nutrilog_spec(env)) as (server, _):
            graph = build_graph(
                ToolCaller(server), model, _pantry_candidates(inputs), confirmations
            )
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
        #
        # The hint names the two things that can be unreachable in this stage. Without it a
        # refused connection to the custom server was classified as "Obsidian is not running"
        # — the same transport error, the wrong advice — and a provider that would not answer
        # was classified as neither.
        # The provider raises its own class, so it arrives already typed and is not guessed
        # at from a transport message; everything else in this stage is the custom server.
        aborted = next((leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None)
        detail = aborted.detail if aborted else describe(error)
        spec = aborted.spec if aborted else classify(error, connection="nutrilog")
        print(render_failure(spec, detail, stage=f"running the flow for {date}"))
        if spec.code is FailureClass.NUTRILOG_TOOL_REFUSED:
            print("  note   the tool that refused is named above, with its own code")
        return RunOutcome(spec.exit_code)

    for line in state.get("trace") or []:
        print(f"  {line}")
    if verbose:
        import json

        print("\nraw tool output:")
        # `unresolved` first, and never truncated. It is the most interesting thing in the
        # payload — the candidates the resolver refused to choose between are the evidence
        # that the ambiguity is real — and it sorts last in the JSON, so a blanket cut at
        # 1400 characters removed exactly the part worth showing. Silent truncation is the
        # worse half of that: output that stops mid-object without saying so reads as data
        # that ends there.
        unresolved = (state.get("resolved") or {}).get("unresolved")
        if unresolved:
            print("\n--- resolved.unresolved ---")
            print(json.dumps(unresolved, indent=2, ensure_ascii=False))
        for key in ("resolved", "energy", "supplements", "plan"):
            if state.get(key):
                body = json.dumps(state[key], indent=2, ensure_ascii=False)
                print(f"\n--- {key} ---")
                if len(body) <= VERBOSE_CHARS:
                    print(body)
                else:
                    print(body[:VERBOSE_CHARS])
                    print(
                        f"    … truncated at {VERBOSE_CHARS} of {len(body)} characters; "
                        "raise VERBOSE_CHARS in agent/run.py to see the rest"
                    )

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
    except BaseException as error:  # noqa: BLE001
        # The refusal has to be dug out of the group anyio wraps it in. A bare
        # `except VerdictWriteRefused` never matched: the raise happens inside
        # `async with open_session(...)`, so what arrives is a BaseExceptionGroup, the
        # generic handler took it, and the one exit code in the table that is not a
        # FailureClass was unreachable. The read path already unpicks groups this way; the
        # write path did not.
        refused = next(
            (leaf for leaf in leaves(error) if isinstance(leaf, VerdictWriteRefused)), None
        )
        if refused is not None:
            print(render_write_refusal(str(refused)), file=sys.stderr)
            return RunOutcome(14, verdict, tuple(state.get("trace") or ()))
        spec = classify(error, connection="obsidian")
        print(render_failure(spec, describe(error), stage="writing the verdict"))
        return RunOutcome(spec.exit_code, verdict, tuple(state.get("trace") or ()))

    return RunOutcome(0, verdict, tuple(state.get("trace") or ()))
