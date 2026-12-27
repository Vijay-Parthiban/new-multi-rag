# Is `max_tokens: 32768` good practice for RAG?

Date: 2026-12-27. Scope: output-token limits for retrieval-augmented generation, especially reasoning models and this repo's chat UI/`og-muse-ember-1.1` pipeline.

## Short answer

**No — not as a blanket default for every RAG route.** `32768` is a reasonable *upper ceiling* for a reasoning-heavy or long-form route, but it is oversized for ordinary Q&A RAG and can remove useful latency/cost guards, increase rate-limit pressure, and let the model ramble if the prompt is weak.

For RAG, size the cap per model and per route:

- **Concise factual Q&A, non-reasoning model:** ~256–1024 output tokens is usually enough; IBM's RAG cookbook cites 100 tokens as a usual starting limit for Q&A RAG [6]. OpenAI's own length-control examples use caps such as 120 and 200 tokens [3].
- **Policy/legal answers with citations or numbered procedures:** ~1024–2048 tokens is a more realistic default; longer reports need separate route/budgeting.
- **Reasoning models:** the cap must include hidden reasoning tokens plus the visible answer. Start with enough total budget for the route, control reasoning separately with effort/thinking budget, and measure actual usage before setting a default.
- **`32768`:** acceptable as an explicit maximum/configurable ceiling for complex reasoning or long-form output; not a good universal default.

## Findings

### 1. `max_tokens` is a ceiling, not a target

`max_tokens` limits the number of tokens generated; it does not force the model to use that many. OpenAI's guide says there is no minimum-tokens setting and recommends prompt instructions/examples for desired length [3]. Cost and latency follow tokens actually generated, so a high cap alone does not make a concise answer verbose.

However, the ceiling still matters operationally:

- It removes the hard guard against runaway generation, long latency, and timeout risk.
- OpenAI's rate-limit guidance explicitly says: **"An output limit that's too high can cause rate limit errors"** and recommends matching the output limit to expected response size [2].
- A too-small cap is worse for reasoning models: it can truncate before any visible answer.

### 2. Reasoning models may spend the cap before emitting text

OpenAI documents that reasoning tokens are billed as output tokens and occupy context-window space. `max_output_tokens` caps reasoning tokens, visible output tokens, and non-visible formatting tokens together. If the cap is reached, the response can be `incomplete` **before any visible output tokens are produced**, after input and reasoning were already consumed [1].

OpenAI recommends reserving at least **25,000 tokens for reasoning and outputs when starting experiments**, then adjusting downward once actual reasoning-token use is known [1]. That is model/vendor-specific guidance, not a universal RAG number.

Anthropic's equivalent rules:

- `max_tokens` is a hard cap on total output, including thinking and response text [4].
- Extended-thinking `budget_tokens` has a minimum of 1,024 and must be less than `max_tokens`; the budget is a target, not a hard guarantee, and `max_tokens` remains the hard limit [4].
- Adaptive thinking lets the model vary thinking by request and is steered with effort rather than a fixed budget [4].

Gemini-style APIs likewise include thought/thinking tokens in the output cap; confirm the exact model/API rule before setting a limit.

### 3. RAG has two competing budgets

A RAG request needs room for system prompt, retrieved context, conversation history, and the answer. Azure's RAG prompt-engineering guidance says to divide the context window into segments and reserve output space based on expected response length; it also warns that too many chunks waste tokens and add noise [5]. Azure's example allocations:

- System message: 200–500 tokens
- Few-shot examples: 300–800 tokens for 2–3 examples
- User query/history: 200–1,000 tokens
- Retrieved context: majority of budget
- Response: reserve tokens according to expected answer length [5]

A fixed 32k output cap competes with input headroom in models with smaller context windows and can interact with request/token rate limits. It also skews denominator/rate-limit accounting on providers that count the requested cap.

### 4. Higher output caps do not fix RAG quality

RAG quality is driven primarily by retrieval, prompt grounding, and evaluation, not by a large output cap. Azure recommends relevance thresholds, top-k selection, de-duplication, and context ordering [5]. IBM's RAG cookbook recommends low temperature (ideally 0 for RAG), experimenting with `max_tokens` to balance complete answers against too much information, and testing prompts against a dataset [6].

A large cap can even hurt groundedness when the model fills the extra room with speculation or repetition; the prompt should demand concise, citation-backed answers and explicitly state what is missing.

## What to do in this repo

Current state: the frontend default was raised from `1024` to `32768` because `og-muse-ember-1.1` is a reasoning model; 1024 tokens were consumed by hidden reasoning, yielding an empty visible answer.

Recommended target configuration:

| Route | Default cap | Maximum/configurable | Reasoning control |
|---|---:|---:|---|
| Normal policy Q&A, concise answer | 2048–4096 | 32768 | Prompt: concise, cite `[n]`, state missing info |
| Complex multi-step/agentic RAG | 8192 | 32768 | Model effort/thinking budget; reserve context headroom |
| Long report/long extraction | 8192–16384 | 32768 | Explicit output schema and length limits |

For this specific `og-muse-ember-1.1` policy assistant, observed runs used about 1,700 hidden reasoning tokens for a short Whistle-Blower answer (1,859 completion tokens total). A **4096–8192 default** gives comfortable margin without advertising a 32k output budget as normal; keep **32768 as the hard/configurable ceiling** for unusual long or complex requests.

Operational guardrails:

1. **Do not use one global cap for all models.** Store model-aware defaults; expose max tokens per pipeline/model.
2. **Track usage and finish reason.** Log `prompt_tokens`, `completion_tokens`, `completion_tokens_details.reasoning_tokens`, `finish_reason`/`incomplete_details`, and empty-answer fallbacks.
3. **Keep the empty-stream fallback.** If streaming returns zero visible deltas, retry non-streaming; if both fail, return a clear "could not generate; retry / raise budget" message, never a false "no relevant sources" message.
4. **Use reasoning effort/budget where supported** instead of merely inflating `max_tokens`.
5. **Set answer length in the prompt** (for example, "answer concisely in at most 4 bullets, cite passages") and evaluate on the policy dataset for groundedness, latency, and token cost.
6. **Watch rate limits and timeouts.** High output limits can increase 429/timeout risk and waste budget when the route is simple Q&A.

Bottom line: **32768 is a useful ceiling for a reasoning model, not a good default output budget for RAG.** Use 4k–8k as the normal policy-Q&A default here, reserve 32k for complex/long routes, and control reasoning separately.

## Sources

1. OpenAI Developers — Reasoning models: https://developers.openai.com/api/docs/guides/reasoning
2. OpenAI Developers — Rate limits: https://developers.openai.com/api/docs/guides/rate-limits
3. OpenAI Help Center — Controlling the length of OpenAI model responses: https://help.openai.com/en/articles/5072518-controlling-the-length-of-openai-model-responses
4. Anthropic Claude Platform Docs — Extended thinking reference: https://platform.claude.com/docs/en/build-with-claude/extended-thinking/reference
5. Microsoft Learn — Develop a RAG Solution on Azure: Prompt Engineering: https://learn.microsoft.com/en-us/azure/architecture/ai-ml/guide/rag/rag-prompt-engineering
6. IBM — RAG Cookbook: Answer Generation: https://www.ibm.com/think/architectures/rag-cookbook/answer-generation
7. Gemini API — Thinking: https://aistudio.google.com/docs/thinking
