"""The agent flow, as a LangGraph state graph.

Why a graph and not a free-running loop
---------------------------------------
The assignment wants a flow whose tool results affect later steps. Both a loop and a graph
can do that; the graph is chosen for three reasons that are worth being able to say out loud.

**Branches are properties of the data.** Whether the deficit is cut, whether the protein
floor was breached, whether the plan is retried — each is a conditional edge evaluated on a
tool's output, not something the model decides. An LLM loop is deterministic only on paper:
at a defence the model may resolve everything, decline to ask, accept an infeasible result
and summarise. A branch that did not fire is a claim you did not show.

**The iteration limits are structural.** Both loops cap at two passes because the graph
counts, not because a prompt asked nicely.

**Only the tool a node needs is bound to that node.** All four schemas together are about
36k tokens of JSON Schema. Sending them on every request would be pure waste, and the graph
already knows what comes next.

What the model does here is narrow on purpose: it interprets a journal line the resolver
could not, and it writes the verdict from numbers the tools already computed. See
`agent/model.py`.

The one rule with no exception
------------------------------
When the plan comes back infeasible, exactly one constraint is relaxed and **never an upper
intake level**. `NUTRIENT_CEILING` can be named as what blocks the plan; raising it would be
advising someone to exceed a published limit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.model import Correction, Model

MAX_RESOLVE_PASSES = 2
MAX_PLAN_PASSES = 2

# Below this, there is nothing worth planning. A planner asked to close 20 kcal is being
# asked a pointless question, and the honest answer is not to ask it — expressed as a named
# threshold rather than by arranging for the data to land on exactly zero.
PLANNABLE_KCAL_MIN = 50

# Which tool each node calls. Bound per node rather than all at once — see the module note.
NODE_TOOLS = {
    "resolve": "resolve_food_entries",
    "reinterpret": "resolve_food_entries",
    "energy": "evaluate_daily_energy_model",
    "supplements": "check_supplement_stack",
    "plan": "plan_gap_closing_intake",
    "replan": "plan_gap_closing_intake",
}


def _append(left: list, right: list) -> list:
    """Reducer for fields the graph accumulates across passes."""
    return [*(left or []), *(right or [])]


class RunState(TypedDict, total=False):
    """Everything the flow carries. Tool outputs are kept whole, never summarised.

    A node that needed a summary of a previous tool's output would be a node that could not
    be re-run in isolation, and the traceability the whole project rests on comes from every
    number still having its original shape available.
    """

    date: str
    inputs: dict
    entries: list[dict]

    resolved: dict
    resolve_passes: int
    corrections: Annotated[list[dict], _append]

    energy: dict
    supplements: dict
    plan: dict
    plan_passes: int
    relaxations: Annotated[list[dict], _append]

    verdict: str
    trace: Annotated[list[str], _append]


@dataclass
class ToolCaller:
    """Calls one tool on the custom server and returns its structured content.

    A tool error is raised rather than returned: the three result classes are the server's
    contract, and a failure has to stay a failure all the way out rather than becoming an
    empty dict that later reads as "nothing found".
    """

    session: Any

    async def __call__(self, name: str, arguments: dict) -> dict:
        result = await self.session.call_tool(name, arguments)
        text = "".join(getattr(block, "text", "") for block in (result.content or []))
        if getattr(result, "is_error", False):
            raise RuntimeError(f"{name} failed: {text[:300]}")
        structured = getattr(result, "structured_content", None) or getattr(
            result, "structuredContent", None
        )
        if structured is not None:
            return structured
        return json.loads(text)


PROFILE_FIELDS = {"sex": str, "age_years": int, "height_cm": float, "weight_kg": float, "goal": str}


def _profile_args(inputs: dict) -> dict:
    """Pass through whatever the profile note carried, and let the tool judge it.

    Deliberately not validated here. `PROFILE_INCOMPLETE` is the tool's contract — it
    refuses rather than substituting a population mean — and pre-checking in the agent would
    replace a documented refusal with a `KeyError`, which is a worse answer to the same
    question and one nobody can look up.
    """
    profile = inputs.get("profile") or {}
    coerced = {}
    for field_name, kind in PROFILE_FIELDS.items():
        if field_name not in profile:
            continue
        try:
            coerced[field_name] = kind(profile[field_name])
        except (TypeError, ValueError):
            coerced[field_name] = profile[field_name]  # let the schema reject it verbatim
    return coerced


# The nine policy constants the energy tool accepts, with the type each one is declared
# as. Named here rather than forwarded wholesale: the profile note is a hand-written table,
# so an unknown key in it is a typo, and a strict schema would turn that typo into a failed
# run instead of a defaulted field.
POLICY_FIELDS = {
    "expenditure_model": str,
    "target_deficit_kcal": int,
    "low_recovery_deficit_kcal": int,
    "recovery_threshold_pct": int,
    "protein_floor_g_per_kg": float,
    "underlog_ratio": float,
    "trend_window_days": int,
    "energy_density_kcal_per_kg": float,
    "strict_cycles": bool,
}


def _policy_args(inputs: dict) -> dict:
    """Forward the policy the user declared in their note, field by field.

    Every one of these is optional with a documented default, so omitting the argument
    would still produce a plausible-looking run — and that is exactly the trap. The
    defaults were chosen to match this profile note, so a run that ignores the note agrees
    with it by coincidence, and «change one line in profile.md» changes nothing. Passing
    them is what makes the note load-bearing.
    """
    policy = inputs.get("policy") or {}
    coerced = {}
    for field_name, kind in POLICY_FIELDS.items():
        if field_name not in policy:
            continue
        value = policy[field_name]
        try:
            coerced[field_name] = value if kind is bool else kind(value)
        except (TypeError, ValueError):
            coerced[field_name] = value  # let the schema reject it verbatim
    return coerced


def _macro_totals(resolved: dict) -> dict:
    """Day totals from resolved entries only.

    Unresolved entries contribute nothing, which is the honest arithmetic: an entry whose
    portion is unknown has no known calories, and inventing some would make the remainder
    look more certain than it is.
    """
    keys = ("kcal", "protein_g", "fat_g", "carb_g", "fiber_g")
    return {
        key: round(sum(entry["macros"][key] for entry in resolved["entries"]), 1) for key in keys
    }


def _food_micronutrients(resolved: dict) -> dict:
    """Sum the resolved entries' micros per (nutrient, basis), preserving the basis.

    This is the input `check_supplement_stack` needs before it will evaluate a total-scope
    limit. Dropping the basis here is the single change that would collapse the whole
    `ul_scope` design into false violations.
    """
    totals: dict[str, dict] = {}
    for entry in resolved["entries"]:
        for nutrient, amount in (entry.get("micros") or {}).items():
            existing = totals.get(nutrient)
            if existing is None:
                totals[nutrient] = {
                    "amount": amount["amount"],
                    "unit": amount["unit"],
                    "basis": amount["basis"],
                    "pool": "food",
                }
            elif existing["basis"] == amount["basis"] and existing["unit"] == amount["unit"]:
                existing["amount"] += amount["amount"]
    return {name: value for name, value in totals.items() if value["amount"] > 0}


def _worth_planning(energy: dict) -> bool:
    """Whether a remainder is large enough that closing it is a real question.

    Both floors matter: a day can have calories left while the protein floor is already met,
    and planning then has nothing to solve for.
    """
    remaining = energy.get("remaining") or {}
    return remaining.get("kcal", 0) >= PLANNABLE_KCAL_MIN and remaining.get("protein_g", 0) > 0


def _nutrient_ceilings(supplements: dict) -> list[dict]:
    """Headroom from `within_limits`, carried in the unit and basis the limit was written in.

    Derived rather than typed: the ceiling is `limit − observed` from the supplement check,
    so it traces to a published limit instead of to a literal.

    The unit and basis are read, not assumed. They used to default to `mg` and `as_nutrient`
    because `within_limits[]` published neither, which sent folate's 200 mcg of headroom as
    200 **mg** and selenium's 288 mcg as 288 mg — a thousandfold overstatement on two
    nutrients out of three, in the exact place this project's own central lesson says not to
    guess. The fix was to publish both on the row rather than to guess better here.
    """
    ceilings = []
    for limit in supplements.get("within_limits") or []:
        headroom = limit.get("limit", 0) - limit.get("observed", 0)
        if headroom <= 0:
            continue
        if not limit.get("unit") or not limit.get("basis"):
            continue  # a headroom whose unit is unknown is not a ceiling, it is a number
        ceilings.append(
            {
                "nutrient": limit["nutrient"],
                "basis": limit["basis"],
                "headroom_amount": round(headroom, 3),
                "unit": limit["unit"],
            }
        )
    return ceilings


def build_graph(
    call: ToolCaller,
    model: Model,
    pantry: list[dict],
    confirmations: list[dict] | None = None,
):
    """Compile the flow. `call` and `model` are injected so tests can drive both.

    `confirmations` seeds the first resolve pass with aliases the *user* has decided, which
    is the half of the resolution loop the model is not allowed to do: when nine almond
    variants score within 0.02 of each other, the right answer is to ask, and the answer to
    the asking has to come from somewhere. Without an entry point for it the ledger could
    only ever be written by the model overruling its own ambiguity.
    """

    seeded = list(confirmations or [])

    async def resolve(state: RunState) -> RunState:
        arguments = {"entries": state["entries"], "sources": ["office_catalog", "usda_local"]}
        if seeded:
            # `persist` needs a date, and a confirmed alias is worth keeping: that is the
            # whole point of confirming it. The date is the day being run, so nothing here
            # knows a demo date.
            arguments["confirmations"] = seeded
            arguments["persist"] = True
            arguments["ledger_date"] = state["date"]
        resolved = await call(NODE_TOOLS["resolve"], arguments)
        return {
            "resolved": resolved,
            "resolve_passes": state.get("resolve_passes", 0) + 1,
            "trace": [
                f"resolve pass {state.get('resolve_passes', 0) + 1}: "
                f"{len(resolved['entries'])} resolved, {len(resolved['unresolved'])} unresolved"
                + (f", {len(seeded)} confirmed alias(es) applied" if seeded else "")
            ],
        }

    async def reinterpret(state: RunState) -> RunState:
        """Ask the model for one correction per unresolved entry, then re-resolve.

        The corrections are re-resolved by the tool rather than applied by the agent: the
        agent never edits the journal, and a correction that the tool refuses stays refused.
        """
        entries = [dict(entry) for entry in state["entries"]]
        confirmations: list[dict] = []
        corrections: list[dict] = []

        for unresolved in state["resolved"]["unresolved"]:
            index = unresolved["index"]
            proposal: Correction = model.interpret(
                unresolved["raw_text"], unresolved["reason"], unresolved.get("candidates") or []
            )
            if not proposal.actionable:
                continue
            described = []
            if proposal.resolved_id:
                confirmations.append(
                    {"raw_text": unresolved["raw_text"], "resolved_id": proposal.resolved_id}
                )
                described.append(proposal.resolved_id)
            if proposal.fraction is not None:
                entries[index]["fraction"] = proposal.fraction
                described.append(f"fraction {proposal.fraction:g}")
            if proposal.grams is not None:
                entries[index]["raw_text"] = f"{unresolved['raw_text']} {proposal.grams:g} г"
                described.append(f"{proposal.grams:g} г")
            if proposal.exclude_component_roles:
                entries[index]["exclude_component_roles"] = list(proposal.exclude_component_roles)
                described.append(f"без {', '.join(proposal.exclude_component_roles)}")
            corrections.append({"raw_text": unresolved["raw_text"], "as": ", ".join(described)})

        arguments = {"entries": entries, "sources": ["office_catalog", "usda_local"]}
        if confirmations:
            arguments["confirmations"] = confirmations
        resolved = await call(NODE_TOOLS["reinterpret"], arguments)
        return {
            "entries": entries,
            "resolved": resolved,
            "resolve_passes": state.get("resolve_passes", 0) + 1,
            "corrections": corrections,
            "trace": [
                f"reinterpret: {len(corrections)} correction(s), "
                f"{len(resolved['unresolved'])} still unresolved"
            ],
        }

    async def energy(state: RunState) -> RunState:
        result = await call(
            NODE_TOOLS["energy"],
            {
                "date": state["date"],
                "profile": _profile_args(state["inputs"]),
                "intake": _macro_totals(state["resolved"]),
                "policy": _policy_args(state["inputs"]),
                # Whoop publishes no weight column, so the observed trend has exactly one
                # source: the dated table in the profile note, read through Obsidian.
                "weight_series": state["inputs"].get("weight_series") or [],
            },
        )
        return {
            "energy": result,
            "trace": [
                f"energy: tdee {result['expenditure']['tdee_kcal']:.0f}, "
                f"deficit {result['target']['deficit_kcal_applied']} "
                f"({result['target']['reason']}), remaining {result['remaining']['kcal']:.0f}"
                + (
                    ""
                    if not result.get("reconciliation")
                    else f", trend {result['reconciliation']['observed_trend_kg_per_week']:+.2f} "
                    f"vs {result['reconciliation']['predicted_trend_kg_per_week']:+.2f} кг/тиж "
                    f"→ residual {result['reconciliation']['residual_kcal_per_day']:+.0f} ккал/добу "
                    f"({result['reconciliation']['confidence']})"
                )
            ],
        }

    async def supplements(state: RunState) -> RunState:
        inputs = state["inputs"]
        stack = inputs.get("supplement_stack") or []
        if not stack:
            return {"supplements": {}, "trace": ["supplements: nothing taken today"]}
        micros = _food_micronutrients(state["resolved"])
        result = await call(
            NODE_TOOLS["supplements"],
            {
                "intake": stack,
                "profile": {
                    "age_years": int(inputs["profile"]["age_years"]),
                    "sex": inputs["profile"]["sex"],
                },
                **({"food_micronutrients": micros} if micros else {}),
                "window_days": 1,
            },
        )
        return {
            "supplements": result,
            "trace": [
                f"supplements: {len(result['violations'])} violation(s), "
                f"{len(result['scope_blocked'])} scope-blocked, "
                f"food contribution for {len(micros)} nutrient(s)"
            ],
        }

    async def plan(state: RunState) -> RunState:
        remaining = state["energy"]["remaining"]
        gap = {
            # Floors clamp at zero. A negative remainder is meaningful in the energy model's
            # own output — "4 g over the fibre target" — but as a floor it is nonsense.
            "kcal_max": max(int(remaining["kcal"]), 0),
            "protein_g_min": max(round(remaining["protein_g"], 1), 0.0),
            "fiber_g_min": max(round(remaining["fiber_g"], 1), 0.0),
        }
        ceilings = _nutrient_ceilings(state.get("supplements") or {})
        if ceilings:
            gap["nutrient_ceilings"] = ceilings
        result = await call(NODE_TOOLS["plan"], {"gap": gap, "candidates": pantry})
        return {
            "plan": result,
            "plan_passes": state.get("plan_passes", 0) + 1,
            "trace": [
                f"plan pass {state.get('plan_passes', 0) + 1}: feasible={result['feasible']}"
                + (
                    ""
                    if result["feasible"]
                    else f", binding {result['infeasibility']['binding_constraint']}"
                )
            ],
        }

    async def replan(state: RunState) -> RunState:
        """Relax exactly one constraint and try again. Never an upper intake level."""
        infeasibility = state["plan"]["infeasibility"]
        remaining = state["energy"]["remaining"]
        gap = {
            "kcal_max": max(int(remaining["kcal"]), 0),
            "protein_g_min": max(round(remaining["protein_g"], 1), 0.0),
            "fiber_g_min": max(round(remaining["fiber_g"], 1), 0.0),
        }

        chosen: dict | None = None
        for suggestion in infeasibility.get("relaxation_suggestions") or []:
            constraint = suggestion["constraint"]
            if "nutrient_ceiling" in constraint or constraint.startswith("gap.nutrient"):
                continue  # the UL is never the constraint that yields
            if constraint == "gap.fiber_g_min":
                gap["fiber_g_min"] = 0.0
            elif constraint == "gap.kcal_max":
                gap["kcal_max"] = int(round(infeasibility["slack_needed"]["kcal"] + gap["kcal_max"]))
            else:
                continue
            chosen = suggestion
            break

        if chosen is None:
            return {
                "plan_passes": state.get("plan_passes", 0) + 1,
                "trace": ["replan: no relaxation is permitted, keeping the infeasible result"],
            }

        result = await call(NODE_TOOLS["replan"], {"gap": gap, "candidates": pantry})
        return {
            "plan": result,
            "plan_passes": state.get("plan_passes", 0) + 1,
            "relaxations": [chosen],
            "trace": [
                f"replan: relaxed {chosen['constraint']} ({chosen['minimal_change']}), "
                f"feasible={result['feasible']}"
            ],
        }

    async def verdict(state: RunState) -> RunState:
        facts = {
            "date": state["date"],
            "resolved": state.get("resolved"),
            "corrections": state.get("corrections"),
            "energy": state.get("energy"),
            "supplements": state.get("supplements"),
            "plan": state.get("plan"),
            "relaxations": state.get("relaxations"),
        }
        return {
            "verdict": model.render_verdict(facts),
            "trace": [f"verdict rendered by {model.name}"],
        }

    # ─── conditional edges: each one reads a tool's output, not a model's opinion ──

    def after_resolve(state: RunState) -> Literal["reinterpret", "energy"]:
        if not state["resolved"]["unresolved"]:
            return "energy"
        if state.get("resolve_passes", 0) >= MAX_RESOLVE_PASSES:
            # Hard cap. The remaining entries stay unresolved and are reported as such —
            # which is a result, and a better one than looping until something matches.
            return "energy"
        return "reinterpret"

    def after_energy(state: RunState) -> Literal["supplements", "verdict"]:
        """The clean day short-circuits here, and that is the proof the flow is not fixed.

        With nothing left of the budget there is nothing to plan, and running the planner
        anyway would be a step taken because the sequence said so rather than because the
        data called for it.
        """
        stack = state["inputs"].get("supplement_stack") or []
        if not stack and not _worth_planning(state["energy"]):
            return "verdict"
        return "supplements"

    def after_supplements(state: RunState) -> Literal["plan", "verdict"]:
        if not _worth_planning(state["energy"]):
            return "verdict"
        return "plan"

    def after_plan(state: RunState) -> Literal["replan", "verdict"]:
        if state["plan"]["feasible"]:
            return "verdict"
        if state.get("plan_passes", 0) >= MAX_PLAN_PASSES:
            return "verdict"
        return "replan"

    graph = StateGraph(RunState)
    graph.add_node("resolve", resolve)
    graph.add_node("reinterpret", reinterpret)
    graph.add_node("energy", energy)
    graph.add_node("supplements", supplements)
    graph.add_node("plan", plan)
    graph.add_node("replan", replan)
    graph.add_node("verdict", verdict)

    graph.add_edge(START, "resolve")
    graph.add_conditional_edges("resolve", after_resolve, ["reinterpret", "energy"])
    graph.add_conditional_edges("reinterpret", after_resolve, ["reinterpret", "energy"])
    graph.add_conditional_edges("energy", after_energy, ["supplements", "verdict"])
    graph.add_conditional_edges("supplements", after_supplements, ["plan", "verdict"])
    graph.add_conditional_edges("plan", after_plan, ["replan", "verdict"])
    graph.add_conditional_edges("replan", after_plan, ["replan", "verdict"])
    graph.add_edge("verdict", END)

    return graph.compile()
