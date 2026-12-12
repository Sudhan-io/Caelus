/**
 * CAELUS — Workspace Projects & Profile B Build Sandbox Viewport
 */

import React, { useState } from "react";
import { IconTerminal } from "../../ui/Icons";
import { TasksPage } from "./TasksPage";

interface ProjectsPageProps {
  workspaceFiles: string[];
  onRefreshFiles?: () => void;
  onSelectFile?: (path: string) => void;
  onRunBuildCommand?: (prompt: string) => void;
}

export const ProjectsPage: React.FC<ProjectsPageProps> = ({
  workspaceFiles,
  onSelectFile,
  onRunBuildCommand,
}) => {
  const [filterText, setFilterText] = useState("");
  const [workspaceTab, setWorkspaceTab] = useState<"files" | "tasks">("files");
  const filtered = workspaceFiles
    .filter((f) => !filterText.trim() || f.toLowerCase().includes(filterText.trim().toLowerCase()))
    .slice(0, 120);

  if (workspaceTab === "tasks") {
    return (
      <div className="page-container">
        <div className="noir-subtabs">
          <button type="button" className="noir-subtab" onClick={() => setWorkspaceTab("files")}>
            Files
          </button>
          <button type="button" className="noir-subtab active" onClick={() => setWorkspaceTab("tasks")}>
            Task Planner
          </button>
        </div>
        <TasksPage />
      </div>
    );
  }

  return (
    <div className="page-container">
      <div className="noir-subtabs">
        <button type="button" className="noir-subtab active" onClick={() => setWorkspaceTab("files")}>
          Files
        </button>
        <button type="button" className="noir-subtab" onClick={() => setWorkspaceTab("tasks")}>
          Task Planner
        </button>
      </div>
      <div className="page-header-block flex-between" style={{ gap: "16px", flexWrap: "wrap" }}>
        <div>
          <h2 className="page-title">Project Files &amp; Checks</h2>
          <p className="page-subtitle">
            Click any file to reference it in Chat, or run safe build and test checks inside the isolated sandbox
          </p>
        </div>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          {[
            { label: "Run pytest", action: "pytest" },
            { label: "Cargo test", action: "cargo_test" },
            { label: "Desktop build", action: "npm_build" },
            { label: "Git status", action: "git_status" },
          ].map((btn) => (
            <button
              key={btn.action}
              type="button"
              className="provider-action-btn"
              onClick={() =>
                onRunBuildCommand?.(
                  `Use run_build_tests with action="${btn.action}" and summarize the results.`
                )
              }
            >
              {btn.label}
            </button>
          ))}
        </div>
      </div>

      <div className="card-cockpit" style={{ padding: "16px" }}>
        <div className="card-header flex-between" style={{ marginBottom: "12px" }}>
          <div className="flex-center-gap">
            <IconTerminal size={15} />
            <strong>Indexed Workspace Files ({workspaceFiles.length})</strong>
          </div>
          <input
            type="text"
            className="onboarding-input"
            style={{ maxWidth: "280px" }}
            placeholder="Filter workspace files..."
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
          />
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: "8px", maxHeight: "420px", overflowY: "auto" }}>
          {filtered.length === 0 ? (
            <div className="sub-caption">No workspace files matched.</div>
          ) : (
            filtered.map((f) => (
              <button
                key={f}
                type="button"
                className="artifact-item font-mono"
                style={{ textAlign: "left", cursor: "pointer", background: "transparent", border: "1px solid var(--border-subtle)" }}
                onClick={() => onSelectFile?.(f)}
                title={`Insert @${f} into chat`}
              >
                {f}
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
