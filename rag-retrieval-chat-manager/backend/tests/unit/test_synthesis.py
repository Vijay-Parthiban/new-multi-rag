from __future__ import annotations

from types import SimpleNamespace

from pydantic import BaseModel

from eval_core.synthesis import (
    ContextGroup,
    LiteLlmModel,
    _effective_per_context,
    _meets_quality_threshold,
    _valid_single,
    build_contexts,
    build_synthesizer,
    order_context_groups,
    synthesize_single,
    _multi_row,
    _split_turns,
    _valid_turns,
    _verify_turns,
)
from eval_core.synthesis_strategy import preset_for_profile


class _ReplyModel:
    """A LiteLlmModel stand-in: `generate` returns the queued replies in order."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.replies.pop(0)

    def get_model_name(self) -> str:
        return "test-model"


def test_build_contexts_groups_by_file_and_skips_parent_and_blank_text():
    chunks = [
        {"file_key": "b.pdf", "page_index": 0, "chunk_index": 0, "text": "b0"},
        {"file_key": "a.pdf", "page_index": 1, "chunk_index": 1, "text": "a1b"},
        {"file_key": "a.pdf", "page_index": 1, "chunk_index": 0, "text": "a1a"},
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 0, "text": ""},
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 1, "text": "a0b"},
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 2, "text": "parent", "record_type": "parent"},
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 0, "text": "a0a"},
    ]

    groups = build_contexts(chunks, chunks_per_context=2)

    assert [(g.file_key, g.texts) for g in groups] == [
        ("a.pdf", ["a0a", "a0b"]),
        ("a.pdf", ["a1a", "a1b"]),
        ("b.pdf", ["b0"]),
    ]
    assert [g.pages for g in groups] == [(0, 0), (1, 1), (0,)]
    # A source names the page it came from, so a retrieved chunk on another page does not
    # count as the one the answer was written from.
    assert groups[1].expected_sources() == [{"name": "a.pdf", "page": 2}]


def test_build_contexts_dedupes_a_repeated_chunk():
    chunk = {"file_key": "a.pdf", "page_index": 0, "chunk_index": 0, "text": "a0"}
    groups = build_contexts([chunk, dict(chunk)], chunks_per_context=4)
    assert groups == [ContextGroup(file_key="a.pdf", texts=["a0"], pages=(0,))]

def test_build_contexts_drops_low_information_chunks_for_synthesis():
    substantive = (
        "The Bank pays interest to customers for delayed realisation of cheques sent for "
        "collection within India and is not liable beyond fourteen working days."
    )
    chunks = [
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 0, "text": "Customer Protection Policy"},
        {"file_key": "a.pdf", "page_index": 0, "chunk_index": 1, "text": "Page 1 of 9\nUpdated: June 2023"},
        {
            "file_key": "a.pdf",
            "page_index": 0,
            "chunk_index": 2,
            "text": "No, the customer will be provided an option to close the account or switch to another eligible scheme without paying the revised charges or interest within sixty days.",
        },
        {
            "file_key": "a.pdf",
            "page_index": 0,
            "chunk_index": 3,
            "text": "Can the Bank discontinue or change a product, existing branch location, working hours, or contact details without informing its customers in advance?",
        },
        {"file_key": "a.pdf", "page_index": 1, "chunk_index": 0, "text": substantive},
    ]
    groups = build_contexts(chunks, chunks_per_context=2, drop_low_information=True)
    assert groups == [
        ContextGroup(file_key="a.pdf", texts=[substantive], pages=(1,))
    ]


def test_order_context_groups_interleaves_files_and_is_seeded():
    groups = [
        ContextGroup(file_key="a.pdf", texts=["a1"]),
        ContextGroup(file_key="b.pdf", texts=["b1"]),
        ContextGroup(file_key="a.pdf", texts=["a2"]),
        ContextGroup(file_key="b.pdf", texts=["b2"]),
    ]
    ordered = order_context_groups(groups, seed="profile-1")
    assert ordered[:2][0].file_key != ordered[:2][1].file_key
    assert ordered == order_context_groups(groups, seed="profile-1")
    assert {g.texts[0] for g in ordered} == {"a1", "a2", "b1", "b2"}


def test_valid_turns_rejects_metadata_questions_and_evasive_answers():
    metadata = {
        "turns": [
            {"question": "What is the exact title of the policy?", "answer": "The policy title is X."}
        ]
    }
    evasive = {
        "turns": [
            {
                "question": "What is the maximum donation limit?",
                "answer": "The context does not state the maximum donation limit.",
            }
        ]
    }
    good = {
        "turns": [
            {
                "question": "What is the maximum donation limit?",
                "answer": "Profit-making banks may donate up to one per cent of net profit.",
            }
        ]
    }
    assert _valid_turns(metadata, 1) is not None
    assert _valid_turns(evasive, 1) is not None
    assert _valid_turns(good, 1) is None


def test_split_turns_returns_the_turns_in_order():
    model = _ReplyModel(
        ['```json\n{"turns": [{"question": "Q1?", "answer": "A1."},'
         ' {"question": "Q2?", "answer": "A2."}]}\n```']
    )

    turns = _split_turns(model, scenario="S", expected_outcome="E", context=["ctx"], turns=2)

    assert turns == [{"question": "Q1?", "answer": "A1."}, {"question": "Q2?", "answer": "A2."}]
    assert len(model.prompts) == 1
    assert "Write exactly 2 user turns" in model.prompts[0]


def test_split_turns_retries_once_after_an_invalid_reply():
    model = _ReplyModel(
        [
            '{"turns": []}',
            '{"turns": [{"question": "Q1?", "answer": "A1."}]}',
        ]
    )

    turns = _split_turns(model, scenario="S", expected_outcome="E", context=["ctx"], turns=1)

    assert turns == [{"question": "Q1?", "answer": "A1."}]
    assert len(model.prompts) == 2
    assert "Your previous reply was invalid" in model.prompts[1]


def test_split_turns_gives_up_after_two_invalid_replies():
    model = _ReplyModel(["not json", '{"turns": [{"question": "", "answer": "A1."}]}'])
    assert _split_turns(model, scenario="S", expected_outcome="E", context=["ctx"], turns=1) is None
    assert len(model.prompts) == 2

def test_split_turns_retries_when_answers_fail_grounding_verification():
    good = '{"turns": [{"question": "What is the limit?", "answer": "One per cent."}]}'
    bad_reply = '{"supported": false, "reason": "limit not stated"}'
    good_reply = '{"supported": true, "reason": "supported"}'
    model = _ReplyModel([good, bad_reply, good, good_reply])
    turns = _split_turns(
        model,
        scenario="S",
        expected_outcome="E",
        context=["The limit is one per cent."],
        turns=1,
        verify=lambda qa: _verify_turns(model, context=["The limit is one per cent."], qa=qa),
    )
    assert turns == [{"question": "What is the limit?", "answer": "One per cent."}]
    assert len(model.prompts) == 4
    assert "not supported by the context" in model.prompts[2]


def test_multi_row_uses_the_last_turn_as_its_question():
    golden = SimpleNamespace(
        scenario="Compare two candidates.",
        expected_outcome="A table.",
        additional_metadata={"evolutions": ["multicontext"], "synthetic_input_quality": 0.9},
    )
    group = ContextGroup(file_key="a.pdf", texts=["ctx one"])
    qa = [
        {"question": "Q1?", "answer": "A1."},
        {"question": "Q2?", "answer": "A2."},
    ]

    row = _multi_row(golden, group, qa, model="m", profile_id="p", version_id="v")

    assert row["question"] == "Q2?"
    assert row["ground_truth_answer"] == "A2."
    assert row["turns"] == [
        {"role": "user", "content": "Q1?"},
        {"role": "user", "content": "Q2?"},
    ]
    assert row["metadata"]["expected_turns"] == [{"content": "A1."}, {"content": "A2."}]
    assert row["metadata"]["scenario"] == "Compare two candidates."
    assert row["metadata"]["expected_outcome"] == "A table."
    assert row["metadata"]["synthetic_version_id"] == "v"
    assert row["expected_sources"] == [{"name": "a.pdf"}]
    assert row["reference_contexts"] == ["ctx one"]


def test_build_synthesizer_disables_filtration_and_normalises_evolution_weights():
    config = {
        "evolutions": ["multicontext", "concretizing", "constrained", "comparative"],
        "num_evolutions": 1,
        "filtration": {"enabled": False, "threshold": 0.9, "max_retries": 9},
        "styling": {"task": "answer questions", "scenario": None},
        "conversational_styling": {},
    }

    synth = build_synthesizer(config, LiteLlmModel("gpt-test", "http://localhost:4000", "sk-test"))

    assert synth.filtration_config.synthetic_input_quality_threshold == 0.0
    assert synth.filtration_config.max_quality_retries == 1
    weights = synth.evolution_config.evolutions
    assert abs(sum(weights.values()) - 1.0) < 1e-9
    assert all(weight == 0.25 for weight in weights.values())
    assert synth.styling_config is not None
    assert synth.styling_config.task == "answer questions"


class _Completions:
    """A fake OpenAI completions endpoint: returns the queued replies in order."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def create(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        text = self.replies.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
        )


class _Row(BaseModel):
    data: list[str]


def _model_with(replies: list[str]) -> tuple[LiteLlmModel, _Completions]:
    completions = _Completions(replies)
    model = LiteLlmModel("test-model", "http://localhost:4000", "sk-test")
    model._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return model, completions


def test_generate_returns_a_schema_instance_from_fenced_json():
    model, completions = _model_with(['Sure, here it is:\n```json\n{"data": ["a", "b"]}\n```'])

    row = model.generate("Write rows.", schema=_Row)

    assert isinstance(row, _Row)
    assert row.data == ["a", "b"]
    assert "JSON schema" in completions.prompts[0]


def test_generate_retries_an_invalid_schema_reply_once():
    model, completions = _model_with(["not json at all", '{"data": ["a"]}'])

    row = model.generate("Write rows.", schema=_Row)

    assert row.data == ["a"]
    assert len(completions.prompts) == 2
    assert "Your previous reply was invalid" in completions.prompts[1]


def test_generate_without_a_schema_returns_the_text():
    model, _ = _model_with(["plain answer"])
    assert model.generate("Ask something.") == "plain answer"


def test_a_slice_that_spans_pages_keeps_one_named_source():
    group = ContextGroup(file_key="dir/a.pdf", texts=["one", "two"], pages=(0, 1))
    assert group.expected_sources() == [{"name": "a.pdf"}]


def test_valid_single_rejects_metadata_questions_and_evasive_answers():
    assert "question" in (_valid_single("What is the exact title?", "X") or "")
    assert "answer" in (
        _valid_single(
            "What is the limit?",
            "The provided context contains only the cover page of the policy.",
        )
        or ""
    )
    assert _valid_single("What is the limit?", "The limit is five.") is None


def test_quality_threshold_rejects_known_low_scores():
    low = SimpleNamespace(additional_metadata={"synthetic_input_quality": 0.2})
    ok = SimpleNamespace(additional_metadata={"synthetic_input_quality": 0.5})
    missing = SimpleNamespace(additional_metadata={})
    assert not _meets_quality_threshold(low, 0.5)
    assert _meets_quality_threshold(ok, 0.5)
    assert _meets_quality_threshold(missing, 0.5)


def test_synthesize_single_skips_invalid_and_low_quality_goldens():
    class _Synth:
        filtration_config = SimpleNamespace(synthetic_input_quality_threshold=0.5)

        def generate_goldens_from_contexts(self, **kwargs):
            return [
                SimpleNamespace(
                    input="What is the document title?",
                    expected_output="Customer Protection Policy",
                    additional_metadata={"synthetic_input_quality": 0.9},
                ),
                SimpleNamespace(
                    input="What is the limit?",
                    expected_output="The context contains only the cover page.",
                    additional_metadata={"synthetic_input_quality": 0.9},
                ),
                SimpleNamespace(
                    input="What is the limit?",
                    expected_output="The limit is five.",
                    additional_metadata={"synthetic_input_quality": 0.2},
                ),
                SimpleNamespace(
                    input="What is the fee?",
                    expected_output="The fee is ten.",
                    additional_metadata={"synthetic_input_quality": 0.8},
                ),
            ]

    rows = synthesize_single(
        _Synth(),
        [ContextGroup(file_key="a.pdf", texts=["The limit is five."], pages=(0,))],
        needed=1,
        per_context=4,
        model="test-model",
        profile_id="profile",
        version_id="version",
        on_progress=lambda *args: None,
    )

    assert len(rows) == 1
    assert rows[0]["question"] == "What is the fee?"
    assert rows[0]["ground_truth_answer"] == "The fee is ten."


def test_structured_strategy_has_its_own_preset():
    assert preset_for_profile("strategy", "structured").key == "structured"


def test_effective_per_context_scales_when_few_contexts_exist():
    assert _effective_per_context(2, 4, 1) == 4
    assert _effective_per_context(2, 4, 2) == 2
    assert _effective_per_context(2, 5, 2) == 3
