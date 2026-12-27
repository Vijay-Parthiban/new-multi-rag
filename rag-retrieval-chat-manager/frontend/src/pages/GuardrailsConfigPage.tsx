import { useEffect, useState, useCallback, useMemo, useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import ArchivedLink from "../components/ArchivedLink";
import { IconEdit, IconGuardrails, IconPlus, IconRefresh, IconTrash } from "../components/Icons";
import StatusBadge from "../components/StatusBadge";
import {
    GuardLibrary,
    GuardLibraryDetail,
    GuardLibraryVersion,
    GuardConfigSnapshot,
    GuardVersionDetail,
    GuardConfigDiff,
    GuardVersionDiff,
    GuardrailsConfig,
    GuardrailsSettings,
    GuardOption,
    GuardParam,
    GuardItemOption,
    OnFailOption,
    KnowledgeProduct,
    listAvailableGuards,
    listGuardOnFailOptions,
    listGuardrailsConfigs,
    listKnowledgeProducts,
    listGuardLibraries,
    createGuardLibrary,
    getGuardLibrary,
    getGuardLibraryVersion,
    createGuardLibraryVersion,
    activateGuardLibraryVersion,
    diffGuardLibraryVersions,
    createGuardLibraryConfig,
    updateGuardLibraryConfig,
    deleteGuardLibraryConfig,
    getLiteLLMModels,
} from "../api";
import { formatRelativeTime } from "../utils/format";

const MODES = [
    { id: "input", label: "Input Only" },
    { id: "output", label: "Output Only" },
    { id: "both", label: "Both" },
] as const;

/** The service's judge model. The catalog's help text names the same one, and an empty Judge
 *  model follows it, so the select shows it as the selected default without pinning it. */
const DEFAULT_JUDGE_MODEL = "og-muse-ember-1.1";

function describeError(err: unknown): string {
    if (err && typeof err === "object" && "code" in err && "message" in err) {
        return `${String(err.code)}: ${String(err.message)}`;
    }
    return err instanceof Error ? err.message : String(err);
}

function shortSha(sha: string): string {
    return sha.slice(0, 7);
}

interface ItemPickerProps {
    label: string;
    selected: string[];
    options: GuardItemOption[];
    allowCustom?: boolean;
    /** Free-text keywords only — same list UI, no option chips or typeahead matches. */
    freeText?: boolean;
    placeholder: string;
    onChange: (next: string[]) => void;
}

function ItemPicker({
    label,
    selected,
    options,
    allowCustom = false,
    freeText = false,
    placeholder,
    onChange,
}: ItemPickerProps) {
    const [adding, setAdding] = useState(false);
    const [query, setQuery] = useState("");
    const [highlight, setHighlight] = useState(0);
    const inputRef = useRef<HTMLInputElement>(null);
    const boxRef = useRef<HTMLDivElement>(null);
    const showMatches = !freeText && options.length > 0;

    const optionById = useMemo(() => {
        const map = new Map<string, GuardItemOption>();
        for (const o of options) map.set(o.id, o);
        return map;
    }, [options]);

    const matches = useMemo(() => {
        if (!showMatches) return [];
        const q = query.trim().toLowerCase();
        return options.filter((o) => {
            if (selected.includes(o.id)) return false;
            if (!q) return true;
            return o.label.toLowerCase().includes(q) || o.id.toLowerCase().includes(q);
        });
    }, [options, selected, query, showMatches]);

    useEffect(() => {
        if (adding) inputRef.current?.focus();
    }, [adding]);

    useEffect(() => {
        setHighlight(0);
    }, [query, adding]);

    useEffect(() => {
        if (!adding) return;
        const onDocClick = (e: MouseEvent) => {
            if (boxRef.current && !boxRef.current.contains(e.target as Node)) {
                setAdding(false);
                setQuery("");
            }
        };
        document.addEventListener("mousedown", onDocClick);
        return () => document.removeEventListener("mousedown", onDocClick);
    }, [adding]);

    const addItem = (id: string) => {
        let value = id.trim();
        if (!value) return;
        if (freeText) value = value.toLowerCase();
        const exists = selected.some((s) => s.toLowerCase() === value.toLowerCase());
        if (exists) return;
        onChange([...selected, value]);
        setQuery("");
        setHighlight(0);
        inputRef.current?.focus();
    };

    const removeItem = (id: string) => {
        onChange(selected.filter((s) => s !== id));
    };

    const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
        if (showMatches && e.key === "ArrowDown") {
            e.preventDefault();
            setHighlight((h) => Math.min(h + 1, Math.max(0, matches.length - 1)));
        } else if (showMatches && e.key === "ArrowUp") {
            e.preventDefault();
            setHighlight((h) => Math.max(h - 1, 0));
        } else if (e.key === "Enter") {
            e.preventDefault();
            if (showMatches && matches[highlight]) {
                addItem(matches[highlight].id);
            } else if ((allowCustom || freeText) && query.trim()) {
                addItem(query);
            }
        } else if (e.key === "Escape") {
            setAdding(false);
            setQuery("");
        }
    };

    const remaining = options.filter((o) => !selected.includes(o.id));
    const quickPicks = showMatches ? remaining.slice(0, 8) : [];

    return (
        <div className="gr-item-picker">
            <div className="gr-item-picker-label">{label}</div>

            {selected.length > 0 && (
                <div className="gr-selected-tags">
                    {selected.map((id) => (
                        <span key={id} className="gr-selected-tag">
                            {optionById.get(id)?.label || id}
                            <button
                                type="button"
                                className="gr-tag-remove"
                                onClick={() => removeItem(id)}
                                aria-label={`Remove ${id}`}
                            >
                                ×
                            </button>
                        </span>
                    ))}
                </div>
            )}

            {quickPicks.length > 0 && !adding && (
                <div className="gr-quick-picks">
                    {quickPicks.map((o) => (
                        <button
                            key={o.id}
                            type="button"
                            className="gr-quick-pick"
                            onClick={() => addItem(o.id)}
                        >
                            + {o.label}
                        </button>
                    ))}
                </div>
            )}

            <div className="gr-add-row" ref={boxRef}>
                {!adding ? (
                    <button
                        type="button"
                        className="btn btn-sm gr-add-items-btn"
                        onClick={() => setAdding(true)}
                        disabled={!freeText && remaining.length === 0 && !allowCustom}
                    >
                        {freeText || remaining.length > 0 || allowCustom ? "+ Add items" : "All items added"}
                    </button>
                ) : (
                    <div className="gr-combobox">
                        <input
                            ref={inputRef}
                            className="gr-input gr-combobox-input"
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            onKeyDown={handleKeyDown}
                            placeholder={placeholder}
                        />
                        {showMatches && matches.length > 0 && (
                            <ul className="gr-combobox-list" role="listbox">
                                {matches.map((o, i) => (
                                    <li
                                        key={o.id}
                                        role="option"
                                        aria-selected={i === highlight}
                                        className={`gr-combobox-option ${i === highlight ? "highlighted" : ""}`}
                                        onMouseEnter={() => setHighlight(i)}
                                        onMouseDown={(e) => {
                                            e.preventDefault();
                                            addItem(o.id);
                                        }}
                                    >
                                        {o.label}
                                        {o.label !== o.id && <span className="gr-option-id">{o.id}</span>}
                                    </li>
                                ))}
                            </ul>
                        )}
                        {showMatches && matches.length === 0 && (
                            <div className="gr-combobox-empty">
                                {query.trim() ? "No matching items" : "Type to filter available items"}
                            </div>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
}

/** Which framework implements each check. The catalog carries this when the guardrails
 *  service image is current; the map keeps the label on an older image. */
const FRAMEWORK_FALLBACK: Record<string, string> = {
  ban_list: "Guardrails AI",
  detect_pii: "Guardrails AI · Presidio",
  toxic_language: "LiteLLM judge",
  self_check_input: "NeMo Guardrails",
  jailbreak_heuristics: "NeMo Guardrails · custom action (heuristics + judge)",
  template_scope: "NeMo Guardrails · custom action (LiteLLM judge)",
  pii_retrieval: "NeMo Guardrails · Presidio",
  self_check_output: "NeMo Guardrails",
  self_check_facts: "NeMo Guardrails",
};

const frameworkOf = (guard: GuardOption): string =>
  guard.framework || FRAMEWORK_FALLBACK[guard.id] || "";

/** Old service images omit supports_fix; only the two PII guards can repair text. */
const supportsFix = (guard: GuardOption): boolean =>
  guard.supports_fix ?? (guard.id === "detect_pii" || guard.id === "pii_retrieval");

const onFailOptionsFor = (guard: GuardOption, options: OnFailOption[]): OnFailOption[] =>
  options.filter((o) => o.id !== "fix" || supportsFix(guard));

/** One guard's parameter values, keyed by parameter name. `on_fail` sits next to them. */
type ParamValues = Record<string, unknown>;

/** Contract fallback. The form must not stop when /guardrails/on-fail-options is down. */
const FALLBACK_ON_FAIL: OnFailOption[] = [
    {
        id: "noop",
        label: "Block the request",
        help: "Record the failure and stop the chat turn. Recommended.",
        fixes_text: false,
    },
    {
        id: "exception",
        label: "Block and raise an error",
        help: "Same effect, but the validator raises instead of returning.",
        fixes_text: false,
    },
    {
        id: "fix",
        label: "Repair the text and continue",
        help: "The validator rewrites the text, for example to mask a secret, and the chat turn continues. Only some validators can do this.",
        fixes_text: true,
    },
];

function isEmptyValue(value: unknown): boolean {
    if (value === undefined || value === null || value === "") return true;
    return Array.isArray(value) && value.length === 0;
}

function valueLabel(param: GuardParam, value: unknown): string {
    if (param.type === "select") {
        return param.options?.find((o) => o.id === value)?.label ?? String(value);
    }
    return String(value);
}

/** Values a guard starts with: the catalog defaults plus the default failure action. */
function seedParams(guard: GuardOption): ParamValues {
    const values: ParamValues = { on_fail: "noop" };
    for (const param of guard.params ?? []) values[param.name] = param.default;
    return values;
}

function firstMissingRequired(guard: GuardOption, values: ParamValues): GuardParam | null {
    for (const param of guard.params ?? []) {
        if (param.required && isEmptyValue(values[param.name])) return param;
    }
    return null;
}

/**
 * Payload builder. Only the selected guards reach `selected`, so a guard that the user
 * deselected contributes no key here. Empty values are dropped as well, and the service
 * then applies its own default for that parameter.
 */
function buildSettings(
    selected: GuardOption[],
    values: Record<string, ParamValues>,
    judgeModel: string,
): GuardrailsSettings {
    const settings: GuardrailsSettings = {};
    for (const guard of selected) {
        const entry = values[guard.id];
        if (!entry) continue;
        const clean: ParamValues = { on_fail: entry.on_fail ?? "noop" };
        for (const param of guard.params ?? []) {
            const value = entry[param.name];
            if (!isEmptyValue(value)) clean[param.name] = value;
        }
        // The form has one judge for the whole config. It is written to each guard that takes
        // one, so the service needs no change and a single guard keeps its own key.
        if (judgeModel && (guard.params ?? []).some((p) => p.name === "model")) {
            clean.model = judgeModel;
        }
        settings[guard.id] = clean;
    }
    return settings;
}

/** Compact "Label: value" line for a saved value. Returns null for a default or empty value. */
function paramSummary(param: GuardParam, value: unknown): string | null {
    if (isEmptyValue(value) || value === param.default) return null;
    if (Array.isArray(value)) {
        return `${param.label}: ${value.map((v) => valueLabel(param, v)).join(", ")}`;
    }
    if (typeof value === "boolean") return `${param.label}: ${value ? "on" : "off"}`;
    return `${param.label}: ${valueLabel(param, value)}`;
}

function guardSettingRows(guard: GuardOption | undefined, settings: ParamValues | undefined): string[] {
    if (!guard || !settings) return [];
    const rows: string[] = [];
    for (const param of guard.params ?? []) {
        const summary = paramSummary(param, settings[param.name]);
        if (summary) rows.push(summary);
    }
    const onFail = typeof settings.on_fail === "string" ? settings.on_fail : "noop";
    if (onFail !== "noop") rows.push(`On fail: ${onFail}`);
    return rows;
}

interface ParamFieldProps {
    guard: GuardOption;
    param: GuardParam;
    value: unknown;
    onChange: (next: unknown) => void;
}

/** One control per declared parameter type. The catalog decides, not the validator id. */
function ParamField({ guard, param, value, onChange }: ParamFieldProps) {
    const id = `gr-param-${guard.id}-${param.name}`;
    const options = param.options ?? [];
    const stored = typeof value === "string" ? value : "";
    let control: ReactNode;

    switch (param.type) {
        case "boolean":
            control = (
                <label className="gr-toggle" htmlFor={id}>
                    <input
                        id={id}
                        type="checkbox"
                        checked={value === true}
                        onChange={(e) => onChange(e.target.checked)}
                    />
                    <span>{value === true ? "On" : "Off"}</span>
                </label>
            );
            break;
        case "integer":
        case "number":
            control = (
                <input
                    id={id}
                    className="gr-input"
                    type="number"
                    inputMode="numeric"
                    value={typeof value === "number" ? String(value) : ""}
                    min={param.min ?? undefined}
                    max={param.max ?? undefined}
                    step={param.type === "integer" ? 1 : "any"}
                    onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
                />
            );
            break;
        case "text":
            // The catalog serves the text this field means when it is empty, so the box shows the
            // rail's own instructions instead of a blank. template_scope is different: the
            // pipeline's prompt template supplies its scope at run time, so the box is frozen and
            // says where the value comes from.
            control = (
                <textarea
                    id={id}
                    className="gr-input gr-textarea"
                    rows={3}
                    value={param.runtime_filled ? "" : stored || param.default_policy || ""}
                    placeholder={
                        param.runtime_filled
                            ? "Filled at run time from the pipeline's prompt template."
                            : undefined
                    }
                    disabled={param.runtime_filled === true}
                    onChange={(e) => onChange(e.target.value)}
                />
            );
            break;
        case "string_list":
            // The chip control already renders its own label.
            control = (
                <ItemPicker
                    label={param.label}
                    selected={Array.isArray(value) ? value.map((v) => String(v)) : []}
                    options={options}
                    freeText={options.length === 0}
                    allowCustom={guard.allow_custom ?? options.length === 0}
                    placeholder={
                        options.length === 0
                            ? "Type a value and press Enter…"
                            : "Type to match an option…"
                    }
                    onChange={onChange}
                />
            );
            break;
        case "select":
            control = (
                <select
                    id={id}
                    className="gr-select gr-select--block"
                    value={typeof value === "string" ? value : ""}
                    onChange={(e) => onChange(e.target.value)}
                >
                    <option value="">Default</option>
                    {options.map((o) => (
                        <option key={o.id} value={o.id}>{o.label}</option>
                    ))}
                </select>
            );
            break;
        case "string":
        default:
            // Single-line text, plus anything the catalog adds later.
            control = (
                <input
                    id={id}
                    className="gr-input"
                    type="text"
                    value={typeof value === "string" ? value : ""}
                    onChange={(e) => onChange(e.target.value)}
                />
            );
    }

    return (
        <div className="gr-param">
            {param.type !== "string_list" && (
                <label className="gr-param-label" htmlFor={id}>
                    {param.label}
                    {param.required && <span className="gr-req" title="Required">*</span>}
                </label>
            )}
            {control}
            {param.help && <p className="gr-param-help">{param.help}</p>}
        </div>
    );
}

export default function GuardrailsConfigPage() {
    const [legacyConfigs, setLegacyConfigs] = useState<GuardrailsConfig[]>([]);
    const [guards, setGuards] = useState<GuardOption[]>([]);
    const [onFailOptions, setOnFailOptions] = useState<OnFailOption[]>(FALLBACK_ON_FAIL);
    const [loading, setLoading] = useState(true);
    const [catalogError, setCatalogError] = useState<string | null>(null);
    const [configsError, setConfigsError] = useState<string | null>(null);
    const [showForm, setShowForm] = useState(false);
    const [products, setProducts] = useState<KnowledgeProduct[]>([]);
    const [libraries, setLibraries] = useState<GuardLibrary[]>([]);
    const [productId, setProductId] = useState("");
    const [library, setLibrary] = useState<GuardLibraryDetail | null>(null);
    const [versionId, setVersionId] = useState<string | null>(null);
    const [versionDetail, setVersionDetail] = useState<GuardVersionDetail | null>(null);
    const [versionDiff, setVersionDiff] = useState<GuardVersionDiff | null>(null);
    const [versionModalOpen, setVersionModalOpen] = useState(false);
    const [versionMessage, setVersionMessage] = useState("");
    const [versionBaseId, setVersionBaseId] = useState("");
    const [importIds, setImportIds] = useState<string[]>([]);
    const [commitMessage, setCommitMessage] = useState("");
    const [deleteMessage, setDeleteMessage] = useState("");
    const [busy, setBusy] = useState(false);

    const [formName, setFormName] = useState("");
    const [formDescription, setFormDescription] = useState("");
    const [formGuards, setFormGuards] = useState<string[]>([]);
    const [formParams, setFormParams] = useState<Record<string, ParamValues>>({});
    const [formMode, setFormMode] = useState("both");
    // One judge for every LLM-assisted guard in this config. Empty means the service default.
    const [formJudgeModel, setFormJudgeModel] = useState("");
    const [editingId, setEditingId] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const [formError, setFormError] = useState<string | null>(null);
    // The config awaiting a delete confirmation. A native confirm() cannot be styled, reads
    // as a browser dialog rather than part of the page, and blocks the whole tab.
    const [pendingDelete, setPendingDelete] = useState<GuardConfigSnapshot | null>(null);
    const [deleting, setDeleting] = useState(false);
    // The proxy's chat models, for the Judge model selects. A load failure leaves this empty and
    // the field falls back to a text input.
    const [chatModels, setChatModels] = useState<{ id: string; label: string }[]>([]);

    const selectedProduct = products.find((item) => item.id === productId) ?? null;
    const matchingLibrary = libraries.some((item) => item.knowledge_product_id === productId);
    const versions = library?.versions ?? [];
    const selectedVersion = versions.find((item) => item.id === versionId) ?? null;
    const isLatest = Boolean(
        selectedVersion && library && selectedVersion.id === library.head_version_id,
    );
    const configs: GuardConfigSnapshot[] =
        versionDetail && versionDetail.version.id === versionId ? versionDetail.configs : [];
    const legacyForImport = useMemo(
        () => legacyConfigs.filter((item) => !item.knowledge_product_id),
        [legacyConfigs],
    );

    const openLibrary = useCallback(
        async (libraryId: string, preferredVersionId?: string | null) => {
            const detail = await getGuardLibrary(libraryId);
            setLibrary(detail);
            setLibraries((prev) => [
                ...prev.filter((item) => item.id !== detail.library.id),
                detail.library,
            ]);
            const nextVersion =
                preferredVersionId && detail.versions.some((item) => item.id === preferredVersionId)
                    ? preferredVersionId
                    : detail.library.active_version_id ??
                      detail.library.head_version_id ??
                      detail.versions[0]?.id ??
                      null;
            setVersionId(nextVersion);
            return detail;
        },
        [],
    );

    const load = useCallback(async () => {
        setLoading(true);
        setCatalogError(null);
        setConfigsError(null);
        const [
            guardsResult,
            configsResult,
            onFailResult,
            modelsResult,
            productsResult,
            librariesResult,
        ] = await Promise.allSettled([
            listAvailableGuards(),
            listGuardrailsConfigs(),
            listGuardOnFailOptions(),
            getLiteLLMModels("chat"),
            listKnowledgeProducts(),
            listGuardLibraries(),
        ]);
        if (guardsResult.status === "fulfilled") {
            setGuards(guardsResult.value);
        } else {
            setGuards([]);
            setCatalogError(
                guardsResult.reason instanceof Error
                    ? guardsResult.reason.message
                    : "Could not load the validator catalog.",
            );
        }
        if (configsResult.status === "fulfilled") {
            setLegacyConfigs(configsResult.value.items);
        } else {
            setConfigsError(
                configsResult.reason instanceof Error
                    ? configsResult.reason.message
                    : "Could not load the saved configurations.",
            );
        }
        if (onFailResult.status === "fulfilled" && onFailResult.value.length > 0) {
            setOnFailOptions(onFailResult.value);
        }
        if (modelsResult.status === "fulfilled") {
            setChatModels(modelsResult.value);
        }
        const nextProducts = productsResult.status === "fulfilled" ? productsResult.value : [];
        const nextLibraries = librariesResult.status === "fulfilled" ? librariesResult.value : [];
        setProducts(nextProducts);
        setLibraries(nextLibraries);
        const initialProduct =
            nextLibraries[0]?.knowledge_product_id ?? nextProducts[0]?.id ?? "";
        setProductId(initialProduct);
        const found = nextLibraries.find(
            (item) => item.knowledge_product_id === initialProduct,
        );
        if (found) {
            try {
                await openLibrary(found.id);
            } catch (exc) {
                setConfigsError(describeError(exc));
            }
        }
        setLoading(false);
    }, [openLibrary]);

    useEffect(() => { void load(); }, [load]);

    useEffect(() => {
        if (!library || !versionId) {
            setVersionDetail(null);
            setVersionDiff(null);
            return;
        }
        let alive = true;
        setVersionDetail(null);
        setVersionDiff(null);
        void (async () => {
            try {
                const detail = await getGuardLibraryVersion(library.library.id, versionId);
                if (!alive) return;
                setVersionDetail(detail);
                const chosen = library.versions.find((item) => item.id === versionId);
                const previous = library.versions.find(
                    (item) => item.version_no === (chosen?.version_no ?? 0) - 1,
                );
                if (!previous) {
                    setVersionDiff(null);
                    return;
                }
                try {
                    const diff = await diffGuardLibraryVersions(
                        library.library.id,
                        versionId,
                        previous.id,
                    );
                    if (alive) setVersionDiff(diff);
                } catch {
                    if (alive) setVersionDiff(null);
                }
            } catch (exc) {
                if (alive) setConfigsError(describeError(exc));
            }
        })();
        return () => { alive = false; };
    }, [library, versionId]);

    const refresh = async () => {
        setBusy(true);
        setConfigsError(null);
        try {
            const [nextLibraries, legacyResponse] = await Promise.all([
                listGuardLibraries(),
                listGuardrailsConfigs(),
            ]);
            setLibraries(nextLibraries);
            setLegacyConfigs(legacyResponse.items ?? []);
            const found = nextLibraries.find(
                (item) => item.knowledge_product_id === productId,
            );
            if (found) {
                await openLibrary(found.id, versionId);
            } else {
                setLibrary(null);
                setVersionId(null);
                setVersionDetail(null);
                setVersionDiff(null);
            }
        } catch (exc) {
            setConfigsError(describeError(exc));
        } finally {
            setBusy(false);
        }
    };

    const onProductChange = async (nextProductId: string) => {
        setProductId(nextProductId);
        setImportIds([]);
        setConfigsError(null);
        const found = libraries.find(
            (item) => item.knowledge_product_id === nextProductId,
        );
        if (!found) {
            setLibrary(null);
            setVersionId(null);
            setVersionDetail(null);
            setVersionDiff(null);
            return;
        }
        setBusy(true);
        try {
            await openLibrary(found.id);
        } catch (exc) {
            setConfigsError(describeError(exc));
        } finally {
            setBusy(false);
        }
    };

    const onCreateLibrary = async (event: FormEvent) => {
        event.preventDefault();
        if (!productId) {
            setConfigsError("Pick a Knowledge Product first.");
            return;
        }
        setBusy(true);
        setConfigsError(null);
        try {
            const created = await createGuardLibrary({
                knowledge_product_id: productId,
                import_config_ids: importIds,
            });
            setLibrary(created);
            setLibraries((prev) => [
                ...prev.filter((item) => item.id !== created.library.id),
                created.library,
            ]);
            setImportIds([]);
            setVersionId(
                created.library.active_version_id ??
                    created.head_version_id ??
                    created.versions[0]?.id ??
                    null,
            );
        } catch (exc) {
            setConfigsError(describeError(exc));
            await listGuardLibraries().then(setLibraries).catch(() => undefined);
        } finally {
            setBusy(false);
        }
    };

    const resetForm = () => {
        setFormName("");
        setFormDescription("");
        setFormGuards([]);
        setFormParams({});
        setFormMode("both");
        setFormJudgeModel("");
        setEditingId(null);
        setShowForm(false);
        setFormError(null);
        setCommitMessage("");
    };

    // Selecting a guard seeds its parameters from the catalog defaults. Deselecting
    // removes the guard's entry, so buildSettings() never sends the stale values.
    const toggleGuard = (id: string) => {
        setFormGuards((prev) =>
            prev.includes(id) ? prev.filter((g) => g !== id) : [...prev, id]
        );
        setFormParams((prev) => {
            if (id in prev) {
                const next = { ...prev };
                delete next[id];
                return next;
            }
            const guard = guards.find((g) => g.id === id);
            return guard ? { ...prev, [id]: seedParams(guard) } : prev;
        });
        setFormError(null);
    };

    const setParamValue = (guardId: string, paramName: string, value: unknown) => {
        setFormParams((prev) => ({
            ...prev,
            [guardId]: { ...(prev[guardId] ?? {}), [paramName]: value },
        }));
        setFormError(null);
    };

    const openEdit = (c: GuardConfigSnapshot) => {
        const saved = c.settings ?? {};
        const seeded: Record<string, ParamValues> = {};
        for (const id of c.guards) {
            const guard = guards.find((g) => g.id === id);
            seeded[id] = { ...(guard ? seedParams(guard) : { on_fail: "noop" }), ...(saved[id] ?? {}) };
        }
        setFormName(c.name);
        setFormDescription(c.description || "");
        setFormGuards([...c.guards]);
        setFormParams(seeded);
        // The common judge was stored on each LLM guard; the first one names it.
        setFormJudgeModel(
            Object.values(seeded)
                .map((entry) => entry.model)
                .find((value): value is string => typeof value === "string" && value.length > 0) ?? "",
        );
        setFormMode(c.mode);
        setEditingId(c.id);
        setCommitMessage("");
        setShowForm(true);
        setFormError(null);
    };

    const selectedGuards = useMemo(
        () => guards.filter((g) => formGuards.includes(g.id)),
        [guards, formGuards],
    );

    const missingParam = useMemo(() => {
        for (const guard of selectedGuards) {
            const param = firstMissingRequired(guard, formParams[guard.id] ?? {});
            if (param) return { guard, param };
        }
        return null;
    }, [selectedGuards, formParams]);

    const canSave = formName.trim().length > 0 && selectedGuards.length > 0 && !missingParam;

    const requiredMessage = missingParam
        ? `Give "${missingParam.param.label}" a value (${missingParam.guard.label}).`
        : null;

    const handleSave = async () => {
        if (missingParam) {
            setFormError(requiredMessage);
            return;
        }
        if (!formName.trim() || selectedGuards.length === 0) {
            setFormError("Give the config a name and select at least one validator.");
            return;
        }
        if (!library || !selectedVersion) {
            setFormError("Select a guard library version first.");
            return;
        }
        const message = commitMessage.trim();
        if (!message) {
            setFormError("Commit message is required.");
            return;
        }
        setSaving(true);
        setFormError(null);
        const settings = buildSettings(selectedGuards, formParams, formJudgeModel);
        try {
            const body = {
                name: formName.trim(),
                description: formDescription.trim() || null,
                guards: formGuards,
                mode: formMode,
                settings,
                message,
                expected_head: selectedVersion.commit_sha,
            };
            const result = editingId
                ? await updateGuardLibraryConfig(
                      library.library.id,
                      selectedVersion.id,
                      editingId,
                      body,
                  )
                : await createGuardLibraryConfig(
                      library.library.id,
                      selectedVersion.id,
                      body,
                  );
            resetForm();
            await openLibrary(library.library.id, result.version.id);
        } catch (e) {
            console.error("Save failed", e);
            setFormError(describeError(e));
        } finally {
            setSaving(false);
        }
    };

    const runDelete = async () => {
        if (!pendingDelete || !library || !selectedVersion) return;
        const message = deleteMessage.trim();
        if (!message) {
            setConfigsError("Commit message is required to delete a config.");
            return;
        }
        setDeleting(true);
        try {
            const result = await deleteGuardLibraryConfig(
                library.library.id,
                selectedVersion.id,
                pendingDelete.id,
                { message, expected_head: selectedVersion.commit_sha },
            );
            setPendingDelete(null);
            setDeleteMessage("");
            await openLibrary(library.library.id, result.version.id);
        } catch (e) {
            console.error("Delete failed", e);
            setConfigsError(describeError(e));
        } finally {
            setDeleting(false);
        }
    };

    const openVersionModal = () => {
        const nextNo = (versions[0]?.version_no ?? 0) + 1;
        setVersionBaseId(
            selectedVersion?.id ??
                library?.library.active_version_id ??
                versions[0]?.id ??
                "",
        );
        setVersionMessage(`Create version v${nextNo}`);
        setVersionModalOpen(true);
    };

    const submitVersion = async (event: FormEvent) => {
        event.preventDefault();
        if (!library) return;
        const message = versionMessage.trim();
        if (!message) {
            setConfigsError("Version message is required.");
            return;
        }
        setBusy(true);
        try {
            const created = await createGuardLibraryVersion(library.library.id, {
                base_version_id: versionBaseId || undefined,
                message,
            });
            setVersionModalOpen(false);
            await openLibrary(library.library.id, created.id);
        } catch (exc) {
            setConfigsError(describeError(exc));
        } finally {
            setBusy(false);
        }
    };

    const onActivateVersion = async (version: GuardLibraryVersion) => {
        if (!library) return;
        setBusy(true);
        try {
            await activateGuardLibraryVersion(library.library.id, version.id);
            await openLibrary(library.library.id, version.id);
        } catch (exc) {
            setConfigsError(describeError(exc));
        } finally {
            setBusy(false);
        }
    };

    const groupedGuards = useMemo(() => {
        const groups = new Map<string, GuardOption[]>();
        for (const guard of guards) {
            const key = guard.category || "Other";
            const list = groups.get(key);
            if (list) list.push(guard);
            else groups.set(key, [guard]);
        }
        return [...groups.entries()];
    }, [guards]);

    const onFailValue = (guardId: string) => {
        const value = formParams[guardId]?.on_fail;
        return typeof value === "string" && value ? value : "noop";
    };

    const onFailHelp = (guardId: string) =>
        onFailOptions.find((o) => o.id === onFailValue(guardId))?.help ?? "";

    return (
        <div className="page-container guardrails-page">
            <div className="page-header">
                <div className="gr-page-head">
                    <span className="gr-page-icon" aria-hidden>
                        <IconGuardrails size={18} />
                    </span>
                    <div>
                        <h1 className="gr-page-title">Guard Configuration</h1>
                        <p className="gr-page-sub">
                            Choose the checks that run on every chat turn, and set what happens
                            when a check fails.
                        </p>
                    </div>
                </div>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                    <ArchivedLink section="guard-configs" />
                    <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => void refresh()}
                        disabled={busy}
                    >
                        <IconRefresh size={14} />
                        Refresh
                    </button>
                    {library && (
                        <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={openVersionModal}
                            disabled={busy}
                        >
                            <IconPlus size={14} />
                            New version
                        </button>
                    )}
                    {library && selectedVersion && (
                        <button
                            className="btn btn-primary"
                            onClick={() => { resetForm(); setShowForm(true); }}
                            disabled={busy}
                        >
                            <IconPlus size={14} />
                            New Config
                        </button>
                    )}
                </div>
            </div>

            {catalogError && (
                <div className="gr-catalog-error">
                    <div>
                        <p className="gr-catalog-error-title">Could not load the validator catalog.</p>
                        <p className="gr-catalog-error-detail">{catalogError}</p>
                    </div>
                    <button type="button" className="btn btn-sm" onClick={() => void load()}>
                        Retry
                    </button>
                </div>
            )}

            <section className="sd-profiles">
                <div className="sd-product">
                    <div className="sd-field">
                        <label htmlFor="guard-product">Knowledge Product</label>
                        <select
                            className="input"
                            id="guard-product"
                            value={productId}
                            onChange={(event) => void onProductChange(event.target.value)}
                            disabled={busy}
                        >
                            <option value="">Pick a product</option>
                            {products.map((product) => (
                                <option key={product.id} value={product.id}>
                                    {product.name}
                                </option>
                            ))}
                        </select>
                    </div>
                </div>
            </section>

            {configsError && (
                <div className="gr-catalog-error" style={{ marginBottom: "1rem" }}>
                    <p>{configsError}</p>
                    <button type="button" className="btn btn-sm" onClick={() => void load()}>
                        Retry
                    </button>
                </div>
            )}

            {loading ? (
                <p className="gr-loading">Loading guard config libraries...</p>
            ) : !productId ? (
                <div className="gr-empty">
                    <p>Pick a Knowledge Product to open its guard library.</p>
                </div>
            ) : !library ? (
                !matchingLibrary ? (
                    <section className="panel" style={{ padding: "1.25rem", display: "grid", gap: "0.9rem" }}>
                        <div>
                            <h2 className="sd-section-title">
                                No guard library for {selectedProduct?.name ?? "this Knowledge Product"} yet
                            </h2>
                            <p className="fabric-meta" style={{ marginTop: "0.35rem" }}>
                                Create one bare Git repository. Each version can hold multiple guard
                                configs and keep its own commit history; activate the version pipelines
                                should read.
                            </p>
                        </div>
                        <form onSubmit={onCreateLibrary} style={{ display: "grid", gap: "0.8rem" }}>
                            {legacyForImport.length > 0 && (
                                <div className="sd-field">
                                    <span className="field-label">Import existing global configs (optional)</span>
                                    <div style={{ display: "grid", gap: "0.35rem" }}>
                                        {legacyForImport.map((config) => (
                                            <label
                                                key={config.id}
                                                style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}
                                            >
                                                <input
                                                    type="checkbox"
                                                    checked={importIds.includes(config.id)}
                                                    onChange={() =>
                                                        setImportIds((prev) =>
                                                            prev.includes(config.id)
                                                                ? prev.filter((id) => id !== config.id)
                                                                : [...prev, config.id],
                                                        )
                                                    }
                                                />
                                                <span>{config.name}</span>
                                            </label>
                                        ))}
                                    </div>
                                    <p className="field-hint">
                                        Imported configs keep their UUIDs, so existing pipelines keep
                                        working.
                                    </p>
                                </div>
                            )}
                            <div className="sd-form-actions">
                                <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                                    <IconPlus size={14} />
                                    {busy ? "Creating…" : "Create guard library"}
                                </button>
                            </div>
                        </form>
                    </section>
                ) : (
                    <p className="gr-loading">Loading guard library...</p>
                )
            ) : (
                <>
                    <div className="sd-profile-head">
                        <div>
                            <h2 className="sd-section-title">
                                {library.library.knowledge_product_name ?? "Guard library"}
                            </h2>
                            <p className="fabric-meta">
                                {versions.length} {versions.length === 1 ? "version" : "versions"} ·{" "}
                                {library.library.active_version_id
                                    ? `active v${library.library.active_version_no} (${library.library.active_config_count} configs)`
                                    : "no active version"}
                            </p>
                        </div>
                    </div>
                    {selectedVersion && (
                        <section className="panel" style={{ marginBottom: "1rem" }}>
                            <div className="panel-header">
                                <div className="sd-version-title">
                                    <h3 className="panel-title sd-num">v{selectedVersion.version_no}</h3>
                                    {selectedVersion.is_active && <StatusBadge status="active" />}
                                    {isLatest && <span className="fabric-meta">latest version</span>}
                                </div>
                                <div className="sd-header-actions">
                                    {!selectedVersion.is_active && (
                                        <button
                                            type="button"
                                            className="btn btn-sm btn-secondary"
                                            onClick={() => void onActivateVersion(selectedVersion)}
                                            disabled={busy}
                                        >
                                            Activate version
                                        </button>
                                    )}
                                </div>
                            </div>
                            <div className="sd-version-body">
                                <dl className="sd-facts">
                                    <div>
                                        <dt>Commit message</dt>
                                        <dd>{selectedVersion.message}</dd>
                                    </div>
                                    <div>
                                        <dt>Author</dt>
                                        <dd>{selectedVersion.author}</dd>
                                    </div>
                                    <div>
                                        <dt>Created</dt>
                                        <dd>
                                            {selectedVersion.created_at
                                                ? formatRelativeTime(selectedVersion.created_at)
                                                : "—"}
                                        </dd>
                                    </div>
                                    <div>
                                        <dt>Git tag / commit</dt>
                                        <dd title={selectedVersion.commit_sha}>
                                            {selectedVersion.tag} · {shortSha(selectedVersion.commit_sha)}
                                        </dd>
                                    </div>
                                </dl>
                                {versions.length > 1 && (
                                    <div style={{ marginTop: "1rem" }}>
                                        {versionDiff && versionDiff.changes.length > 0 ? (
                                            <details className="panel" style={{ padding: "0.75rem" }}>
                                                <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                                                    Changes vs v{versionDiff.from_version.version_no}
                                                </summary>
                                                <div style={{ display: "grid", gap: "0.7rem", marginTop: "0.75rem" }}>
                                                    {versionDiff.changes.map((change: GuardConfigDiff) => (
                                                        <div key={`${change.change}-${change.slug ?? change.name}`}>
                                                            <div style={{ marginBottom: "0.25rem" }}>
                                                                <strong>{change.name}</strong>{" "}
                                                                <span className="fabric-meta">{change.change}</span>
                                                            </div>
                                                            <pre className="prompt-diff">{change.diff || "No content diff"}</pre>
                                                        </div>
                                                    ))}
                                                </div>
                                            </details>
                                        ) : (
                                            <p className="fabric-meta" style={{ margin: 0 }}>
                                                {versionDetail
                                                    ? "No differences from the previous version."
                                                    : "Loading changes…"}
                                            </p>
                                        )}
                                    </div>
                                )}
                            </div>
                        </section>
                    )}
                    <div className="prompt-layout">
                        <div style={{ display: "grid", gap: "1rem", minWidth: 0 }}>
                            {showForm && (
                <div className="gr-card gr-form-card">
                    <h3>{editingId ? "Edit Config" : "Create Config"}</h3>

                    <label className="gr-label">Name</label>
                    <input
                        className="gr-input"
                        value={formName}
                        onChange={(e) => setFormName(e.target.value)}
                        placeholder="e.g. Production Safety"
                    />

                    <label className="gr-label">Description (optional)</label>
                    <input
                        className="gr-input"
                        value={formDescription}
                        onChange={(e) => setFormDescription(e.target.value)}
                        placeholder="Brief description..."
                    />

                    <label className="gr-label" htmlFor="gr-judge-model">
                        LLM judge
                    </label>
                    <select
                        id="gr-judge-model"
                        className="gr-select gr-select--block"
                        value={formJudgeModel || DEFAULT_JUDGE_MODEL}
                        onChange={(e) =>
                            setFormJudgeModel(e.target.value === DEFAULT_JUDGE_MODEL ? "" : e.target.value)
                        }
                    >
                        <option value={DEFAULT_JUDGE_MODEL}>{DEFAULT_JUDGE_MODEL} (service default)</option>
                        {chatModels
                            .filter((m) => m.id !== DEFAULT_JUDGE_MODEL)
                            .map((m) => (
                                <option key={m.id} value={m.id}>
                                    {m.label || m.id}
                                </option>
                            ))}
                        {formJudgeModel &&
                            formJudgeModel !== DEFAULT_JUDGE_MODEL &&
                            !chatModels.some((m) => m.id === formJudgeModel) && (
                                <option value={formJudgeModel}>{formJudgeModel}</option>
                            )}
                    </select>
                    <p className="gr-param-help">
                        Used by every LLM-assisted guard below: self checks, jailbreak, scope, facts and
                        toxic language. Each guard keeps its own policy.
                    </p>

                    {/* The picker and the settings are separate. Showing every validator's
                        parameters at once buried the form under sixteen open panels. */}
                    <div className="gr-form-split">
                        <div className="gr-form-picker">
                            <p className="gr-section-label">
                                Validators
                                <span className="gr-section-count">{groupedGuards.reduce((n, [, items]) => n + items.length, 0)}</span>
                            </p>
                            {groupedGuards.length === 0 && (
                                <p className="gr-param-help">
                                    The service reported no validators. Use Retry above, or check the
                                    guardrails service.
                                </p>
                            )}
                            {groupedGuards.map(([category, items]) => (
                                <div key={category} className="gr-picker-group">
                                    <p className="gr-picker-group-title">
                                        {category}
                                        <span className="gr-picker-group-count">{items.length}</span>
                                    </p>
                                    {items.map((g) => {
                                        const selected = formGuards.includes(g.id);
                                        const disabled = g.available === false;
                                        const note = disabled
                                            ? (g.unavailable_reason || "Not installed in the service.")
                                            : g.description;
                                        return (
                                            <label
                                                key={g.id}
                                                className={`gr-picker-chip ${selected ? "selected" : ""} ${disabled ? "gr-picker-chip--unavailable" : ""}`}
                                                title={note || undefined}
                                            >
                                                <input
                                                    type="checkbox"
                                                    checked={selected}
                                                    disabled={disabled}
                                                    onChange={() => toggleGuard(g.id)}
                                                />
                                                <span className="gr-picker-text">
                                                    <span className="gr-picker-head">
                                                        <span className="gr-picker-name">{g.label}</span>
                                                        <span className={`gr-tag gr-tag--${g.kind || "local"}`}>{g.kind || "local"}</span>
                                                    </span>
                                                    {frameworkOf(g) && (
                                                        <span className="gr-tag gr-tag--framework" title="Which framework implements this check">
                                                            {frameworkOf(g)}
                                                        </span>
                                                    )}
                                                    {note && <span className="gr-picker-desc">{note}</span>}
                                                </span>
                                            </label>
                                        );
                                    })}
                                </div>
                            ))}
                        </div>

                        <div className="gr-form-settings">
                            <p className="gr-section-label">
                                Settings
                                <span className="gr-section-count">{selectedGuards.length}</span>
                            </p>

                            {selectedGuards.length === 0 ? (
                                <div className="gr-settings-empty">
                                    <p>No validators selected.</p>
                                    <p className="gr-param-help">
                                        Pick one on the left. Its options appear here.
                                    </p>
                                </div>
                            ) : (
                                selectedGuards.map((g) => (
                                    <div key={g.id} className="gr-setting-card">
                                        <div className="gr-setting-head">
                                            <div>
                                                <span className="gr-setting-name">{g.label}</span>
                                                {frameworkOf(g) && (
                                                    <span className="gr-tag gr-tag--framework">{frameworkOf(g)}</span>
                                                )}
                                                <span className={`gr-tag gr-tag--${g.kind || "local"}`}>{g.phase || "both"}</span>
                                            </div>
                                            <button
                                                type="button"
                                                className="gr-setting-remove"
                                                onClick={() => toggleGuard(g.id)}
                                                aria-label={`Remove ${g.label}`}
                                            >
                                                Remove
                                            </button>
                                        </div>
                                        <p className="gr-setting-desc">{g.description}</p>

                                        {(g.params ?? [])
                                            .filter((param) => param.name !== "model")
                                            .map((param) => (
                                                <ParamField
                                                    key={param.name}
                                                    guard={g}
                                                    param={param}
                                                    value={(formParams[g.id] ?? {})[param.name]}
                                                    onChange={(next) => setParamValue(g.id, param.name, next)}
                                                />
                                            ))}

                                        <div className="gr-param">
                                            <label className="gr-param-label" htmlFor={`gr-onfail-${g.id}`}>
                                                Action when the text fails
                                            </label>
                                            <select
                                                id={`gr-onfail-${g.id}`}
                                                className="gr-select gr-select--block"
                                                value={onFailValue(g.id)}
                                                onChange={(e) => setParamValue(g.id, "on_fail", e.target.value)}
                                            >
                                                {onFailOptionsFor(g, onFailOptions).map((o) => (
                                                    <option key={o.id} value={o.id}>{o.label}</option>
                                                ))}
                                            </select>
                                            <p className="gr-param-help">{onFailHelp(g.id)}</p>
                                        </div>
                                    </div>
                                ))
                            )}
                        </div>
                    </div>

                    <label className="gr-label">Mode</label>
                    <div className="gr-mode-radios">
                        {MODES.map((m) => (
                            <label key={m.id} className={`gr-mode-radio ${formMode === m.id ? "selected" : ""}`}>
                                <input
                                    type="radio"
                                    name="gr-mode"
                                    value={m.id}
                                    checked={formMode === m.id}
                                    onChange={() => setFormMode(m.id)}
                                />
                                {m.label}
                            </label>
                        ))}
                    </div>

                    {(formError || requiredMessage) && (
                        <p className="gr-form-error" role="alert">
                            {formError || requiredMessage}
                        </p>
                    )}

                    <label className="gr-label" htmlFor="gr-commit-message">
                        Commit message
                    </label>
                    <input
                        id="gr-commit-message"
                        className="gr-input"
                        value={commitMessage}
                        maxLength={500}
                        placeholder="What changed in this version?"
                        onChange={(e) => setCommitMessage(e.target.value)}
                    />
                    <p className="field-hint">
                        Saving commits to v{selectedVersion?.version_no ?? "this version"}. If the
                        version is active, pipelines read the change immediately; otherwise activate
                        the version when ready.
                    </p>

                    <div className="gr-form-actions">
                        <button className="btn btn-secondary" onClick={resetForm}>Cancel</button>
                        <button
                            className="btn btn-primary"
                            onClick={handleSave}
                            disabled={saving || !canSave}
                        >
                            {saving ? "Saving..." : editingId ? "Update" : "Create"}
                        </button>
                    </div>
                </div>
                            )}

            {!versionDetail || versionDetail.version.id !== selectedVersion?.id ? (
                <p className="gr-loading">Loading configs...</p>
            ) : configs.length === 0 ? (
                <div className="gr-empty">
                    <p>This version has no guardrails configurations yet.</p>
                    <p>Click "+ New Config" to create one.</p>
                </div>
            ) : (
                <div className="gr-config-grid">
                    {configs.map((c) => (
                        <div key={c.id} className={`gr-config-card ${!c.is_active ? "inactive" : ""}`}>
                            <div className="gr-config-header">
                                <h3>{c.name}</h3>
                                <span className={`gr-badge gr-badge-${c.is_active ? "active" : "inactive"}`}>
                                    {c.is_active ? "Active" : "Inactive"}
                                </span>
                            </div>
                            {c.description && <p className="gr-config-desc">{c.description}</p>}
                            <div className="gr-config-detail">
                                <span className="gr-detail-label">Mode:</span>
                                <span className="gr-mode-badge">{c.mode}</span>
                            </div>
                            <div className="gr-config-guards">
                                {c.guards.map((guardId) => {
                                    const guard = guards.find((g) => g.id === guardId);
                                    const rows = guardSettingRows(guard, c.settings?.[guardId]);
                                    return (
                                        <div key={guardId} className="gr-config-guard">
                                            <div className="gr-guard-tags">
                                                <span className="gr-guard-tag">{guard?.label || guardId}</span>
                                                {rows.length === 0 && (
                                                    <span className="gr-config-guard-hint">
                                                        {guard ? "Default settings" : "Not in the catalog"}
                                                    </span>
                                                )}
                                            </div>
                                            {rows.length > 0 && (
                                                <div className="gr-config-values">
                                                    {rows.map((row) => (
                                                        <span key={row} className="gr-item-tag">{row}</span>
                                                    ))}
                                                </div>
                                            )}
                                        </div>
                                    );
                                })}
                            </div>
                            <div className="gr-config-actions">
                                <button type="button" className="btn btn-sm" onClick={() => openEdit(c)}>
                                    <IconEdit size={14} />
                                    Edit
                                </button>
                                <button
                                    type="button"
                                    className="btn btn-sm btn-danger"
                                    onClick={() => { setPendingDelete(c); setDeleteMessage(""); }}
                                >
                                    <IconTrash size={14} />
                                    Delete
                                </button>
                            </div>
                        </div>
                    ))}
                </div>
            )}
                        </div>
                        <aside className="panel prompt-version-rail">
                            <div className="panel-header">
                                <h3 className="panel-title">Versions</h3>
                                <span className="fabric-meta">{versions.length}</span>
                            </div>
                            <div style={{ display: "grid", gap: "0.5rem", padding: "0.75rem" }}>
                                {versions.map((version) => (
                                    <button
                                        type="button"
                                        key={version.id}
                                        className={`prompt-version-item${
                                            version.id === versionId ? " prompt-version-item--selected" : ""
                                        }`}
                                        onClick={() => setVersionId(version.id)}
                                    >
                                        <span className="prompt-version-item-head">
                                            <strong>v{version.version_no}</strong>
                                            {version.is_active && <StatusBadge status="active" />}
                                        </span>
                                        <span className="fabric-meta">{version.message}</span>
                                        <span className="fabric-meta">
                                            {version.author} ·{" "}
                                            {version.created_at ? formatRelativeTime(version.created_at) : "—"} ·{" "}
                                            {shortSha(version.commit_sha)} · {version.config_count}{" "}
                                            {version.config_count === 1 ? "config" : "configs"}
                                        </span>
                                    </button>
                                ))}
                            </div>
                        </aside>
                    </div>
                </>
            )}

            {pendingDelete && (
                <div
                    className="modal-overlay"
                    role="presentation"
                    onClick={() => { if (!deleting) setPendingDelete(null); }}
                    onKeyDown={(e) => { if (e.key === "Escape" && !deleting) setPendingDelete(null); }}
                >
                    <div
                        className="modal-panel modal-panel--sm"
                        role="alertdialog"
                        aria-modal="true"
                        aria-labelledby="gr-delete-title"
                        onClick={(e) => e.stopPropagation()}
                    >
                        <div className="modal-header">
                            <h3 className="modal-title" id="gr-delete-title">Delete this configuration?</h3>
                        </div>
                        <div className="modal-body">
                            <p className="gr-modal-body">
                                <strong>{pendingDelete.name}</strong> is removed from this version.
                                Older Git versions keep their snapshot; the active version stops
                                offering it.
                            </p>
                            <label className="gr-label" htmlFor="gr-delete-message">
                                Commit message
                            </label>
                            <input
                                id="gr-delete-message"
                                className="gr-input"
                                value={deleteMessage}
                                onChange={(e) => setDeleteMessage(e.target.value)}
                                placeholder="Why are you deleting this config?"
                            />
                        </div>
                        <div className="modal-footer">
                            <button
                                type="button"
                                className="btn btn-sm btn-secondary"
                                onClick={() => setPendingDelete(null)}
                                disabled={deleting}
                            >
                                Cancel
                            </button>
                            <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                onClick={() => void runDelete()}
                                disabled={deleting || !deleteMessage.trim()}
                            >
                                {deleting ? "Deleting…" : "Delete"}
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {versionModalOpen && library && (
                <div
                    className="modal-overlay"
                    role="dialog"
                    aria-modal="true"
                    aria-labelledby="guard-version-modal-title"
                    onClick={() => setVersionModalOpen(false)}
                >
                    <form
                        className="modal-panel modal-panel--md"
                        onSubmit={submitVersion}
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="modal-header">
                            <h2 className="modal-title" id="guard-version-modal-title">
                                New guard version
                            </h2>
                            <button
                                type="button"
                                className="modal-close"
                                onClick={() => setVersionModalOpen(false)}
                                aria-label="Close"
                            >
                                ✕
                            </button>
                        </div>
                        <div className="modal-body">
                            <p className="fabric-meta">
                                The new version starts as a copy of the selected base version. Then
                                add, edit, or delete guard configs under it.
                            </p>
                            <label className="field-label" htmlFor="guard-version-base">
                                Base version
                            </label>
                            <select
                                id="guard-version-base"
                                className="input"
                                value={versionBaseId}
                                onChange={(event) => setVersionBaseId(event.target.value)}
                            >
                                {versions.map((version) => (
                                    <option key={version.id} value={version.id}>
                                        v{version.version_no}
                                        {version.is_active ? " (active)" : ""} · {version.message}
                                    </option>
                                ))}
                            </select>
                            <label className="field-label" htmlFor="guard-version-message">
                                Version message
                            </label>
                            <input
                                id="guard-version-message"
                                className="input"
                                value={versionMessage}
                                maxLength={500}
                                onChange={(event) => setVersionMessage(event.target.value)}
                            />
                        </div>
                        <div className="modal-footer">
                            <button
                                type="button"
                                className="btn btn-secondary"
                                onClick={() => setVersionModalOpen(false)}
                            >
                                Cancel
                            </button>
                            <button type="submit" className="btn btn-primary" disabled={busy}>
                                {busy ? "Creating…" : "Create version"}
                            </button>
                        </div>
                    </form>
                </div>
            )}
        </div>
    );
}
