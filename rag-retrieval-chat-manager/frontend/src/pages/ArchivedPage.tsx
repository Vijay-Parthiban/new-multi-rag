import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import PageHeader from "../components/PageHeader";
import { IconTrash } from "../components/Icons";
import {
  deleteArchivedSyntheticProfile,
  deleteArchivedUploadedProfile,
  deleteGuardLibrary,
  deletePromptLibrary,
  getArchivedGuardLibraryVersion,
  getArchivedPromptLibraryVersion,
  getSyntheticProfile,
  getUploadedProfile,
  listArchivedGuardLibraries,
  listArchivedPromptLibraries,
  listArchivedSyntheticProfiles,
  listArchivedUploadedProfiles,
  listSyntheticVersionItems,
  listUploadedVersionItems,
  type GuardLibraryDetail,
  type GuardVersionDetail,
  type PromptLibraryDetail,
  type PromptVersionDetail,
  type SyntheticProfile,
  type SyntheticProfileDetail,
  type SyntheticVersionItem,
} from "../api";
import { formatRelativeTime } from "../utils/format";

type SectionName =
  | "prompts"
  | "guard-configs"
  | "guard-evaluation"
  | "dataset-validator"
  | "synthetic-datasets"
  | "uploaded-datasets"
  | "offline-evaluation";

type DatasetSource = "synthetic" | "manual" | "both";

const SECTIONS: Record<
  SectionName,
  { title: string; description: string; backLabel: string; backTo: string; datasetSource?: DatasetSource }
> = {
  prompts: {
    title: "Archived Prompts",
    description: "Prompt versions linked to deleted Knowledge Products.",
    backLabel: "Prompts",
    backTo: "/prompts",
  },
  "guard-configs": {
    title: "Archived Guard Configs",
    description: "Guard config versions linked to deleted Knowledge Products.",
    backLabel: "Guard Config",
    backTo: "/guardrails/config",
  },
  "guard-evaluation": {
    title: "Archived Guard Evaluation Configs",
    description: "Guard config versions linked to deleted Knowledge Products.",
    backLabel: "Guard Evaluation",
    backTo: "/guardrails/evaluation",
  },
  "dataset-validator": {
    title: "Archived Dataset Validator Profiles",
    description: "Core and strategy profiles archived when their Knowledge Product was deleted.",
    backLabel: "Dataset Validator",
    backTo: "/dataset-validator",
    datasetSource: "both",
  },
  "synthetic-datasets": {
    title: "Archived Synthetic Datasets",
    description: "Synthetic dataset profiles and versions linked to deleted Knowledge Products.",
    backLabel: "Synthetic Datasets",
    backTo: "/synthetic-datasets",
    datasetSource: "synthetic",
  },
  "uploaded-datasets": {
    title: "Archived Uploaded Datasets",
    description: "Uploaded dataset profiles and versions linked to deleted Knowledge Products.",
    backLabel: "Uploaded Datasets",
    backTo: "/uploaded-datasets",
    datasetSource: "manual",
  },
  "offline-evaluation": {
    title: "Archived Offline Evaluation Datasets",
    description: "Synthetic and uploaded dataset profiles archived when their Knowledge Product was deleted.",
    backLabel: "Offline Evaluation",
    backTo: "/golden-evaluations",
    datasetSource: "both",
  },
};

function ArchivedShell({
  section,
  children,
}: {
  section: SectionName;
  children: React.ReactNode;
}) {
  const config = SECTIONS[section];
  return (
    <div className="page">
      <PageHeader
        title={config.title}
        description={config.description}
        breadcrumbs={[
          { label: "Overview", to: "/" },
          { label: config.backLabel, to: config.backTo },
          { label: "Archived" },
        ]}
        actions={
          <Link to={config.backTo} className="btn btn-secondary btn-sm">
            Back
          </Link>
        }
      />
      {children}
    </div>
  );
}

function ArchivedPrompts() {
  const [libraries, setLibraries] = useState<PromptLibraryDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, PromptVersionDetail>>({});

  useEffect(() => {
    void (async () => {
      try {
        setLibraries(await listArchivedPromptLibraries());
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "Could not load archived prompts.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const viewVersion = async (libraryId: string, versionId: string) => {
    const key = `${libraryId}:${versionId}`;
    if (selectedKey === key) {
      setSelectedKey(null);
      return;
    }
    setSelectedKey(key);
    if (details[key]) return;
    try {
      const detail = await getArchivedPromptLibraryVersion(libraryId, versionId);
      setDetails((prev) => ({ ...prev, [key]: detail }));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not load prompt version.");
    }
  };

  const removeLibrary = async (library: PromptLibraryDetail) => {
    const label = library.library.knowledge_product_name ?? library.library.knowledge_product_id;
    if (!window.confirm(`Permanently delete archived prompt versions for "${label}"?`)) return;
    setBusy(true);
    setError(null);
    try {
      await deletePromptLibrary(library.library.id);
      setLibraries((prev) => prev.filter((item) => item.library.id !== library.library.id));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not delete archived prompt library.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {error && <div className="alert alert-error">{error}</div>}
      {loading ? (
        <p className="muted">Loading archived prompts…</p>
      ) : libraries.length === 0 ? (
        <div className="panel panel-empty">
          <p className="muted" style={{ margin: 0 }}>
            No archived prompt versions.
          </p>
        </div>
      ) : (
        <div style={{ display: "grid", gap: "1rem" }}>
          {libraries.map((library) => (
            <section key={library.library.id} className="panel" style={{ padding: "1rem" }}>
              <div className="sd-profiles-head" style={{ marginBottom: "0.75rem" }}>
                <div>
                  <h2 className="sd-section-title">
                    {library.library.knowledge_product_name ??
                      library.library.knowledge_product_id}
                  </h2>
                  <p className="fabric-meta" style={{ margin: "0.25rem 0 0" }}>
                    Archived{" "}
                    {library.library.archived_at
                      ? formatRelativeTime(library.library.archived_at)
                      : "—"}{" "}
                    · {library.versions.length}{" "}
                    {library.versions.length === 1 ? "version" : "versions"}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-danger-ghost"
                  onClick={() => void removeLibrary(library)}
                  disabled={busy}
                >
                  <IconTrash size={14} />
                  Delete
                </button>
              </div>
              <div style={{ display: "grid", gap: "0.5rem" }}>
                {library.versions.map((version) => {
                  const key = `${library.library.id}:${version.id}`;
                  const detail = details[key];
                  const open = selectedKey === key;
                  return (
                    <div key={version.id} className="panel" style={{ padding: "0.75rem" }}>
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: "0.75rem",
                        }}
                      >
                        <div>
                          <strong>v{version.version_no}</strong>{" "}
                          <span className="fabric-meta">
                            {version.message} · {version.template_count}{" "}
                            {version.template_count === 1 ? "template" : "templates"} ·{" "}
                            {version.created_at ? formatRelativeTime(version.created_at) : "—"}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => void viewVersion(library.library.id, version.id)}
                        >
                          {open ? "Hide" : "View"}
                        </button>
                      </div>
                      {open && (
                        <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.75rem" }}>
                          {!detail ? (
                            <p className="muted" style={{ margin: 0 }}>
                              Loading prompt data…
                            </p>
                          ) : detail.templates.length === 0 ? (
                            <p className="muted" style={{ margin: 0 }}>
                              No templates in this version.
                            </p>
                          ) : (
                            detail.templates.map((template) => (
                              <article key={template.id} className="prompt-template-card">
                                <strong>{template.name}</strong>
                                {template.description && (
                                  <div className="fabric-meta">{template.description}</div>
                                )}
                                <pre className="prompt-template-content">{template.content}</pre>
                              </article>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </>
  );
}

function ArchivedGuardConfigs() {
  const [libraries, setLibraries] = useState<GuardLibraryDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, GuardVersionDetail>>({});

  useEffect(() => {
    void (async () => {
      try {
        setLibraries(await listArchivedGuardLibraries());
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "Could not load archived guard configs.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const viewVersion = async (libraryId: string, versionId: string) => {
    const key = `${libraryId}:${versionId}`;
    if (selectedKey === key) {
      setSelectedKey(null);
      return;
    }
    setSelectedKey(key);
    if (details[key]) return;
    try {
      const detail = await getArchivedGuardLibraryVersion(libraryId, versionId);
      setDetails((prev) => ({ ...prev, [key]: detail }));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not load guard config version.");
    }
  };

  const removeLibrary = async (library: GuardLibraryDetail) => {
    const label = library.library.knowledge_product_name ?? library.library.knowledge_product_id;
    if (!window.confirm(`Permanently delete archived guard config versions for "${label}"?`)) return;
    setBusy(true);
    setError(null);
    try {
      await deleteGuardLibrary(library.library.id);
      setLibraries((prev) => prev.filter((item) => item.library.id !== library.library.id));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not delete archived guard library.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {error && <div className="alert alert-error">{error}</div>}
      {loading ? (
        <p className="muted">Loading archived guard configs…</p>
      ) : libraries.length === 0 ? (
        <div className="panel panel-empty">
          <p className="muted" style={{ margin: 0 }}>
            No archived guard config versions.
          </p>
        </div>
      ) : (
        <div style={{ display: "grid", gap: "1rem" }}>
          {libraries.map((library) => (
            <section key={library.library.id} className="panel" style={{ padding: "1rem" }}>
              <div className="sd-profiles-head" style={{ marginBottom: "0.75rem" }}>
                <div>
                  <h2 className="sd-section-title">
                    {library.library.knowledge_product_name ??
                      library.library.knowledge_product_id}
                  </h2>
                  <p className="fabric-meta" style={{ margin: "0.25rem 0 0" }}>
                    Archived{" "}
                    {library.library.archived_at
                      ? formatRelativeTime(library.library.archived_at)
                      : "—"}{" "}
                    · {library.versions.length}{" "}
                    {library.versions.length === 1 ? "version" : "versions"}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-danger-ghost"
                  onClick={() => void removeLibrary(library)}
                  disabled={busy}
                >
                  <IconTrash size={14} />
                  Delete
                </button>
              </div>
              <div style={{ display: "grid", gap: "0.5rem" }}>
                {library.versions.map((version) => {
                  const key = `${library.library.id}:${version.id}`;
                  const detail = details[key];
                  const open = selectedKey === key;
                  return (
                    <div key={version.id} className="panel" style={{ padding: "0.75rem" }}>
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: "0.75rem",
                        }}
                      >
                        <div>
                          <strong>v{version.version_no}</strong>{" "}
                          <span className="fabric-meta">
                            {version.message} · {version.config_count}{" "}
                            {version.config_count === 1 ? "config" : "configs"} ·{" "}
                            {version.created_at ? formatRelativeTime(version.created_at) : "—"}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => void viewVersion(library.library.id, version.id)}
                        >
                          {open ? "Hide" : "View"}
                        </button>
                      </div>
                      {open && (
                        <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.75rem" }}>
                          {!detail ? (
                            <p className="muted" style={{ margin: 0 }}>
                              Loading guard config data…
                            </p>
                          ) : detail.configs.length === 0 ? (
                            <p className="muted" style={{ margin: 0 }}>
                              No guard configs in this version.
                            </p>
                          ) : (
                            detail.configs.map((config) => (
                              <article key={config.id} className="prompt-template-card">
                                <strong>{config.name}</strong>
                                {config.description && (
                                  <div className="fabric-meta">{config.description}</div>
                                )}
                                <div className="fabric-meta">
                                  Mode: {config.mode} · Guards: {config.guards.join(", ")}
                                </div>
                                <pre className="prompt-template-content">
                                  {JSON.stringify(config.settings ?? {}, null, 2)}
                                </pre>
                              </article>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </>
  );
}

type ArchivedProfileItem = { profile: SyntheticProfile; source: "synthetic" | "manual" };
type RowsState = { count: number; items: SyntheticVersionItem[] };

function ArchivedDatasets({ source }: { source: DatasetSource }) {
  const [items, setItems] = useState<ArchivedProfileItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, SyntheticProfileDetail>>({});
  const [rows, setRows] = useState<Record<string, RowsState>>({});

  useEffect(() => {
    void (async () => {
      try {
        const [synthetic, manual] = await Promise.all([
          source === "manual"
            ? Promise.resolve([] as SyntheticProfile[])
            : listArchivedSyntheticProfiles(),
          source === "synthetic"
            ? Promise.resolve([] as SyntheticProfile[])
            : listArchivedUploadedProfiles(),
        ]);
        setItems([
          ...synthetic.map((profile) => ({ profile, source: "synthetic" as const })),
          ...manual.map((profile) => ({ profile, source: "manual" as const })),
        ]);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "Could not load archived datasets.");
      } finally {
        setLoading(false);
      }
    })();
  }, [source]);

  const viewProfile = async (item: ArchivedProfileItem) => {
    if (openId === item.profile.id) {
      setOpenId(null);
      return;
    }
    setOpenId(item.profile.id);
    if (details[item.profile.id]) return;
    try {
      const detail =
        item.source === "manual"
          ? await getUploadedProfile(item.profile.id)
          : await getSyntheticProfile(item.profile.id);
      setDetails((prev) => ({ ...prev, [item.profile.id]: detail }));
      const entries = await Promise.all(
        detail.versions.flatMap((version) =>
          version.datasets.map(async (dataset) => {
            const result =
              item.source === "manual"
                ? await listUploadedVersionItems(version.id, dataset.kind, 0, 20)
                : await listSyntheticVersionItems(version.id, dataset.kind, 0, 20);
            return [dataset.id, result] as const;
          }),
        ),
      );
      setRows((prev) => ({ ...prev, ...Object.fromEntries(entries) }));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not load archived dataset.");
    }
  };

  const removeProfile = async (item: ArchivedProfileItem) => {
    if (
      !window.confirm(
        `Permanently delete archived profile "${item.profile.name}"? Its versions and datasets will be removed.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (item.source === "manual") {
        await deleteArchivedUploadedProfile(item.profile.id);
      } else {
        await deleteArchivedSyntheticProfile(item.profile.id);
      }
      setItems((prev) => prev.filter((entry) => entry.profile.id !== item.profile.id));
      setOpenId((prev) => (prev === item.profile.id ? null : prev));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Could not delete archived profile.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {error && <div className="alert alert-error">{error}</div>}
      {loading ? (
        <p className="muted">Loading archived datasets…</p>
      ) : items.length === 0 ? (
        <div className="panel panel-empty">
          <p className="muted" style={{ margin: 0 }}>
            No archived datasets.
          </p>
        </div>
      ) : (
        <div style={{ display: "grid", gap: "1rem" }}>
          {items.map((item) => {
            const profile = item.profile;
            const open = openId === profile.id;
            const detail = details[profile.id];
            const type = (profile.profile_type ?? "core") === "core" ? "Core" : "Strategy";
            const sourceLabel = item.source === "synthetic" ? "Synthetic" : "Manual";
            return (
              <section key={`${item.source}-${profile.id}`} className="panel" style={{ padding: "1rem" }}>
                <div className="sd-profiles-head" style={{ marginBottom: "0.75rem" }}>
                  <div>
                    <h2 className="sd-section-title">{profile.name}</h2>
                    <p className="fabric-meta" style={{ margin: "0.25rem 0 0" }}>
                      {profile.knowledge_product_name ?? profile.knowledge_product_id} · {type} ·{" "}
                      {sourceLabel} · {profile.version_count}{" "}
                      {profile.version_count === 1 ? "version" : "versions"} · Archived{" "}
                      {profile.archived_at ? formatRelativeTime(profile.archived_at) : "—"}
                    </p>
                  </div>
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() => void viewProfile(item)}
                    >
                      {open ? "Hide" : "View"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger-ghost"
                      onClick={() => void removeProfile(item)}
                      disabled={busy}
                    >
                      <IconTrash size={14} />
                      Delete
                    </button>
                  </div>
                </div>
                {open && (
                  <div style={{ display: "grid", gap: "0.75rem" }}>
                    {!detail ? (
                      <p className="muted" style={{ margin: 0 }}>
                        Loading dataset data…
                      </p>
                    ) : detail.versions.length === 0 ? (
                      <p className="muted" style={{ margin: 0 }}>
                        This profile has no versions.
                      </p>
                    ) : (
                      detail.versions.map((version) => (
                        <div key={version.id} className="panel" style={{ padding: "0.75rem" }}>
                          <h3 className="panel-title">
                            v{version.version_no}
                            {version.description ? ` · ${version.description}` : ""}
                            {version.status ? ` · ${version.status}` : ""}
                          </h3>
                          {version.datasets.length === 0 ? (
                            <p className="muted" style={{ margin: "0.5rem 0 0" }}>
                              No datasets in this version.
                            </p>
                          ) : (
                            <div style={{ display: "grid", gap: "0.75rem", marginTop: "0.5rem" }}>
                              {version.datasets.map((dataset) => {
                                const data = rows[dataset.id];
                                return (
                                  <div key={dataset.id} style={{ display: "grid", gap: "0.35rem" }}>
                                    <div className="fabric-meta">
                                      <strong>
                                        {dataset.kind === "single_turn" ? "Single-turn" : "Multi-turn"}
                                      </strong>{" "}
                                      · {dataset.row_count ?? data?.count ?? 0} rows
                                      {data && data.count > data.items.length
                                        ? ` · showing ${data.items.length}`
                                        : ""}
                                    </div>
                                    {!data ? (
                                      <span className="muted">Loading rows…</span>
                                    ) : data.items.length === 0 ? (
                                      <span className="muted">No rows.</span>
                                    ) : (
                                      <div className="fabric-viewer-scroll">
                                        <table className="fabric-table">
                                          <thead>
                                            <tr>
                                              <th scope="col">Question</th>
                                              <th scope="col">Ground truth</th>
                                              <th scope="col">Sources</th>
                                              <th scope="col">Turns</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {data.items.map((row) => (
                                              <tr key={row.id}>
                                                <td>{row.question}</td>
                                                <td>{row.ground_truth_answer ?? "—"}</td>
                                                <td>
                                                  {row.expected_sources
                                                    .map((source) =>
                                                      typeof source === "object" &&
                                                      source !== null &&
                                                      "name" in source
                                                        ? String((source as { name: unknown }).name)
                                                        : String(source),
                                                    )
                                                    .join(", ") || "—"}
                                                </td>
                                                <td>{row.turns?.length ?? 1}</td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      </div>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
    </>
  );
}

export default function ArchivedPage({ section }: { section: string }) {
  const config = SECTIONS[section as SectionName];
  if (!config) {
    return (
      <div className="page">
        <PageHeader
          title="Archived"
          description="Archived records linked to deleted Knowledge Products."
          breadcrumbs={[{ label: "Overview", to: "/" }, { label: "Archived" }]}
        />
        <div className="panel panel-empty">
          <p className="muted" style={{ margin: 0 }}>
            Unknown archive section.
          </p>
        </div>
      </div>
    );
  }
  return (
    <ArchivedShell section={section as SectionName}>
      {section === "prompts" ? (
        <ArchivedPrompts />
      ) : section === "guard-configs" || section === "guard-evaluation" ? (
        <ArchivedGuardConfigs />
      ) : (
        <ArchivedDatasets
          source={config.datasetSource ?? "both"}
        />
      )}
    </ArchivedShell>
  );
}
