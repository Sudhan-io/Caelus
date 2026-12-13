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
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div style={{ padding: "10px 24px 0" }}>
        <div className="caelus-tab-strip" role="tablist">
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "planner" ? "active" : ""}`}
            onClick={() => onSelectTab("planner")}
          >
            Task Planner
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "files" ? "active" : ""}`}
            onClick={() => onSelectTab("files")}
          >
            Workspace Files ({workspaceFiles.length})
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflowY: "auto" }}>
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
