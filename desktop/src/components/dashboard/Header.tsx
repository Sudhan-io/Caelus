import React from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { DashboardRoute } from "./Sidebar";
import { IconSearch } from "../ui/Icons";

export interface TelemetrySnapshot {
  ttftMs?: number | null;
  tokensPerSecond?: number | null;
  totalTokens?: number | null;
  cacheHitRatio?: number | null;
}

interface HeaderProps {
  activeRoute: DashboardRoute;
  daemonConnected: boolean;
  gatewayPolicy: string;
  telemetry?: TelemetrySnapshot | null;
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

export const Header: React.FC<HeaderProps> = ({
  activeRoute,
  daemonConnected,
  gatewayPolicy,
  telemetry: _telemetry = null,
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
  const routeNames: Record<DashboardRoute, string> = {
    overview: "Home",
    conversation: "Chat",
    projects: "Workspace",
    vault: "Obsidian Vault",
    agents: "Agents",
    tasks: "Task Planner",
    memory: "Memory",
    research: "Research",
    models: "Models & Cloud",
    integrations: "Integrations",
    observatory: "Security",
    guide: "Help & Guide",
    settings: "Settings",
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
        <button className="search-palette-trigger" onClick={onOpenCommandPalette} title="Search or run command (Ctrl+K)">
          <IconSearch size={12} />
          <span>Search or ask...</span>
          <kbd className="search-kbd">Ctrl+K</kbd>
        </button>
      </div>

      {/* Right Cell: Quiet Ready Indicator + Surface Toggles */}
      <div className="ribbon-cell header-right">
        <span className={`local-core-tag font-mono ${daemonConnected ? "online" : "offline"}`} title={`Privacy mode: ${gatewayPolicy}`}>
          ● {daemonConnected ? "Ready" : "Offline"}
        </span>

        {onToggleInspector && (
          <button
            className={`ribbon-action-btn ${inspectorOpen ? "active" : ""}`}
            onClick={onToggleInspector}
            title="Toggle System Details (Ctrl+I)"
          >
            <span>Details</span>
          </button>
        )}

        <button
          className={`ribbon-action-btn ${companionVisible ? "active" : ""}`}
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
          title="Summon Companion (Ctrl+Space)"
        >
          <span>Companion</span>
        </button>
      </div>
    </header>
    {quarantineMode && (
      <div
        className="font-mono"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          padding: "8px 16px",
          background: "rgba(239, 68, 68, 0.14)",
          borderBottom: "1px solid rgba(239, 68, 68, 0.45)",
          color: "#fca5a5",
          fontSize: "11px",
        }}
      >
        <span>
          QUARANTINE MODE ACTIVE — Memory retrieval &amp; persistence paused.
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
