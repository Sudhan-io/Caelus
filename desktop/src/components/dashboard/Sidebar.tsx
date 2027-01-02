import React from "react";
import { CharacterFamily } from "../characters/CelestialCharacters";
import {
  IconTerminal,
  IconSettings,
  IconResearch,
  IconSpark,
  IconProjects,
  IconChevronsLeft,
  IconChevronsRight,
} from "../ui/Icons";

export type DashboardRoute = "chat" | "knowledge" | "tasks" | "automations";

interface RouteItem {
  id: DashboardRoute;
  label: string;
  icon: React.ReactNode;
}

const PRIMARY_ROUTES: RouteItem[] = [
  { id: "chat", label: "Chat", icon: <IconTerminal size={16} /> },
  { id: "knowledge", label: "Knowledge", icon: <IconResearch size={16} /> },
  { id: "tasks", label: "Tasks", icon: <IconProjects size={16} /> },
  { id: "automations", label: "Automation", icon: <IconSpark size={16} /> },
];

interface SidebarProps {
  activeRoute: DashboardRoute;
  onRouteChange: (route: DashboardRoute) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  selectedFamily?: CharacterFamily;
  onSelectFamily?: (fam: CharacterFamily) => void;
  unreadAlerts?: number;
  onOpenSettings?: () => void;
  onOpenGuide?: () => void;
  daemonCommit?: string;
  daemonVersion?: string | null;
  daemonStartedAt?: string;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeRoute,
  onRouteChange,
  collapsed,
  onToggleCollapse,
  unreadAlerts = 0,
  onOpenSettings,
  onOpenGuide,
  daemonCommit, daemonVersion,
  daemonStartedAt,
}) => {
  return (
    <aside className={`dashboard-sidebar ${collapsed ? "collapsed" : ""}`}>
      <div className="sidebar-header">
        {!collapsed && <span className="sidebar-brand-sub">CAELUS</span>}
        <button
          className="collapse-btn"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand rail" : "Collapse rail"}
        >
          {collapsed ? <IconChevronsRight size={14} /> : <IconChevronsLeft size={14} />}
        </button>
      </div>

      <nav className="sidebar-nav">
        {PRIMARY_ROUTES.map((item) => (
          <button
            key={item.id}
            className={`nav-item-btn ${activeRoute === item.id ? "active" : ""}`}
            onClick={() => onRouteChange(item.id)}
            title={item.label}
          >
            <span className="nav-glyph">{item.icon}</span>
            {!collapsed && (
              <span className="nav-label-box">
                <span className="nav-label">{item.label}</span>
                {item.id === "automations" && unreadAlerts > 0 && (
                  <span
                    className="status-badge operational"
                    style={{ background: "rgba(56, 189, 248, 0.18)", color: "var(--accent-cyan)" }}
                  >
                    {unreadAlerts}
                  </span>
                )}
              </span>
            )}
          </button>
        ))}
      </nav>

      <div className="sidebar-footer-links" style={{ display: "flex", flexDirection: "column", gap: "2px" }}>
        {onOpenSettings && (
          <button
            className="nav-item-btn nav-item-subtle"
            onClick={onOpenSettings}
            title="Settings"
          >
            <span className="nav-glyph"><IconSettings size={15} /></span>
            {!collapsed && <span className="nav-label">Settings</span>}
          </button>
        )}
        {onOpenGuide && (
          <button
            className="nav-item-btn nav-item-subtle"
            onClick={onOpenGuide}
            title="Help & Guide"
          >
            <span className="nav-glyph"><IconResearch size={15} /></span>
            {!collapsed && <span className="nav-label">Help &amp; Guide</span>}
          </button>
        )}
        {!collapsed && (daemonCommit || daemonStartedAt) && (
          <div
            style={{
              fontFamily: "var(--font-ui)",
              fontSize: "var(--text-xs)",
              color: "var(--text-muted)",
              padding: "6px 10px 2px",
              lineHeight: 1.4,
            }}
            title={`Daemon commit: ${daemonCommit || "unknown"} | Started: ${daemonStartedAt || "unknown"}`}
          >
            <div>Build: {daemonCommit || "unknown"}{daemonVersion ? ` · v${daemonVersion}` : ""}</div>
            {daemonStartedAt && <div>Up: {daemonStartedAt.replace("T", " ").slice(0, 19)}Z</div>}
          </div>
        )}
      </div>
    </aside>
  );
};
