import React, { Suspense, lazy } from "react";
import ReactDOM from "react-dom/client";
import "./tokens.css";
import { AnnotationOverlay } from "./components/overlay/AnnotationOverlay";

// Code-split windows so companion WebView never parses dashboard bundle and vice versa
const App = lazy(() => import("./App"));
const CompanionWindow = lazy(() =>
  import("./components/companion/CompanionWindow").then((m) => ({
    default: m.CompanionWindow,
  }))
);

const isCompanionWindow = window.location.search.includes("window=companion");
const isOverlayWindow = window.location.search.includes("window=overlay");

if (isCompanionWindow || isOverlayWindow) {
  document.documentElement.style.backgroundColor = "transparent";
  document.body.style.backgroundColor = "transparent";
  document.body.classList.add(isOverlayWindow ? "overlay-mode" : "companion-mode");
} else {
  document.body.classList.add("dashboard-mode");
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <Suspense fallback={null}>
      {isOverlayWindow ? <AnnotationOverlay /> : isCompanionWindow ? <CompanionWindow /> : <App />}
    </Suspense>
  </React.StrictMode>
);

