import { FormEvent, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import PageHeader from "../components/PageHeader";
import StatusBadge from "../components/StatusBadge";
import {
  IconCheckCircle,
  IconClose,
  IconCopy,
  IconDelete,
  IconEdit,
  IconGuardrails,
  IconPipeline,
  IconPlus,
  IconPrompts,
  IconRefresh,
} from "../components/Icons";
import {
  ApiError,
  CreatePipelineRequest,
  DEFAULT_MODEL_SETTINGS,
  GuardrailsConfig,
  KnowledgeProduct,
  MODEL_SETTING_FIELDS,
  ModelSettings,
  PipelinePatchRequest,
  PipelineRecord,
  PromptTemplate,
  RAG_STRATEGY_GROUP_LABELS,
  RAG_STRATEGY_LABELS,
  STRATEGY_KINDS,
  assistantBaseUrl,
  assistantChatUrl,
  assistantSessionUrl,
  sessionMemoryFor,
  createPipeline,
  deletePipeline,
  destinationStoreLabel,
  enabledRetrievalDestinations,
  getLiteLLMModels,
  listGuardrailsConfigs,
  listKnowledgeProducts,
  listPipelines,
  listPromptTemplates,
  strategiesForDestinations,
  updatePipeline,
} from "../api";

/** The ingestion manager owns the Knowledge Store UI. Same reason as src/api.ts for 127.0.0.1. */
const INGESTION_KNOWLEDGE_STORE_URL = "http://127.0.0.1:5173/knowledge-store";
/** The ingestion row rejects an empty embedding model, so this is the floor. */
const DEFAULT_EMBEDDING_MODEL = "nvidia-embed-textonly";

const CHIP_STYLE = {
  padding: "0.15rem 0.5rem",
  borderRadius: 999,
  border: "1px solid rgba(88, 166, 253, 0.3)",
  background: "rgba(56, 139, 253, 0.08)",
  fontSize: "0.72rem",
  color: "#8b949e",
  whiteSpace: "nowrap" as const,
};

type StrategyConfigDraft = {
  relevanceThreshold: number | null;
  selfRagMaxRevisions: number;
  adaptiveMaxRetrievalRounds: number;
  adaptiveAllowDirectAnswer: boolean;
  adaptiveRouterModel: string;
};

const EMPTY_STRATEGY_CONFIG: StrategyConfigDraft = {
  relevanceThreshold: null,
  selfRagMaxRevisions: 1,
  adaptiveMaxRetrievalRounds: 2,
  adaptiveAllowDirectAnswer: true,
  adaptiveRouterModel: "",
};

function strategyConfigPayload(config: StrategyConfigDraft) {
  return {
    relevance_threshold: config.relevanceThreshold,
    self_rag_max_revisions: config.selfRagMaxRevisions,
    adaptive_max_retrieval_rounds: config.adaptiveMaxRetrievalRounds,
    adaptive_allow_direct_answer: config.adaptiveAllowDirectAnswer,
    adaptive_router_model: config.adaptiveRouterModel || null,
  };
}

type Draft = {
  name: string;
  description: string;
  knowledgeProductId: string;
  ragStrategy: string;
  promptTemplateId: string;
  guardrailsConfigId: string;
  chatModel: string;
  retrieveLimit: number;
  rerankEnabled: boolean;
  rerankTopK: number;
  /** Empty means the deployment's reranker model applies. */
  rerankModel: string;
  model_settings: ModelSettings;
  strategyConfig: StrategyConfigDraft;
};

const MAX_RETRIEVAL_COUNT = 256;
const MAX_RERANK_COUNT = 256;

function countsValid(draft: Draft): boolean {
  return (
    draft.retrieveLimit >= 1 &&
    draft.retrieveLimit <= MAX_RETRIEVAL_COUNT &&
    draft.rerankTopK >= 1 &&
    draft.rerankTopK <= MAX_RERANK_COUNT &&
    (!draft.rerankEnabled || draft.rerankTopK <= draft.retrieveLimit)
  );
}

const EMPTY_DRAFT: Draft = {
  name: "",
  description: "",
  knowledgeProductId: "",
  ragStrategy: "",
  promptTemplateId: "",
  guardrailsConfigId: "",
  chatModel: "",
  // Mirror the ingestion API's own defaults, so a pipeline created here and one
  // created by a script start from the same numbers.
  retrieveLimit: 20,
  rerankEnabled: true,
  rerankTopK: 5,
  // A new pipeline opens on the first reranker the proxy serves, so the picker
  // shows a real model. The create dialog refills this once the list has loaded.
  rerankModel: "",
  // A new pipeline opens on the tuned values, not on empty boxes.
  model_settings: { ...DEFAULT_MODEL_SETTINGS },
  strategyConfig: { ...EMPTY_STRATEGY_CONFIG },
};

function describeError(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : String(err);
}

/** The ingestion API sends the product's embedding model; the shared type predates that field. */
function productEmbeddingModel(product: KnowledgeProduct | null): string {
  const value = (product as { text_embedding_model?: string } | null)?.text_embedding_model;
  return (value ?? "").trim() || DEFAULT_EMBEDDING_MODEL;
}

function CopyEndpointButton({ url }: { url: string }) {
  const [copied, setCopied] = useState(false);

  function handleCopy() {
    navigator.clipboard.writeText(url);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }

  return (
    <button
      type="button"
      className="btn btn-secondary btn-sm"
      onClick={handleCopy}
      aria-label="Copy assistant endpoint"
      title={url}
    >
      {copied ? <IconCheckCircle size={12} /> : <IconCopy size={12} />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

/**
 * One labelled URL with its own copy control. The pipeline hands out two endpoints, so the
 * label matters more than the URL does.
 */
function EndpointRow({ label, url, hint }: { label: string; url: string; hint?: string }) {
  return (
    <div className="endpoint-row">
      <div className="endpoint-label">
        {label}
        {hint && <span className="endpoint-hint">{hint}</span>}
      </div>
      <div className="endpoint-value">
        <code>{url}</code>
        <CopyEndpointButton url={url} />
      </div>
    </div>
  );
}

/**
 * One dialog shell for create, view and edit. Escape closes it, a click on the scrim closes it,
 * focus moves inside on open, and the background cannot scroll while it is up.
 */
function Modal({
  title,
  onClose,
  children,
  footer,
  size = "md",
  initialFocus,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  size?: "md" | "lg" | "sm";
  initialFocus?: { current: HTMLElement | null };
}) {
  const panelRef = useRef<HTMLDivElement | null>(null);

  // The scroll lock and the first focus belong to the dialog's own lifetime. They must not depend
  // on onClose: the callers pass an inline arrow, so its identity changes on every parent render,
  // and this effect would run again on every keystroke and pull focus back to the first field.
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    (initialFocus?.current ?? panelRef.current)?.focus();
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [initialFocus]);

  // Escape must always reach the current handler, so it keeps an effect of its own.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        ref={panelRef}
        className={`modal-panel modal-panel--${size}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-header">
          <h2 className="modal-title">{title}</h2>
          <button type="button" className="modal-close" onClick={onClose} aria-label="Close">
            <IconClose size={14} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

/** Delete asks for a second click. It names the pipeline and says what stops working. */
function ConfirmDeleteDialog({
  pipeline,
  busy,
  onCancel,
  onConfirm,
}: {
  pipeline: PipelineRecord;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <div className="modal-overlay" onClick={onCancel}>
      <div
        className="modal-panel modal-panel--sm"
        role="alertdialog"
        aria-modal="true"
        aria-label={`Delete ${pipeline.name}`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="confirm-body">
          <div className="confirm-icon">
            <IconDelete size={20} />
          </div>
          <h2 className="confirm-title">Delete this pipeline?</h2>
          <p className="confirm-text">
            <strong>{pipeline.description || pipeline.name}</strong> will be removed permanently.
          </p>
          {pipeline.slug && (
            <p className="confirm-text confirm-text--warn">
              Its endpoint <code>{assistantBaseUrl(pipeline.slug)}</code> stops working immediately. Any
              client pointing at it will fail.
            </p>
          )}
          <p className="confirm-text muted">This cannot be undone.</p>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="btn btn-danger" onClick={onConfirm} disabled={busy}>
            {busy ? "Deleting…" : "Delete pipeline"}
          </button>
        </div>
      </div>
    </div>
  );
}

/** The seven assistant fields. One renderer serves both the create card and the edit modal. */
function PipelineFields({
  draft,
  setDraft,
  products,
  templates,
  guardrails,
  chatModels,
  rerankModels,
  visionModels,
  loadingProducts,
  loadingModels,
  idPrefix,
  onNameRef,
  showErrors,
}: {
  draft: Draft;
  setDraft: (next: Draft) => void;
  products: KnowledgeProduct[];
  templates: PromptTemplate[];
  guardrails: GuardrailsConfig[];
  chatModels: { id: string; label: string }[];
  /** The models the proxy reports with mode `rerank`. */
  rerankModels: { id: string; label: string }[];
  /** The models the proxy reports with mode `vision`, for the page-image strategy. */
  visionModels: { id: string; label: string }[];
  loadingProducts: boolean;
  loadingModels: boolean;
  idPrefix: string;
  onNameRef?: (el: HTMLInputElement | null) => void;
  showErrors: boolean;
}) {
  const product = products.find((p) => p.id === draft.knowledgeProductId) ?? null;
  const strategies = strategiesForDestinations(product?.destinations, product?.modality_mode);
  // The page-image strategy answers from the images, so its model list is the
  // vision-capable one and its reranker is the multimodal one.
  const isImageVision = draft.ragStrategy === "image_vision";
  const isAdaptive = draft.ragStrategy === "adaptive";
  const isSelfRag = draft.ragStrategy === "self_rag";
  const isCorrective = draft.ragStrategy === "corrective";
  const usesRelevanceThreshold = isSelfRag || isCorrective;
  const strategyConfigHint =
    draft.ragStrategy === "adaptive"
      ? "Adaptive RAG routes each question to a direct answer, one retrieval pass, or iterative multi-step retrieval."
      : draft.ragStrategy === "self_rag"
        ? "Self-reflective RAG grades passages before generation, checks grounding, and can revise the answer."
        : draft.ragStrategy === "corrective"
          ? "Corrective RAG grades passages and answers only from the relevant ones, abstaining when none pass."
          : draft.ragStrategy === "image_vision"
            ? "Image Vision RAG reads page images with the multimodal chat model and reranker."
            : draft.ragStrategy === "hybrid"
              ? "Hybrid fuses Qdrant dense and OpenSearch BM25 rankings; both destinations must be enabled."
              : draft.ragStrategy === "lexical"
                ? "Keyword search reads OpenSearch BM25; the retrieval and reranking settings below apply."
                : draft.ragStrategy === "vector"
                  ? "Vector search reads Qdrant dense vectors; the retrieval and reranking settings below apply."
                  : "";
  const modelChoices = isImageVision ? visionModels : chatModels;
  const enabledTypes = enabledRetrievalDestinations(product?.destinations);
  const destinations = (product?.destinations ?? []).filter((d) => enabledTypes.has(d.destination_type));

  const nameError = draft.name.trim().length < 2 ? "The internal name needs at least 2 characters." : null;
  const descriptionError =
    draft.description.trim().length < 8 ? "The description needs at least 8 characters." : null;
  const strategyError = !draft.ragStrategy ? "Choose a RAG strategy." : null;
  const chatModelError = !draft.chatModel ? "Choose a chat model." : null;

  function fieldError(message: string | null, touched: boolean) {
    if (!message || !(showErrors || touched)) return null;
    return <p className="field-hint">{message}</p>;
  }

  function selectProduct(id: string) {
    const next = products.find((p) => p.id === id) ?? null;
    setDraft({
      ...draft,
      knowledgeProductId: id,
      // The old strategy may need a store the new product does not have.
      ragStrategy: strategiesForDestinations(next?.destinations, next?.modality_mode)[0] ?? "",
    });
  }

  return (
    <>
      <label className="field-label" htmlFor={`${idPrefix}-name`}>
        Internal name
      </label>
      <input
        id={`${idPrefix}-name`}
        ref={onNameRef}
        className="input"
        value={draft.name}
        minLength={2}
        required
        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        placeholder="resume-screener"
      />
      {fieldError(nameError, draft.name.length > 0)}

      <label className="field-label" htmlFor={`${idPrefix}-description`}>
        Description
      </label>
      <input
        id={`${idPrefix}-description`}
        className="input"
        value={draft.description}
        minLength={8}
        required
        onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        placeholder="Screens candidate resumes from the Knowledge Store"
      />
      <p className="field-hint">Shown as the assistant&apos;s name in chat.</p>
      {fieldError(descriptionError, draft.description.length > 0)}

      <label className="field-label" htmlFor={`${idPrefix}-product`}>
        Knowledge Product
      </label>
      <select
        id={`${idPrefix}-product`}
        className="input"
        value={draft.knowledgeProductId}
        required
        onChange={(e) => selectProduct(e.target.value)}
      >
        <option value="" disabled>
          Select a product…
        </option>
        {products.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name} — {enabledRetrievalDestinations(p.destinations).size} destinations
          </option>
        ))}
      </select>
      {loadingProducts && <p className="field-hint">Loading knowledge products…</p>}
      {destinations.length > 0 && (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.4rem",
            margin: "0.4rem 0 1rem",
          }}
        >
          {destinations.map((d) => (
            <span key={d.destination_type} style={CHIP_STYLE}>
              {destinationStoreLabel(d) ?? d.destination_type}
            </span>
          ))}
        </div>
      )}

      <label className="field-label" htmlFor={`${idPrefix}-strategy`}>
        RAG Strategy
      </label>
      <select
        id={`${idPrefix}-strategy`}
        className="input"
        value={draft.ragStrategy}
        required
        disabled={strategies.length === 0}
        aria-describedby={`${idPrefix}-strategy-hint`}
        onChange={(e) => setDraft({ ...draft, ragStrategy: e.target.value })}
      >
        <option value="" disabled>
          {draft.knowledgeProductId ? "Select a strategy…" : "Choose a Knowledge Product first"}
        </option>
        {/* Grouped rather than one flat list: the two kinds behave differently,
            and the reason to pick one over the other is not obvious from the name. */}
        {STRATEGY_KINDS.map((kind) => {
          const inGroup = strategies.filter((id) => RAG_STRATEGY_LABELS[id]?.kind === kind);
          if (inGroup.length === 0) return null;
          return (
            <optgroup key={kind} label={RAG_STRATEGY_GROUP_LABELS[kind]}>
              {inGroup.map((id) => (
                <option key={id} value={id}>
                  {RAG_STRATEGY_LABELS[id]?.label ?? id}
                </option>
              ))}
            </optgroup>
          );
        })}
      </select>
      {/* The description is persistent helper text rather than part of the option
          text, so it stays readable after the choice is made. */}
      {strategies.length === 0 ? (
        <p className="field-hint" id={`${idPrefix}-strategy-hint`}>
          {draft.knowledgeProductId
            ? "This product has no enabled retrieval destination. Enable one in the Ingestion Manager."
            : "A Knowledge Product decides the list: each strategy reads a store that product has enabled. Hybrid needs both the vector and the keyword store."}
        </p>
      ) : (
        <>
          <p className="field-hint" id={`${idPrefix}-strategy-hint`}>
            {draft.ragStrategy
              ? RAG_STRATEGY_LABELS[draft.ragStrategy]?.description
              : "Pick where to search, or a reasoning pattern that grades what it found before answering."}
          </p>
          {fieldError(strategyError, strategies.length > 0)}
        </>
      )}

      <label className="field-label" htmlFor={`${idPrefix}-prompt`}>
        Prompt Template
      </label>
      <select
        id={`${idPrefix}-prompt`}
        className="input"
        value={draft.promptTemplateId}
        onChange={(e) => setDraft({ ...draft, promptTemplateId: e.target.value })}
      >
        <option value="">None (default RAG prompt)</option>
        {templates.map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
      </select>
      <p className="field-hint">
        The template is the system message for the answers and the behaviour NeMo Guardrails
        enforces on every turn. It applies whether or not a Guardrails Config is selected.
      </p>

      <label className="field-label" htmlFor={`${idPrefix}-guardrails`}>
        Guardrails Config
      </label>
      <select
        id={`${idPrefix}-guardrails`}
        className="input"
        value={draft.guardrailsConfigId}
        onChange={(e) => setDraft({ ...draft, guardrailsConfigId: e.target.value })}
      >
        <option value="">None</option>
        {guardrails.map((g) => (
          <option key={g.id} value={g.id}>
            {g.name}
            {g.is_active ? "" : " (inactive)"}
          </option>
        ))}
      </select>

      <label className="field-label" htmlFor={`${idPrefix}-model`}>
        {isImageVision ? "Multimodal chat model" : "Chat Model"}
      </label>
      <select
        id={`${idPrefix}-model`}
        className="input mono"
        value={draft.chatModel}
        required
        disabled={loadingModels && modelChoices.length === 0}
        onChange={(e) => setDraft({ ...draft, chatModel: e.target.value })}
      >
        <option value="" disabled>
          {loadingModels && modelChoices.length === 0
            ? "Loading models from LiteLLM…"
            : "Select a model…"}
        </option>
        {modelChoices.map((m) => (
          <option key={m.id} value={m.id}>
            {m.label || m.id}
          </option>
        ))}
      </select>
      {loadingModels && modelChoices.length > 0 && (
        <p className="field-hint">Refreshing models from LiteLLM…</p>
      )}
      {!loadingModels && modelChoices.length === 0 && (
        <p className="field-hint">
          No {isImageVision ? "vision" : "chat"} models were reported by LiteLLM&apos;s{" "}
          <code>/v1/model/info</code>.
        </p>
      )}
      {fieldError(chatModelError, draft.chatModel.length > 0)}
      {isImageVision ? (
        <p className="field-hint">
          This model reads the page images the search returned. The question is embedded with the
          product's own multimodal model, so the question and the pages land in one space.
        </p>
      ) : null}

      <fieldset style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
        <legend className="field-label">Retrieval &amp; reranking</legend>
        <p className="field-hint" style={{ margin: "0 0 0.75rem" }}>
          The search runs first, the reranker reorders what it found, and the answering model
          reads what survives. These values are saved on the pipeline and the assistant endpoint
          uses them on a turn that names none of its own.
        </p>

        <label className="field-label" htmlFor={`${idPrefix}-retrieve-limit`}>
          Retrieval count
        </label>
        <input
          id={`${idPrefix}-retrieve-limit`}
          className="input"
          type="number"
          min={1}
          max={MAX_RETRIEVAL_COUNT}
          required
          value={draft.retrieveLimit}
          aria-describedby={`${idPrefix}-retrieve-limit-hint`}
          onChange={(e) => {
            const nextLimit = Math.min(
              Math.max(parseInt(e.target.value) || 1, 1),
              MAX_RETRIEVAL_COUNT,
            );
            setDraft({
              ...draft,
              retrieveLimit: nextLimit,
              rerankTopK: Math.min(draft.rerankTopK, nextLimit),
            });
          }}
        />
        <p className="field-hint" id={`${idPrefix}-retrieve-limit-hint`}>
          How many chunks the search returns.
        </p>

        <label className="check-row" htmlFor={`${idPrefix}-rerank-enabled`}>
          <input
            id={`${idPrefix}-rerank-enabled`}
            type="checkbox"
            checked={draft.rerankEnabled}
            aria-describedby={`${idPrefix}-rerank-hint`}
            onChange={(e) =>
              setDraft({
                ...draft,
                rerankEnabled: e.target.checked,
                rerankTopK: e.target.checked
                  ? Math.min(draft.rerankTopK, draft.retrieveLimit)
                  : draft.rerankTopK,
              })
            }
          />
          Rerank the retrieved chunks
        </label>
        <p className="field-hint" id={`${idPrefix}-rerank-hint`}>
          A reranker scores every retrieved chunk against the question and puts the best ones
          first. It costs one extra call on every turn.
        </p>

        {/* Progressive disclosure: the count has nothing to select from while reranking is
            off, so the form hides it and states what happens instead. */}
        {draft.rerankEnabled ? (
          <>
            <label className="field-label" htmlFor={`${idPrefix}-rerank-model`}>
              {isImageVision ? "Multimodal reranker model" : "Reranker model"}
            </label>
            <select
              id={`${idPrefix}-rerank-model`}
              className="input mono"
              value={draft.rerankModel}
              aria-describedby={`${idPrefix}-rerank-model-hint`}
              onChange={(e) => setDraft({ ...draft, rerankModel: e.target.value })}
            >
              <option value="">Service default</option>
              {rerankModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label || m.id}
                </option>
              ))}
            </select>
            <p className="field-hint" id={`${idPrefix}-rerank-model-hint`}>
              {rerankModels.length === 0
                ? "The LiteLLM proxy serves no rerank model, so the deployment's own reranker applies."
                : isImageVision
                  ? "A multimodal reranker scores the page images themselves against the question. Service default is the deployment's reranker."
                  : "Which model reorders the chunks. Service default is the deployment's reranker."}
            </p>

            <label className="field-label" htmlFor={`${idPrefix}-rerank-top-k`}>
              Rerank count
            </label>
            <input
              id={`${idPrefix}-rerank-top-k`}
              className="input"
              type="number"
              min={1}
              max={Math.min(draft.retrieveLimit, MAX_RERANK_COUNT)}
              required
              value={draft.rerankTopK}
              aria-describedby={`${idPrefix}-rerank-top-k-hint`}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  rerankTopK: Math.min(
                    Math.max(parseInt(e.target.value) || 1, 1),
                    Math.min(draft.retrieveLimit, MAX_RERANK_COUNT),
                  ),
                })
              }
            />
            <p className="field-hint" id={`${idPrefix}-rerank-top-k-hint`}>
              How many of the retrieved chunks reach the chat model after reranking. At most the
              retrieval count.
            </p>
          </>
        ) : (
          <p className="field-hint">
            Reranking is off, so all {draft.retrieveLimit} retrieved chunks reach the chat model.
          </p>
        )}
      </fieldset>

      {draft.ragStrategy && (
        <fieldset style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
          <legend className="field-label">Strategy configuration</legend>
          <p className="field-hint" style={{ margin: "0 0 0.75rem" }}>
            {strategyConfigHint}
          </p>
          {usesRelevanceThreshold && (
            <div>
              <label className="field-label" htmlFor={`${idPrefix}-relevance-threshold`}>
                Relevance threshold
              </label>
              <input
                id={`${idPrefix}-relevance-threshold`}
                className="input"
                type="number"
                min={0}
                max={1}
                step={0.05}
                placeholder="Service default (0.5)"
                value={draft.strategyConfig.relevanceThreshold ?? ""}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    strategyConfig: {
                      ...draft.strategyConfig,
                      relevanceThreshold:
                        e.target.value === "" ? null : Number(e.target.value),
                    },
                  })
                }
              />
              <p className="field-hint">
                Passages scoring below this are dropped before the answer is written. Leave blank
                to use the deployment default.
              </p>
            </div>
          )}
          {isSelfRag && (
            <div>
              <label className="field-label" htmlFor={`${idPrefix}-self-rag-revisions`}>
                Maximum grounding revisions
              </label>
              <input
                id={`${idPrefix}-self-rag-revisions`}
                className="input"
                type="number"
                min={1}
                max={3}
                required
                value={draft.strategyConfig.selfRagMaxRevisions}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    strategyConfig: {
                      ...draft.strategyConfig,
                      selfRagMaxRevisions: parseInt(e.target.value) || 1,
                    },
                  })
                }
              />
              <p className="field-hint">
                How many times a self-reflective answer may be rewritten when the grounding check
                returns UNGROUNDED.
              </p>
            </div>
          )}
          {isAdaptive && (
            <>
              <div>
                <label className="field-label" htmlFor={`${idPrefix}-adaptive-router-model`}>
                  Adaptive router model
                </label>
                <select
                  id={`${idPrefix}-adaptive-router-model`}
                  className="input mono"
                  value={draft.strategyConfig.adaptiveRouterModel}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      strategyConfig: {
                        ...draft.strategyConfig,
                        adaptiveRouterModel: e.target.value,
                      },
                    })
                  }
                >
                  <option value="">Same as chat model</option>
                  {draft.strategyConfig.adaptiveRouterModel &&
                    !chatModels.some(
                      (m) => m.id === draft.strategyConfig.adaptiveRouterModel,
                    ) && (
                      <option value={draft.strategyConfig.adaptiveRouterModel}>
                        {draft.strategyConfig.adaptiveRouterModel} (existing)
                      </option>
                    )}
                  {chatModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label || m.id}
                    </option>
                  ))}
                </select>
                <p className="field-hint">
                  Model that classifies query complexity before retrieval. Leave on the pipeline
                  chat model unless you want a cheaper or faster router.
                </p>
              </div>
              <div>
                <label className="field-label" htmlFor={`${idPrefix}-adaptive-rounds`}>
                  Maximum retrieval rounds
                </label>
                <input
                  id={`${idPrefix}-adaptive-rounds`}
                  className="input"
                  type="number"
                  min={1}
                  max={4}
                  required
                  value={draft.strategyConfig.adaptiveMaxRetrievalRounds}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      strategyConfig: {
                        ...draft.strategyConfig,
                        adaptiveMaxRetrievalRounds: parseInt(e.target.value) || 2,
                      },
                    })
                  }
                />
                <p className="field-hint">
                  First retrieval pass plus follow-up passes for multi-step queries. Set to 1 to
                  disable iterative retrieval while keeping the route classifier.
                </p>
              </div>
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  marginTop: "0.75rem",
                  fontSize: "0.85rem",
                }}
              >
                <input
                  type="checkbox"
                  checked={draft.strategyConfig.adaptiveAllowDirectAnswer}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      strategyConfig: {
                        ...draft.strategyConfig,
                        adaptiveAllowDirectAnswer: e.target.checked,
                      },
                    })
                  }
                />
                Allow direct answers for simple or conversational questions
              </label>
              <p className="field-hint">
                When off, every question goes through retrieval. Direct answers skip retrieval and
                return no sources.
              </p>
            </>
          )}
        </fieldset>
      )}

      <fieldset style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
        <legend className="field-label">Model settings</legend>
        <p className="field-hint" style={{ margin: "0 0 0.75rem" }}>
          These values are saved on the pipeline. The Chat page can override them for a test
          without saving.
        </p>
        {/* The sampler's top_k is dropped here. It is not an OpenAI parameter, so it
            changes nothing for the models this app calls, and it is not the count of
            chunks that reach the prompt — that is the rerank count above. The Chat
            page keeps the field, for a model that does sample. */}
        {MODEL_SETTING_FIELDS.filter((field) => field.key !== "top_k").map((field) => (
          <div key={field.key}>
            <label className="field-label" htmlFor={`${idPrefix}-${field.key}`}>
              {field.label}
            </label>
            <input
              id={`${idPrefix}-${field.key}`}
              className="input"
              type="number"
              min={field.min}
              max={field.max}
              step={field.step}
              value={draft.model_settings[field.key] ?? ""}
              onChange={(e) => {
                const next = { ...draft.model_settings };
                // An empty box means "let the service default apply".
                next[field.key] = e.target.value === "" ? null : Number(e.target.value);
                setDraft({ ...draft, model_settings: next });
              }}
            />
            <p className="field-hint">{field.hint}</p>
          </div>
        ))}
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => setDraft({ ...draft, model_settings: { ...DEFAULT_MODEL_SETTINGS } })}
        >
          <IconRefresh size={12} />
          Reset to defaults
        </button>
      </fieldset>
    </>
  );
}

export default function PipelinesPage() {
  const [pipelines, setPipelines] = useState<PipelineRecord[]>([]);
  const [products, setProducts] = useState<KnowledgeProduct[]>([]);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  /** Active prompt templates for the Knowledge Product in each open pipeline form. */
  const [createTemplates, setCreateTemplates] = useState<PromptTemplate[]>([]);
  const [editTemplates, setEditTemplates] = useState<PromptTemplate[]>([]);
  const [createGuardrails, setCreateGuardrails] = useState<GuardrailsConfig[]>([]);
  const [editGuardrails, setEditGuardrails] = useState<GuardrailsConfig[]>([]);
  const [guardrails, setGuardrails] = useState<GuardrailsConfig[]>([]);
  const [chatModels, setChatModels] = useState<{ id: string; label: string }[]>([]);
  /** The proxy's rerank models, for the pipeline's reranker picker. */
  const [rerankModels, setRerankModels] = useState<{ id: string; label: string }[]>([]);
  // The models the proxy reports with mode `vision`, for the page-image strategy.
  const [visionModels, setVisionModels] = useState<{ id: string; label: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingModels, setLoadingModels] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [showCreate, setShowCreate] = useState(false);
  const [viewing, setViewing] = useState<PipelineRecord | null>(null);

  const [editing, setEditing] = useState<PipelineRecord | null>(null);
  const [editDraft, setEditDraft] = useState<Draft>(EMPTY_DRAFT);
  const [editShowErrors, setEditShowErrors] = useState(false);
  const [savingEdit, setSavingEdit] = useState(false);

  const [deleting, setDeleting] = useState<PipelineRecord | null>(null);
  const [deletingBusy, setDeletingBusy] = useState(false);
  const createNameRef = useRef<HTMLInputElement | null>(null);
  const editNameRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    // One failed call must not blank the page, so every call keeps its own fallback.
    let firstError: unknown;
    const capture = <T,>(promise: Promise<T>, fallback: T): Promise<T> =>
      promise.catch((err) => {
        if (firstError === undefined) firstError = err;
        return fallback;
      });

    const [pipes, prods, tpls, grds, models, rerankers, vision] = await Promise.all([
      capture(listPipelines(), [] as PipelineRecord[]),
      capture(listKnowledgeProducts(), [] as KnowledgeProduct[]),
      capture(listPromptTemplates(), { count: 0, items: [] as PromptTemplate[] }),
      capture(listGuardrailsConfigs(), { count: 0, items: [] as GuardrailsConfig[] }),
      capture(getLiteLLMModels("chat"), [] as { id: string; label: string }[]),
      capture(getLiteLLMModels("rerank"), [] as { id: string; label: string }[]),
      capture(getLiteLLMModels("vision"), [] as { id: string; label: string }[]),
    ]);

    setPipelines(pipes);
    setProducts(prods);
    setTemplates(tpls.items ?? []);
    setGuardrails(grds.items ?? []);
    setChatModels(models);
    setRerankModels(rerankers);
    setVisionModels(vision);
    setError(firstError === undefined ? null : describeError(firstError));
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const refreshModelCatalog = useCallback(async () => {
    setLoadingModels(true);
    try {
      const [chat, rerank, vision] = await Promise.all([
        getLiteLLMModels("chat", true),
        getLiteLLMModels("rerank", true),
        getLiteLLMModels("vision", true),
      ]);
      setChatModels(chat);
      setRerankModels(rerank);
      setVisionModels(vision);
      return { chat, rerank, vision };
    } catch (err) {
      setFormError(describeError(err));
      return null;
    } finally {
      setLoadingModels(false);
    }
  }, []);

  useEffect(() => {
    if (!showCreate || !draft.knowledgeProductId) {
      setCreateTemplates([]);
      return;
    }
    let alive = true;
    void listPromptTemplates(draft.knowledgeProductId)
      .then((res) => {
        if (alive) setCreateTemplates(res.items ?? []);
      })
      .catch(() => {
        if (alive) setCreateTemplates([]);
      });
    return () => {
      alive = false;
    };
  }, [showCreate, draft.knowledgeProductId]);

  useEffect(() => {
    if (!editing || !editDraft.knowledgeProductId) {
      setEditTemplates([]);
      return;
    }
    let alive = true;
    void listPromptTemplates(editDraft.knowledgeProductId)
      .then((res) => {
        if (alive) setEditTemplates(res.items ?? []);
      })
      .catch(() => {
        if (alive) setEditTemplates([]);
      });
    return () => {
      alive = false;
    };
  }, [editing, editDraft.knowledgeProductId]);

  useEffect(() => {
    if (!showCreate || !draft.knowledgeProductId) {
      setCreateGuardrails([]);
      return;
    }
    let alive = true;
    void listGuardrailsConfigs(false, draft.knowledgeProductId)
      .then((res) => {
        if (alive) setCreateGuardrails(res.items ?? []);
      })
      .catch(() => {
        if (alive) setCreateGuardrails([]);
      });
    return () => {
      alive = false;
    };
  }, [showCreate, draft.knowledgeProductId]);

  useEffect(() => {
    if (!editing || !editDraft.knowledgeProductId) {
      setEditGuardrails([]);
      return;
    }
    let alive = true;
    void listGuardrailsConfigs(false, editDraft.knowledgeProductId)
      .then((res) => {
        if (alive) setEditGuardrails(res.items ?? []);
      })
      .catch(() => {
        if (alive) setEditGuardrails([]);
      });
    return () => {
      alive = false;
    };
  }, [editing, editDraft.knowledgeProductId]);

  // Escape and initial focus are the Modal's job now, so no per-dialog listener lives here.
  const eligibleProducts = useMemo(
    () => products.filter((p) => enabledRetrievalDestinations(p.destinations).size > 0),
    [products],
  );

  /** Newest first, so a pipeline created a moment ago is the first card in the grid. */
  const sortedPipelines = useMemo(
    () =>
      [...pipelines].sort(
        (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
      ),
    [pipelines],
  );

  const viewingStoreDestinations = (viewing?.knowledge_product?.destinations ?? []).filter((d) =>
    enabledRetrievalDestinations([d]).has(d.destination_type),
  );
  const viewingMemory = sessionMemoryFor(viewing?.knowledge_product?.destinations);

  const canCreate =
    draft.name.trim().length >= 2 &&
    draft.description.trim().length >= 8 &&
    draft.knowledgeProductId.length > 0 &&
    draft.ragStrategy.length > 0 &&
    draft.chatModel.length > 0 &&
    countsValid(draft);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    setShowErrors(true);
    if (!canCreate) return;
    setSubmitting(true);
    setFormError(null);
    try {
      const product = products.find((p) => p.id === draft.knowledgeProductId) ?? null;
      const body: CreatePipelineRequest = {
        name: draft.name.trim(),
        description: draft.description.trim(),
        knowledge_product_id: draft.knowledgeProductId,
        rag_strategy: draft.ragStrategy,
        chat_model: draft.chatModel,
        retrieve_limit: draft.retrieveLimit,
        rerank_enabled: draft.rerankEnabled,
        rerank_top_k: draft.rerankTopK,
        // null, not "": the backend reads a null as "no model pinned", which is
        // what "Service default" means.
        rerank_model: draft.rerankModel || null,
        prompt_template_id: draft.promptTemplateId || null,
        guardrails_config_id: draft.guardrailsConfigId || null,
        model_settings: draft.model_settings,
        strategy_config: strategyConfigPayload(draft.strategyConfig),
        embedding_model: productEmbeddingModel(product),
      };
      await createPipeline(body);
      setDraft(EMPTY_DRAFT);
      setShowErrors(false);
      // The card appears in the grid; the dialog closes. The endpoint is one click away on it.
      setShowCreate(false);
      await load();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setSubmitting(false);
    }
  }

  function openCreate() {
    // The picker opens on a model the proxy actually serves, when it serves one.
    setDraft({ ...EMPTY_DRAFT, rerankModel: rerankModels[0]?.id ?? "" });
    setShowErrors(false);
    setFormError(null);
    setShowCreate(true);
    // Re-read /v1/model/info when the dialog opens, so models added in LiteLLM since
    // the page mounted appear without a reload.
    void refreshModelCatalog().then((catalog) => {
      if (!catalog) return;
      setDraft((prev) =>
        prev.rerankModel ? prev : { ...prev, rerankModel: catalog.rerank[0]?.id ?? "" },
      );
    });
  }

  function openEdit(pipeline: PipelineRecord) {
    setEditDraft({
      name: pipeline.name,
      description: pipeline.description,
      knowledgeProductId: pipeline.knowledge_product?.id ?? pipeline.knowledge_product_id ?? "",
      ragStrategy: pipeline.rag_strategy,
      promptTemplateId: pipeline.prompt_template_id ?? "",
      guardrailsConfigId: pipeline.guardrails_config_id ?? "",
      chatModel: pipeline.chat_model ?? "",
      // A record written before these columns existed reads as null here, so every
      // field falls back on the same default the API uses.
      retrieveLimit: pipeline.retrieve_limit ?? 20,
      rerankEnabled: pipeline.rerank_enabled ?? true,
      rerankTopK: pipeline.rerank_top_k ?? 5,
      // Empty means the record pins no model, so the deployment's reranker applies.
      rerankModel: pipeline.rerank_model ?? "",
      // A saved record may omit a knob or hold null, so every box falls back on the default.
      model_settings: {
        temperature: pipeline.model_settings?.temperature ?? DEFAULT_MODEL_SETTINGS.temperature,
        top_p: pipeline.model_settings?.top_p ?? DEFAULT_MODEL_SETTINGS.top_p,
        top_k: pipeline.model_settings?.top_k ?? DEFAULT_MODEL_SETTINGS.top_k,
        max_tokens: pipeline.model_settings?.max_tokens ?? DEFAULT_MODEL_SETTINGS.max_tokens,
      },
      strategyConfig: {
        relevanceThreshold: pipeline.strategy_config?.relevance_threshold ?? null,
        selfRagMaxRevisions: pipeline.strategy_config?.self_rag_max_revisions ?? 1,
        adaptiveMaxRetrievalRounds:
          pipeline.strategy_config?.adaptive_max_retrieval_rounds ?? 2,
        adaptiveAllowDirectAnswer:
          pipeline.strategy_config?.adaptive_allow_direct_answer ?? true,
        adaptiveRouterModel: pipeline.strategy_config?.adaptive_router_model ?? "",
      },
    });
    setEditShowErrors(false);
    setFormError(null);
    setViewing(null);
    setEditing(pipeline);
    void refreshModelCatalog();
  }

  function closeEdit() {
    setEditing(null);
    setFormError(null);
  }

  async function handleEditSubmit(e: FormEvent) {
    e.preventDefault();
    if (!editing) return;
    setEditShowErrors(true);
    const product = products.find((p) => p.id === editDraft.knowledgeProductId) ?? null;
    const complete =
      editDraft.name.trim().length >= 2 &&
      editDraft.description.trim().length >= 8 &&
      editDraft.knowledgeProductId.length > 0 &&
      editDraft.ragStrategy.length > 0 &&
      editDraft.chatModel.length > 0 &&
      countsValid(editDraft);
    if (!complete) return;
    setSavingEdit(true);
    setFormError(null);
    try {
      const body: PipelinePatchRequest = {
        name: editDraft.name.trim(),
        description: editDraft.description.trim(),
        embedding_model: productEmbeddingModel(product),
        rag_strategy: editDraft.ragStrategy,
        chat_model: editDraft.chatModel,
        retrieve_limit: editDraft.retrieveLimit,
        rerank_enabled: editDraft.rerankEnabled,
        rerank_top_k: editDraft.rerankTopK,
        // An explicit null clears a pinned model, which is how the form returns a
        // pipeline to the deployment's reranker.
        rerank_model: editDraft.rerankModel || null,
        knowledge_product_id: editDraft.knowledgeProductId,
        // null, not undefined: the backend reads a present null as "detach".
        prompt_template_id: editDraft.promptTemplateId || null,
        guardrails_config_id: editDraft.guardrailsConfigId || null,
        model_settings: editDraft.model_settings,
        strategy_config: strategyConfigPayload(editDraft.strategyConfig),
      };
      await updatePipeline(editing.id, body);
      closeEdit();
      await load();
    } catch (err) {
      setFormError(describeError(err));
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleDelete(pipeline: PipelineRecord) {
    setDeletingBusy(true);
    try {
      await deletePipeline(pipeline.id);
      setDeleting(null);
      setViewing(null);
      await load();
    } catch (err) {
      setDeleting(null);
      setError(describeError(err));
    } finally {
      setDeletingBusy(false);
    }
  }

  return (
    <div className="page">
      <PageHeader
        title="Pipelines"
        description="A pipeline is a chat assistant: one Knowledge Product, one RAG strategy, one chat model, plus an optional prompt template and guardrails config."
        breadcrumbs={[{ label: "Overview", to: "/" }, { label: "Pipelines" }]}
        actions={
          <div className="header-actions">
            <button type="button" className="btn btn-primary" onClick={openCreate}>
              <IconPlus size={14} />
              Create Pipeline
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => load()}
              disabled={loading}
            >
              <IconRefresh size={14} />
              Refresh
            </button>
          </div>
        }
      />

      {error && <div className="alert alert-error">{error}</div>}

      <div className="stats-overview-grid" style={{ marginBottom: "1.5rem" }}>
        <div className="stats-overview-card">
          <div>
            <div className="stats-overview-label">Total Pipelines</div>
            <div className="stats-overview-value">{pipelines.length}</div>
            <div className="stats-overview-subtext">Every assistant with its own endpoint</div>
          </div>
          <div className="stats-overview-icon stats-icon--blue">
            <IconPipeline size={22} />
          </div>
        </div>

        <div className="stats-overview-card">
          <div>
            <div className="stats-overview-label">With Guardrails</div>
            <div className="stats-overview-value">
              {pipelines.filter((p) => p.guardrails_config_id).length}
            </div>
            <div className="stats-overview-subtext">Answers pass a guardrails config first</div>
          </div>
          <div className="stats-overview-icon stats-icon--green">
            <IconGuardrails size={22} />
          </div>
        </div>

        <div className="stats-overview-card">
          <div>
            <div className="stats-overview-label">With Prompt Templates</div>
            <div className="stats-overview-value">
              {pipelines.filter((p) => p.prompt_template_id).length}
            </div>
            <div className="stats-overview-subtext">The template is the system message</div>
          </div>
          <div className="stats-overview-icon stats-icon--purple">
            <IconPrompts size={22} />
          </div>
        </div>
      </div>

      {loading ? (
        <p className="panel-empty muted">Loading pipelines…</p>
      ) : sortedPipelines.length === 0 ? (
        <div className="panel-empty">
          No pipelines yet. Select <strong>Create Pipeline</strong> to build one.
        </div>
      ) : (
        <div className="pipeline-cards">
          {sortedPipelines.map((p) => (
            <article
              key={p.id}
              className="pipeline-card"
              role="button"
              tabIndex={0}
              aria-label={`Open ${p.name}`}
              onClick={() => setViewing(p)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  setViewing(p);
                }
              }}
            >
              <div className="pipeline-card-head">
                <h3 className="pipeline-card-name">{p.name}</h3>
                <span className="pipeline-card-strategy">
                  {RAG_STRATEGY_LABELS[p.rag_strategy]?.label ?? p.rag_strategy}
                </span>
              </div>

              <p className="pipeline-card-desc">{p.description}</p>

              <dl className="pipeline-card-meta">
                <div>
                  <dt>Knowledge Product</dt>
                  <dd>{p.knowledge_product?.name ?? "—"}</dd>
                </div>
                <div>
                  <dt>Chat model</dt>
                  <dd className="mono">{p.chat_model ?? "—"}</dd>
                </div>
              </dl>

              <div className="pipeline-card-chips">
                <span className="pipeline-chip">
                  {templates.find((t) => t.id === p.prompt_template_id)?.name ?? "No prompt"}
                </span>
                <span className="pipeline-chip">
                  {guardrails.find((g) => g.id === p.guardrails_config_id)?.name ?? "No guardrails"}
                </span>
                {sessionMemoryFor(p.knowledge_product?.destinations).enabled && (
                  <span className="pipeline-chip pipeline-chip--memory">Memory</span>
                )}
              </div>

              <div className="pipeline-card-endpoint">
                {p.slug ? (
                  <>
                    <span className="pipeline-card-endpoint-label">Endpoint</span>
                    <code>{assistantBaseUrl(p.slug)}</code>
                  </>
                ) : (
                  <span className="muted">No endpoint. This is a legacy ingestion pipeline.</span>
                )}
              </div>

              <div className="pipeline-card-actions">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={(event) => {
                    event.stopPropagation();
                    setViewing(p);
                  }}
                >
                  View
                </button>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={(event) => {
                    event.stopPropagation();
                    setDeleting(p);
                  }}
                  aria-label={`Delete ${p.name}`}
                >
                  <IconDelete size={12} />
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {!loading && eligibleProducts.length === 0 && (
        <div className="panel-empty">
          No Knowledge Product has an enabled retrieval destination yet.{" "}
          <a href={INGESTION_KNOWLEDGE_STORE_URL} target="_blank" rel="noreferrer">
            Open the Knowledge Store
          </a>
          .
        </div>
      )}

      {showCreate && (
        <Modal
          title="Create pipeline"
          size="lg"
          onClose={() => setShowCreate(false)}
          initialFocus={createNameRef}
          footer={
            <>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreate(false)}>
                Cancel
              </button>
              <button
                type="submit"
                form="create-pipeline-form"
                className="btn btn-primary"
                disabled={loading || submitting || !canCreate}
              >
                {submitting ? "Creating…" : "Create Pipeline"}
              </button>
            </>
          }
        >
          <form id="create-pipeline-form" className="pipeline-form" onSubmit={handleCreate}>
            <fieldset
              disabled={loading || submitting}
              style={{ border: 0, margin: 0, minWidth: 0 }}
            >
              <PipelineFields
                draft={draft}
                setDraft={setDraft}
                products={eligibleProducts}
                templates={createTemplates}
                guardrails={createGuardrails}
                chatModels={chatModels}
                rerankModels={rerankModels}
                visionModels={visionModels}
                loadingProducts={loading}
                loadingModels={loadingModels}
                idPrefix="create"
                showErrors={showErrors}
                onNameRef={(el) => {
                  createNameRef.current = el;
                }}
              />
            </fieldset>
            {formError && <div className="alert alert-error">{formError}</div>}
          </form>
        </Modal>
      )}

      {viewing && (
        <Modal
          title={viewing.name}
          size="lg"
          onClose={() => setViewing(null)}
          footer={
            <>
              <button type="button" className="btn btn-danger" onClick={() => setDeleting(viewing)}>
                <IconDelete size={12} />
                Delete
              </button>
              <span className="modal-spacer" />
              <Link to="/chat" className="btn btn-secondary">
                Open in Chat
              </Link>
              <button type="button" className="btn btn-secondary" onClick={() => setViewing(null)}>
                Close
              </button>
              <button type="button" className="btn btn-primary" onClick={() => openEdit(viewing)}>
                <IconEdit size={12} />
                Edit configuration
              </button>
            </>
          }
        >
          <p className="view-desc">{viewing.description}</p>

          <section className="view-section">
            <h3 className="view-section-title">Endpoint</h3>
            {viewing.slug ? (
              <>
                <EndpointRow
                  label="OpenAI-compatible base URL"
                  url={assistantBaseUrl(viewing.slug)}
                  hint="Point an OpenAI client's base_url here."
                />
                <EndpointRow label="Native chat URL" url={assistantChatUrl(viewing.slug)} />
              </>
            ) : (
              <p className="muted">
                No endpoint. This is a legacy ingestion pipeline, which the assistant routes do not serve.
              </p>
            )}
          </section>

          <section className="view-section">
            <h3 className="view-section-title">Session memory</h3>
            {viewingMemory.enabled ? (
              <>
                <p className="view-note">
                  This assistant remembers what you send under one <code>session_id</code>. Send the
                  same id on the next turn and it sees the earlier exchange, including a follow-up
                  that only makes sense in context. The memory clears when you call the end endpoint,
                  or after{" "}
                  {viewingMemory.ttlSeconds
                    ? `${Math.round(viewingMemory.ttlSeconds / 3600)} hours`
                    : "its TTL"}{" "}
                  without a turn.
                </p>
                {viewing.slug && (
                  <>
                    <EndpointRow
                      label="Read a session"
                      url={assistantSessionUrl(viewing.slug)}
                      hint="GET, replace {session_id}. Reports the turns this assistant remembers."
                    />
                    <EndpointRow
                      label="End a session"
                      url={assistantSessionUrl(viewing.slug)}
                      hint="DELETE, replace {session_id}. Clears the memory. Safe to retry."
                    />
                  </>
                )}
              </>
            ) : (
              <p className="muted">
                Session memory is off. This Knowledge Product has no enabled Redis destination, so
                each turn is answered on its own. Enable the Redis destination in the Ingestion
                Manager to give the assistant a conversation.
              </p>
            )}
          </section>

          <section className="view-section">
            <h3 className="view-section-title">Configuration</h3>
            <dl className="view-grid">
              <div>
                <dt>Knowledge Product</dt>
                <dd>
                  {viewing.knowledge_product ? (
                    <span className="view-product">
                      {viewing.knowledge_product.name}
                      <StatusBadge status={viewing.knowledge_product.status} />
                    </span>
                  ) : (
                    "—"
                  )}
                </dd>
              </div>
              <div>
                <dt>RAG strategy</dt>
                <dd>{RAG_STRATEGY_LABELS[viewing.rag_strategy]?.label ?? viewing.rag_strategy}</dd>
              </div>
              <div>
                <dt>Chat model</dt>
                <dd className="mono">{viewing.chat_model ?? "—"}</dd>
              </div>
              <div>
                <dt>Retrieval</dt>
                <dd>
                  {viewing.retrieve_limit} chunks read ·{" "}
                  {viewing.rerank_enabled
                    ? `rerank on (${viewing.rerank_model || "service default"}), top ${
                        viewing.rerank_top_k
                      } reach the model`
                    : "rerank off, all of them reach the model"}
                </dd>
              </div>
              <div>
                <dt>Prompt template</dt>
                <dd>
                  {templates.find((t) => t.id === viewing.prompt_template_id)?.name ?? "No prompt"}
                </dd>
              </div>
              <div>
                <dt>Guardrails config</dt>
                <dd>
                  {guardrails.find((g) => g.id === viewing.guardrails_config_id)?.name ??
                    "No guardrails"}
                </dd>
              </div>
              <div>
                <dt>Created</dt>
                <dd>{new Date(viewing.created_at).toLocaleString()}</dd>
              </div>
              <div>
                <dt>Updated</dt>
                <dd>{new Date(viewing.updated_at).toLocaleString()}</dd>
              </div>
            </dl>
          </section>

          <section className="view-section">
            <h3 className="view-section-title">Stores read</h3>
            {viewingStoreDestinations.length === 0 ? (
              <p className="field-hint">No enabled retrieval destination.</p>
            ) : (
              <ul className="view-stores">
                {viewingStoreDestinations.map((d) => {
                  const store = destinationStoreLabel(d) ?? d.destination_type;
                  const table = d.config?.table_name as string | undefined;
                  return (
                    <li key={d.destination_type}>
                      <span className="view-store-kind">{d.destination_type}</span>
                      <code>
                        {store}
                        {table ? `.${table}` : ""}
                      </code>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </Modal>
      )}

      {editing && (
        <Modal
          title="Edit pipeline"
          size="lg"
          onClose={closeEdit}
          initialFocus={editNameRef}
          footer={
            <>
              <button type="button" className="btn btn-secondary" onClick={closeEdit}>
                Cancel
              </button>
              <button
                type="submit"
                form="edit-pipeline-form"
                className="btn btn-primary"
                disabled={savingEdit}
              >
                {savingEdit ? "Saving…" : "Save changes"}
              </button>
            </>
          }
        >
          <form id="edit-pipeline-form" className="pipeline-form" onSubmit={handleEditSubmit}>
            <PipelineFields
              draft={editDraft}
              setDraft={setEditDraft}
              products={eligibleProducts}
              templates={editTemplates}
              guardrails={editGuardrails}
              chatModels={chatModels}
              rerankModels={rerankModels}
              visionModels={visionModels}
              loadingProducts={loading}
              loadingModels={loadingModels}
              idPrefix="edit"
              showErrors={editShowErrors}
              onNameRef={(el) => {
                editNameRef.current = el;
              }}
            />
            {formError && <div className="alert alert-error">{formError}</div>}
          </form>
        </Modal>
      )}

      {deleting && (
        <ConfirmDeleteDialog
          pipeline={deleting}
          busy={deletingBusy}
          onCancel={() => setDeleting(null)}
          onConfirm={() => void handleDelete(deleting)}
        />
      )}
    </div>
  );
}
