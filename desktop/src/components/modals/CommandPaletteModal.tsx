/**
 * CAELUS Command Palette Modal (Ctrl+K)
 */

import React, { useState, useEffect, useRef } from "react";
import { DashboardRoute } from "../dashboard/Sidebar";
import { CharacterFamily } from "../characters/CelestialCharacters";
import {
  IconOverview,
  IconTerminal,
  IconModels,
  IconObservatory,
  IconTasks,
  IconSettings,
  IconProjects,
  IconAgents,
  IconMemory,
  IconResearch,
  IconIntegrations,
  IconSpark,
  IconSearch,
} from "../ui/Icons";

export interface PaletteItem {
  id: string;
  category: "Route" | "Companion" | "Action";
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  shortcut?: string;
  action: () => void;
}

interface CommandPaletteModalProps {
  isOpen: boolean;
  onClose: () => void;
  onNavigate: (route: DashboardRoute) => void;
  onSelectFamily: (fam: CharacterFamily) => void;
  onToggleInspector: () => void;
  onToggleSidebar: () => void;
  onSummonCompanion: () => void;
}

export const CommandPaletteModal: React.FC<CommandPaletteModalProps> = ({
  isOpen,
  onClose,
  onNavigate,
  onSelectFamily,
  onToggleInspector,
  onToggleSidebar,
  onSummonCompanion,
}) => {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      setQuery("");
      setSelectedIndex(0);
      setTimeout(() => inputRef.current?.focus(), 40);
    }
  }, [isOpen]);

  const items: PaletteItem[] = [
    {
      id: "r_overview",
      category: "Route",
      title: "Mission overview",
      subtitle: "System entity status, process SID, and security invariants",
      icon: <IconOverview size={15} />,
      action: () => { onNavigate("overview"); onClose(); },
    },
    {
      id: "r_conversation",
      category: "Route",
      title: "Cognitive dialogue",
      subtitle: "Full duplex Named Pipe cognitive turn stream",
      icon: <IconTerminal size={15} />,
      action: () => { onNavigate("conversation"); onClose(); },
    },
    {
      id: "r_models",
      category: "Route",
      title: "Model gateway and policies",
      subtitle: "Inspect local inference engine and routing policies",
      icon: <IconModels size={15} />,
      action: () => { onNavigate("models"); onClose(); },
    },
    {
      id: "r_observatory",
      category: "Route",
      title: "Observatory and invariants",
      subtitle: "Win32 Job Object Profiles A & B and HMAC audit ledger",
      icon: <IconObservatory size={15} />,
      action: () => { onNavigate("observatory"); onClose(); },
    },
    {
      id: "r_tasks",
      category: "Route",
      title: "Task execution DAGs",
      subtitle: "Hierarchical execution checkpoints and dependencies",
      icon: <IconTasks size={15} />,
      action: () => { onNavigate("tasks"); onClose(); },
    },
    {
      id: "r_settings",
      category: "Route",
      title: "Settings and configuration",
      subtitle: "Companion character selection, opacity, and identity",
      icon: <IconSettings size={15} />,
      action: () => { onNavigate("settings"); onClose(); },
    },
    {
      id: "r_projects",
      category: "Route",
      title: "Project workspaces",
      subtitle: "Local workspace boundary management",
      icon: <IconProjects size={15} />,
      action: () => { onNavigate("projects"); onClose(); },
    },
    {
      id: "r_agents",
      category: "Route",
      title: "Agent topology",
      subtitle: "Swarm subagent routing and delegation graphs",
      icon: <IconAgents size={15} />,
      action: () => { onNavigate("agents"); onClose(); },
    },
    {
      id: "r_memory",
      category: "Route",
      title: "Continuum memory",
      subtitle: "Persistent encrypted context storage",
      icon: <IconMemory size={15} />,
      action: () => { onNavigate("memory"); onClose(); },
    },
    {
      id: "r_research",
      category: "Route",
      title: "Synthesis engine",
      subtitle: "Automated local knowledge synthesis",
      icon: <IconResearch size={15} />,
      action: () => { onNavigate("research"); onClose(); },
    },
    {
      id: "r_integrations",
      category: "Route",
      title: "MCP tool bus",
      subtitle: "Local tool and MCP server endpoints",
      icon: <IconIntegrations size={15} />,
      action: () => { onNavigate("integrations"); onClose(); },
    },
    {
      id: "c_satura",
      category: "Companion",
      title: "Switch to Satura",
      subtitle: "3D Fibonacci Saturnian particle sphere and orbital rings",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("satura"); onClose(); },
    },
    {
      id: "c_luna",
      category: "Companion",
      title: "Switch to Luna",
      subtitle: "3D prolate lunar ellipsoid and crescent stardust halo",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("luna"); onClose(); },
    },
    {
      id: "c_orbita",
      category: "Companion",
      title: "Switch to Orbita",
      subtitle: "3D mechanical gyroscopic orrery and singularity core",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("orbita"); onClose(); },
    },
    {
      id: "c_thena",
      category: "Companion",
      title: "Switch to Thena",
      subtitle: "3D holographic feminine celestial maiden and ribbons",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("thena"); onClose(); },
    },
    {
      id: "a_companion",
      category: "Action",
      title: "Toggle floating companion",
      subtitle: "Show or hide the persistent desktop companion window",
      icon: <IconSpark size={15} />,
      shortcut: "Ctrl+Space",
      action: () => { onSummonCompanion(); onClose(); },
    },
    {
      id: "a_inspector",
      category: "Action",
      title: "Toggle telemetry inspector",
      subtitle: "Open or collapse the right-hand contextual inspector",
      icon: <IconObservatory size={15} />,
      shortcut: "Ctrl+I",
      action: () => { onToggleInspector(); onClose(); },
    },
    {
      id: "a_sidebar",
      category: "Action",
      title: "Toggle navigation sidebar",
      subtitle: "Collapse or expand the left navigation rail",
      icon: <IconOverview size={15} />,
      shortcut: "Ctrl+\\",
      action: () => { onToggleSidebar(); onClose(); },
    },
  ];

  const filteredItems = items.filter((item) => {
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return (
      item.title.toLowerCase().includes(q) ||
      item.subtitle.toLowerCase().includes(q) ||
      item.category.toLowerCase().includes(q)
    );
  });

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev + 1) % Math.max(1, filteredItems.length));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev - 1 + filteredItems.length) % Math.max(1, filteredItems.length));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (filteredItems[selectedIndex]) {
        filteredItems[selectedIndex].action();
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };

  if (!isOpen) return null;

  return (
    <div className="command-palette-backdrop" onClick={onClose}>
      <div className="command-palette-chassis" onClick={(e) => e.stopPropagation()}>
        <div className="palette-input-strip">
          <span className="palette-search-icon">
            <IconSearch size={16} />
          </span>
          <input
            ref={inputRef}
            type="text"
            className="palette-search-field"
            placeholder="Search routes, companions, or actions"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
            onKeyDown={handleKeyDown}
          />
          <kbd className="palette-kbd-badge">Esc</kbd>
        </div>

        <div className="palette-results-list">
          {filteredItems.length === 0 ? (
            <div className="palette-empty-state">
              <span>No matching commands found for "{query}"</span>
            </div>
          ) : (
            filteredItems.map((item, idx) => {
              const isSelected = idx === selectedIndex;
              return (
                <div
                  key={item.id}
                  className={`palette-item-row ${isSelected ? "selected" : ""}`}
                  onClick={() => item.action()}
                  onMouseEnter={() => setSelectedIndex(idx)}
                >
                  <div className="palette-item-left">
                    <span className="palette-item-glyph">{item.icon}</span>
                    <div className="palette-item-info">
                      <span className="palette-item-title">{item.title}</span>
                      <span className="palette-item-sub">{item.subtitle}</span>
                    </div>
                  </div>

                  <div className="palette-item-right">
                    <span className={`palette-cat-badge ${item.category.toLowerCase()}`}>
                      {item.category}
                    </span>
                    {item.shortcut && <kbd className="palette-shortcut-badge">{item.shortcut}</kbd>}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="palette-footer-strip">
          <div className="palette-hint">
            <kbd>↑</kbd> <kbd>↓</kbd> <span>Navigate</span>
          </div>
          <div className="palette-hint">
            <kbd>Enter</kbd> <span>Select</span>
          </div>
          <div className="palette-hint">
            <kbd>Esc</kbd> <span>Close</span>
          </div>
        </div>
      </div>
    </div>
  );
};
