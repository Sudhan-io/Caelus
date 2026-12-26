/**
 * CAELUS — Unified Tasks & Workspace Hub
 */

import React from "react";
import { TasksPage } from "./TasksPage";
import { ProjectsPage } from "./ProjectsPage";

export type TasksTab = "planner" | "files";

interface TasksProjectsPageProps {
  activeTab: TasksTab;
  onSelectTab: (tab: TasksTab) => void;
  workspaceFiles: string[];
  onRefreshFiles?: () => void;
  onSelectFile?: (path: string) => void;
  onRunBuildCommand?: (prompt: string) => void;
}

export const TasksProjectsPage: React.FC<TasksProjectsPageProps> = ({
  activeTab,
  onSelectTab,
  workspaceFiles,
  onRefreshFiles,
  onSelectFile,
  onRunBuildCommand,
}) => {
  const tabs: TasksTab[] = ["planner", "files"];
  const onTabKeyDown = (event: React.KeyboardEvent) => {
    const idx = tabs.indexOf(activeTab);
    let next: TasksTab | undefined;
    if (event.key === "ArrowRight") next = tabs[(idx + 1) % tabs.length];
    else if (event.key === "ArrowLeft") next = tabs[(idx - 1 + tabs.length) % tabs.length];
    else if (event.key === "Home") next = tabs[0];
    else if (event.key === "End") next = tabs[tabs.length - 1];
    if (next) {
      event.preventDefault();
      onSelectTab(next);
      document.getElementById(`tasks-tab-${next}`)?.focus();
    }
  };
  const tabProps = (tab: TasksTab) => ({
    role: "tab" as const,
    id: `tasks-tab-${tab}`,
    "aria-selected": activeTab === tab,
    "aria-controls": `tasks-panel-${tab}`,
    tabIndex: activeTab === tab ? 0 : -1,
    onKeyDown: onTabKeyDown,
  });
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div style={{ padding: "10px 24px 0" }}>
        <div className="caelus-tab-strip" role="tablist">
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "planner" ? "active" : ""}`}
            {...tabProps("planner")}
            onClick={() => onSelectTab("planner")}
          >
            Task Planner
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "files" ? "active" : ""}`}
            {...tabProps("files")}
            onClick={() => onSelectTab("files")}
          >
            Workspace Files ({workspaceFiles.length})
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflowY: "auto" }} role="tabpanel" id={`tasks-panel-${activeTab}`} aria-labelledby={`tasks-tab-${activeTab}`}>
        {activeTab === "planner" ? (
          <TasksPage />
        ) : (
          <ProjectsPage
            workspaceFiles={workspaceFiles}
            onRefreshFiles={onRefreshFiles}
            onSelectFile={onSelectFile}
            onRunBuildCommand={onRunBuildCommand}
          />
        )}
      </div>
    </div>
  );
};
