/**
 * CAELUS Command Palette Modal (Ctrl+K)
 */

import React, { useState, useEffect, useRef } from "react";
import { DashboardRoute } from "../dashboard/Sidebar";
import type { SettingsCategory } from "../dashboard/pages/SettingsPage";
import { CharacterFamily } from "../characters/CelestialCharacters";
import { searchFilesTimeSliced } from "../../utils/fileIndex";
import {
  IconOverview,
  IconTerminal,
  IconModels,
  IconObservatory,
  IconSettings,
  IconProjects,
  IconResearch,
  IconSpark,
  IconSearch,
} from "../ui/Icons";

export interface PaletteItem {
  id: string;
  category: "Route" | "Companion" | "Action" | "File";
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
  onOpenSettings?: (cat?: SettingsCategory) => void;
  onOpenGuide?: () => void;
  onSelectFamily: (fam: CharacterFamily) => void;
  onToggleInspector: () => void;
  onToggleSidebar: () => void;
  onSummonCompanion: () => void;
  workspaceFiles?: string[];
  onSelectFile?: (path: string) => void;
}

export const CommandPaletteModal: React.FC<CommandPaletteModalProps> = ({
  isOpen,
  onClose,
  onNavigate,
  onOpenSettings,
  onOpenGuide,
  onSelectFamily,
  onToggleInspector,
  onToggleSidebar,
  onSummonCompanion,
  workspaceFiles = [],
  onSelectFile,
}) => {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [matchedFiles, setMatchedFiles] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const rowRefs = useRef<(HTMLDivElement | null)[]>([]);

  useEffect(() => {
    if (isOpen) {
      setQuery("");
      setSelectedIndex(0);
      setMatchedFiles([]);
      setTimeout(() => inputRef.current?.focus(), 40);
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || !query.trim() || workspaceFiles.length === 0) {
      setMatchedFiles([]);
      return;
    }
    const ctrl = new AbortController();
    searchFilesTimeSliced(workspaceFiles, query, 8, ctrl.signal).then((res) => {
      if (!ctrl.signal.aborted) {
        setMatchedFiles(res.map((r) => r.path));
      }
    });
    return () => ctrl.abort();
  }, [isOpen, query, workspaceFiles]);

  const items: PaletteItem[] = [
    {
      id: "r_chat",
      category: "Route",
      title: "Chat",
      subtitle: "Talk with your companion, switch roles, or attach @files",
      icon: <IconTerminal size={15} />,
      action: () => { onNavigate("chat"); onClose(); },
    },
    {
      id: "r_knowledge",
      category: "Route",
      title: "Knowledge (Vault, Research & Memory)",
      subtitle: "Browse Obsidian notes, Scholar research, Knowledge Graph & saved workflows",
      icon: <IconOverview size={15} />,
      action: () => { onNavigate("knowledge"); onClose(); },
    },
    {
      id: "r_tasks",
      category: "Route",
      title: "Tasks & Workspace",
      subtitle: "Plan multi-step DAGs, browse project files, and run sandboxed checks",
      icon: <IconProjects size={15} />,
      action: () => { onNavigate("tasks"); onClose(); },
    },
    {
      id: "r_automations",
      category: "Route",
      title: "Automation & Proactive Rules",
      subtitle: "Manage background reminders, deadlines, and proactive alerts",
      icon: <IconSpark size={15} />,
      action: () => { onNavigate("automations"); onClose(); },
    },
    {
      id: "r_models",
      category: "Action",
      title: "Models & Hardware Settings",
      subtitle: "Choose local AI, VRAM settings, or optional cloud providers",
      icon: <IconModels size={15} />,
      action: () => { onOpenSettings?.("models"); onClose(); },
    },
    {
      id: "r_agents",
      category: "Action",
      title: "Agents & Role Permissions",
      subtitle: "Inspect Scholar, Architect, Advisor RBAC and subagent runs",
      icon: <IconSpark size={15} />,
      action: () => { onOpenSettings?.("agents"); onClose(); },
    },
    {
      id: "r_mcp",
      category: "Action",
      title: "External Tool Servers (MCP)",
      subtitle: "Connect sandboxed stdio MCP servers and inspect tools",
      icon: <IconProjects size={15} />,
      action: () => { onOpenSettings?.("mcp"); onClose(); },
    },
    {
      id: "r_observatory",
      category: "Action",
      title: "Security & Observatory",
      subtitle: "Inspect sandbox profiles, audit ledger, and quarantine controls",
      icon: <IconObservatory size={15} />,
      action: () => { onOpenSettings?.("security"); onClose(); },
    },
    {
      id: "r_guide",
      category: "Action",
      title: "Help & Guide",
      subtitle: "Plain-English guide to every feature and shortcut",
      icon: <IconResearch size={15} />,
      action: () => { onOpenGuide?.(); onClose(); },
    },
    {
      id: "r_settings",
      category: "Action",
      title: "Settings",
      subtitle: "General preferences, folders, backups, and system controls",
      icon: <IconSettings size={15} />,
      shortcut: "Ctrl+,",
      action: () => { onOpenSettings?.("general"); onClose(); },
    },
    {
      id: "c_satura",
      category: "Companion",
      title: "Switch to Satura",
      subtitle: "Calm & strategic golden celestial companion",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("satura"); onClose(); },
    },
    {
      id: "c_luna",
      category: "Companion",
      title: "Switch to Luna",
      subtitle: "Reflective & deep lunar companion",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("luna"); onClose(); },
    },
    {
      id: "c_orbita",
      category: "Companion",
      title: "Switch to Orbita",
      subtitle: "Direct & pragmatic obsidian mechanical companion",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("orbita"); onClose(); },
    },
    {
      id: "c_thena",
      category: "Companion",
      title: "Switch to Thena",
      subtitle: "Warm & curious celestial companion",
      icon: <IconSpark size={15} />,
      action: () => { onSelectFamily("thena"); onClose(); },
    },
    {
      id: "a_companion",
      category: "Action",
      title: "Toggle floating companion",
      subtitle: "Show or hide the floating desktop companion",
      icon: <IconSpark size={15} />,
      shortcut: "Ctrl+Space",
      action: () => { onSummonCompanion(); onClose(); },
    },
    {
      id: "a_inspector",
      category: "Action",
      title: "Toggle System Details",
      subtitle: "Open or hide the right-hand details panel",
      icon: <IconObservatory size={15} />,
      shortcut: "Ctrl+I",
      action: () => { onToggleInspector(); onClose(); },
    },
    {
      id: "a_sidebar",
      category: "Action",
      title: "Toggle navigation rail",
      subtitle: "Collapse or expand the left sidebar",
      icon: <IconOverview size={15} />,
      shortcut: "Ctrl+\\",
      action: () => { onToggleSidebar(); onClose(); },
    },
  ];

  const fileItems: PaletteItem[] = matchedFiles.map((filePath) => ({
    id: `f_${filePath}`,
    category: "File",
    title: filePath.split("/").pop() || filePath,
    subtitle: filePath,
    icon: <IconProjects size={15} />,
    action: () => {
      if (onSelectFile) {
        onSelectFile(filePath);
      } else {
        onNavigate("chat");
      }
      onClose();
    },
  }));

  const filteredCommandItems = items.filter((item) => {
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return (
      item.title.toLowerCase().includes(q) ||
      item.subtitle.toLowerCase().includes(q) ||
      item.category.toLowerCase().includes(q)
    );
  });

  const filteredItems: PaletteItem[] = [...filteredCommandItems, ...fileItems];
  const safeIndex = filteredItems.length > 0 ? Math.min(selectedIndex, filteredItems.length - 1) : 0;

  useEffect(() => {
    if (selectedIndex !== safeIndex) {
      setSelectedIndex(safeIndex);
    }
    rowRefs.current[safeIndex]?.scrollIntoView({ block: "nearest" });
  }, [safeIndex, selectedIndex, filteredItems.length]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (filteredItems.length > 0) {
        setSelectedIndex((safeIndex + 1) % filteredItems.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (filteredItems.length > 0) {
        setSelectedIndex((safeIndex - 1 + filteredItems.length) % filteredItems.length);
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (filteredItems[safeIndex]) {
        filteredItems[safeIndex].action();
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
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
              const isSelected = idx === safeIndex;
              return (
                <div
                  key={item.id}
                  ref={(el) => {
                    rowRefs.current[idx] = el;
                  }}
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
