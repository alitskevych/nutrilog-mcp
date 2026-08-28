"""The model, behind an interface, with a deterministic stand-in.

What the model is actually for
------------------------------
Two jobs, and deliberately only two:

1. **Interpret a journal line the resolver could not.** «авокадо 1» named the food but not
   what "1" weighs; the model proposes a correction — a fraction, a unit override, an
   exclusion — which is then re-resolved by the tool. The tool decides what the correction
   *means*; the model only guesses what the human meant.
2. **Write the verdict prose** from tool output that is already computed.

Everything else — which tool runs next, whether the deficit is cut, whether the plan is
retried — is a conditional edge in the graph, evaluated on tool output. That is not a
stylistic preference. An LLM loop is deterministic only on paper: at a defence the model may
resolve everything, decline to ask, accept an infeasible result and summarise. A branch that
did not fire is a claim you did not show, so the branches are properties of the data.

Why a stub, and why it is not a fake
------------------------------------
The graph's shape, its branch conditions and its iteration limits are the interesting part,
and none of them need a model to be exercised. `StubModel` implements the same two jobs
deterministically, so the whole graph is testable with no key, no network and no cost — and
the real call stays the one thing that needs a live provider.

The stub is not a stand-in for tool results. It never invents a number: the verdict it
renders is assembled from fields the tools returned, exactly as the real prompt instructs.
Its corrections come from a small explicit table, so a test can assert which branch a given
journal line takes.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

SYSTEM_INTERPRET = """\
You correct one food-journal line that a resolver could not resolve. You are given the line,
the reason it failed, and the candidates the resolver found.

Reply with a single JSON object and nothing else, using only these keys:
  resolved_id  - a candidate id to confirm, when one is clearly right
  fraction     - a number in (0, 1] when the line says part of a serving was eaten
  grams        - an explicit weight in grams when the line implies one
  exclude_component_roles - a list from [protein carb fat veg sauce dairy]
  give_up      - true when the line cannot be corrected from what is here

Do not invent nutrition values. Do not choose a candidate that merely resembles the text.
Preferring give_up over a plausible guess is correct: an unresolved entry is reported with
its reason, while a wrong match silently changes every total for the day.\
"""

SYSTEM_VERDICT = """\
You write the verdict block that goes back into the user's own note, below their own writing.

Use only the numbers in the tool output you are given. Never compute, round or restate a
figure that is not there. If something is absent, say it is absent and why - the tools report
emptiness with a reason attached, and that reason is the useful part.

Write in Ukrainian, as a flat list of short lines. No heading, no preamble, no advice about
what to eat. Upper intake levels are population reference values, so a breach is reported
with the exclusion clause the source attaches to it, and nothing is ever described as safe.\
"""


@dataclass(frozen=True)
class Correction:
    """What the model proposes for one unresolved entry."""

    resolved_id: str | None = None
    fraction: float | None = None
    grams: float | None = None
    exclude_component_roles: tuple[str, ...] = ()
    give_up: bool = False

    @property
    def actionable(self) -> bool:
        return not self.give_up and any(
            (self.resolved_id, self.fraction, self.grams, self.exclude_component_roles)
        )


class Model(Protocol):
    """The two things the graph asks a model to do."""

    name: str

    def interpret(self, raw_text: str, reason: str, candidates: list[dict]) -> Correction: ...

    def render_verdict(self, facts: dict) -> str: ...


# ─── the deterministic stand-in ──────────────────────────────────────────────

FRACTION_WORDS = {
    "половину": 0.5, "пів": 0.5, "половина": 0.5,
    "третину": 1 / 3, "чверть": 0.25,
}
GRAMS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:г|g|грам)")
COUNT = re.compile(r"\b(\d+)\b")

# Typical edible weight of one piece, for foods a journal counts rather than weighs.
#
# A real model derives these from general knowledge — "one avocado is about 200 g" is not
# nutrition data, it is a guess about what the human meant, and the tool still computes the
# macros from USDA afterwards. The stub tabulates them so a test can assert which branch a
# line takes. `IMPLAUSIBLE_PORTION` is the guardrail if a guess is wrong.
PIECE_GRAMS = {
    "авокадо": 200.0, "банан": 120.0, "яблуко": 180.0, "яйце": 50.0,
    "апельсин": 150.0, "картопля": 150.0, "помідор": 120.0, "огірок": 100.0,
}


@dataclass
class StubModel:
    """Deterministic stand-in with the same contract as the real model.

    Its rules are the ones a competent model would apply to these lines, written out so a
    test can assert which branch a line takes. It is used for every test in the suite; the
    real model is used for `make agent`.
    """

    name: str = "stub"
    calls: list[tuple[str, str]] = field(default_factory=list)

    def interpret(self, raw_text: str, reason: str, candidates: list[dict]) -> Correction:
        """Correct one entry, keyed on *why* it failed.

        The reason matters more than the text. `PORTION_UNKNOWN` means the food is already
        identified and the weight is not, so confirming a candidate changes nothing — the
        correction has to be a portion. An ambiguous match is the opposite: the weight is
        fine and the food is in question.
        """
        self.calls.append(("interpret", raw_text))
        text = raw_text.lower()

        portion: Correction | None = None
        for word, value in FRACTION_WORDS.items():
            if word in text:
                portion = Correction(fraction=round(value, 4))
                break
        if portion is None:
            weight = GRAMS.search(text)
            if weight:
                portion = Correction(grams=float(weight.group(1).replace(",", ".")))

        if reason == "PORTION_UNKNOWN":
            if portion is not None:
                return portion
            # A counted piece of a food whose typical weight is known: «авокадо 1» means one
            # avocado, not one gram. Proposing the weight is a guess about intent, and the
            # tool still computes the macros from its own data — with IMPLAUSIBLE_PORTION
            # waiting if the guess is bad.
            count = COUNT.search(text)
            if count:
                for name, grams in PIECE_GRAMS.items():
                    if name in text:
                        return Correction(grams=int(count.group(1)) * grams)
            # Nothing recoverable, and no confirmation would help: the entry stays
            # unresolved with its reason, which is the honest outcome.
            return Correction(give_up=True)

        if portion is not None:
            return portion

        # A single candidate, or a clear leader, is a confirmation. Guessing between
        # near-equals is exactly what produces a silently wrong total for the day.
        if len(candidates) == 1:
            return Correction(resolved_id=candidates[0]["id"])
        if len(candidates) >= 2:
            best, second = candidates[0], candidates[1]
            if best.get("score", 0) - second.get("score", 0) > 0.1:
                return Correction(resolved_id=best["id"])

        return Correction(give_up=True)

    def render_verdict(self, facts: dict) -> str:
        """Assemble the verdict from tool output. Nothing here originates a number."""
        self.calls.append(("render_verdict", facts.get("date", "")))
        lines: list[str] = []

        energy = facts.get("energy") or {}
        target, remaining = energy.get("target") or {}, energy.get("remaining") or {}
        if remaining:
            lines.append(
                f"- Залишок {remaining['kcal']:.0f} ккал при дефіциті "
                f"{target.get('deficit_kcal_applied')} ккал "
                f"({target.get('reason')}, recovery {target.get('recovery_pct')}%)"
            )
        for flag in energy.get("flags") or []:
            lines.append(f"- {flag['code']}: {flag['detail']}")
        flag_codes = {flag["code"] for flag in energy.get("flags") or []}
        calibration = energy.get("reconciliation")
        if calibration:
            # The one number in the whole run that the formula cannot produce: the scale
            # disagreeing with the arithmetic. Reported with its own sign convention spelled
            # out, because «+103» alone reads as a surplus rather than as a model error.
            residual = calibration["residual_kcal_per_day"]
            lines.append(
                f"- Калібрування трендом ваги: спостережено "
                f"{calibration['observed_trend_kg_per_week']:+.2f} кг/тиж проти "
                f"{calibration['predicted_trend_kg_per_week']:+.2f} обіцяних планом за "
                f"{calibration['days_used']} дн. — розходження {residual:+.0f} ккал/добу "
                f"(довіра {calibration['confidence']}), тобто "
                + (
                    "витрати завищені, лог занижений або план не виконувався"
                    if residual > 0
                    else "тренд іде швидше за план: витрати занижені або лог завищений"
                    if residual < 0
                    else "тренд і план сходяться"
                )
            )
        elif energy and "TREND_WINDOW_TOO_SHORT" not in flag_codes:
            lines.append("- Калібрування за трендом ваги не робилось")

        resolved = facts.get("resolved") or {}
        for entry in resolved.get("unresolved") or []:
            lines.append(f"- Не розпізнано «{entry['raw_text']}»: {entry['reason']}")
        for warning in resolved.get("warnings") or []:
            lines.append(f"- {warning['code']}: {warning['detail']}")
        for correction in facts.get("corrections") or []:
            lines.append(f"- Інтерпретовано «{correction['raw_text']}» як {correction['as']}")
        if resolved.get("degraded"):
            codes = ", ".join(error["code"] for error in resolved.get("errors") or [])
            lines.append(
                f"- Часткова деградація ({codes}): відсутні значення не враховані як нуль, "
                f"покриття {resolved.get('coverage')}"
            )

        supplements = facts.get("supplements") or {}
        for violation in supplements.get("violations") or []:
            if violation["code"] != "UL_EXCEEDED":
                continue
            lines.append(
                f"- {violation['code']} {violation['nutrient']}: "
                f"{violation['observed']:.1f} проти {violation['limit']:g} "
                f"{violation['unit']} ({violation['ul_scope']}). "
                f"{violation['exclusion_clause'][:110]}…"
            )
        for blocked in supplements.get("scope_blocked") or []:
            lines.append(f"- Не оцінено {blocked['nutrient']}: {blocked['reason']}")
        if supplements.get("no_reference"):
            lines.append(
                f"- Ліміту не існує: {', '.join(supplements['no_reference'])} — це не порушення"
            )

        for relaxation in facts.get("relaxations") or []:
            lines.append(
                f"- Послаблено констрейнт {relaxation['constraint']}: "
                f"{relaxation['minimal_change']} (верхня межа споживання не послаблюється ніколи)"
            )

        plan = facts.get("plan") or {}
        if plan.get("infeasibility"):
            lines.append(
                f"- План: {plan['infeasibility']['binding_constraint']} — "
                f"{plan['infeasibility']['explanation']}"
            )
        for option in (plan.get("options") or [])[:1]:
            items = ", ".join(f"{item['name']} {item['grams']:g} г" for item in option["items"])
            lines.append(f"- План на {option['totals']['kcal']:.0f} ккал: {items}")

        return "\n".join(lines) + "\n" if lines else "- Нічого не залоговано\n"


# ─── the real one ────────────────────────────────────────────────────────────


def first_json_object(text: str) -> dict | None:
    """The first JSON object in a reply, whatever the model wrapped it around it.

    Why this is not `strip().removeprefix("```json").removesuffix("```")`
    --------------------------------------------------------------------
    That worked only when the reply was *exactly* a fenced block. A live model routinely
    answers with the block **and** a paragraph explaining it, and then the closing fence is
    no longer the last thing in the string: the suffix strip is a no-op, `json.loads` sees
    trailing prose, and a perfectly good correction is discarded as unparseable. Every
    correction came back as `give_up`, which reads exactly like a cautious model rather than
    like a parser fault.

    The stub never reached this line — it returns a `Correction` directly — so the first
    real model to run was also the first caller to exercise it. Found on
    `anthropic/claude-sonnet-4.5`, which answers with a fence followed by two sentences of
    explanation, and on `openai/gpt-oss-120b`, which does the same.

    `raw_decode` rather than a brace scan: it stops at the end of the first JSON value and
    ignores whatever follows, and it counts braces inside strings correctly, which a manual
    scan does not.
    """
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    for chunk in ([fenced.group(1)] if fenced else []) + [text]:
        start = chunk.find("{")
        if start == -1:
            continue
        try:
            payload, _ = json.JSONDecoder().raw_decode(chunk[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


@dataclass
class OpenRouterModel:
    """The live model, reached through OpenRouter.

    Only the two calls above go to it, each with a single tool bound where a tool is needed
    at all. Binding all four schemas to every request would ship ~36k tokens of JSON Schema
    per call for no benefit — the graph already knows which tool comes next, which is one of
    the reasons it is a graph.
    """

    model: str
    api_key: str
    base_url: str = "https://openrouter.ai/api/v1"
    temperature: float = 0.0
    name: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            self.name = self.model

    def _chat(self):
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=self.model,
            api_key=self.api_key,
            base_url=self.base_url,
            temperature=self.temperature,
            timeout=60,
            max_retries=2,
        )

    def _invoke(self, system: str, human: str) -> str:
        """One provider round trip, with its failures typed rather than left as transport noise.

        Without this the provider's failures were indistinguishable from everything else that
        can go wrong mid-graph: a refused connection to OpenRouter is the same
        `ConnectError` a stopped MCP server produces, so it was classified as an unreachable
        server and the advice printed was to start one that was already running.
        `INFERENCE_UNAVAILABLE` and its exit code existed and could not be reached.

        Raising the class here rather than pattern-matching a URL later is the difference
        between knowing and guessing: this is the only code in the project that talks to the
        provider, so it is the only place that can say so without inference.
        """
        from agent.failures import AgentAborted, FailureClass, describe, spec_for

        try:
            return str(self._chat().invoke([("system", system), ("human", human)]).content)
        except BaseException as error:  # noqa: BLE001 — re-raised, typed, immediately
            raise AgentAborted(
                spec_for(FailureClass.INFERENCE_UNAVAILABLE),
                f"{self.base_url} ({self.model}): {describe(error)}",
            ) from error

    def interpret(self, raw_text: str, reason: str, candidates: list[dict]) -> Correction:
        prompt = json.dumps(
            {"line": raw_text, "reason": reason, "candidates": candidates}, ensure_ascii=False
        )
        reply = self._invoke(SYSTEM_INTERPRET, prompt)
        payload = first_json_object(str(reply))
        if payload is None:
            # An unparseable correction is not a correction. Giving up leaves the entry in
            # `unresolved` with its reason, which is a better output than a guess.
            return Correction(give_up=True)
        return Correction(
            resolved_id=payload.get("resolved_id"),
            fraction=payload.get("fraction"),
            grams=payload.get("grams"),
            exclude_component_roles=tuple(payload.get("exclude_component_roles") or ()),
            give_up=bool(payload.get("give_up")),
        )

    def render_verdict(self, facts: dict) -> str:
        import json

        reply = self._invoke(SYSTEM_VERDICT, json.dumps(facts, ensure_ascii=False, default=str))
        return str(reply).strip() + "\n"


def from_env(env: dict[str, str] | None = None) -> Model:
    """The real model when configured, the stub otherwise.

    Falling back rather than failing is deliberate for the stub's own sake: the graph must be
    runnable and testable with no provider at all. `make doctor` is what reports the provider
    as unconfigured, in one place, instead of every entry point growing its own check.
    """
    env = env or dict(os.environ)
    key = env.get("OPENROUTER_API_KEY", "")
    model = env.get("LLM_MODEL", "")
    if key in {"", "replace-me"} or model in {"", "replace-me"}:
        return StubModel()
    return OpenRouterModel(
        model=model,
        api_key=key,
        base_url=env.get("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1",
        temperature=_temperature(env.get("LLM_TEMPERATURE")),
    )


def _temperature(raw: str | None) -> float:
    """Parse the temperature, and say which variable is wrong when it is wrong.

    A bare `ValueError: could not convert string to float: 'zero'` names neither the variable
    nor the file it came from, and it arrives before anything else has run — the worst place
    to have to guess. Not defaulted silently either: a typo in a sampling parameter changes
    every model answer downstream, so it is worth stopping for.
    """
    if raw is None or raw == "":
        return 0.0
    try:
        return float(raw)
    except ValueError:
        raise ValueError(
            f"LLM_TEMPERATURE in .env is {raw!r}, which is not a number. "
            "Leave it unset for 0."
        ) from None
