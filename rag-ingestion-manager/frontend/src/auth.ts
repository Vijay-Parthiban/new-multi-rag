import Keycloak from "keycloak-js";

export const KEYCLOAK_ENABLED = (import.meta.env.VITE_KEYCLOAK_ENABLED ?? "true") !== "false";
const KEYCLOAK_URL = import.meta.env.VITE_KEYCLOAK_URL ?? "http://localhost:8081";
const KEYCLOAK_REALM = import.meta.env.VITE_KEYCLOAK_REALM ?? "multi-rag";
const KEYCLOAK_CLIENT_ID = import.meta.env.VITE_KEYCLOAK_CLIENT_ID ?? "rag-web";

let keycloak: Keycloak | null = null;
let initPromise: Promise<void> | null = null;

export function initAuth(): Promise<void> {
  if (!KEYCLOAK_ENABLED) return Promise.resolve();
  if (!initPromise) {
    initPromise = (async () => {
      const client = new Keycloak({
        url: KEYCLOAK_URL,
        realm: KEYCLOAK_REALM,
        clientId: KEYCLOAK_CLIENT_ID,
      });
      const authenticated = await client.init({
        onLoad: "login-required",
        pkceMethod: "S256",
        checkLoginIframe: false,
      });
      if (!authenticated) throw new Error("Keycloak login did not complete");
      keycloak = client;
    })();
  }
  return initPromise;
}

async function accessToken(): Promise<string> {
  await initAuth();
  if (!keycloak) throw new Error("Authentication is not initialized");
  try {
    await keycloak.updateToken(30);
  } catch {
    await keycloak.login({ redirectUri: window.location.href });
    throw new Error("Session expired; redirecting to login");
  }
  if (!keycloak.token) throw new Error("Keycloak did not issue an access token");
  return keycloak.token;
}

export async function authHeaders(): Promise<Record<string, string>> {
  if (!KEYCLOAK_ENABLED) return {};
  return { Authorization: `Bearer ${await accessToken()}` };
}

export async function authFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!KEYCLOAK_ENABLED) return fetch(input, init);
  const headers = new Headers(init?.headers ?? {});
  const auth = await authHeaders();
  for (const [name, value] of Object.entries(auth)) headers.set(name, value);
  const response = await fetch(input, { ...init, headers });
  if (response.status === 401 && keycloak) {
    await keycloak.login({ redirectUri: window.location.href });
  }
  return response;
}

export function currentUsername(): string {
  const parsed = keycloak?.tokenParsed as Record<string, unknown> | undefined;
  const value = parsed?.preferred_username ?? parsed?.name ?? parsed?.email ?? parsed?.sub;
  return typeof value === "string" && value ? value : "Signed in";
}

export function logout(): void {
  if (keycloak) {
    void keycloak.logout({ redirectUri: window.location.origin });
  }
}

export async function getAuthorizedBlobUrl(url: string): Promise<string> {
  const res = await authFetch(url);
  if (!res.ok) {
    throw new Error(`File request failed (${res.status} ${res.statusText})`);
  }
  return URL.createObjectURL(await res.blob());
}
