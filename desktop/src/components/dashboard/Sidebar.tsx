import React from "react";
import { CharacterFamily } from "../characters/CelestialCharacters";
import {
  IconOverview,
  IconTerminal,
  IconModels,
  IconSettings,
  IconResearch,
  IconSpark,
  IconProjects,
  IconObservatory,
  IconChevronsLeft,
  IconChevronsRight,
} from "../ui/Icons";

export type DashboardRoute =
  | "overview"
  | "conversation"
  | "projects"
  | "vault"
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

interface RouteGroup {
  title: string;
  items: RouteItem[];
}

const ROUTE_GROUPS: RouteGroup[] = [
  {
    title: "Core",
    items: [
      { id: "overview", label: "Home", icon: <IconOverview size={16} /> },
      { id: "conversation", label: "Chat", icon: <IconTerminal size={16} /> },
      { id: "tasks", label: "Tasks", icon: <IconResearch size={16} /> },
    ],
  },
  {
    title: "Knowledge",
    items: [
      { id: "vault", label: "Vault", icon: <IconOverview size={16} /> },
      { id: "memory", label: "Memory", icon: <IconSpark size={16} /> },
      { id: "research", label: "Research", icon: <IconResearch size={16} /> },
    ],
  },
  {
    title: "Intelligence",
    items: [
      { id: "agents", label: "Agents", icon: <IconSpark size={16} /> },
      { id: "models", label: "Models", icon: <IconModels size={16} /> },
      { id: "integrations", label: "Automation", icon: <IconProjects size={16} /> },
    ],
  },
  {
    title: "System",
    items: [
      { id: "projects", label: "Workspace", icon: <IconProjects size={16} /> },
      { id: "observatory", label: "Security", icon: <IconObservatory size={16} /> },
      { id: "settings", label: "Settings", icon: <IconSettings size={16} /> },
    ],
  },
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
        {!collapsed && <span className="sidebar-brand-sub">CAELUS</span>}
        <button
          className="collapse-btn"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand rail (Ctrl+\\)" : "Collapse rail (Ctrl+\\)"}
        >
          {collapsed ? <IconChevronsRight size={14} /> : <IconChevronsLeft size={14} />}
        </button>
      </div>

      <nav className="sidebar-nav" style={{ overflowY: "auto" }}>
        {ROUTE_GROUPS.map((group) => (
          <div key={group.title} className="sidebar-group">
            {!collapsed && <div className="sidebar-group-label">{group.title}</div>}
            {group.items.map((item) => (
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
          </div>
        ))}
      </nav>

      <div className="sidebar-footer-links">
        <button
          className={`nav-item-btn nav-item-subtle ${activeRoute === "guide" ? "active" : ""}`}
          onClick={() => onRouteChange("guide")}
          title="Help & Guide"
        >
          <span className="nav-glyph"><IconResearch size={15} /></span>
          {!collapsed && <span className="nav-label">Help &amp; Guide</span>}
        </button>
      </div>
    </aside>
  );
};
