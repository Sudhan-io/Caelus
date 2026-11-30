import React from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { DashboardRoute } from "./Sidebar";
import { IconSearch } from "../ui/Icons";

interface HeaderProps {
  activeRoute: DashboardRoute;
  daemonConnected: boolean;
  gatewayPolicy: string;
  companionVisible: boolean;
  onToggleCompanion: () => void;
  onOpenCommandPalette: () => void;
  inspectorOpen?: boolean;
  onToggleInspector?: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  activeRoute,
  daemonConnected,
  gatewayPolicy,
  companionVisible,
  onToggleCompanion,
  onOpenCommandPalette,
  inspectorOpen = false,
  onToggleInspector,
}) => {
  const routeNames: Record<DashboardRoute, string> = {
    overview: "Overview",
    conversation: "Chat",
    projects: "Project Workspaces",
    agents: "Agent Topology",
    tasks: "Workflow Ledger",
    memory: "Memory Atlas",
    research: "Synthesis Engine",
    models: "Local Models",
    integrations: "Tool Bus",
    observatory: "Observatory",
    guide: "User Guide",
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
    <header className="dashboard-header telemetry-ribbon" data-tauri-drag-region onMouseDown={handleHeaderMouseDown}>
      {/* Left Cell: Engine Status */}
      <div className="ribbon-cell header-left" data-tauri-drag-region>
        <span className={`local-core-tag font-mono ${daemonConnected ? "online" : "offline"}`}>
          ● {daemonConnected ? "LOCAL CORE" : "QUIESCENT"}
        </span>
        <span className="breadcrumb-divider">|</span>
        <span className="app-name-serif">CAELUS</span>
      </div>

      {/* Center Cell: Session Title & Palette Trigger */}
      <div className="ribbon-cell header-center" data-tauri-drag-region>
        <span className="ribbon-session-title">{routeNames[activeRoute]}</span>
        <button className="search-palette-trigger" onClick={onOpenCommandPalette} title="Command Palette (Ctrl+K)">
          <IconSearch size={12} />
          <kbd className="search-kbd">Ctrl+K</kbd>
        </button>
      </div>

      {/* Right Cell: Policy + Surface Toggles */}
      <div className="ribbon-cell header-right">
        <div className="telemetry-metrics-strip font-mono tabular-nums">
          <span className="metric-item">POLICY: {gatewayPolicy}</span>
        </div>

        {onToggleInspector && (
          <button
            className={`ribbon-action-btn ${inspectorOpen ? "active" : ""}`}
            onClick={onToggleInspector}
            title="Toggle Memory Inspector (Ctrl+I)"
          >
            <span>Inspector</span>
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
  );
};
