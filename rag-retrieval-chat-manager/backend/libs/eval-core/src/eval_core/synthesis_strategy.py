"""Strategy-aware synthetic dataset presets.

A Core profile is a shared benchmark; every strategy is expected to do well on it.
A strategy-specific profile targets the failure modes of the pipeline it is linked to.
The preset below changes the generator's styling and evolutions, and for the reasoning
patterns adds a small share of unanswerable rows so abstention is measurable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from eval_core.synthesis_constants import EVOLUTION_NAMES, RAG_SAFE_EVOLUTIONS


@dataclass(frozen=True)
class StrategyPreset:
    key: str
    label: str
    description: str
    capability: str
    evolutions: tuple[str, ...]
    num_evolutions: int = 1
    styling: dict[str, str] = field(default_factory=dict)
    conversational_styling: dict[str, str] = field(default_factory=dict)
    refusal_ratio: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.key,
            "label": self.label,
            "description": self.description,
            "capability": self.capability,
            "evolutions": [name for name in self.evolutions if name in EVOLUTION_NAMES],
            "num_evolutions": self.num_evolutions,
            "styling": dict(self.styling),
            "conversational_styling": dict(self.conversational_styling),
            "refusal_ratio": self.refusal_ratio,
        }


CORE = StrategyPreset(
    key="core",
    label="Core benchmark",
    description=(
        "A shared, answerable benchmark for comparing pipelines over the same corpus."
    ),
    capability="core",
    evolutions=tuple(RAG_SAFE_EVOLUTIONS),
)

VECTOR = StrategyPreset(
    key="vector",
    label="Vector search",
    description=(
        "Semantic and paraphrase-heavy questions that reward meaning-based dense retrieval "
        "without relying on exact wording from the passage."
    ),
    capability="semantic_paraphrase",
    evolutions=("concretizing", "constrained", "comparative"),
    styling={
        "task": (
            "Write questions that ask for the meaning of the passage using synonyms and "
            "paraphrases. Avoid copying rare names, identifiers, or exact wording from the passage."
        ),
        "scenario": "A user asking a conceptual, meaning-based question about the document",
        "input_format": "A natural-language question with paraphrased wording",
        "expected_output_format": "A concise answer grounded in the passage",
    },
    conversational_styling={
        "scenario_context": "A user exploring the document through natural follow-up questions",
        "conversational_task": (
            "Ask follow-ups that paraphrase earlier wording and depend on the conversation context"
        ),
        "participant_roles": "User and assistant",
    },
)

LEXICAL = StrategyPreset(
    key="lexical",
    label="Keyword search",
    description=(
        "Exact-term questions containing names, acronyms, identifiers, numbers, or technical "
        "terms that reward BM25/keyword retrieval."
    ),
    capability="exact_keyword",
    evolutions=("concretizing", "constrained"),
    styling={
        "task": (
            "Write questions that include the exact names, acronyms, identifiers, dates, "
            "numbers, or technical terms from the passage so keyword search can match them."
        ),
        "scenario": "A user looking up a specific term, identifier, date, or name",
        "input_format": "A short keyword-rich question containing exact terms from the passage",
        "expected_output_format": "A direct factual answer",
    },
    conversational_styling={
        "scenario_context": "A user looking up exact details in the document",
        "conversational_task": (
            "Ask short follow-ups using exact names, numbers, or identifiers from the passage"
        ),
        "participant_roles": "User and assistant",
    },
)

HYBRID = StrategyPreset(
    key="hybrid",
    label="Hybrid search",
    description=(
        "Questions combining specific terms with meaning-based phrasing, including cases that "
        "need evidence across multiple passages."
    ),
    capability="hybrid_multi_context",
    evolutions=("multicontext", "comparative", "constrained"),
    styling={
        "task": (
            "Write questions that combine exact terms from the passage with meaning-based "
            "phrasing. Where useful, require combining evidence from more than one part of the "
            "provided context."
        ),
        "scenario": (
            "A user asking a question that needs both keyword matching and semantic "
            "understanding across passages"
        ),
        "input_format": "A question containing one or two specific terms plus a conceptual ask",
        "expected_output_format": "An answer that combines the relevant passages",
    },
    conversational_styling={
        "scenario_context": "A user comparing details across the document",
        "conversational_task": (
            "Ask follow-ups that combine exact terms with meaning-based questions across passages"
        ),
        "participant_roles": "User and assistant",
    },
)

SELF_RAG = StrategyPreset(
    key="self_rag",
    label="Self-reflective RAG",
    description=(
        "Grounding and relevance-grading cases, with some evidence-insufficient rows that test "
        "whether the pipeline rejects unsupported answers."
    ),
    capability="self_rag_grounding",
    evolutions=("multicontext", "comparative", "constrained"),
    styling={
        "task": (
            "Write precise questions whose answers must be grounded in the passage. Prefer "
            "questions where some context is only partially relevant and the answer must use "
            "only the supporting evidence."
        ),
        "scenario": (
            "A user asking a precise question where retrieved context may contain irrelevant "
            "or partially relevant material"
        ),
        "input_format": "A specific question whose answer must be grounded in the passage",
        "expected_output_format": "A grounded answer that ignores irrelevant context",
    },
    conversational_styling={
        "scenario_context": "A user checking details and revising an earlier assumption",
        "conversational_task": (
            "Ask follow-ups that require grounding in the passage and correcting unsupported claims"
        ),
        "participant_roles": "User and assistant",
    },
    refusal_ratio=0.15,
)

ADAPTIVE = StrategyPreset(
    key="adaptive",
    label="Adaptive RAG",
    description=(
        "Routes easy questions directly, factual questions through one retrieval "
        "pass, and multi-hop or comparative questions through iterative retrieval."
    ),
    capability="adaptive_routing",
    evolutions=("multicontext", "comparative", "constrained", "concretizing"),
    styling={
        "task": (
            "Write questions that vary in complexity, including factual lookups and "
            "questions requiring evidence from more than one passage."
        ),
        "scenario": "A user asking a question whose retrieval needs vary with its complexity",
        "input_format": "A natural-language question",
        "expected_output_format": "A concise answer grounded in the relevant passages",
    },
    conversational_styling={
        "scenario_context": "A user asking a mix of simple and multi-step follow-up questions",
        "conversational_task": (
            "Ask follow-ups ranging from simple lookups to questions that need evidence "
            "from earlier turns and multiple passages"
        ),
        "participant_roles": "User and assistant",
    },
)


CORRECTIVE = StrategyPreset(
    key="corrective",
    label="Corrective RAG",
    description=(
        "Evidence sufficiency and abstention: answerable questions plus unanswerable rows "
        "where the pipeline must correct its retrieval and refuse."
    ),
    capability="corrective_abstention",
    evolutions=("concretizing", "constrained", "multicontext"),
    styling={
        "task": (
            "Write factual questions based on the passage, including precise questions that "
            "require exact evidence from it."
        ),
        "scenario": (
            "A user asking a factual lookup where the corpus may or may not contain the answer"
        ),
        "input_format": "A concise factual question",
        "expected_output_format": (
            "A grounded answer, or an explicit refusal when the evidence is missing"
        ),
    },
    conversational_styling={
        "scenario_context": "A user asking factual follow-ups where some answers may be missing",
        "conversational_task": (
            "Ask follow-ups that require exact evidence and should be refused when absent"
        ),
        "participant_roles": "User and assistant",
    },
    refusal_ratio=0.30,
)

IMAGE_VISION = StrategyPreset(
    key="image_vision",
    label="Image vision",
    description=(
        "A fallback preset for page-image pipelines; synthetic text generation still reads "
        "the product's text chunks."
    ),
    capability="page_image_grounding",
    evolutions=tuple(RAG_SAFE_EVOLUTIONS),
    styling={
        "task": "Write questions that can be answered from the content on a document page.",
        "scenario": "A user asking about information on a page",
        "input_format": "A direct question about the page",
        "expected_output_format": "A concise answer grounded in the page",
    },
)

GENERAL = StrategyPreset(
    key="general",
    label="General RAG",
    description="A general answerable benchmark for legacy or uncategorised strategies.",
    capability="general_rag",
    evolutions=tuple(RAG_SAFE_EVOLUTIONS),
)

STRUCTURED = StrategyPreset(
    key="structured",
    label="Structured RAG",
    description=(
        "Questions over tabular or structured data: values, filters, aggregates, joins, "
        "comparisons and date ranges."
    ),
    capability="structured_sql",
    evolutions=tuple(RAG_SAFE_EVOLUTIONS),
    styling={
        "task": (
            "Write questions that ask for values, calculations, comparisons, filters or "
            "aggregates from the structured passage. Include exact column and table names "
            "when they appear."
        ),
        "scenario": "A user querying a structured relational table or dataset",
        "input_format": "A natural-language analytics or lookup question",
        "expected_output_format": "A concise answer with the value or calculation from the data",
    },
    conversational_styling={
        "scenario_context": "A user exploring a structured dataset with follow-up queries",
        "conversational_task": (
            "Ask follow-ups that refine a previous filter, aggregation or comparison in the data"
        ),
        "participant_roles": "User and analyst",
    },
)

_PRESETS: dict[str, StrategyPreset] = {
    "core": CORE,
    "vector": VECTOR,
    "lexical": LEXICAL,
    "hybrid": HYBRID,
    "self_rag": SELF_RAG,
    "corrective": CORRECTIVE,
    "adaptive": ADAPTIVE,
    "structured": STRUCTURED,
    "image_vision": IMAGE_VISION,
    "general": GENERAL,
}

PRESET_ORDER = (
    "core",
    "vector",
    "lexical",
    "hybrid",
    "self_rag",
    "corrective",
    "adaptive",
    "structured",
    "image_vision",
    "general",
)


def preset_for(strategy: str | None) -> StrategyPreset:
    return _PRESETS.get((strategy or "").strip().lower(), GENERAL)


def preset_for_profile(profile_type: str | None, strategy: str | None) -> StrategyPreset:
    if (profile_type or "core") == "core":
        return CORE
    return preset_for(strategy)


def list_presets() -> list[dict[str, Any]]:
    return [_PRESETS[key].as_dict() for key in PRESET_ORDER]


def merge_preset_into_config(config: dict[str, Any], preset: StrategyPreset) -> dict[str, Any]:
    """Fill blanks a saved version left open; explicit user settings win."""
    merged = dict(config or {})
    original_styling = dict(merged.get("styling") or {})
    styling_was_blank = not any(
        str(original_styling.get(field_name) or "").strip() for field_name in preset.styling
    )
    for key in ("styling", "conversational_styling"):
        current = dict(merged.get(key) or {})
        for field_name, value in getattr(preset, key).items():
            if not str(current.get(field_name) or "").strip():
                current[field_name] = value
        if current:
            merged[key] = current
    current_evolutions = list(merged.get("evolutions") or [])
    if not current_evolutions or (
        styling_was_blank and current_evolutions == list(RAG_SAFE_EVOLUTIONS)
    ):
        merged["evolutions"] = list(preset.evolutions)
    merged.setdefault("num_evolutions", preset.num_evolutions)
    return merged


def refusal_row_count(total: int, ratio: float) -> int:
    """How many of `total` rows should be unanswerable, keeping one answerable row."""
    if total <= 1 or ratio <= 0:
        return 0
    return max(1, min(total - 1, int(total * ratio + 0.5)))


__all__ = [
    "StrategyPreset",
    "CORE",
    "VECTOR",
    "LEXICAL",
    "HYBRID",
    "SELF_RAG",
    "CORRECTIVE",
    "IMAGE_VISION",
    "GENERAL",
    "preset_for",
    "preset_for_profile",
    "list_presets",
    "merge_preset_into_config",
    "refusal_row_count",
]
