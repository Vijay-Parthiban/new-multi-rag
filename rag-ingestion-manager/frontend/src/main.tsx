import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { initAuth } from "./auth";
import "./index.css";

async function start() {
  try {
    await initAuth();
  } catch (error) {
    const root = document.getElementById("root");
    if (root) {
      const box = document.createElement("div");
      box.style.cssText = "padding:2rem;font-family:system-ui,sans-serif;color:#b00020";
      box.textContent =
        "Sign-in unavailable. Start Keycloak on http://localhost:8081 and reload. " +
        (error instanceof Error ? error.message : String(error));
      root.replaceChildren(box);
    }
    return;
  }
  console.log("Main.tsx: Mounting React App");
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </StrictMode>,
  );
}

void start();
