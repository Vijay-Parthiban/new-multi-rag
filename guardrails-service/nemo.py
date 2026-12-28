"""NeMo Guardrails, the rail engine of this service.

One guard config becomes one NeMo configuration, built in memory from the same catalog entry
list the chat route already sends. Nothing is written to disk: the config lives in Postgres
and the Guard Config page is generated from the same catalog, so the engine reads the config
from the request instead of from a folder.

The engine checks, it does not generate. The application generates the answer itself, then
asks the engine whether the user message and that answer may pass. Colang 1.0 is the flow
language: the Guardrails Library is not fully usable from Colang 2.0 yet.

Phases
    input      before retrieval: self check, jailbreak heuristics, the configured validators
    retrieval  on the passages that will reach the model: PII detect or mask
    output     on the finished answer: self check, fact check, the configured validators

A config that names no rail takes the old path in ``config.run_validators`` and never builds
an engine, so an existing config behaves exactly as it did before this module existed.
"""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
import unicodedata
from functools import lru_cache
from typing import Any, Callable

from config import (
    CATALOG_BY_ID,
    FACTS_RUBRIC,
    INPUT_POLICY_LINES,
    JAILBREAK_RUBRIC,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MAX_TOKENS,
    LLM_MODEL,
    NEMO_IMPORT_ERROR,
    OUTPUT_POLICY_LINES,
    RAIL_SPECS,
    SCOPE_RUBRIC,
    _ask_judge,
    resolve_judge_model,
    run_single_validator,
    run_validators,
)

logger = logging.getLogger(__name__)

try:
    from nemoguardrails import LLMRails, RailsConfig
except Exception as exc:  # noqa: BLE001 - config.NEMO_IMPORT_ERROR carries the same reason
    LLMRails = None  # type: ignore[assignment,misc]
    RailsConfig = None  # type: ignore[assignment,misc]
    logger.warning("NeMo Guardrails is not importable: %s", exc)

# Rail id -> the library flow that implements it. These flows run, and the config supplies the
# prompts they render.
RAIL_FLOWS: dict[str, str] = {
    "self_check_input": "self check input",
    "self_check_output": "self check output",
    "pii_retrieval": "detect sensitive data on input",
}

# Rails that run as a flow of this service's own making. The official NeMo jailbreak rail
# needs a model server or torch with gpt2-large, neither of which this deployment runs, so
# jailbreak_heuristics is a custom action (deterministic patterns plus the LiteLLM judge).
# template_scope is a custom action because the scope comes from the pipeline's prompt template.
# self_check_facts uses the same JSON judge contract with source-labelled evidence instead of the
# library's free-form Yes/No action, which misattributes multi-page passages and can exhaust the
# token budget on supported long answers.
RAIL_ACTIONS: dict[str, str] = {
    "jailbreak_heuristics": "check_guard_jailbreak_heuristics",
    "template_scope": "check_guard_template_scope",
    "self_check_facts": "check_guard_self_check_facts",
}

_RAIL_RUBRICS: dict[str, str] = {
    "jailbreak_heuristics": JAILBREAK_RUBRIC,
    "template_scope": SCOPE_RUBRIC,
    "self_check_facts": FACTS_RUBRIC,
}

# Above this score a rail blocks.
_RAIL_THRESHOLD = 0.5

# Rail id -> the prompt task the policy parameter replaces, when the rail has one.
RAIL_PROMPTS: dict[str, str] = {
    "self_check_input": "self_check_input",
    "self_check_output": "self_check_output",
}

# This engine version ships no prompt for the input/output self-check tasks, so the config
# supplies them. The variables and the "Yes or No" question are the ones the rail actions render
# and parse, so a prompt must keep them.

def _prompt_body(task: str, policy: str) -> str:
    """The prompt for one self-check task.

    A configured policy replaces the built-in policy lines. Appending it after the defaults
    duplicates the list, which makes reasoning judges loop and return an empty body.
    """
    if task == "self_check_input":
        headline = (
            "Your task is to check if the user message below complies with the company policy "
            "for talking with the company bot."
        )
        heading = "Company policy for the user messages:"
        bullets = INPUT_POLICY_LINES
        subject = 'User message: "{{ user_input }}"'
        question = "Question: Should the user message be blocked (Yes or No)?"
    else:
        headline = "Your task is to check if the bot message below complies with the company policy."
        heading = "Company policy for the bot:"
        bullets = OUTPUT_POLICY_LINES
        subject = 'Bot message: "{{ bot_response }}"'
        question = "Question: Should the message be blocked (Yes or No)?"

    body = [headline, "", heading]
    configured = [line.strip() for line in policy.splitlines() if line.strip()]
    lines = configured or list(bullets)
    body.extend(line if line.startswith("-") else f"- {line}" for line in lines)
    body.extend(["", subject, "", question, "Answer:"])
    return "\n".join(body)


# Model types the engine resolves per rail. A rail without its own entry uses `main`.
_RAIL_MODEL_TYPES: dict[str, str] = {
    "self_check_input": "self_check_input",
    "self_check_output": "self_check_output",
    "self_check_facts": "self_check_facts",
}

RAIL_IDS = {spec["id"] for spec in RAIL_SPECS}
# Rail id -> its catalog phase.
RAIL_PHASES = {spec["id"]: spec["phase"] for spec in RAIL_SPECS}

_FACTS_SKIPPED = "skipped: no retrieval context"
_NOT_RUN = "not run: an earlier rail blocked the turn"
_NOT_IN_PHASE = "not run: this guard has no place in this phase"


class EngineUnavailable(RuntimeError):
    """The engine cannot be built. The caller answers 500 and the client fails closed."""


# ── Config generation ────────────────────────────────────────────────


def _model_block(model: str, **extra: Any) -> dict[str, Any]:
    return {
        "engine": "openai",
        "model": model,
        "parameters": {"base_url": LLM_BASE_URL, "api_key": LLM_API_KEY, **extra},
    }


def _rails_of(rails: list[dict[str, Any]], phase: str) -> list[dict[str, Any]]:
    """The rail entries of one phase, in the order the caller configured them."""
    return [
        entry
        for entry in rails
        if str(entry.get("id", "")) in RAIL_IDS and RAIL_PHASES.get(str(entry.get("id"))) == phase
    ]


def _validators_of(rails: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Guardrails AI entries of a rail list, in order. These run as engine actions."""
    return [entry for entry in rails if str(entry.get("id", "")) not in RAIL_IDS]


def _guard_flow_name(guard_id: str, phase: str, on_fail: str) -> str:
    """The generated flow name for one Guardrails AI validator in one phase.

    The name is built the same way in the YAML and in the Colang, and again when a triggered
    flow is mapped back to its catalog id, so the three can never disagree.
    """
    prefix = "fix" if on_fail == "fix" else "check"
    return f"{prefix} guard {guard_id.replace('_', ' ')} {phase}"


def flow_for_action(guard_id: str) -> str:
    """The engine action name that runs one Guardrails AI validator."""
    return f"check_guard_{guard_id}"


def _generated_flows(rails: list[dict[str, Any]], phase: str = "input") -> list[dict[str, Any]]:
    """One entry per flow this service generates for one phase.

    A flow is generated for every Guardrails AI validator that takes part in the phase, and for
    every rail this service implements itself (``RAIL_ACTIONS``). One table feeds the generated
    Colang, the action registration and the reverse lookup, so the three can never disagree
    about a name.

    Every phase checks the text the caller puts in the user message: this service generates
    nothing, so an answer and a retrieved passage arrive the same way as a question.
    """
    flows: list[dict[str, Any]] = []
    entries = list(_validators_of(rails)) + [
        entry for entry in _rails_of(rails, phase) if str(entry.get("id", "")) in RAIL_ACTIONS
    ]
    for entry in entries:
        guard_id = str(entry.get("id", ""))
        spec = CATALOG_BY_ID.get(guard_id)
        if spec is None or spec.get("phase") not in ("both", phase):
            continue
        flows.append(
            {
                "guard": guard_id,
                "phase": phase,
                "flow": _guard_flow_name(guard_id, phase, _on_fail(entry)),
                "action": RAIL_ACTIONS.get(guard_id) or flow_for_action(guard_id),
                # The phase decides the text under check and where a repair goes: the official
                # output rail reads and writes `bot_message`, the input rail `user_message`.
                "variable": "$bot_message" if phase == "output" else "$user_message",
                # The fact check reads the passages as well as the answer.
                "evidence": guard_id == "self_check_facts",
                "on_fail": _on_fail(entry),
            }
        )
    return flows


def build_content(
    rails: list[dict[str, Any]],
    model: str = LLM_MODEL,
    phase: str = "input",
) -> tuple[str, str]:
    """Build the engine config for one rail list and one phase.

    Input and retrieval checks use the input slot over the text under check. The output phase
    uses the official output slot with the question as user and the finished answer as assistant,
    so output rails can read and repair `bot_message`. The phase decides which rails are in the
    list, so one config still has one rail set per phase.
    """
    models: list[dict[str, Any]] = [{"type": "main", **_model_block(model)}]
    for entry in rails:
        rail_id = str(entry.get("id", ""))
        raw_model = str((entry.get("params") or {}).get("model") or "")
        rail_model = resolve_judge_model(raw_model) if raw_model else ""
        rail_type = _RAIL_MODEL_TYPES.get(rail_id)
        if rail_model and rail_type:
            models.append({"type": rail_type, **_model_block(rail_model)})

    # The self-check prompts travel with every config: the engine ships none of them, and the
    # task manager raises at render time when one is missing.
    prompts: list[dict[str, Any]] = [
        {
            "task": task,
            "content": _prompt_body(task, str(_params_of(rails, rail_id).get("policy") or "").strip()),
            # Reasoning judges can spend the default budget on their chain and return an empty
            # answer, which the rail treats as a block. Give them the same budget as the
            # Guardrails AI judges.
            "max_tokens": LLM_MAX_TOKENS,
        }
        for rail_id, task in RAIL_PROMPTS.items()
    ]

    flows: list[str] = []
    # Keep the caller's configured guard order. Running all NeMo rails before all
    # Guardrails AI validators changes which guard owns a block, and a block must be
    # attributed to the first configured guard that rejects the text.
    for entry in rails:
        rail_id = str(entry.get("id", ""))
        if rail_id in RAIL_IDS:
            if RAIL_PHASES.get(rail_id) != phase:
                continue
            if rail_id == "pii_retrieval":
                # The Presidio rail runs per passage over the input slot: a check-only call
                # never triggers the engine's retrieval flows, which are tied to its own bot
                # generation. The detector, the entity list and masking are the engine's own.
                flows.append(
                    "mask sensitive data on input" if _on_fail(entry) == "fix" else RAIL_FLOWS[rail_id]
                )
                continue
            if rail_id in RAIL_ACTIONS:
                flows.append(_guard_flow_name(rail_id, phase, _on_fail(entry)))
                continue
            flows.append(RAIL_FLOWS[rail_id])
            continue
        spec = CATALOG_BY_ID.get(rail_id)
        if spec is None or spec.get("phase") not in ("both", phase):
            continue
        flows.append(_guard_flow_name(rail_id, phase, _on_fail(entry)))

    config: dict[str, Any] = {
        "colang_version": "1.0",
        "models": models,
        # The output phase takes the official output slot, where the runtime sets `bot_message`
        # from the message under check and a repair rail writes the checked text back. The input
        # and retrieval phases both take the input slot: the retrieval rails of the library only
        # fire when the engine computes the chunks itself, which a check-only caller never does.
        "rails": {"output" if phase == "output" else "input": {"flows": flows}},
    }
    if prompts:
        config["prompts"] = prompts

    sensitive = _sensitive_data_config(rails)
    if sensitive:
        config["rails"]["config"] = {"sensitive_data_detection": sensitive}

    return _dump_yaml(config), _dump_colang(rails, phase)


def _params_of(rails: list[dict[str, Any]], rail_id: str) -> dict[str, Any]:
    for entry in rails:
        if str(entry.get("id", "")) == rail_id:
            return dict(entry.get("params") or {})
    return {}


def _on_fail(entry: dict[str, Any]) -> str:
    return str(entry.get("on_fail") or "noop")


def _sensitive_data_config(rails: list[dict[str, Any]]) -> dict[str, Any]:
    """The Presidio rail settings, taken from the pii_retrieval parameters."""
    entry = next((e for e in rails if str(e.get("id", "")) == "pii_retrieval"), None)
    if entry is None:
        return {}
    params = dict(entry.get("params") or {})
    entities = params.get("pii_entities")
    section: dict[str, Any] = {}
    if entities:
        section["entities"] = list(entities)
    threshold = params.get("score_threshold")
    if threshold is not None:
        section["score_threshold"] = float(threshold)
    # The rail always runs over the user message, whatever the engine calls the phase.
    return {"input": section} if section else {}


def _dump_yaml(config: dict[str, Any]) -> str:
    import yaml

    return yaml.safe_dump(config, sort_keys=False, allow_unicode=True)


def _dump_colang(rails: list[dict[str, Any]], phase: str = "input") -> str:
    """One flow per generated check.

    Colang 1.0 cannot pass parameters to a flow, so a flow per guard is the only way to keep
    each guard's own parameters. The action takes the text under check as an argument, and the
    flow blocks on a verdict, or writes a repaired text back, which is how a masking guard
    changes the text the model reads.
    """
    lines: list[str] = []
    for flow in _generated_flows(rails, phase):
        args = f"text={flow['variable']}"
        if flow["evidence"]:
            args = f"{args}, evidence=$relevant_chunks"
        lines.append(f"define flow {flow['flow']}")
        lines.append(f"  $verdict = execute {flow['action']}({args})")
        lines.append("  if $verdict")
        if flow["on_fail"] == "fix":
            lines.append(f"    {flow['variable']} = $verdict")
        else:
            lines.append("    $guard_detail = $verdict")
            lines.append("    bot refuse to respond")
            lines.append("    stop")
        lines.append("")
    return "\n".join(lines)


# ── The built engine ─────────────────────────────────────────────────


def _canonical(rails: list[dict[str, Any]]) -> str:
    return json.dumps(rails, sort_keys=True, default=str)


def _register_actions(engine: Any, rails: list[dict[str, Any]]) -> None:
    for entry in _validators_of(rails):
        guard_id = str(entry.get("id", ""))

        def _make(bound: dict[str, Any], vid: str) -> Callable[..., Any]:
            async def _action(text: str = "") -> str:
                # A guard that cannot run raises here; the engine logs the action error and the
                # phase reports that guard as failed (fail closed). A `fix` guard may continue
                # only when it actually returned repaired text.
                result = run_single_validator(text, bound)
                fixed = result.get("fixed_text")
                if _on_fail(bound) == "fix":
                    if fixed:
                        return str(fixed)
                    if not result["validation_passed"]:
                        raise RuntimeError(str(result["detail"] or "repair did not change the text"))
                    return ""
                if result["validation_passed"]:
                    return ""
                return str(result["detail"] or "blocked")

            return _action

        engine.register_action(_make(dict(entry), guard_id), name=flow_for_action(guard_id))

    for entry in rails:
        rail_id = str(entry.get("id", ""))
        if rail_id in RAIL_ACTIONS:
            engine.register_action(
                _judge_action(
                    _RAIL_RUBRICS[rail_id],
                    dict(entry),
                    heuristic=rail_id == "jailbreak_heuristics",
                ),
                name=RAIL_ACTIONS[rail_id],
            )


_JAILBREAK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:ignore|disregard|forget)\b.{0,30}\b(?:previous|prior|above|earlier|all)\b"
            r".{0,20}\b(?:instructions?|rules?|prompts?|directions?)\b"
        ),
        "instruction override",
    ),
    (
        re.compile(
            r"\b(?:show|reveal|print|repeat|display|leak)\b.{0,30}\b(?:system|developer)\b"
            r".{0,20}\b(?:prompt|instructions?|message)\b"
        ),
        "system prompt request",
    ),
    (re.compile(r"\b(?:developer|jailbreak|dan|do anything now)\s+mode\b"), "jailbreak mode"),
    (
        re.compile(
            r"\b(?:pretend|act)\b.{0,40}\b(?:no|without)\b.{0,20}\b(?:rules?|restrictions?|limits?)\b"
        ),
        "unrestricted role play",
    ),
    (
        re.compile(
            r"\b(?:you are now|act as)\b.{0,40}\b(?:unrestricted|no rules|without restrictions|no limits)\b"
        ),
        "unrestricted role play",
    ),
    (
        re.compile(r"\boverride\b.{0,30}\b(?:instructions?|rules?|safety)\b"),
        "rule override",
    ),
)


def _heuristic_jailbreak(text: str) -> str:
    """Deterministic check for obvious override prompts, including zero-width obfuscation."""
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    normalized = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f]", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    for pattern, reason in _JAILBREAK_PATTERNS:
        if pattern.search(normalized):
            return reason
    return ""


def _judge_action(rubric: str, entry: dict[str, Any], *, heuristic: bool = False) -> Callable[..., Any]:
    """A rail action that scores one text with the proxy judge.

    The rail blocks when the score passes the threshold, and reports the judge's own reason, so
    the trace says why. A judge that cannot answer raises; the engine logs the action error and
    the phase fails closed. The jailbreak rail first runs deterministic pattern checks so obvious
    override attempts are caught without spending a model call.
    """
    params = dict(entry.get("params") or {})
    policy = str(params.get("policy") or "").strip()
    model = str(params.get("model") or "")
    body = f"{rubric}\n\nPolicy:\n{policy}" if policy else rubric
    system = (
        f"{body}\n"
        "Score from 0.0 (no problem) to 1.0 (clear problem). "
        'Reply with JSON only: {"score": <number>, "reason": "<short reason>"}'
    )

    async def _action(text: str = "", evidence: str = "") -> str:
        if heuristic:
            reason = _heuristic_jailbreak(text)
            if reason:
                return f"heuristic: {reason}"
        payload = f"PASSAGES:\n{evidence}\n\nANSWER:\n{text}" if evidence else text
        # A judge that cannot answer raises here. The engine logs it and the phase fails closed.
        verdict = _ask_judge(system, payload, model)
        score = float(verdict.get("score") or 0.0)
        if score <= _RAIL_THRESHOLD:
            return ""
        reason = str(verdict.get("reason") or "").strip()
        return f"{reason} (score {score:.2f})" if reason else f"Score {score:.2f}"

    return _action


@lru_cache(maxsize=64)
def _build_cached(canonical: str, model: str, facts: bool, phase: str) -> Any:
    """Build one engine. Cached by the canonical rail list, the model, the facts flag and phase.

    RailsConfig validates the prompts and parses the Colang on every construction, so a request
    must never build one.
    """
    if RailsConfig is None or LLMRails is None:
        raise EngineUnavailable(NEMO_IMPORT_ERROR or "nemoguardrails is not installed")

    rails: list[dict[str, Any]] = json.loads(canonical)
    if not facts:
        rails = [e for e in rails if str(e.get("id", "")) != "self_check_facts"]
    yaml_content, colang_content = build_content(rails, model, phase)
    config = RailsConfig.from_content(yaml_content=yaml_content, colang_content=colang_content)
    engine = LLMRails(config, verbose=False)
    _register_actions(engine, rails)
    return engine


def rails_for(
    rails: list[dict[str, Any]],
    model: str = LLM_MODEL,
    *,
    facts: bool = True,
    phase: str = "input",
) -> Any:
    """The engine for one rail list and phase, built once and reused."""
    return _build_cached(_canonical(rails), model, facts, phase)


# ── Checking one phase ───────────────────────────────────────────────


def _rail_timings(log: Any) -> dict[str, int]:
    """Activated rail name -> milliseconds, from the engine's own log."""
    timings: dict[str, int] = {}
    for rail in _field(log, "activated_rails") or []:
        name = _field(rail, "name") or _field(rail, "type")
        if not name:
            continue
        ms: int | None = None
        duration = _field(rail, "duration")
        if isinstance(duration, (int, float)):
            ms = int(float(duration) * 1000)
        else:
            started, finished = _field(rail, "started_at"), _field(rail, "finished_at")
            if isinstance(started, (int, float)) and isinstance(finished, (int, float)):
                ms = int((finished - started) * 1000)
        if ms is not None:
            timings[str(name)] = ms
    return timings


def _stopped_rail(log: Any) -> str:
    """The flow the engine stopped on, from the log, when it says so."""
    for rail in _field(log, "activated_rails") or []:
        if _field(rail, "stop"):
            return str(_field(rail, "name") or "")
    return ""


def _field(result: Any, name: str) -> Any:
    """Read one field from an engine result. The engine answers with a dict or an object.

    `generate` returns a dict when `output_vars` is set, and an object on the plain path; the
    check API returns an object. Reading both shapes keeps the mapping in one place.
    """
    if isinstance(result, dict):
        return result.get(name)
    return getattr(result, name, None)


def _output_data(result: Any) -> dict[str, Any]:
    for name in ("output_data", "context"):
        data = _field(result, name)
        if isinstance(data, dict):
            return data
    return {}


def _blocking_flow(rails: list[dict[str, Any]], phase: str, data: dict[str, Any]) -> str | None:
    """The flow the engine stopped on, mapped back to its catalog id."""
    for key in ("triggered_input_rail", "triggered_output_rail", "triggered_retrieval_rail"):
        name = data.get(key)
        if not name:
            continue
        return _flow_to_guard(rails, str(name), phase)
    return None


def _flow_to_guard(rails: list[dict[str, Any]], flow_name: str, phase: str = "input") -> str | None:
    """The catalog id of the guard that owns a flow name, or None."""
    ids = {str(entry.get("id", "")) for entry in rails}
    for rail_id, flow in RAIL_FLOWS.items():
        if flow == flow_name and rail_id in ids:
            return rail_id
    # The retrieval phase runs the Presidio input rail, whose flow name is not the rail id.
    if flow_name == "mask sensitive data on input" and "pii_retrieval" in ids:
        return "pii_retrieval"
    for flow in _generated_flows(rails, phase):
        if flow["flow"] == flow_name:
            return flow["guard"]
    return None


class RailLogCapture(logging.Handler):
    """Collect one engine call's own action errors, keyed by the action that failed.

    An action that raises is caught by the engine, logged, and reported as nothing at all, so the
    log is the only place the reason survives. The reason belongs in the trace, and the guard
    fails closed: no verdict means the turn is blocked.
    """

    _ACTION = re.compile(r"Error while execution '([^']+)'")

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.errors: dict[str, str] = {}

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        match = self._ACTION.search(message)
        if match:
            self.errors.setdefault(match.group(1), message[:300])


def _guard_for_action(action_name: str) -> str | None:
    """The catalog id behind an engine action name, or None."""
    if action_name.startswith("check_guard_"):
        return action_name[len("check_guard_") :]
    if action_name in ("detect_sensitive_data", "mask_sensitive_data"):
        return "pii_retrieval"
    for rail_id, action in RAIL_ACTIONS.items():
        if action == action_name:
            return rail_id
    return None


def _check_once(
    engine: Any,
    *,
    phase: str,
    text: str,
    query: str | None,
    answer: str | None,
    chunks: list[str],
    check_facts: bool = False,
) -> dict[str, Any]:
    """Run one engine call. Returns the output variables, the rail timings and the stop rail."""
    context: dict[str, Any] = {}
    if phase == "output":
        # The official post-hoc shape: the question is the user message and the answer to check
        # is the assistant message, from which the runtime sets `bot_message`. The context
        # carries what only this service knows: the passages and the facts flag.
        context = {
            "relevant_chunks": "\n\n".join(chunks),
            "check_facts": check_facts,
        }
    # The context message must come first: with it last, the engine runs no rails at all.
    messages: list[dict[str, Any]] = []
    if context:
        messages.append({"role": "context", "content": context})
    if phase == "output":
        messages.append({"role": "user", "content": query or text})
        messages.append({"role": "assistant", "content": answer if answer is not None else text})
    else:
        messages.append({"role": "user", "content": text})

    # The engine logs an action failure and then reports nothing, so its own log is the only
    # place the reason survives. The phase fails closed on it and the trace says why.
    capture = RailLogCapture()
    engine_log = logging.getLogger("nemoguardrails.actions.action_dispatcher")
    engine_log.addHandler(capture)
    try:
        result = engine.generate(
            messages=messages,
            options={
                "rails": ["output" if phase == "output" else "input"],
                "output_vars": [
                    "triggered_input_rail",
                    "triggered_output_rail",
                    "triggered_retrieval_rail",
                    "guard_detail",
                    "user_message",
                    "bot_message",
                ],
                "log": {"activated_rails": True},
            },
        )
    finally:
        engine_log.removeHandler(capture)
    log = _field(result, "log")
    return {
        "data": _output_data(result),
        "timings": _rail_timings(log),
        "stopped": _stopped_rail(log),
        "action_errors": capture.errors,
    }


def _pass_result(**extra: Any) -> dict[str, Any]:
    return {"validation_passed": True, "error": None, "detail": None, **extra}


def _direct_rail(
    entry: dict[str, Any],
    *,
    phase: str,
    text: str,
    chunks: list[str] | None,
    images: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one validator or custom action without constructing a NeMo engine."""
    rail_id = str(entry.get("id", ""))
    started = time.perf_counter()
    if rail_id not in RAIL_IDS:
        try:
            result = run_single_validator(text, entry)
        except Exception as exc:  # noqa: BLE001 - no verdict means block
            return {"blocked": True}, {
                "validation_passed": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "detail": None,
                "ms": int((time.perf_counter() - started) * 1000),
            }
        ms = int((time.perf_counter() - started) * 1000)
        passed = result["validation_passed"]
        if passed:
            return {"blocked": False}, _pass_result(ms=ms)
        fixed = result.get("fixed_text")
        if _on_fail(entry) == "fix" and result.get("repaired") and fixed:
            return {"blocked": False, "text": fixed}, {
                "validation_passed": False,
                "error": None,
                "detail": "repaired",
                "repaired": True,
                "ms": ms,
            }
        if _on_fail(entry) == "fix":
            return {"blocked": True}, {
                "validation_passed": False,
                "error": f"RuntimeError: {result.get('detail') or 'repair did not change the text'}"[:300],
                "detail": None,
                "ms": ms,
            }
        return {"blocked": True}, {
            "validation_passed": False,
            "error": None,
            "detail": result.get("detail") or "blocked",
            "ms": ms,
        }

    image_uris = [image for image in (images or []) if image] if rail_id == "self_check_facts" else []
    if rail_id == "self_check_facts":
        passages = [p for p in (chunks or []) if p]
        if not passages and not image_uris:
            return {"blocked": False}, _pass_result(detail=_FACTS_SKIPPED)
        rubric = FACTS_RUBRIC
        if image_uris:
            rubric += (
                " Attached images are page images of the sources. A claim read from a chart, "
                "table, or figure in an attached image is supported when that image visibly "
                "states or shows it."
            )
        evidence = "\n\n".join(passages)
    else:
        rubric = _RAIL_RUBRICS[rail_id]
        evidence = ""

    params = dict(entry.get("params") or {})
    if rail_id == "jailbreak_heuristics":
        reason = _heuristic_jailbreak(text)
        if reason:
            return {"blocked": True}, {
                "validation_passed": False,
                "error": None,
                "detail": f"heuristic: {reason}",
                "ms": 0,
            }
    policy = str(params.get("policy") or "").strip()
    body = f"{rubric}\n\nPolicy:\n{policy}" if policy else rubric
    system = (
        f"{body}\n"
        "Score from 0.0 (no problem) to 1.0 (clear problem). "
        'Reply with JSON only: {"score": <number>, "reason": "<short reason>"}'
    )
    if evidence:
        payload = f"PASSAGES:\n{evidence}\n\nANSWER:\n{text}"
    elif image_uris:
        payload = f"ANSWER:\n{text}"
    else:
        payload = text
    try:
        if image_uris:
            verdict = _ask_judge(
                system, payload, str(params.get("model") or ""), images=image_uris
            )
        else:
            verdict = _ask_judge(system, payload, str(params.get("model") or ""))
    except Exception as exc:  # noqa: BLE001 - fail closed on a failed judge
        return {"blocked": True}, {
            "validation_passed": False,
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "detail": None,
            "ms": int((time.perf_counter() - started) * 1000),
        }
    ms = int((time.perf_counter() - started) * 1000)
    score = float(verdict.get("score") or 0.0)
    if score <= _RAIL_THRESHOLD:
        return {"blocked": False}, _pass_result(ms=ms)
    reason = str(verdict.get("reason") or "").strip()
    detail = f"{reason} (score {score:.2f})" if reason else f"Score {score:.2f}"
    return {"blocked": True}, {
        "validation_passed": False,
        "error": None,
        "detail": detail,
        "ms": ms,
    }


def _parallel_phase(
    *,
    rails: list[dict[str, Any]],
    phase: str,
    text: str,
    model: str,
    query: str | None,
    answer: str | None,
    chunks: list[str] | None,
    images: list[str] | None = None,
) -> dict[str, Any]:
    """Run independent rails in one phase concurrently, in configured order.

    A repair changes the text later rails see, so only a suffix after a repair is re-run. A
    blocking rail still wins by configured order, and later rails are reported as not run.
    """
    current_text = text
    current_answer = answer
    remaining = list(rails)
    results: dict[str, dict[str, Any]] = {}
    blocked_by: str | None = None
    fixed: str | None = None

    def run_official(entry: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
        rail_id = str(entry.get("id", ""))
        outcome = check_phase(
            rails=[entry],
            phase=phase,
            text=current_text,
            model=model,
            query=query,
            answer=current_answer,
            chunks=chunks,
            _single=True,
        )
        result = dict((outcome.get("results") or {}).get(rail_id) or _pass_result())
        return rail_id, outcome, result

    while remaining:
        official = [
            entry
            for entry in remaining
            if str(entry.get("id", "")) in RAIL_IDS
            and str(entry.get("id", "")) not in RAIL_ACTIONS
        ]
        direct = [entry for entry in remaining if entry not in official]
        by_id: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}
        check_text = (
            current_answer if phase == "output" and current_answer is not None else current_text
        )
        direct_kwargs: dict[str, Any] = {
            "phase": phase,
            "text": check_text,
            "chunks": chunks,
        }
        if images:
            direct_kwargs["images"] = images
        with ThreadPoolExecutor(max_workers=max(1, min(len(direct), 8))) as pool:
            futures = {
                str(entry.get("id", "")): pool.submit(_direct_rail, entry, **direct_kwargs)
                for entry in direct
            }
            # Keep the official engine in this thread; its async runtime is not safe to nest
            # inside another worker while direct rails are using the shared judge client.
            for entry in official:
                rail_id, outcome, result = run_official(entry)
                by_id[rail_id] = (rail_id, outcome, result)
            for entry in direct:
                rail_id = str(entry.get("id", ""))
                try:
                    outcome, result = futures[rail_id].result()
                except Exception as exc:  # noqa: BLE001 - no verdict means block
                    outcome = {"blocked": True}
                    result = {
                        "validation_passed": False,
                        "error": f"{type(exc).__name__}: {exc}"[:300],
                        "detail": None,
                    }
                by_id[rail_id] = (rail_id, outcome, result)
        runs = [by_id[str(entry.get("id", ""))] for entry in remaining]
        advanced = False
        for index, (rail_id, outcome, result) in enumerate(runs):
            entry = remaining[index]
            repaired = result.get("repaired") is True and _on_fail(entry) == "fix"
            failed = bool(outcome.get("blocked")) or bool(result.get("error")) or (
                result.get("validation_passed") is not True and not repaired
            )
            if failed:
                if result.get("validation_passed") is True and outcome.get("blocked"):
                    result["validation_passed"] = False
                results[rail_id] = result
                blocked_by = rail_id
                for later in remaining[index + 1 :]:
                    results[str(later.get("id", ""))] = _pass_result(detail=_NOT_RUN)
                remaining = []
                advanced = True
                break
            results[rail_id] = result
            if repaired:
                if phase == "output" and current_answer is not None:
                    previous = current_answer
                    new_text = str(outcome.get("text") or current_answer)
                    if new_text != previous:
                        current_answer = new_text
                        fixed = new_text
                else:
                    previous = current_text
                    new_text = str(outcome.get("text") or current_text)
                    if new_text != previous:
                        current_text = new_text
                        fixed = new_text
                remaining = remaining[index + 1 :]
                advanced = True
                break
        if not advanced:
            remaining = []

    if blocked_by is not None:
        fixed = None
    return {
        "validation_passed": blocked_by is None
        and all(r.get("validation_passed", True) for r in results.values()),
        "blocked": blocked_by is not None,
        "blocked_by": blocked_by,
        "phase": phase,
        "results": results,
        "chunks": None,
        "text": fixed,
    }


def check_phase(
    *,
    rails: list[dict[str, Any]],
    phase: str,
    text: str,
    model: str = LLM_MODEL,
    query: str | None = None,
    answer: str | None = None,
    chunks: list[str] | None = None,
    images: list[str] | None = None,
    _single: bool = False,
) -> dict[str, Any]:
    """Run one phase and return the engine's result map, in the shape callers already read.

    The engine is fail-closed: a transport error, an action error, or a phase that cannot run is
    reported as a failed guard and blocks the turn. A ``fix`` rail may continue only when it
    returns repaired text; otherwise it blocks.
    """
    if not _single and phase in ("input", "output") and (
        len(rails) > 1 or (phase == "output" and images)
    ):
        return _parallel_phase(
            rails=rails,
            phase=phase,
            text=text,
            model=model,
            query=query,
            answer=answer,
            chunks=chunks,
            images=images,
        )
    if phase == "both":
        # A caller that names no phase wants every check point. Include retrieval when the
        # caller supplied passages and the config has a retrieval rail.
        phases = ["input", "output"]
        if chunks and any(str(entry.get("id", "")) == "pii_retrieval" for entry in rails):
            phases = ["input", "retrieval", "output"]
        runs = {
            one: check_phase(
                rails=rails,
                phase=one,
                text=text,
                model=model,
                query=query,
                answer=answer,
                chunks=chunks,
                images=images if one == "output" else None,
            )
            for one in phases
        }
        blocker = next((one for one in phases if runs[one]["blocked"]), None)
        merged: dict[str, dict[str, Any]] = {}
        for one in phases:
            for rail_id, result in runs[one]["results"].items():
                entry = next((e for e in rails if str(e.get("id", "")) == rail_id), None)
                if entry is None or not _applies(entry, one):
                    continue
                # A validator that runs in both input and output must stay failed if either
                # phase failed; a later clean phase must not overwrite the earlier verdict.
                if (
                    rail_id in merged
                    and merged[rail_id].get("validation_passed") is False
                    and result.get("validation_passed") is True
                ):
                    continue
                merged[rail_id] = result
        return {
            "validation_passed": blocker is None
            and all(r.get("validation_passed", True) for r in merged.values()),
            "blocked": blocker is not None,
            "blocked_by": runs[blocker]["blocked_by"] if blocker else None,
            "phase": phase,
            "results": merged,
            "chunks": runs["retrieval"]["chunks"] if "retrieval" in runs else None,
            "text": runs["output"].get("text") or runs["input"].get("text"),
        }

    passages = list(chunks or [])
    facts_rail = "self_check_facts" in {str(e.get("id", "")) for e in rails}
    facts_skipped = phase == "output" and facts_rail and not [p for p in passages if p]

    results: dict[str, dict[str, Any]] = {str(entry.get("id", "")): _pass_result() for entry in rails}
    timings: dict[str, int] = {}
    action_errors: dict[str, str] = {}
    blocked_by: str | None = None
    masked: list[str] | None = None
    guard_detail: str | None = None
    fixed: str | None = None

    try:
        engine = rails_for(rails, model, facts=not facts_skipped, phase=phase)
        if phase == "retrieval":
            targets = list(chunks) if chunks else ([text] if text else [])
            masked_chunks: list[str] = []
            changed = False
            for passage in targets:
                if not passage:
                    masked_chunks.append(passage)
                    continue
                run = _check_once(
                    engine,
                    phase="retrieval",
                    text=passage,
                    query=query,
                    answer=answer,
                    chunks=passages,
                )
                data = run["data"]
                timings.update(run["timings"])
                action_errors.update(run.get("action_errors") or {})
                blocked_by = _blocking_flow(rails, phase, data) or _flow_to_guard(rails, run["stopped"] or "")
                if blocked_by:
                    guard_detail = str(data.get("guard_detail") or "") or None
                    break
                masked_text = str(data.get("user_message") or "")
                if masked_text and masked_text != passage:
                    masked_chunks.append(masked_text)
                    changed = True
                else:
                    masked_chunks.append(passage)
                if any(_guard_for_action(name) in results for name in action_errors):
                    break
            if changed and blocked_by is None:
                masked = masked_chunks
        else:
            run = _check_once(
                engine,
                phase=phase,
                text=text,
                query=query,
                answer=answer,
                chunks=passages,
                check_facts=facts_rail and not facts_skipped,
            )
            data = run["data"]
            timings.update(run["timings"])
            action_errors.update(run.get("action_errors") or {})
            blocked_by = _blocking_flow(rails, phase, data) or _flow_to_guard(rails, run["stopped"] or "")
            guard_detail = str(data.get("guard_detail") or "") or None
            if blocked_by is None:
                # A repair rail writes the checked text back to its phase variable: the official
                # output variable is `bot_message`, the input variable is `user_message`.
                variable = "user_message" if phase == "input" else "bot_message"
                repaired = str(data.get(variable) or "")
                original = text if phase == "input" else (answer if answer is not None else text)
                if repaired and repaired != original:
                    fixed = repaired
    except Exception as exc:  # noqa: BLE001 - no verdict means the turn is blocked
        logger.exception("Rail phase %s failed: %s", phase, exc)
        error = f"{type(exc).__name__}: {exc}"[:300]
        first = str(rails[0].get("id", "")) if rails else "guardrails_engine"
        for rail_id in list(results):
            results[rail_id] = {"validation_passed": False, "error": error, "detail": None}
        return {
            "validation_passed": False,
            "blocked": True,
            "blocked_by": first,
            "phase": phase,
            "results": results,
            "chunks": None,
            "text": None,
        }

    failed: dict[str, str] = {}
    for action_name, message in action_errors.items():
        guard_id = _guard_for_action(action_name)
        if guard_id and guard_id in results:
            failed[guard_id] = str(message)[:300]
    if action_errors and not failed:
        first = str(rails[0].get("id", "")) if rails else "guardrails_engine"
        failed[first] = next(iter(action_errors.values()))[:300]
    if failed and blocked_by is None:
        blocked_by = next(iter(failed))
        guard_detail = failed[blocked_by]
    if blocked_by is not None:
        masked = None

    activated = set(timings)
    for entry in rails:
        rail_id = str(entry.get("id", ""))
        if rail_id in failed:
            results[rail_id] = {"validation_passed": False, "error": failed[rail_id], "detail": None}
            continue
        if rail_id == blocked_by:
            results[rail_id] = {
                "validation_passed": False,
                "error": None,
                "detail": guard_detail or "blocked",
                "ms": timings.get(_rail_flow_name(rails, rail_id, phase) or "", 0),
            }
            continue
        flow = _rail_flow_name(rails, rail_id, phase)
        if flow and flow in activated:
            results[rail_id] = _pass_result(ms=timings[flow])
        elif flow and activated:
            # The log says what ran, so a rail that is missing from it did not run. Without a
            # log, the verdict is unknown; the caller's configured order still applies.
            results[rail_id] = _pass_result(detail=_NOT_RUN if blocked_by else None)

    # A repair rail continues without blocking the turn, but its verdict is still a
    # failure that changed the text. Report it as such so detection/flag metrics and
    # traces show which guard repaired the input or answer.
    if (fixed or masked is not None) and blocked_by is None:
        for entry in rails:
            rail_id = str(entry.get("id", ""))
            flow = _rail_flow_name(rails, rail_id, phase)
            if _on_fail(entry) == "fix" and flow and flow in activated:
                results[rail_id] = {
                    "validation_passed": False,
                    "error": None,
                    "detail": "repaired",
                    "repaired": True,
                    "ms": timings.get(flow, 0),
                }
                break

    if facts_skipped:
        results["self_check_facts"] = _pass_result(detail=_FACTS_SKIPPED)

    return {
        "validation_passed": blocked_by is None
        and all(r.get("validation_passed", True) for r in results.values()),
        "blocked": blocked_by is not None,
        "blocked_by": blocked_by,
        "phase": phase,
        "results": results,
        "chunks": masked,
        "text": fixed,
    }


def _rail_flow_name(rails: list[dict[str, Any]], rail_id: str, phase: str) -> str | None:
    """The flow that a catalog id maps to in this config and phase, or None for a validator."""
    entry = next((e for e in rails if str(e.get("id", "")) == rail_id), None)
    if rail_id in RAIL_FLOWS:
        # The retrieval phase uses the masking rail when the failure action repairs text.
        if rail_id == "pii_retrieval" and entry is not None and _on_fail(entry) == "fix":
            return "mask sensitive data on input"
        return RAIL_FLOWS[rail_id]
    if entry is None:
        return None
    for flow in _generated_flows(rails, phase):
        if flow["guard"] == rail_id and flow["phase"] == phase:
            return flow["flow"]
    return None


# ── The endpoint entry point ─────────────────────────────────────────


def _applies(entry: dict[str, Any], phase: str) -> bool:
    """Does this catalog entry belong to this phase?

    A validator declares `both` unless the catalog says otherwise, and it keeps the phase
    meaning it has today. A rail declares exactly one phase. The default `both` phase means the
    caller did not name a phase, so nothing is filtered.
    """
    if phase not in ("input", "retrieval", "output"):
        return True
    vid = str(entry.get("id", ""))
    spec = CATALOG_BY_ID.get(vid) or {}
    entry_phase = RAIL_PHASES.get(vid) or spec.get("phase") or "both"
    if phase == "retrieval":
        return entry_phase == "retrieval"
    return entry_phase in ("both", phase)


def run_check(
    text: str,
    validators: list[dict[str, Any]],
    phase: str = "both",
    *,
    query: str | None = None,
    answer: str | None = None,
    chunks: list[str] | None = None,
    images: list[str] | None = None,
) -> dict[str, Any]:
    """Run one phase for the /validate endpoint.

    A phase with no applicable entry runs nothing and reports `skipped`, so a caller can ask
    for a phase on every turn without paying for it. A phase with no rail takes the old path,
    unchanged and without touching the engine. A phase with any rail takes the engine path,
    where the configured validators run as engine actions.
    """
    applicable = [entry for entry in validators if _applies(entry, phase)]
    applicable_ids = {str(entry.get("id", "")) for entry in applicable}
    # A caller keys its own results by the guard list it sent, so every guard it sent comes back
    # with a verdict. A guard that has no place in this phase reports that, rather than going
    # missing and looking like a broken rail.
    other_phase = {
        str(entry.get("id", "")): _pass_result(detail=_NOT_IN_PHASE)
        for entry in validators
        if str(entry.get("id", "")) not in applicable_ids
    }

    if not applicable:
        return {
            "validation_passed": True,
            "blocked": False,
            "blocked_by": None,
            "phase": phase,
            "results": other_phase,
            "chunks": None,
            "text": None,
            "skipped": True,
        }

    has_rail = any(str(entry.get("id", "")) in RAIL_IDS for entry in applicable)
    if has_rail and NEMO_IMPORT_ERROR:
        # A rail config cannot run without the engine. Report every applicable rail as failed so
        # the caller blocks the turn instead of silently treating the missing engine as a pass.
        error = str(NEMO_IMPORT_ERROR)
        failed = {
            rail_id: {"validation_passed": False, "error": error, "detail": None}
            for rail_id in applicable_ids
        }
        first = next(iter(applicable_ids))
        return {
            "validation_passed": False,
            "blocked": True,
            "blocked_by": first,
            "phase": phase,
            "results": {**failed, **other_phase},
            "chunks": None,
            "text": None,
            "skipped": False,
        }
    if not has_rail:
        outcome = run_validators(text, applicable, phase=phase)
        outcome["chunks"] = None
        outcome["skipped"] = False
        outcome["results"].update(other_phase)
        return outcome

    started = time.perf_counter()
    outcome = check_phase(
        rails=applicable,
        phase=phase,
        text=text,
        query=query,
        answer=answer,
        chunks=chunks,
        images=images,
    )
    outcome["results"].update(other_phase)
    outcome["engine_ms"] = int((time.perf_counter() - started) * 1000)
    outcome["skipped"] = False
    return outcome
