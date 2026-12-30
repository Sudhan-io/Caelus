import React from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { DashboardRoute } from "./Sidebar";
import { IconCompanionGlyph, IconSearch, getCharacterAccent } from "../ui/Icons";
import type { CharacterFamily } from "../characters/CelestialCharacters";

export interface TelemetrySnapshot {
  ttftMs?: number | null;
  tokensPerSecond?: number | null;
  totalTokens?: number | null;
  cacheHitRatio?: number | null;
}

export type AssistantStatusState = "ready" | "thinking" | "error" | "offline";

interface HeaderProps {
  activeRoute: DashboardRoute;
  daemonConnected: boolean;
  assistantStatus?: AssistantStatusState;
  gatewayPolicy: string;
  telemetry?: TelemetrySnapshot | null;
  selectedFamily?: CharacterFamily;
  companionVisible: boolean;
  onToggleCompanion: () => void;
  onOpenCommandPalette: () => void;
  inspectorOpen?: boolean;
  onToggleInspector?: () => void;
  quarantineMode?: boolean;
  quarantineReason?: string;
  quarantineError?: string;
  quarantineBusy?: boolean;
  onClearQuarantine?: () => void;
}

const STATUS_LABELS: Record<AssistantStatusState, string> = {
  ready: "Ready",
  thinking: "Thinking",
  error: "Error",
  offline: "Offline",
};

export const Header: React.FC<HeaderProps> = ({
  activeRoute,
  daemonConnected,
  assistantStatus,
  gatewayPolicy,
  telemetry: _telemetry = null,
  selectedFamily = "satura",
  companionVisible,
  onToggleCompanion,
  onOpenCommandPalette,
  inspectorOpen = false,
  onToggleInspector,
  quarantineMode = false,
  quarantineReason = "",
  quarantineError = "",
  quarantineBusy = false,
  onClearQuarantine,
}) => {
  const effectiveStatus: AssistantStatusState =
    assistantStatus ?? (daemonConnected ? "ready" : "offline");
  const routeNames: Record<DashboardRoute, string> = {
    chat: "Chat",
    knowledge: "Knowledge",
    tasks: "Tasks & Workspace",
    automations: "Automation",
  };

  const handleHeaderMouseDown = (e: React.MouseEvent<HTMLElement>) => {
    if (e.button === 0 && !(e.target as HTMLElement).closest("button, input, select, a, kbd")) {
      try {
        getCurrentWindow().startDragging();
      } catch {}
    }
  };

  return (
    <>
      <header className="dashboard-header telemetry-ribbon" data-tauri-drag-region onMouseDown={handleHeaderMouseDown}>
      {/* Left Cell: Brand + Engine Dot */}
      <div className="ribbon-cell header-left" data-tauri-drag-region>
        <span className="app-name-serif">CAELUS</span>
        <span className="breadcrumb-divider">/</span>
        <span className="ribbon-session-title">{routeNames[activeRoute]}</span>
      </div>

      {/* Center Cell: Minimal Search Trigger */}
      <div className="ribbon-cell header-center" data-tauri-drag-region>
        <button className="search-palette-trigger" onClick={onOpenCommandPalette} title="Search or run command">
          <IconSearch size={12} />
          <span>Search or ask...</span>
        </button>
      </div>

      {/* Right Cell: Live Status Chip + Surface Toggles */}
      <div className="ribbon-cell header-right">
        <span
          role="status"
          aria-live="polite"
          className={`caelus-status-chip caelus-state-chip caelus-grad-ready status-${effectiveStatus}`}
          title={`Status: ${STATUS_LABELS[effectiveStatus]} · Privacy mode: ${gatewayPolicy.replace(/_/g, " ")}`}
        >
          <span className={`planet-orbit-icon status-${effectiveStatus}`} aria-hidden="true">
            <span className="planet-orbit-core" />
            <span className="planet-orbit-track">
              <span className="planet-orbit-dot" />
            </span>
          </span>
          <span>{STATUS_LABELS[effectiveStatus]}</span>
        </span>

        {onToggleInspector && (
          <button
            className={`ribbon-action-btn ${inspectorOpen ? "active" : ""}`}
            onClick={onToggleInspector}
            title="Toggle System Details"
          >
            <span>Details</span>
          </button>
        )}

        <button
          type="button"
          data-accent={getCharacterAccent(selectedFamily)}
          className={`glass-dd-trigger companion-mode-pill ${companionVisible ? "active" : ""}`}
          aria-pressed={companionVisible}
          onClick={async () => {
            if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
              try {
                const { invoke } = await import("@tauri-apps/api/core");
                await invoke("toggle_companion");
              } catch (e) {
                console.warn("toggle_companion invoke error:", e);
              }
            } else {
              onToggleCompanion();
            }
          }}
          title="Toggle Companion"
        >
          <span className="glass-dd-trigger-icon companion-mode-icon" aria-hidden="true">
            <IconCompanionGlyph family={selectedFamily} size={13} />
          </span>
          <span className="glass-dd-trigger-label">Companion</span>
        </button>
      </div>
    </header>
    {quarantineMode && (
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          padding: "8px 16px",
          background: "rgba(239, 68, 68, 0.14)",
          borderBottom: "1px solid rgba(239, 68, 68, 0.45)",
          color: "#fca5a5",
          fontFamily: "var(--font-ui)",
          fontSize: "var(--text-xs)",
        }}
      >
        <span>
          Quarantine mode active — Memory retrieval &amp; persistence paused.
          {quarantineReason ? ` (${quarantineReason})` : ""}
          {quarantineError ? ` · Error: ${quarantineError}` : ""}
        </span>
        {onClearQuarantine && (
          <button
            className="ribbon-action-btn"
            style={{ borderColor: "rgba(248, 113, 113, 0.6)", color: "#fecaca" }}
            disabled={quarantineBusy}
            onClick={onClearQuarantine}
          >
            {quarantineBusy ? "Verifying..." : "Verify & Exit Quarantine"}
          </button>
        )}
      </div>
    )}
    </>
  );
};
