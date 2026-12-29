import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useEffect, useMemo, useState } from "react";
import { KEYCLOAK_ENABLED, currentUsername, logout } from "../auth";
import { IconBrowse, IconDatabase, IconHome, IconIngestion, IconSources } from "./Icons";
import HomePage from "../pages/HomePage";
import BrowsePage from "../pages/BrowsePage";
import DirectoryPage from "../pages/DirectoryPage";
import FileViewerPage from "../pages/FileViewerPage";
import SourcesPage from "../pages/SourcesPage";
import SourceDetailPage from "../pages/SourceDetailPage";
import KnowledgeStorePage from "../pages/KnowledgeStorePage";
import KnowledgeProductPage from "../pages/KnowledgeProductPage";
import IngestionProfilesPage from "../pages/IngestionProfilesPage";

const NAV: { to: string; label: string; icon: typeof IconHome; end?: boolean }[] = [
  { to: "/", label: "Overview", icon: IconHome, end: true },
  { to: "/browse", label: "Fabric Viewer", icon: IconBrowse },
  { to: "/sources", label: "Knowledge Fabric", icon: IconSources },
  { to: "/ingestion-profiles", label: "Ingestion Profiles", icon: IconIngestion },
  { to: "/knowledge-store", label: "Knowledge Hub", icon: IconDatabase },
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
    if (knowledgeProductMatch)
      return { id: knowledgeProductMatch[1], type: "knowledge-product" as const };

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

export default function AppLayout() {
  const location = useLocation();
  const navigate = useNavigate();
  const path = location.pathname;
  const params = useRouteParams(path);
  const { theme, toggle: toggleTheme } = useTheme();

  const isHome = path === "/";
  const isBrowseExact = path === "/browse" || path === "/directories";
  const isSourcesExact = path === "/sources";
  const isIngestionProfiles = path === "/ingestion-profiles";
  const isKnowledgeStore = path === "/knowledge-store";
  const isDirectory = params.type === "directory";
  const isViewer = params.type === "viewer";
  const isSourceDetail = params.type === "source-detail";
  const isKnowledgeProduct = params.type === "knowledge-product";
  const activePage = isHome
    ? "home"
    : isBrowseExact
      ? "browse"
      : isSourcesExact
        ? "sources"
        : isIngestionProfiles
          ? "ingestion-profiles"
          : isKnowledgeStore
            ? "knowledge-store"
            : null;
  const mounted = useMountedPages(activePage);
  const show = (key: string) => mounted.has(key) || activePage === key;

  return (
    <div className="shell">
      <aside className="sidebar">
        <NavLink to="/" className="sidebar-brand" end>
          <IconIngestion className="brand-icon" />
          <span>Ingestion Manager</span>
        </NavLink>

        <nav className="sidebar-nav" aria-label="Main">
          <p className="sidebar-section">Workspace</p>
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) => `sidebar-link${isActive ? " active" : ""}`}
            >
              <Icon className="sidebar-link-icon" size={16} />
              {label}
            </NavLink>
          ))}
        </nav>

        {/* Theme Toggle */}
        <div style={{ padding: "0.75rem 0.625rem" }}>
          <button className="theme-toggle" onClick={toggleTheme} title="Toggle theme">
            <span className="theme-toggle-icon">{theme === "dark" ? "☀️" : "🌙"}</span>
            {theme === "dark" ? "Light Mode" : "Dark Mode"}
          </button>
          {KEYCLOAK_ENABLED && (
            <div style={{ marginTop: "0.5rem", display: "grid", gap: "0.35rem" }}>
              <span
                className="muted"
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
                Sign out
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

        {show("ingestion-profiles") && (
          <PersistentPage visible={isIngestionProfiles}>
            <IngestionProfilesPage />
          </PersistentPage>
        )}

        {show("knowledge-store") && (
          <PersistentPage visible={isKnowledgeStore}>
            <KnowledgeStorePage />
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

