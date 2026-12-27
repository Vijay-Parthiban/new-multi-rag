from __future__ import annotations

from rag_shared.types import RerankedChunk

NO_SOURCES_ANSWER = (
    "I could not find any relevant sources in the knowledge base to answer this question."
)
EMPTY_ANSWER = (
    "I could not generate an answer from the retrieved sources. Please retry."
)

RAG_SYSTEM_PROMPT = (
    "You are a helpful RAG assistant. Answer the user's question using ONLY the "
    "numbered context passages provided in the user message.\n\n"
    "Rules:\n"
    "- If no context passages are provided, or none of them contain information "
    "relevant to the question, respond clearly that you could not find relevant "
    "sources to answer the question. Do not guess, invent facts, or use outside knowledge.\n"
    "- If the passages only partially answer the question, answer what is supported "
    "and state what information is missing.\n"
    "- When you use information from a passage, cite its source number."
)
DIRECT_SYSTEM_PROMPT = (
    "You are a helpful assistant. Answer the user's question directly and concisely. "
    "Do not claim to have searched the user's documents or cite sources that were "
    "not provided."
)

FUSION_SYSTEM_PROMPT = (
    "You are a helpful assistant. Combine the partial answers into one coherent "
    "response to the user's question. Prefer facts supported by the partial answers. "
    "If they conflict, note the uncertainty. If neither partial answer contains "
    "relevant information, say clearly that no relevant sources were found to "
    "answer the question."
)


def build_direct_prompt(
    query: str,
    *,
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Messages for Adaptive RAG's no-retrieval route."""
    messages: list[dict[str, str]] = [{"role": "system", "content": DIRECT_SYSTEM_PROMPT}]
    if history:
        messages.extend({"role": turn["role"], "content": turn["content"]} for turn in history)
    messages.append({"role": "user", "content": query})
    return messages


def build_rag_prompt(
    query: str,
    chunks: list[RerankedChunk],
    *,
    system_prompt: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Build the RAG messages.

    ``history`` holds earlier turns of the same session as ``{"role", "content"}``
    pairs. They sit between the system message and the context message, so the
    grounding rules still apply to the question and the citations still point at
    the passages in the final user message.
    """
    if chunks:
        context_parts = []
        for i, chunk in enumerate(chunks, start=1):
            locator = chunk.source_locator or "unknown"
            context_parts.append(f"[{i}] Source: {locator}\n{chunk.content}")
        context = "\n\n".join(context_parts)
    else:
        context = "(No sources were retrieved for this question.)"

    user = f"Context:\n{context}\n\nQuestion: {query}"
    system = system_prompt or RAG_SYSTEM_PROMPT
    if history:
        # Without this the grounding rule wins over the conversation, and a follow-up about
        # the conversation itself ("what did I just ask?") is refused even though the earlier
        # turns sit right there in the message list.
        system += (
            "\n\nThe messages before the final user message are earlier turns of this session. "
            "Use them to understand the final question, and answer anything it asks about the "
            "conversation itself, such as what was asked or answered before. The numbered "
            "context passages stay the only source for facts about the documents: if a "
            "document question is not covered by them, say so."
        )
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    if history:
        messages.extend({"role": turn["role"], "content": turn["content"]} for turn in history)
    messages.append({"role": "user", "content": user})
    return messages


QUERY_REWRITE_SYSTEM_PROMPT = (
    "You rewrite a follow-up question into a standalone question that can be "
    "searched on its own.\n\n"
    "Rules:\n"
    "- Resolve pronouns and references from the conversation, for example replace "
    "\"his\" with the person the conversation is about.\n"
    "- Keep the user's meaning and the user's language. Do not answer the question.\n"
    "- If the follow-up already stands on its own, return it unchanged.\n"
    "- Reply with the question only, on one line. No preamble, no quotes."
)


def build_query_rewrite_prompt(
    question: str,
    history: list[dict[str, str]],
) -> list[dict[str, str]]:
    lines = []
    for turn in history:
        speaker = "User" if turn.get("role") == "user" else "Assistant"
        lines.append(f"{speaker}: {turn.get('content', '')}")
    transcript = "\n".join(lines) if lines else "(No earlier turns.)"

    user = (
        f"Conversation:\n{transcript}\n\n"
        f"Follow-up question: {question}\n\n"
        f"Standalone question:"
    )
    return [
        {"role": "system", "content": QUERY_REWRITE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def build_fusion_prompt(
    query: str,
    *,
    text_answer: str | None = None,
    vision_answer: str | None = None,
) -> list[dict[str, str]]:
    sections: list[str] = []
    if text_answer:
        sections.append(f"Text-source answer:\n{text_answer}")
    if vision_answer:
        sections.append(f"Image-source answer:\n{vision_answer}")

    combined = "\n\n".join(sections) if sections else "(No partial answers were produced.)"
    user = f"{combined}\n\nQuestion: {query}\n\nFinal answer:"
    return [
        {"role": "system", "content": FUSION_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
