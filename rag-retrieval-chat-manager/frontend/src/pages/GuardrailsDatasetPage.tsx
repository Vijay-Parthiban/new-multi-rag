import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";

import PageHeader from "../components/PageHeader";
import Pager from "../components/Pager";
import StatusBadge from "../components/StatusBadge";
import {
  IconChevronRight,
  IconPlus,
  IconRefresh,
  IconTrash,
  IconUpload,
} from "../components/Icons";
import {
  activateGuardrailsDatasetVersion,
  createGuardrailsDatasetProfile,
  createGuardrailsDatasetVersion,
  deleteGuardrailsDatasetProfile,
  deleteGuardrailsDatasetVersion,
  deleteGuardrailsVersionDataset,
  getGuardrailsDatasetProfile,
  listGuardrailsDatasetProfiles,
  listGuardrailsVersionItems,
  uploadGuardrailsVersionDataset,
  type GuardrailsDatasetItem,
  type GuardrailsDatasetProfile,
  type GuardrailsDatasetProfileDetail,
  type GuardrailsDatasetVersion,
} from "../api";
import { formatRelativeTime } from "../utils/format";

const ACCEPT = ".json";
const PAGE_SIZE = 20;

export default function GuardrailsDatasetPage() {
  const [profiles, setProfiles] = useState<GuardrailsDatasetProfile[]>([]);
  const [profileId, setProfileId] = useState<string | null>(null);
  const [detail, setDetail] = useState<GuardrailsDatasetProfileDetail | null>(null);
  const [versionId, setVersionId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [profileFormOpen, setProfileFormOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");

  const [creatorOpen, setCreatorOpen] = useState(false);
  const [newVersionNo, setNewVersionNo] = useState("");
  const [newVersionDescription, setNewVersionDescription] = useState("");

  const [pick, setPick] = useState<File | null>(null);
  const [rowsOpen, setRowsOpen] = useState(false);
  const [rows, setRows] = useState<GuardrailsDatasetItem[]>([]);
  const [rowCount, setRowCount] = useState(0);
  const [page, setPage] = useState(0);
  const [selectedRow, setSelectedRow] = useState<GuardrailsDatasetItem | null>(null);

  const versionRef = useRef<HTMLElement | null>(null);

  const profile = detail?.profile ?? profiles.find((item) => item.id === profileId) ?? null;
  const version = detail?.versions.find((item) => item.id === versionId) ?? null;
  const nextVersionNo = (detail?.versions[0]?.version_no ?? 0) + 1;

  const loadProfiles = useCallback(async () => {
    const next = await listGuardrailsDatasetProfiles();
    setProfiles(next);
    return next;
  }, []);

  const loadDetail = useCallback(async (id: string) => {
    const next = await getGuardrailsDatasetProfile(id);
    setDetail(next);
    return next;
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        await loadProfiles();
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : String(exc));
      } finally {
        setLoading(false);
      }
    })();
  }, [loadProfiles]);

  useEffect(() => {
    if (!versionId || !rowsOpen) return;
    let alive = true;
    void (async () => {
      try {
        const res = await listGuardrailsVersionItems(versionId, page * PAGE_SIZE, PAGE_SIZE);
        if (!alive) return;
        setRows(res.items);
        setRowCount(res.count);
      } catch (exc) {
        if (alive) setError(exc instanceof Error ? exc.message : String(exc));
      }
    })();
    return () => {
      alive = false;
    };
  }, [versionId, rowsOpen, page]);

  useEffect(() => {
    if (version) versionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [version?.id]);

  const resetVersionView = () => {
    setVersionId(null);
    setRowsOpen(false);
    setRows([]);
    setRowCount(0);
    setSelectedRow(null);
    setPage(0);
    setPick(null);
  };

  const openProfile = async (id: string) => {
    setBusy(true);
    setError(null);
    setPick(null);
    setRowsOpen(false);
    setSelectedRow(null);
    try {
      const next = await loadDetail(id);
      setProfileId(id);
      setVersionId(next.versions[0]?.id ?? null);
      setCreatorOpen(next.versions.length === 0);
      setProfileFormOpen(false);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const backToProfiles = () => {
    setProfileId(null);
    setDetail(null);
    resetVersionView();
    setCreatorOpen(false);
  };

  const refresh = async () => {
    setBusy(true);
    setError(null);
    try {
      await loadProfiles();
      if (profileId) await loadDetail(profileId);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onCreateProfile = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await createGuardrailsDatasetProfile({
        name: newName.trim(),
        description: newDescription.trim() || null,
      });
      setNewName("");
      setNewDescription("");
      setProfileFormOpen(false);
      await loadProfiles();
      await openProfile(created.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onCreateVersion = async (event: FormEvent) => {
    event.preventDefault();
    if (!profileId) return;
    setBusy(true);
    setError(null);
    try {
      const created = await createGuardrailsDatasetVersion(profileId, {
        version_no: newVersionNo ? Number(newVersionNo) : undefined,
        description: newVersionDescription.trim() || null,
      });
      setNewVersionNo("");
      setNewVersionDescription("");
      setCreatorOpen(false);
      const next = await loadDetail(profileId);
      setProfiles((prev) =>
        prev.map((item) =>
          item.id === profileId ? { ...item, version_count: next.versions.length } : item,
        ),
      );
      setVersionId(created.id);
      setPick(null);
      setRowsOpen(false);
      setSelectedRow(null);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onActivateVersion = async (row: GuardrailsDatasetVersion) => {
    setBusy(true);
    setError(null);
    try {
      await activateGuardrailsDatasetVersion(row.id);
      if (profileId) await loadDetail(profileId);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onDeleteProfile = async () => {
    if (!profile) return;
    if (
      !window.confirm(
        `Delete the profile "${profile.name}"? Delete its versions first if it has any.`,
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await deleteGuardrailsDatasetProfile(profile.id);
      backToProfiles();
      await loadProfiles();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onDeleteVersion = async (row: GuardrailsDatasetVersion) => {
    if (!window.confirm(`Delete version ${row.version_no} and the guardrails dataset it holds?`))
      return;
    setBusy(true);
    setError(null);
    try {
      await deleteGuardrailsDatasetVersion(row.id);
      if (versionId === row.id) resetVersionView();
      if (profileId) {
        const next = await loadDetail(profileId);
        setProfiles((prev) =>
          prev.map((item) =>
            item.id === profileId ? { ...item, version_count: next.versions.length } : item,
          ),
        );
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const onPick = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) setPick(file);
  };

  const onUpload = async () => {
    if (!pick || !versionId) return;
    setUploading(true);
    setError(null);
    try {
      const updated = await uploadGuardrailsVersionDataset(versionId, pick);
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              versions: prev.versions.map((item) => (item.id === updated.id ? updated : item)),
            }
          : prev,
      );
      setPick(null);
      if (rowsOpen) setPage(0);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setUploading(false);
    }
  };

  const onDeleteDataset = async () => {
    if (!versionId) return;
    if (!window.confirm("Delete this guardrails dataset and its rows?")) return;
    setBusy(true);
    setError(null);
    try {
      await deleteGuardrailsVersionDataset(versionId);
      if (rowsOpen) {
        setRowsOpen(false);
        setRows([]);
        setRowCount(0);
        setSelectedRow(null);
      }
      if (profileId) await loadDetail(profileId);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const viewRows = () => {
    setRowsOpen(true);
    setPage(0);
    setRows([]);
    setSelectedRow(null);
  };

  const dataset = version?.dataset ?? null;

  return (
    <div className="page">
      <PageHeader
        title="Guardrails Dataset"
        description="Group guardrails JSON datasets into named profiles with numbered versions. Upload one guardrails dataset file per version, activate the version you want to use, and inspect its rows."
        breadcrumbs={[
          { label: "Overview", to: "/" },
          { label: "Guardrails Dataset", to: "/guardrails/dataset" },
        ]}
        actions={
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => void refresh()}
            disabled={busy}
          >
            <IconRefresh size={14} />
            Refresh
          </button>
        }
      />

      {error && <p className="form-error">{error}</p>}

      {!profileId ? (
        <section className="sd-profiles">
          <div className="sd-profiles-head">
            <h2 className="sd-section-title">Profiles</h2>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => setProfileFormOpen((prev) => !prev)}
            >
              <IconPlus size={14} />
              New profile
            </button>
          </div>

          {profileFormOpen && (
            <form className="panel sd-form sd-form--wide" onSubmit={onCreateProfile}>
              <div className="sd-grid">
                <div className="sd-field">
                  <label htmlFor="gd-new-name">Name</label>
                  <input
                    className="input"
                    id="gd-new-name"
                    value={newName}
                    onChange={(event) => setNewName(event.target.value)}
                    placeholder="Guardrails core suite"
                    required
                  />
                </div>
                <div className="sd-field">
                  <label htmlFor="gd-new-description">Description</label>
                  <input
                    className="input"
                    id="gd-new-description"
                    value={newDescription}
                    onChange={(event) => setNewDescription(event.target.value)}
                    placeholder="What these guardrails datasets cover"
                  />
                </div>
              </div>
              <div className="sd-form-actions">
                <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                  Create profile
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setProfileFormOpen(false)}
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          {loading ? (
            <p className="muted">Loading...</p>
          ) : profiles.length === 0 ? (
            <div className="panel panel-empty">
              <p className="muted" style={{ margin: 0 }}>
                No guardrails dataset profile yet.
              </p>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => setProfileFormOpen(true)}
              >
                <IconPlus size={14} />
                New profile
              </button>
            </div>
          ) : (
            <div className="sd-cards">
              {profiles.map((item) => (
                <div key={item.id} className="sd-card">
                  <span className="sd-card-name">{item.name}</span>
                  <span className="sd-card-kp">{item.description ?? "No description"}</span>
                  <span className="sd-card-foot">
                    <span className="sd-card-count">
                      {item.version_count} {item.version_count === 1 ? "version" : "versions"}
                    </span>
                    <span className="sd-card-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-secondary"
                        onClick={() => void openProfile(item.id)}
                        disabled={busy}
                      >
                        Open
                      </button>
                    </span>
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : (
        <>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ marginBottom: "0.75rem" }}
            onClick={backToProfiles}
          >
            <IconChevronRight size={14} className="sd-back-icon" />
            All profiles
          </button>

          <div className="sd-profile-head">
            <div>
              <h2 className="sd-section-title">{profile?.name ?? "Profile"}</h2>
              <p className="fabric-meta">{profile?.description ?? "No description"}</p>
            </div>
            <div className="sd-header-actions">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => setCreatorOpen((prev) => !prev)}
                disabled={busy}
              >
                <IconPlus size={14} />
                New version
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => void onDeleteProfile()}
                disabled={busy}
                aria-label="Delete profile"
                title="Delete profile"
              >
                <IconTrash size={14} />
              </button>
            </div>
          </div>

          {creatorOpen && (
            <form className="panel sd-creator" onSubmit={onCreateVersion}>
              <div className="panel-header">
                <h3 className="panel-title">New version</h3>
                <span className="fabric-meta">Uploads arrive after creation</span>
              </div>
              <div className="sd-creator-body">
                <div className="sd-grid">
                  <div className="sd-field">
                    <label htmlFor="gd-version-no">Version no</label>
                    <input
                      className="input"
                      id="gd-version-no"
                      type="number"
                      min={1}
                      placeholder={String(nextVersionNo)}
                      value={newVersionNo}
                      onChange={(event) => setNewVersionNo(event.target.value)}
                    />
                  </div>
                  <div className="sd-field">
                    <label htmlFor="gd-version-description">Description</label>
                    <input
                      className="input"
                      id="gd-version-description"
                      value={newVersionDescription}
                      onChange={(event) => setNewVersionDescription(event.target.value)}
                      placeholder="Baseline guardrail checks"
                    />
                  </div>
                </div>
                <div className="sd-form-actions">
                  <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                    Create version
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setCreatorOpen(false)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            </form>
          )}

          <div className="panel sd-versions">
            <div className="panel-header">
              <h3 className="panel-title">Versions</h3>
              <span className="fabric-meta">{detail?.versions.length ?? 0}</span>
            </div>
            {(detail?.versions.length ?? 0) === 0 ? (
              <p className="muted sd-empty">
                No version yet. Create one, then upload a guardrails JSON file into it.
              </p>
            ) : (
              <table className="fabric-table">
                <thead>
                  <tr>
                    <th scope="col">Version</th>
                    <th scope="col">Rows</th>
                    <th scope="col">Status</th>
                    <th scope="col">Created</th>
                    <th scope="col">Active</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(detail?.versions ?? []).map((row) => (
                    <tr
                      key={row.id}
                      className={versionId === row.id ? "sd-row-open" : undefined}
                      aria-current={versionId === row.id ? "true" : undefined}
                    >
                      <td>
                        <div className="sd-entry">
                          <span className="sd-num">v{row.version_no}</span>
                          {row.description && (
                            <span className="sd-entry-desc">{row.description}</span>
                          )}
                        </div>
                      </td>
                      <td>{row.dataset?.row_count ?? 0}</td>
                      <td>
                        <StatusBadge status={row.status} />
                      </td>
                      <td>{row.created_at ? formatRelativeTime(row.created_at) : "—"}</td>
                      <td>
                        {row.is_active ? (
                          <StatusBadge status="active" />
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => void onActivateVersion(row)}
                            disabled={busy || !row.dataset}
                            title={!row.dataset ? "Upload a guardrails dataset first" : undefined}
                          >
                            Activate
                          </button>
                        )}
                      </td>
                      <td>
                        <div className="sd-row-actions">
                          <button
                            type="button"
                            className="btn btn-sm btn-secondary"
                            onClick={() => {
                              if (versionId === row.id) {
                                resetVersionView();
                              } else {
                                setVersionId(row.id);
                                setRowsOpen(false);
                                setSelectedRow(null);
                                setPick(null);
                              }
                            }}
                          >
                            {versionId === row.id ? "Close" : "View"}
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => void onDeleteVersion(row)}
                            disabled={busy}
                            aria-label={`Delete version ${row.version_no}`}
                            title={`Delete version ${row.version_no}`}
                          >
                            <IconTrash size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {version && (
            <section className="panel sd-version" ref={versionRef}>
              <div className="panel-header">
                <div className="sd-version-title">
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={resetVersionView}
                    aria-label="Back to versions"
                    title="Back to versions"
                  >
                    <IconChevronRight size={14} className="sd-back-icon" />
                  </button>
                  <h3 className="panel-title sd-num">v{version.version_no}</h3>
                  {version.description && (
                    <span className="fabric-meta">{version.description}</span>
                  )}
                </div>
                {version.is_active ? (
                  <StatusBadge status="active" />
                ) : (
                  <button
                    type="button"
                    className="btn btn-sm btn-secondary"
                    onClick={() => void onActivateVersion(version)}
                    disabled={busy || !version.dataset}
                    title={!version.dataset ? "Upload a guardrails dataset first" : undefined}
                  >
                    Activate version
                  </button>
                )}
              </div>

              <div className="sd-version-body">
                <div className="sd-panes sd-panes--single">
                  <section className="sd-slot">
                    <div className="sd-slot-head">
                      <h3 className="sd-pane-title">Guardrails dataset</h3>
                      {dataset ? (
                        <StatusBadge status="completed" />
                      ) : (
                        <span className="fabric-meta">Not uploaded</span>
                      )}
                    </div>

                    <div className="sd-slot-body">
                      {dataset ? (
                        <dl className="sd-facts">
                          <div>
                            <dt>Rows</dt>
                            <dd>{dataset.row_count}</dd>
                          </div>
                          <div>
                            <dt>File</dt>
                            <dd className="sd-file-name">
                              {dataset.original_filename ?? "—"}
                            </dd>
                          </div>
                          <div>
                            <dt>Uploaded</dt>
                            <dd>
                              {dataset.created_at
                                ? formatRelativeTime(dataset.created_at)
                                : "—"}
                            </dd>
                          </div>
                        </dl>
                      ) : (
                        <p className="muted sd-slot-hint">
                          Upload a guardrails JSON file: an object with an{" "}
                          <code>items</code> array, or a JSON list of rows.
                        </p>
                      )}

                      <input
                        className="sd-file"
                        id="gd-file"
                        type="file"
                        accept={ACCEPT}
                        title="Guardrails JSON file"
                        aria-label={`${dataset ? "Replace" : "Upload"} guardrails dataset file`}
                        onChange={onPick}
                        disabled={uploading}
                      />

                      <div className="sd-slot-actions">
                        <button
                          type="button"
                          className={`btn btn-sm ${dataset ? "btn-secondary" : "btn-primary"}`}
                          onClick={() => void onUpload()}
                          disabled={!pick || uploading}
                        >
                          <IconUpload size={14} />
                          {uploading ? "Uploading..." : dataset ? "Replace dataset" : "Upload dataset"}
                        </button>
                        {dataset && (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm btn-secondary"
                              onClick={viewRows}
                            >
                              View rows
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-danger-ghost"
                              onClick={() => void onDeleteDataset()}
                              disabled={busy || uploading}
                            >
                              <IconTrash size={14} />
                              Delete
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </section>
                </div>
              </div>

              {rowsOpen && (
                <div className="sd-rows">
                  <div className="sd-rows-head">
                    <h3 className="panel-title">Rows</h3>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={() => {
                        setRowsOpen(false);
                        setRows([]);
                        setRowCount(0);
                        setSelectedRow(null);
                      }}
                    >
                      Close
                    </button>
                  </div>
                  {rows.length === 0 ? (
                    <p className="sd-empty muted">No rows yet.</p>
                  ) : (
                    <div className="fabric-viewer-scroll">
                      <table className="fabric-table">
                        <thead>
                          <tr>
                            <th scope="col" className="fabric-th-num">
                              #
                            </th>
                            <th scope="col">Text</th>
                            <th scope="col">Phase</th>
                            <th scope="col">Expected</th>
                            <th scope="col">Guard</th>
                            <th scope="col">Category</th>
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((row, index) => {
                            const position = page * PAGE_SIZE + index + 1;
                            return (
                              <tr
                                key={row.id}
                                className="sd-row-click"
                                onClick={() => setSelectedRow(row)}
                              >
                                <td className="fabric-th-num">{position}</td>
                                <td>
                                  <span className="sd-cell-clamp" title={row.text}>
                                    {row.text}
                                  </span>
                                </td>
                                <td>{row.phase}</td>
                                <td>{row.expected_blocked ? "Block" : "Allow"}</td>
                                <td>{row.expected_guard ?? "—"}</td>
                                <td>{row.category ?? "—"}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <Pager
                    page={page}
                    pageCount={Math.max(1, Math.ceil(rowCount / PAGE_SIZE))}
                    from={page * PAGE_SIZE + 1}
                    to={Math.min(rowCount, (page + 1) * PAGE_SIZE)}
                    total={rowCount}
                    onChange={(next) => {
                      setPage(next);
                      setSelectedRow(null);
                    }}
                  />
                  {selectedRow && (
                    <div className="panel">
                      <div className="panel-header">
                        <h3 className="panel-title">Row detail</h3>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={() => setSelectedRow(null)}
                        >
                          Close
                        </button>
                      </div>
                      <dl className="sd-facts">
                        <div>
                          <dt>Text</dt>
                          <dd style={{ whiteSpace: "pre-wrap" }}>{selectedRow.text}</dd>
                        </div>
                        <div>
                          <dt>Expected</dt>
                          <dd>
                            {selectedRow.expected_blocked ? "Block" : "Allow"}
                            {selectedRow.expected_guard
                              ? ` · ${selectedRow.expected_guard}`
                              : ""}
                          </dd>
                        </div>
                        <div>
                          <dt>Metadata</dt>
                          <dd>
                            <pre style={{ whiteSpace: "pre-wrap", margin: 0 }}>
                              {JSON.stringify(selectedRow.metadata, null, 2)}
                            </pre>
                          </dd>
                        </div>
                      </dl>
                    </div>
                  )}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
