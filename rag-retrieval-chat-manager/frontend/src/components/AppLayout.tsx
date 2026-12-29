import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useEffect, useMemo, useState } from "react";
import { KEYCLOAK_ENABLED, currentUsername, logout } from "../auth";
import { IconChat, IconCheckCircle, IconChevronRight, IconGuardrails, IconHome, IconIngestion, IconPipeline, IconPrompts, IconEvaluation, IconSparkles, IconUpload } from "./Icons";
import HomePage from "../pages/HomePage";
import BrowsePage from "../pages/BrowsePage";
import UploadPage from "../pages/UploadPage";
import DirectoryPage from "../pages/DirectoryPage";
import FileViewerPage from "../pages/FileViewerPage";
import PipelinesPage from "../pages/PipelinesPage";
import ChatPage from "../pages/ChatPage";
import EvaluationsPage from "../pages/EvaluationsPage";
import EvalRunDetailPage from "../pages/EvalRunDetailPage";
import GoldenEvaluationsPage from "../pages/GoldenEvaluationsPage";
import LeaderboardPage from "../pages/LeaderboardPage";
import DatasetValidatorPage from "../pages/DatasetValidatorPage";
import UploadedDatasetsPage from "../pages/UploadedDatasetsPage";
import SyntheticDatasetPage from "../pages/SyntheticDatasetPage";
import PromptsPage from "../pages/PromptsPage";
import GuardrailsConfigPage from "../pages/GuardrailsConfigPage";
import GuardrailsTracesPage from "../pages/GuardrailsTracesPage";
import GuardrailsDatasetPage from "../pages/GuardrailsDatasetPage";
import GuardrailsEvaluationPage from "../pages/GuardrailsEvaluationPage";
import ArchivedPage from "../pages/ArchivedPage";
import SourcesPage from "../pages/SourcesPage";
import SourceDetailPage from "../pages/SourceDetailPage";
import KnowledgeStorePage from "../pages/KnowledgeStorePage";
import KnowledgeProductPage from "../pages/KnowledgeProductPage";
import { IconDatabase } from "./Icons";

const NAV: { to: string; label: string; icon: typeof IconHome; end?: boolean }[] = [
  { to: "/", label: "Overview", icon: IconHome, end: true },
  { to: "/knowledge-store", label: "Knowledge Store", icon: IconDatabase },
  { to: "/pipelines", label: "Pipelines", icon: IconPipeline },
  { to: "/chat", label: "Chat", icon: IconChat },
  { to: "/prompts", label: "Prompts", icon: IconPrompts },
  { to: "/evaluations", label: "Real Time Monitoring", icon: IconEvaluation },
  { to: "/dataset-validator", label: "Dataset Validator", icon: IconCheckCircle },
  { to: "/uploaded-datasets", label: "Uploaded Datasets", icon: IconUpload },
  { to: "/synthetic-datasets", label: "Synthetic Datasets", icon: IconSparkles },
  { to: "/golden-evaluations", label: "Offline Evaluation", icon: IconEvaluation },
  { to: "/leaderboard", label: "Performance Leaderboard", icon: IconEvaluation },
  { to: "/guardrails/dataset", label: "Guardrails Dataset", icon: IconUpload },
  { to: "/guardrails/config", label: "Guard Config", icon: IconGuardrails },
  { to: "/guardrails/traces", label: "Guard Traces", icon: IconGuardrails },
  { to: "/guardrails/evaluation", label: "Guard Evaluation", icon: IconGuardrails },
];

/**
 * Persistent page wrapper: once a page is first visited it stays mounted, but hidden
 * pages are not mounted at all. That keeps form state across navigation without making
 * every page fetch its data on initial load.
 */
function PersistentPage({
  visible,
  children,
}: {
  visible: boolean;
  children: React.ReactNode;
}) {
  return (
    <div
      className={`persistent-page${visible ? " persistent-page--active" : ""}`}
      aria-hidden={!visible}
    >
      {children}
    </div>
  );
}

function useMountedPages(activePage: string | null): Set<string> {
  const [mounted, setMounted] = useState<Set<string>>(
    () => new Set(activePage ? [activePage] : []),
  );
  useEffect(() => {
    if (!activePage) return;
    setMounted((prev) => (prev.has(activePage) ? prev : new Set(prev).add(activePage)));
  }, [activePage]);
  return mounted;
}

/** Extract route params from pathname since pages aren't inside <Route> */
function useRouteParams(path: string) {
  return useMemo(() => {
    // /archived/:section
    const archivedMatch = path.match(/^\/archived\/([^/]+)\/?$/);
    if (archivedMatch) return { section: archivedMatch[1], type: "archived" as const };
    // /browse/:name/view/:fileId
    const viewMatch = path.match(/^\/browse\/([^/]+)\/view\/([^/]+)/);
    if (viewMatch) return { name: viewMatch[1], fileId: viewMatch[2], type: "viewer" as const };

    // /directories/:name/view/:fileId (legacy)
    const legacyViewMatch = path.match(/^\/directories\/([^/]+)\/view\/([^/]+)/);
    if (legacyViewMatch) return { name: legacyViewMatch[1], fileId: legacyViewMatch[2], type: "viewer" as const };

    // /files/:id/view (legacy)
    const filesViewMatch = path.match(/^\/files\/([^/]+)\/view/);
    if (filesViewMatch) return { name: undefined, fileId: filesViewMatch[1], type: "viewer" as const };

    // /browse/:name
    const dirMatch = path.match(/^\/browse\/([^/]+)\/?$/);
    if (dirMatch) return { name: dirMatch[1], type: "directory" as const };

    // /directories/:name (legacy)
    const legacyDirMatch = path.match(/^\/directories\/([^/]+)\/?$/);
    if (legacyDirMatch) return { name: legacyDirMatch[1], type: "directory" as const };
    // /sources/:id
    const sourceMatch = path.match(/^\/sources\/([^/]+)\/?$/);
    if (sourceMatch) return { id: sourceMatch[1], type: "source-detail" as const };

    // /knowledge-store/:id
    const knowledgeProductMatch = path.match(/^\/knowledge-store\/([^/]+)\/?$/);
    if (knowledgeProductMatch) return { id: knowledgeProductMatch[1], type: "knowledge-product" as const };

    return { type: "none" as const };
  }, [path]);
}

function useTheme() {
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    const stored = localStorage.getItem("app-theme");
    return stored === "light" ? "light" : "dark";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("app-theme", theme);
  }, [theme]);

  const toggle = () => setTheme((prev) => (prev === "dark" ? "light" : "dark"));

  return { theme, toggle };
}

/**
 * The sidebar keeps its own collapsed state, so it survives a page reload and stays
 * collapsed while the user moves between pages.
 */
function useSidebar() {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("sidebar-collapsed") === "1");

  useEffect(() => {
    localStorage.setItem("sidebar-collapsed", collapsed ? "1" : "0");
  }, [collapsed]);

  return { collapsed, toggle: () => setCollapsed((prev) => !prev) };
}

export default function AppLayout() {
  const location = useLocation();
  const navigate = useNavigate();
  const path = location.pathname;
  const params = useRouteParams(path);
  const { theme, toggle: toggleTheme } = useTheme();
  const { collapsed, toggle: toggleSidebar } = useSidebar();

  const isHome = path === "/";
  const isBrowseExact = path === "/browse" || path === "/directories";
  const isSourcesExact = path === "/sources";
  const isKnowledgeStore = path === "/knowledge-store";
  const isUpload = path === "/upload";
  const isPipelines = path === "/pipelines";
  const isChat = path === "/chat";
  const isPrompts = path === "/prompts";
  const isEvaluations = path === "/evaluations";
  const isDatasetValidator = path === "/dataset-validator";
  const isUploadedDatasets = path === "/uploaded-datasets";
  const isSyntheticDatasets = path === "/synthetic-datasets";
  const isGoldenEvaluations = path === "/golden-evaluations";
  const isLeaderboard = path === "/leaderboard";
  // The run detail page lives under the evaluation page, so it must be matched before the
  // exact comparison below and must not also switch the evaluation page on.
  const isEvalRunDetail = /^\/golden-evaluations\/runs\/[^/]+/.test(path);
  const isGuardrailsDataset = path === "/guardrails/dataset";
  const isGuardrailsConfig = path === "/guardrails/config";
  const isGuardrailsTraces = path === "/guardrails/traces";
  const isGuardrailsEvaluation = path === "/guardrails/evaluation";
  const isDirectory = params.type === "directory";
  const isViewer = params.type === "viewer";
  const isSourceDetail = params.type === "source-detail";
  const isKnowledgeProduct = params.type === "knowledge-product";
  const isArchived = params.type === "archived";
  const activePage = isHome
    ? "home"
    : isBrowseExact
      ? "browse"
      : isSourcesExact
        ? "sources"
        : isKnowledgeStore
          ? "knowledge-store"
          : isUpload
            ? "upload"
            : isPipelines
              ? "pipelines"
              : isChat
                ? "chat"
                : isPrompts
                  ? "prompts"
                  : isEvaluations
                    ? "evaluations"
                    : isDatasetValidator
                      ? "dataset-validator"
                      : isUploadedDatasets
                        ? "uploaded-datasets"
                        : isSyntheticDatasets
                          ? "synthetic-datasets"
                          : isGoldenEvaluations
                            ? "golden-evaluations"
                            : isLeaderboard
                              ? "leaderboard"
                              : isEvalRunDetail
                                ? "eval-run-detail"
                              : isGuardrailsDataset
                                ? "guardrails-dataset"
                                : isGuardrailsConfig
                                  ? "guardrails-config"
                                  : isGuardrailsTraces
                                    ? "guardrails-traces"
                                    : isGuardrailsEvaluation
                                      ? "guardrails-evaluation"
                                    : isArchived
                                      ? "archived"
                                      : null;
  const mounted = useMountedPages(activePage);
  const show = (key: string) => mounted.has(key) || activePage === key;

  return (
    <div className={`shell${collapsed ? " shell--collapsed" : ""}`}>
      <aside className="sidebar" id="app-sidebar" aria-label="Workspace">
        <div className="sidebar-head">
          <NavLink to="/" className="sidebar-brand" end title="Overview">
            <IconIngestion className="brand-icon" />
            <span className="sidebar-label">Retrieval & Chat</span>
          </NavLink>
          <button
            type="button"
            className="sidebar-toggle"
            onClick={toggleSidebar}
            aria-expanded={!collapsed}
            aria-controls="app-sidebar"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            <span className="sidebar-toggle-glyph">
              <IconChevronRight size={14} />
            </span>
          </button>
        </div>

        <nav className="sidebar-nav" aria-label="Main">
          <p className="sidebar-section">Workspace</p>
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              title={collapsed ? label : undefined}
              aria-label={label}
              className={({ isActive }) => `sidebar-link${isActive ? " active" : ""}`}
            >
              <Icon className="sidebar-link-icon" />
              <span className="sidebar-label">{label}</span>
            </NavLink>
          ))}
        </nav>

        {/* Theme Toggle */}
        <div style={{ padding: "0.75rem 0.625rem" }}>
          <button
            className="theme-toggle"
            onClick={toggleTheme}
            title="Toggle theme"
            aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          >
            <span className="theme-toggle-icon">{theme === "dark" ? "☀️" : "🌙"}</span>
            <span className="sidebar-label">{theme === "dark" ? "Light Mode" : "Dark Mode"}</span>
          </button>
          {KEYCLOAK_ENABLED && (
            <div style={{ marginTop: "0.5rem", display: "grid", gap: "0.35rem" }}>
              <span
                className="sidebar-label muted"
                title={currentUsername()}
                style={{ fontSize: "0.75rem", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
              >
                {currentUsername()}
              </span>
              <button
                type="button"
                className="theme-toggle"
                onClick={logout}
                title="Sign out"
                aria-label="Sign out"
              >
                <span className="sidebar-label">Sign out</span>
              </button>
            </div>
          )}
        </div>
      </aside>

      <div className="shell-body">
        {/* ── Persistent top-level pages (mounted on first visit) ── */}
        {show("home") && (
          <PersistentPage visible={isHome}>
            <HomePage />
          </PersistentPage>
        )}

        {show("browse") && (
          <PersistentPage visible={isBrowseExact}>
            <BrowsePage />
          </PersistentPage>
        )}
        {show("sources") && (
          <PersistentPage visible={isSourcesExact}>
            <SourcesPage />
          </PersistentPage>
        )}

        {show("knowledge-store") && (
          <PersistentPage visible={isKnowledgeStore}>
            <KnowledgeStorePage />
          </PersistentPage>
        )}

        {show("upload") && (
          <PersistentPage visible={isUpload}>
            <UploadPage />
          </PersistentPage>
        )}

        {show("pipelines") && (
          <PersistentPage visible={isPipelines}>
            <PipelinesPage />
          </PersistentPage>
        )}

        {show("chat") && (
          <PersistentPage visible={isChat}>
            <ChatPage />
          </PersistentPage>
        )}

        {show("prompts") && (
          <PersistentPage visible={isPrompts}>
            <PromptsPage />
          </PersistentPage>
        )}

        {show("evaluations") && (
          <PersistentPage visible={isEvaluations}>
            <EvaluationsPage />
          </PersistentPage>
        )}

        {show("dataset-validator") && (
          <PersistentPage visible={isDatasetValidator}>
            <DatasetValidatorPage />
          </PersistentPage>
        )}

        {show("uploaded-datasets") && (
          <PersistentPage visible={isUploadedDatasets}>
            <UploadedDatasetsPage />
          </PersistentPage>
        )}

        {show("synthetic-datasets") && (
          <PersistentPage visible={isSyntheticDatasets}>
            <SyntheticDatasetPage />
          </PersistentPage>
        )}

        {show("golden-evaluations") && (
          <PersistentPage visible={isGoldenEvaluations}>
            <GoldenEvaluationsPage />
          </PersistentPage>
        )}

        {show("leaderboard") && (
          <PersistentPage visible={isLeaderboard}>
            <LeaderboardPage />
          </PersistentPage>
        )}

        {show("eval-run-detail") && (
          <PersistentPage visible={isEvalRunDetail}>
            <EvalRunDetailPage />
          </PersistentPage>
        )}

        {show("guardrails-dataset") && (
          <PersistentPage visible={isGuardrailsDataset}>
            <GuardrailsDatasetPage />
          </PersistentPage>
        )}

        {show("guardrails-config") && (
          <PersistentPage visible={isGuardrailsConfig}>
            <GuardrailsConfigPage />
          </PersistentPage>
        )}

        {show("guardrails-traces") && (
          <PersistentPage visible={isGuardrailsTraces}>
            <GuardrailsTracesPage />
          </PersistentPage>
        )}

        {show("guardrails-evaluation") && (
          <PersistentPage visible={isGuardrailsEvaluation}>
            <GuardrailsEvaluationPage />
          </PersistentPage>
        )}

        {show("archived") && isArchived && params.section && (
          <PersistentPage visible={isArchived}>
            <ArchivedPage key={params.section} section={params.section} />
          </PersistentPage>
        )}

        {/* Dynamic-param pages: re-mount when params change via key */}
        {isDirectory && params.name && (
          <PersistentPage visible={true}>
            <DirectoryPage routeName={params.name} routeNavigate={navigate} />
          </PersistentPage>
        )}

        {isViewer && params.fileId && (
          <PersistentPage visible={true}>
            <FileViewerPage
              routeDir={params.name}
              routeFileId={params.fileId}
              routeNavigate={navigate}
            />
          </PersistentPage>
        )}
        {isSourceDetail && params.id && (
          <PersistentPage visible={true}>
            <SourceDetailPage key={params.id} routeSourceId={params.id} />
          </PersistentPage>
        )}
        {isKnowledgeProduct && params.id && (
          <PersistentPage visible={true}>
            <KnowledgeProductPage key={params.id} routeProductId={params.id} />
          </PersistentPage>
        )}
      </div>
    </div>
  );
}

