import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import ArchivedLink from "../components/ArchivedLink";
import PageHeader from "../components/PageHeader";
import StatusBadge from "../components/StatusBadge";
import { IconEdit, IconPlus, IconRefresh, IconTrash } from "../components/Icons";
import {
  ApiError,
  activatePromptLibraryVersion,
  createPromptLibrary,
  createPromptLibraryVersion,
  createPromptLibraryTemplate,
  deletePromptLibraryTemplate,
  diffPromptLibraryVersions,
  getPromptLibrary,
  getPromptLibraryVersion,
  listKnowledgeProducts,
  listPromptLibraries,
  listPromptTemplates,
  updatePromptLibraryTemplate,
  type KnowledgeProduct,
  type PromptLibrary,
  type PromptLibraryDetail,
  type PromptLibraryVersion,
  type PromptTemplate,
  type PromptVersionDetail,
  type PromptVersionDiff,
} from "../api";
import { formatRelativeTime } from "../utils/format";

const PREVIEW_CHARS = 320;

function describeError(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : String(err);
}

function shortSha(sha: string): string {
  return sha.slice(0, 7);
}

/**
 * Prompts: one Git-backed library per Knowledge Product.
 *
 * Every version holds an editable snapshot with its own Git branch. Adding,
 * editing, or deleting a template commits to the selected version; activation
 * is a separate pointer that controls which templates pipelines can attach.
 */
export default function PromptsPage() {
  const [products, setProducts] = useState<KnowledgeProduct[]>([]);
  const [libraries, setLibraries] = useState<PromptLibrary[]>([]);
  const [legacyTemplates, setLegacyTemplates] = useState<PromptTemplate[]>([]);
  const [productId, setProductId] = useState("");
  const [library, setLibrary] = useState<PromptLibraryDetail | null>(null);
  const [versionId, setVersionId] = useState<string | null>(null);
  const [versionDetail, setVersionDetail] = useState<PromptVersionDetail | null>(null);
  const [versionDiff, setVersionDiff] = useState<PromptVersionDiff | null>(null);
  const [importIds, setImportIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [modalMode, setModalMode] = useState<"create" | "edit" | null>(null);
  const [editing, setEditing] = useState<PromptTemplate | null>(null);
  const [form, setForm] = useState({ name: "", description: "", content: "" });
  const [commitMessage, setCommitMessage] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [versionModalOpen, setVersionModalOpen] = useState(false);
  const [versionMessage, setVersionMessage] = useState("");
  const [versionBaseId, setVersionBaseId] = useState("");

  const selectedProduct = products.find((item) => item.id === productId) ?? null;
  const matchingLibrary = libraries.some(
    (item) => item.knowledge_product_id === productId,
  );
  const versions = library?.versions ?? [];
  const selectedVersion =
    versions.find((item) => item.id === versionId) ?? null;
  const isLatest =
    Boolean(selectedVersion && library && selectedVersion.id === library.head_version_id);
  const templates =
    versionDetail && versionDetail.version.id === versionId ? versionDetail.templates : [];
  const legacyForImport = useMemo(
    () => legacyTemplates.filter((item) => !item.knowledge_product_id),
    [legacyTemplates],
  );

  const refreshLibraries = useCallback(async (): Promise<PromptLibrary[]> => {
    const next = await listPromptLibraries();
    setLibraries(next);
    return next;
  }, []);

  const openLibrary = useCallback(
    async (libraryId: string, preferredVersionId?: string | null) => {
      const detail = await getPromptLibrary(libraryId);
      setLibrary(detail);
      setLibraries((prev) => [
        ...prev.filter((item) => item.id !== detail.library.id),
        detail.library,
      ]);
      const nextVersion =
        preferredVersionId && detail.versions.some((item) => item.id === preferredVersionId)
          ? preferredVersionId
          : detail.library.active_version_id ??
            detail.head_version_id ??
            detail.versions[0]?.id ??
            null;
      setVersionId(nextVersion);
      return detail;
    },
    [],
  );

  useEffect(() => {
    void (async () => {
      try {
        const [nextProducts, nextLibraries, templatesResponse] = await Promise.all([
          listKnowledgeProducts(),
          listPromptLibraries(),
          listPromptTemplates(),
        ]);
        setProducts(nextProducts);
        setLibraries(nextLibraries);
        setLegacyTemplates(templatesResponse.items ?? []);
        const initialProduct =
          nextLibraries[0]?.knowledge_product_id ?? nextProducts[0]?.id ?? "";
        setProductId(initialProduct);
        const found = nextLibraries.find(
          (item) => item.knowledge_product_id === initialProduct,
        );
        if (found) await openLibrary(found.id);
      } catch (exc) {
        setError(describeError(exc));
      } finally {
        setLoading(false);
      }
    })();
  }, [openLibrary]);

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
        const detail = await getPromptLibraryVersion(library.library.id, versionId);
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
          const diff = await diffPromptLibraryVersions(
            library.library.id,
            versionId,
            previous.id,
          );
          if (alive) setVersionDiff(diff);
        } catch {
          if (alive) setVersionDiff(null);
        }
      } catch (exc) {
        if (alive) setError(describeError(exc));
      }
    })();
    return () => {
      alive = false;
    };
  }, [library, versionId]);

  const refresh = async () => {
    setBusy(true);
    setError(null);
    try {
      const [nextLibraries, templatesResponse] = await Promise.all([
        listPromptLibraries(),
        listPromptTemplates(),
      ]);
      setLibraries(nextLibraries);
      setLegacyTemplates(templatesResponse.items ?? []);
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
      setError(describeError(exc));
    } finally {
      setBusy(false);
    }
  };

  const onProductChange = async (nextProductId: string) => {
    setProductId(nextProductId);
    setImportIds([]);
    setError(null);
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
      setError(describeError(exc));
    } finally {
      setBusy(false);
    }
  };

  const onCreateLibrary = async (event: FormEvent) => {
    event.preventDefault();
    if (!productId) {
      setError("Pick a Knowledge Product first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await createPromptLibrary({
        knowledge_product_id: productId,
        import_template_ids: importIds,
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
      const templatesResponse = await listPromptTemplates();
      setLegacyTemplates(templatesResponse.items ?? []);
    } catch (exc) {
      setError(describeError(exc));
      await refreshLibraries().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  };

  const refreshLibrary = async (libraryId: string, preferredVersionId?: string) => {
    await openLibrary(libraryId, preferredVersionId);
  };

  const openCreateModal = () => {
    setEditing(null);
    setModalMode("create");
    setForm({ name: "", description: "", content: "" });
    setCommitMessage("");
    setFormError(null);
  };

  const openEditModal = (template: PromptTemplate) => {
    setEditing(template);
    setModalMode("edit");
    setForm({
      name: template.name,
      description: template.description ?? "",
      content: template.content,
    });
    setCommitMessage("");
    setFormError(null);
  };

  const closeModal = () => {
    setModalMode(null);
    setEditing(null);
    setFormError(null);
  };

  const submitModal = async (event: FormEvent) => {
    event.preventDefault();
    if (!library || !selectedVersion) {
      setFormError("Select a version before editing.");
      return;
    }
    const name = form.name.trim();
    const content = form.content.trim();
    const message = commitMessage.trim();
    if (!name) {
      setFormError("Name is required.");
      return;
    }
    if (!content) {
      setFormError("Content is required.");
      return;
    }
    if (!message) {
      setFormError("Commit message is required.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const common = {
        name,
        description: form.description.trim() || null,
        content,
        message,
        expected_head: selectedVersion.commit_sha,
      };
      const result =
        modalMode === "edit" && editing
          ? await updatePromptLibraryTemplate(
              library.library.id,
              selectedVersion.id,
              editing.id,
              common,
            )
          : await createPromptLibraryTemplate(
              library.library.id,
              selectedVersion.id,
              common,
            );
      closeModal();
      await refreshLibrary(library.library.id, result.version.id);
    } catch (exc) {
      setFormError(describeError(exc));
    } finally {
      setSaving(false);
    }
  };

  const onActivate = async (version: PromptLibraryVersion) => {
    if (!library) return;
    setBusy(true);
    setError(null);
    try {
      await activatePromptLibraryVersion(library.library.id, version.id);
      await refreshLibrary(library.library.id, version.id);
    } catch (exc) {
      setError(describeError(exc));
    } finally {
      setBusy(false);
    }
  };

  const onDeleteTemplate = async (template: PromptTemplate) => {
    if (!library || !selectedVersion) return;
    const referenced = (selectedProduct?.pipelines ?? []).filter(
      (pipeline) => pipeline.prompt_template_id === template.id,
    );
    const warning =
      referenced.length > 0
        ? ` It is attached to ${referenced.length} pipeline(s): ${referenced
            .map((pipeline) => pipeline.name)
            .join(", ")}. Those pipelines will fail until repointed.`
        : "";
    if (!window.confirm(`Delete the prompt template "${template.name}"?${warning}`)) return;
    const message = window.prompt(
      "Commit message for deleting this template",
      `Remove ${template.name}`,
    );
    if (message === null) return;
    const text = message.trim() || `Remove ${template.name}`;
    setBusy(true);
    setError(null);
    try {
      const result = await deletePromptLibraryTemplate(
        library.library.id,
        selectedVersion.id,
        template.id,
        {
          message: text,
          expected_head: selectedVersion.commit_sha,
        },
      );
      await refreshLibrary(library.library.id, result.version.id);
    } catch (exc) {
      setError(describeError(exc));
    } finally {
      setBusy(false);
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
      setError("Version message is required.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await createPromptLibraryVersion(library.library.id, {
        base_version_id: versionBaseId || undefined,
        message,
      });
      setVersionModalOpen(false);
      await refreshLibrary(library.library.id, created.id);
    } catch (exc) {
      setError(describeError(exc));
    } finally {
      setBusy(false);
    }
  };

  const toggleImport = (templateId: string) => {
    setImportIds((prev) =>
      prev.includes(templateId)
        ? prev.filter((id) => id !== templateId)
        : [...prev, templateId],
    );
  };

  return (
    <div className="page">
      <PageHeader
        title="Prompts"
        description={
          library
            ? "Each version holds its own templates and Git history. Edit any version, then activate the one pipelines should use."
            : "A prompt template becomes an assistant's system message. The retrieved passages and the user question are sent separately."
        }
        actions={
          <>
            <ArchivedLink section="prompts" />
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void refresh()}
              disabled={busy}
            >
              <IconRefresh size={14} />
              Refresh
            </button>
          </>
        }
      />

      {error && <div className="alert alert-error">{error}</div>}

      <section className="sd-profiles">
        <div className="sd-product">
          <div className="sd-field">
            <label htmlFor="prompt-product">Knowledge Product</label>
            <select
              className="input"
              id="prompt-product"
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

      {loading ? (
        <p className="muted">Loading prompt libraries…</p>
      ) : !productId ? (
        <div className="panel panel-empty">
          <p className="muted" style={{ margin: 0 }}>
            Pick a Knowledge Product to open its prompt library.
          </p>
        </div>
      ) : !library ? (
        !matchingLibrary ? (
          <section className="panel" style={{ padding: "1.25rem", display: "grid", gap: "0.9rem" }}>
            <div>
              <h2 className="sd-section-title">
                No prompt library for {selectedProduct?.name ?? "this Knowledge Product"} yet
              </h2>
              <p className="fabric-meta" style={{ marginTop: "0.35rem" }}>
                Create one bare Git repository. Each version can hold multiple templates and keep
                its own commit history; activate the version pipelines should read.
              </p>
            </div>
            <form onSubmit={onCreateLibrary} style={{ display: "grid", gap: "0.8rem" }}>
              {legacyForImport.length > 0 && (
                <div className="sd-field">
                  <span className="field-label">Import existing global templates (optional)</span>
                  <div style={{ display: "grid", gap: "0.35rem" }}>
                    {legacyForImport.map((template) => (
                      <label
                        key={template.id}
                        style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}
                      >
                        <input
                          type="checkbox"
                          checked={importIds.includes(template.id)}
                          onChange={() => toggleImport(template.id)}
                        />
                        <span>{template.name}</span>
                      </label>
                    ))}
                  </div>
                  <p className="field-hint">
                    Imported templates keep their UUIDs, so pipelines already pointing at them keep
                    working.
                  </p>
                </div>
              )}
              <div className="sd-form-actions">
                <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                  <IconPlus size={14} />
                  {busy ? "Creating…" : "Create prompt library"}
                </button>
              </div>
            </form>
          </section>
        ) : (
          <p className="muted">Loading prompt library…</p>
        )
      ) : (
        <>
          <div className="sd-profile-head">
            <div>
              <h2 className="sd-section-title">
                {library.library.knowledge_product_name ?? "Prompt library"}
              </h2>
              <p className="fabric-meta">
                {versions.length} {versions.length === 1 ? "version" : "versions"} ·{" "}
                {library.library.active_version_id
                  ? `active v${library.library.active_version_no} (${library.library.active_template_count} templates)`
                  : "no active version"}
              </p>
            </div>
            <div className="sd-header-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={openVersionModal}
                disabled={busy}
              >
                <IconPlus size={14} />
                New version
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={openCreateModal}
                disabled={busy || !selectedVersion}
              >
                <IconPlus size={14} />
                New template
              </button>
            </div>
          </div>

          <div className="prompt-layout">
            <div style={{ display: "grid", gap: "1rem", minWidth: 0 }}>
              {selectedVersion ? (
                <section className="panel">
                  <div className="panel-header">
                    <div className="sd-version-title">
                      <h3 className="panel-title sd-num">v{selectedVersion.version_no}</h3>
                      {selectedVersion.is_active && <StatusBadge status="active" />}
                      {isLatest && (
                        <span className="fabric-meta">latest version</span>
                      )}
                    </div>
                    <div className="sd-header-actions">
                      {!selectedVersion.is_active && (
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => void onActivate(selectedVersion)}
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
                              {versionDiff.changes.map((change) => (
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

                    <div style={{ marginTop: "1.25rem", display: "grid", gap: "0.75rem" }}>
                      {!versionDetail || versionDetail.version.id !== selectedVersion.id ? (
                        <p className="muted" style={{ margin: 0 }}>
                          Loading templates…
                        </p>
                      ) : templates.length === 0 ? (
                        <div className="panel-empty">
                          <p className="muted" style={{ margin: 0 }}>
                            This version has no templates yet.
                          </p>
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={openCreateModal}
                            disabled={busy}
                          >
                            <IconPlus size={14} />
                            New template
                          </button>
                        </div>
                      ) : (
                        templates.map((template) => (
                          <article className="prompt-template-card" key={template.id}>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "flex-start",
                                justifyContent: "space-between",
                                gap: "0.75rem",
                              }}
                            >
                              <div>
                                <strong>{template.name}</strong>
                                {template.slug && (
                                  <div className="fabric-meta">{template.slug}</div>
                                )}
                                {template.description && (
                                  <div className="fabric-meta">{template.description}</div>
                                )}
                              </div>
                              <div style={{ display: "flex", gap: "0.4rem" }}>
                                <button
                                  type="button"
                                  className="btn btn-sm btn-secondary"
                                  onClick={() => openEditModal(template)}
                                  disabled={busy}
                                  aria-label={`Edit ${template.name}`}
                                >
                                  <IconEdit size={14} />
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-sm btn-danger-ghost"
                                  onClick={() => void onDeleteTemplate(template)}
                                  disabled={busy}
                                  aria-label={`Delete ${template.name}`}
                                >
                                  <IconTrash size={14} />
                                  Delete
                                </button>
                              </div>
                            </div>
                            <pre className="prompt-template-content">
                              {template.content.length > PREVIEW_CHARS
                                ? `${template.content.slice(0, PREVIEW_CHARS)}…`
                                : template.content}
                            </pre>
                          </article>
                        ))
                      )}
                    </div>
                  </div>
                </section>
              ) : (
                <div className="panel panel-empty">
                  <p className="muted" style={{ margin: 0 }}>
                    {versions.length === 0
                      ? "No versions yet."
                      : "Pick a version on the right to inspect its templates."}
                  </p>
                </div>
              )}
            </div>

            <aside className="panel prompt-version-rail">
              <div className="panel-header">
                <h3 className="panel-title">Versions</h3>
                <span className="fabric-meta">{versions.length}</span>
              </div>
              <div style={{ display: "grid", gap: "0.5rem", padding: "0.75rem" }}>
                {versions.length === 0 ? (
                  <p className="muted" style={{ margin: 0 }}>
                    No versions yet.
                  </p>
                ) : (
                  versions.map((version) => (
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
                        {shortSha(version.commit_sha)} · {version.template_count}{" "}
                        {version.template_count === 1 ? "template" : "templates"}
                      </span>
                    </button>
                  ))
                )}
              </div>
            </aside>
          </div>
        </>
      )}

      {modalMode && (
        <div
          className="modal-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="prompt-template-modal-title"
          onClick={closeModal}
        >
          <form
            className="modal-panel modal-panel--lg"
            onSubmit={submitModal}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="modal-header">
              <h2 className="modal-title" id="prompt-template-modal-title">
                {modalMode === "edit" ? "Edit prompt template" : "Create prompt template"}
              </h2>
              <button
                type="button"
                className="modal-close"
                onClick={closeModal}
                aria-label="Close"
              >
                ✕
              </button>
            </div>
            <div className="modal-body">
              <label className="field-label" htmlFor="prompt-template-name">
                Name
              </label>
              <input
                id="prompt-template-name"
                className="input"
                value={form.name}
                maxLength={128}
                autoFocus
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />

              <label className="field-label" htmlFor="prompt-template-description">
                Description (optional)
              </label>
              <input
                id="prompt-template-description"
                className="input"
                value={form.description}
                onChange={(event) => setForm({ ...form, description: event.target.value })}
              />

              <label className="field-label" htmlFor="prompt-template-content">
                Content
              </label>
              <textarea
                id="prompt-template-content"
                className="input"
                style={{ fontFamily: "monospace", minHeight: 220 }}
                value={form.content}
                onChange={(event) => setForm({ ...form, content: event.target.value })}
              />
              <p className="field-hint">
                This text becomes the assistant&apos;s system message. The retrieved passages and
                the user question are sent separately.
              </p>

              <label className="field-label" htmlFor="prompt-commit-message">
                Commit message
              </label>
              <input
                id="prompt-commit-message"
                className="input"
                value={commitMessage}
                maxLength={500}
                placeholder="What changed in this version?"
                onChange={(event) => setCommitMessage(event.target.value)}
              />

              <p className="field-hint">
                Saving commits to v{selectedVersion?.version_no ?? "this version"}. If the version is
                active, pipelines read the change immediately; otherwise activate the version when
                ready.
              </p>
              {formError && <div className="alert alert-error">{formError}</div>}
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={closeModal}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? "Saving…" : "Save version"}
              </button>
            </div>
          </form>
        </div>
      )}

      {versionModalOpen && library && (
        <div
          className="modal-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="prompt-version-modal-title"
          onClick={() => setVersionModalOpen(false)}
        >
          <form
            className="modal-panel modal-panel--md"
            onSubmit={submitVersion}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="modal-header">
              <h2 className="modal-title" id="prompt-version-modal-title">
                New prompt version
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
                The new version starts as a copy of the selected base version. You can then add,
                edit, or delete as many templates as you need under it.
              </p>
              <label className="field-label" htmlFor="prompt-version-base">
                Base version
              </label>
              <select
                id="prompt-version-base"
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
              <label className="field-label" htmlFor="prompt-version-message">
                Version message
              </label>
              <input
                id="prompt-version-message"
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
