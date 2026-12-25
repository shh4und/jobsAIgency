import "@fontsource-variable/geist";
import "@fontsource-variable/inter";
import "@fontsource/instrument-serif";
import "@fontsource-variable/newsreader";
import "@fontsource/barlow-condensed/400.css";
import "@fontsource/barlow-condensed/500.css";
import "@fontsource/barlow-condensed/600.css";
import "@fontsource-variable/syne";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/ibm-plex-mono/600.css";
import "@fontsource-variable/jetbrains-mono";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/index.css";
import App from "./App";
import { initAppearance } from "./lib/appearance";

initAppearance();

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Elemento #root não encontrado no DOM.");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
