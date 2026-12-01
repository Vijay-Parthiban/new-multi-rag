# 08 — Prompts

**Sidebar label:** Prompts · **Route:** `/prompts` · **Component:** `frontend/src/pages/PromptsPage.tsx`

## 1. Purpose and route

The page is full CRUD over **prompt templates**. A template is the system message an assistant
pipeline attaches, and the behaviour NeMo Guardrails checks a governed turn against.

The template becomes the system message of the generated answer. The retrieved passages and the
question are sent separately, in their own user message. There are no `{context}` or `{question}`
placeholders to fill in.

Generation reads the template in `libs/generation-core/src/generation_core/prompt_builder.py`
(`build_rag_prompt(query, chunks, *, system_prompt=None, history=None)`), falling back to
`RAG_SYSTEM_PROMPT` when no template is attached. All routes are on the retrieval API (`8001`) behind
the shared API key dependency, which is a no-op while `API_KEY` is empty.

## 2. UI layout and sections

```
+-----------------------------------------------------------------------------------+
| Prompts                                            [ Create prompt template ]      |
| "A prompt template becomes an assistant's system message. The retrieved passages   |
|  and the user question are sent separately."                                      |
+-----------------------------------------------------------------------------------+
| [ N Prompt Templates ]                                                             |
+-----------------------------------------------------------------------------------+
| <name>                                                              [Edit] [Delete] |
| <description>                                                                     |
| <pre>: first 160 characters of the content, then an ellipsis when longer>          |
+-----------------------------------------------------------------------------------+
```

- The list loads once on mount and after every create, edit and delete.
- One stat card shows the template count, or `—` while loading.
- `Create prompt template` and `Edit` open the same modal; the title states which.
- `Delete` confirms with `window.confirm("Delete the prompt template \"<name>\"?")`.

The modal has three fields:

| Field | Control | Rules |
|---|---|---|
| `Name` | text input, `maxLength=128`, autofocus | required |
| `Description (optional)` | text input | none |
| `Content` | textarea, monospace, `minHeight: 220` | required |

The hint under `Content` reads: "This text becomes the assistant's system message. The retrieved
passages and the user question are sent separately." The footer holds `Cancel` and `Save`; submit
reads `Saving…`. Client checks show `Name is required.` and `Content is required.`; a server error
renders as `{code}: {message}` inside the modal. The modal is `role="dialog"`, `aria-modal`, labelled,
closes on Escape, on a click outside and on `Cancel`, and focuses the name input.

States: `Loading prompt templates…`, `No prompt templates yet. Create one to give a pipeline its own
behaviour.`, and an `.alert-error` above the list on a load failure.

## 3. API endpoints used

Prefix `/prompt-templates`, mounted without an `/api` prefix (`rag_api/main.py`), base
`http://127.0.0.1:8001`.

| Method | Path | Body | Response |
|---|---|---|---|
| `GET` | `/prompt-templates` | — | `{"count": int, "items": [PromptTemplate]}` |
| `POST` | `/prompt-templates` | `PromptTemplateCreate` | `PromptTemplate`, 201 |
| `GET` | `/prompt-templates/{id}` | — | `PromptTemplate` |
| `PUT` | `/prompt-templates/{id}` | `PromptTemplateUpdate` | `PromptTemplate` |
| `DELETE` | `/prompt-templates/{id}` | — | 204 |

`PromptTemplate` fields: `id`, `name`, `description`, `content`, `created_at`, `updated_at`.
`PromptTemplateCreate` requires `name` (1–128) and non-empty `content`;
`PromptTemplateUpdate` makes all three fields optional, and `PUT` sends
`model_dump(exclude_unset=True)`, so an omitted key keeps its stored value.

The page maps these to `listPromptTemplates`, `createPromptTemplate`, `updatePromptTemplate` and
`deletePromptTemplate` in `api.ts`.

## 4. Backend behaviour

Table `prompt_templates` (`rag_db/models/prompt.py`, repository
`rag_db/repositories/prompt_repository.py`, migration `003_prompt_templates`):

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | primary key |
| `name` | text(128) | unique and indexed; a duplicate answers 409 |
| `description` | text, nullable | shown under the name |
| `content` | text, not null | the system message |
| `created_at`, `updated_at` | timestamp | server defaults / on update |

Migration `003` creates the table from `Base.metadata` and seeds one row, `Default RAG`, whose
content is `RAG_SYSTEM_PROMPT` imported from the generation library. The insert is guarded with
`WHERE NOT EXISTS (SELECT 1 FROM prompt_templates)`, so a re-run adds nothing.

Errors: `409 PROMPT_TEMPLATE_NAME_TAKEN` on a duplicate name; `404 PROMPT_TEMPLATE_NOT_FOUND` on an
unknown id. `GET /prompt-templates` orders by name.

A pipeline attaches a template through `prompt_template_id`; a chat request may override it for one
turn. The guardrails service reads the same text as the `template_scope` rail's policy, which is why
the template also governs scope.

## 5. Data and configuration touched

| Item | Read | Written |
|---|---|---|
| `prompt_templates` | yes | create, update, delete |
| The pipeline records that reference a template | — | no (attachment is on the Pipelines page or over the API) |

## 6. Limits and notes

- There are no placeholders and no variables: the template is the whole system message.
- The old packaged catalog under `/prompts` still answers, but the page does not call it. The six
  `/prompts` helpers in `api.ts` (`listPrompts`, `getPrompt`, `updatePrompt`, `updatePromptsBulk`,
  `resetPrompt`, `resetAllPrompts`) are exported and unused. Those routes wrote override files that
  nothing read, so the real system message stayed hardcoded — which is why prompt templates exist.
- Deleting a template that a pipeline references leaves that pipeline's id dangling; the assistant
  route then answers `404 PROMPT_TEMPLATE_NOT_FOUND` for that pipeline until it is repointed.

## 7. The seeded default

Migration `003` inserts one row so a fresh install has a working default:

| Field | Value |
|---|---|
| `name` | `Default RAG` |
| `description` | `The prompt the code shipped with.` |
| `content` | the text of `RAG_SYSTEM_PROMPT`, imported from the generation library |

The insert is guarded with `WHERE NOT EXISTS (SELECT 1 FROM prompt_templates)`, and the content is
imported rather than copied, so the row and the code cannot drift.

## 8. Worked example

1. Create a template through `POST /prompt-templates` with `name`, `description` and the one-word
   `content` (`Answer in exactly one word.`).
2. Attach it to a pipeline on the ingestion service, or override it for one turn with
   `prompt_template_id` in an assistant chat request.
3. Ask through the assistant; with the one-word template in force the answer holds no more than a
   dozen words. The end-to-end script `backend/scripts/e2e_assistant_pipelines.py` asserts that.

The same text is what the guardrails service reads as the `template_scope` policy, so a one-word
template also narrows the scope NeMo enforces on the question and the answer.

## 9. Related pages

- `06-pipelines.md` attaches a template to a pipeline.
- `14-guard-config.md` explains the `template_scope` rail and how a template governs scope.
- `07-chat.md` describes the per-turn prompt-template override.
