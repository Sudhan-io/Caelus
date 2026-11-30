import React from "react";
import { CharacterFamily } from "../characters/CelestialCharacters";
import {
  IconOverview,
  IconTerminal,
  IconModels,
  IconObservatory,
  IconSettings,
  IconResearch,
  IconChevronsLeft,
  IconChevronsRight,
} from "../ui/Icons";

export type DashboardRoute =
  | "overview"
  | "conversation"
  | "projects"
  | "agents"
  | "tasks"
  | "memory"
  | "research"
  | "models"
  | "integrations"
  | "observatory"
  | "guide"
  | "settings";

interface RouteItem {
  id: DashboardRoute;
  label: string;
  icon: React.ReactNode;
}

const ROUTES: RouteItem[] = [
  { id: "overview", label: "Overview", icon: <IconOverview size={16} /> },
  { id: "conversation", label: "Chat", icon: <IconTerminal size={16} /> },
  { id: "models", label: "Local Models", icon: <IconModels size={16} /> },
  { id: "guide", label: "Guide", icon: <IconResearch size={16} /> },
  { id: "observatory", label: "Observatory", icon: <IconObservatory size={16} /> },
  { id: "settings", label: "Settings", icon: <IconSettings size={16} /> },
];

interface SidebarProps {
  activeRoute: DashboardRoute;
  onRouteChange: (route: DashboardRoute) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  selectedFamily?: CharacterFamily;
  onSelectFamily?: (fam: CharacterFamily) => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeRoute,
  onRouteChange,
  collapsed,
  onToggleCollapse,
}) => {
  return (
    <aside className={`dashboard-sidebar ${collapsed ? "collapsed" : ""}`}>
      <div className="sidebar-header">
        {!collapsed && <span className="sidebar-brand-sub">Navigation</span>}
        <button
          className="collapse-btn"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand rail (Ctrl+\\)" : "Collapse rail (Ctrl+\\)"}
        >
          {collapsed ? <IconChevronsRight size={14} /> : <IconChevronsLeft size={14} />}
        </button>
      </div>

      <nav className="sidebar-nav">
        {ROUTES.map((item) => (
          <button
            key={item.id}
            className={`nav-item-btn ${activeRoute === item.id ? "active" : ""}`}
            onClick={() => onRouteChange(item.id)}
            title={item.label}
          >
            <span className="nav-glyph">{item.icon}</span>
            {!collapsed && <span className="nav-label">{item.label}</span>}
          </button>
        ))}
      </nav>
    </aside>
  );
};
