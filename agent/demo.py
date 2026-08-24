#!/usr/bin/env python3
"""One command that walks the whole mechanism end to end, for rehearsal and for smoke-testing.

What this is, and what it is not
--------------------------------
This is a **scripted** pass: a fixed sequence of calls with the inputs written down. It
proves the mechanics — both connections answer, the four tools compute the documented
numbers from the committed data, the verdict lands in one section of one note, a repeat is
idempotent, and a broken connection aborts with a typed error.

It is **not** the agent flow, and it must never be presented as one. A fixed sequence of
preselected runs is explicitly not what the assignment means by agentic behaviour: there the
model has to decide what to call next based on what came back. That orchestration is `make
agent`, and this script exists so that when it misbehaves you can tell whether the problem
is the model's reasoning or the plumbing underneath it.

Every number printed below comes from the committed datasets and is asserted by the test
suite. If a line here disagrees with `docs/tools.md`, one of them is wrong and that is worth
knowing before a defence rather than during one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIRTY_DAY = "2026-08-23"
JOURNAL_LINE = re.compile(r"^-\s*(?P<time>\d{2}:\d{2})\s+(?P<text>.+?)\s*$")


def _rule(title: str) -> None:
    print(f"\n{'─' * 78}\n{title}\n{'─' * 78}")


def _payload(result) -> dict:
    """Parse a tool result, refusing to hand back a string that only looks like data.

    Returning the raw text on a parse failure made a tool error surface fifty lines later as
    `string indices must be integers`, which says nothing about what went wrong.
    """
    text = "".join(getattr(block, "text", "") for block in (result.content or []))
    if getattr(result, "is_error", False):
        raise SystemExit(f"tool call failed: {text[:400]}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise SystemExit(f"tool result was not JSON ({error}): {text[:400]}") from error


async def run(date: str, *, apply_write: bool) -> int:
    from dotenv import dotenv_values

    from agent.connections import nutrilog_spec, obsidian_spec, open_session
    from agent.graph import _policy_args
    from agent.failures import AgentAborted, classify, describe, leaves, render as render_failure
    from agent.read_day import read_day
    from agent.verdict_writer import apply_write as write_verdict, plan_write

    env = {k: v for k, v in dotenv_values(".env").items() if v}

    _rule("0 — state reset")
    from agent.reset_state import main as reset

    if reset(["--quiet"]) != 0:
        return 1
    print("vault restored from pristine, ledger cleared")

    _rule("1 — both connections, and the model path")
    from agent.doctor import run as doctor

    text, doctor_code = await doctor(env)
    print(text)
    if doctor_code != 0:
        print("(the inference provider is unconfigured; the scripted pass does not need it)")

    _rule(f"2 — stage one: gather {date} from the vault, through the Obsidian connection")
    try:
        async with open_session(obsidian_spec(env)) as (obsidian, _):
            inputs = await read_day(obsidian, date)
    except BaseException as error:  # noqa: BLE001
        aborted = next((leaf for leaf in leaves(error) if isinstance(leaf, AgentAborted)), None)
        spec = aborted.spec if aborted else classify(error)
        detail = aborted.detail if aborted else describe(error)
        print(render_failure(spec, detail, stage=f"reading inputs for {date}"))
        return spec.exit_code

    print(f"journal        {len(inputs.journal)} lines")
    print(f"profile        {inputs.profile}")
    print(f"policy         {len(inputs.policy)} declared fields, read from profile.md")
    print(f"weight series  {len(inputs.weight_series)} points")

    _rule("3 — the custom server: four tools over the committed data")
    async with open_session(nutrilog_spec(env)) as (server, _):
        resolved = _payload(
            await server.call_tool(
                "resolve_food_entries",
                {"entries": inputs.journal, "sources": ["office_catalog", "usda_local"]},
            )
        )
        totals = {
            key: round(sum(entry["macros"][key] for entry in resolved["entries"]), 1)
            for key in ("kcal", "protein_g", "fat_g", "carb_g", "fiber_g")
        }
        print(f"resolve_food_entries   {len(resolved['entries'])} resolved, "
              f"{len(resolved['unresolved'])} unresolved, coverage {resolved['coverage']}")
        for entry in resolved["unresolved"]:
            print(f"  unresolved  {entry['raw_text']!r} -> {entry['reason']}")
        for warning in resolved["warnings"]:
            print(f"  warning     {warning['code']} on entry {warning['entry_index']}")
        if resolved["degraded"]:
            print(f"  degraded    {[error['code'] for error in resolved['errors']]}")
        print(f"  totals      {totals}")

        energy = _payload(
            await server.call_tool(
                "evaluate_daily_energy_model",
                {
                    "date": date,
                    "profile": {
                        "sex": inputs.profile["sex"],
                        "age_years": int(inputs.profile["age_years"]),
                        "height_cm": float(inputs.profile["height_cm"]),
                        "weight_kg": float(inputs.profile["weight_kg"]),
                        "goal": inputs.profile["goal"],
                    },
                    "intake": {key: totals[key] for key in ("kcal", "protein_g", "fat_g", "carb_g", "fiber_g")},
                    # The note is the authority on both. Every policy field is optional with
                    # a default, and the defaults agree with this note — so a call that omits
                    # them produces identical numbers and proves nothing about the wiring.
                    "policy": _policy_args({"policy": inputs.policy}),
                    "weight_series": inputs.weight_series,
                },
            )
        )
        spend, target, remaining = energy["expenditure"], energy["target"], energy["remaining"]
        print(f"\nevaluate_daily_energy_model")
        print(f"  expenditure bmr {spend['bmr_kcal']} + activity {spend['activity_residual_kcal']} "
              f"= tdee {spend['tdee_kcal']} over {spend['cycle_hours']} h")
        print(f"  target      {target['deficit_kcal_applied']} kcal ({target['reason']}, "
              f"recovery {target['recovery_pct']}%)")
        print(f"  remaining   {remaining}")
        calibration = energy["reconciliation"]
        print(
            "  trend       "
            + (
                "reconciliation: null (see the flag for why)"
                if not calibration
                else f"observed {calibration['observed_trend_kg_per_week']:+.2f} vs predicted "
                f"{calibration['predicted_trend_kg_per_week']:+.2f} kg/wk over "
                f"{calibration['days_used']} d -> residual "
                f"{calibration['residual_kcal_per_day']:+.0f} kcal/day "
                f"({calibration['confidence']})"
            )
        )
        print(f"  flags       {[flag['code'] for flag in energy['flags']]}")

        stack = json.loads((ROOT / "data" / "supplements.json").read_text(encoding="utf-8"))
        supplements = _payload(
            await server.call_tool(
                "check_supplement_stack",
                {
                    "intake": stack["demo_stack"]["entries"],
                    "profile": {"age_years": int(inputs.profile["age_years"]), "sex": inputs.profile["sex"]},
                    "window_days": 1,
                },
            )
        )
        print(f"\ncheck_supplement_stack")
        for violation in supplements["violations"]:
            observed = (
                f"{violation['observed']:g}/{violation['limit']:g} {violation['unit']}"
                if violation.get("observed") is not None
                else ""
            )
            print(f"  {violation['code']:22} {violation.get('nutrient') or '-':12} {observed:16} "
                  f"tier {violation['evidence_tier']}")
        print(f"  within_limits  {[(w['nutrient'], round(w['headroom_pct'])) for w in supplements['within_limits']]}")
        print(f"  no_reference   {supplements['no_reference']}")
        print(f"  scope_blocked  {[s['nutrient'] for s in supplements['scope_blocked']]}")

        # The tool-to-tool dependency: violations become typed planner constraints, and the
        # headroom comes from within_limits rather than from a number typed here.
        ceilings = [
            {
                "nutrient": limit["nutrient"],
                "basis": "as_nutrient",
                "headroom_amount": max(limit["limit"] - limit["observed"], 0),
                "unit": "mg",
            }
            for limit in supplements["within_limits"]
            if limit["nutrient"] == "magnesium"
        ]
        pantry = _pantry()
        plan = _payload(
            await server.call_tool(
                "plan_gap_closing_intake",
                {
                    # Floors are clamped at zero. A negative remainder is meaningful in the
                    # energy model's own output — "you are 4 g over the fibre target" — but as
                    # a *floor* it is nonsense, and the schema rejects it. Today's journal
                    # already cleared the fibre target, so that floor is simply not binding.
                    "gap": {
                        "kcal_max": max(int(remaining["kcal"]), 0),
                        "protein_g_min": max(round(remaining["protein_g"], 1), 0.0),
                        "fiber_g_min": max(round(remaining["fiber_g"], 1), 0.0),
                        **({"nutrient_ceilings": ceilings} if ceilings else {}),
                    },
                    "candidates": pantry,
                },
            )
        )
        print(f"\nplan_gap_closing_intake")
        print(f"  feasible {plan['feasible']}, {plan['search']['combinations_evaluated']} combinations, "
              f"method {plan['search']['method']}")
        if plan["infeasibility"]:
            print(f"  binding  {plan['infeasibility']['binding_constraint']}")
            print(f"  because  {plan['infeasibility']['explanation']}")
            for suggestion in plan["infeasibility"]["relaxation_suggestions"]:
                print(f"  relax    {suggestion['constraint']}: {suggestion['minimal_change']}")
        for option in plan["options"][:2]:
            print(f"  option   {option['totals']['kcal']:.0f} kcal — "
                  + ", ".join(f"{item['name'][:24]} {item['grams']:g} g" for item in option["items"]))

    _rule("4 — the verdict, written into one section of one note")
    verdict = _render_verdict(resolved, energy, supplements, plan)
    async with open_session(obsidian_spec(env)) as (obsidian, _):
        first = await plan_write(obsidian, f"daily/{date}.md", verdict)
        print(first.diff())
        if not apply_write:
            print("\n--dry-run: nothing was written")
            return 0
        print(f"\n{await write_verdict(obsidian, first)}")

        second = await plan_write(obsidian, f"daily/{date}.md", verdict)
        print(f"second pass unchanged: {second.unchanged}  (replace is idempotent)")

    _rule("5 — a realistic failure of the approved server")
    broken = dict(env, OBSIDIAN_API_KEY=(env.get("OBSIDIAN_API_KEY", "x")[:-1] + "X"))
    from agent.connections import HttpTrace

    trace = HttpTrace()
    try:
        async with open_session(obsidian_spec(broken), trace) as (session, _):
            await read_day(session, date)
        print("the corrupted key was accepted — that is a defect")
        return 1
    except BaseException as error:  # noqa: BLE001
        spec = classify(error, hint=trace.hint())
        print(render_failure(spec, describe(error), stage="reading inputs with a corrupted key"))
        print(f"\n(exit code would be {spec.exit_code}; the verdict written in step 4 is untouched)")

    _rule("done")
    print("Mechanics verified. The model-driven orchestration is `make agent` (T30):")
    print("this script decided the call order in advance, which is exactly the thing an")
    print("agentic flow is not allowed to do.")
    return 0


def _pantry() -> list[dict]:
    """The pantry note's items, resolved through the committed USDA subset."""
    from server.sources import loaders

    wanted = [
        ("Cheese, cottage, lowfat, 2% milkfat", 50, 400, 25),
        ("Oats", 25, 200, 25),
        ("Nuts, almonds", 25, 100, 25),
        ("Bananas, raw", 50, 200, 25),
        ("Oil, olive", 5, 30, 5),
        ("Honey", 10, 60, 10),
    ]
    candidates = []
    for prefix, low, high, step in wanted:
        matches = [
            (fdc_id, food["description"])
            for fdc_id, food in loaders.usda_foods().items()
            if food["description"].startswith(prefix)
        ]
        fdc_id, description = sorted(matches, key=lambda row: len(row[1]))[0]
        amount = lambda key: loaders.usda_nutrient(fdc_id, key) or 0.0  # noqa: E731
        candidates.append({
            "id": f"usda:{fdc_id}",
            "name": description[:40],
            "source": "usda_local",
            "kcal_per_100g": amount("kcal"),
            "protein_g_per_100g": amount("protein_g"),
            "fat_g_per_100g": amount("fat_g"),
            "carb_g_per_100g": amount("carb_g"),
            "fiber_g_per_100g": amount("fiber_g"),
            "min_g": low, "max_g": high, "step_g": step,
        })
    return candidates


def _render_verdict(resolved: dict, energy: dict, supplements: dict, plan: dict) -> str:
    """Assemble the verdict from tool output only. Nothing here invents a number."""
    lines: list[str] = []
    remaining = energy["remaining"]
    target = energy["target"]
    lines.append(
        f"- Залишок {remaining['kcal']:.0f} ккал при дефіциті {target['deficit_kcal_applied']} "
        f"({target['reason']}, recovery {target['recovery_pct']}%)"
    )
    for flag in energy["flags"]:
        lines.append(f"- {flag['code']}: {flag['detail']}")
    for entry in resolved["unresolved"]:
        lines.append(f"- Не розпізнано «{entry['raw_text']}»: {entry['reason']}")
    for warning in resolved["warnings"]:
        lines.append(f"- {warning['code']}: {warning['detail']}")
    for violation in supplements["violations"]:
        if violation["code"] != "UL_EXCEEDED":
            continue
        lines.append(
            f"- {violation['code']} {violation['nutrient']}: {violation['observed']:g} проти "
            f"{violation['limit']:g} {violation['unit']} ({violation['ul_scope']}). "
            f"{violation['exclusion_clause'][:90]}…"
        )
    if plan.get("infeasibility"):
        lines.append(f"- План: {plan['infeasibility']['binding_constraint']} — "
                     f"{plan['infeasibility']['explanation'][:120]}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="demo", description=__doc__)
    parser.add_argument("--date", default=DIRTY_DAY)
    parser.add_argument("--dry-run", action="store_true", help="print the verdict diff without writing")
    args = parser.parse_args(argv)
    return asyncio.run(run(args.date, apply_write=not args.dry_run))


if __name__ == "__main__":
    sys.exit(main())
