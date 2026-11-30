/**
 * CAELUS — Hierarchical Task DAG Execution Viewport
 */

import React, { useState } from "react";
import { OrbitaCharacter } from "../../characters/CelestialCharacters";
import { IconCheck, IconRefresh, IconFile, IconChevronRight } from "../../ui/Icons";

interface DagNode {
  id: string;
  code: string;
  title: string;
  phase: string;
  status: "COMPLETED" | "ACTIVE" | "PENDING";
  summary: string;
  dependencies: string[];
  artifacts: string[];
  logs: string[];
}

export const TasksPage: React.FC = () => {
  const [filter, setFilter] = useState<"ALL" | "COMPLETED" | "ACTIVE" | "PENDING">("ALL");
  const [selectedNodeId, setSelectedNodeId] = useState<string>("WP-M2-03");
  const [isSimulating, setIsSimulating] = useState(false);

  const [nodes, setNodes] = useState<DagNode[]>([
    {
      id: "WP-M2-01",
      code: "WP-M2-01",
      title: "Tauri v2 scaffolding and native host",
      phase: "Milestone M2: Foundations",
      status: "COMPLETED",
      summary: "Dual-surface application chassis with Rust host, Vite, React 18, and Windows system tray integration.",
      dependencies: ["WP-M1-Architecture-Approved"],
      artifacts: ["desktop/src-tauri/Cargo.toml", "desktop/tauri.conf.json"],
      logs: [
        "Cargo build validated for x86_64-pc-windows-msvc",
        "System tray menu registered with Show/Hide Companion",
        "Tauri capability config locked down with zero network permissions",
      ],
    },
    {
      id: "WP-M2-02",
      code: "WP-M2-02",
      title: "Native Named Pipe IPC client and SID verification",
      phase: "Milestone M2: Foundations",
      status: "COMPLETED",
      summary: "16-byte binary framed Win32 Named Pipe client with OpenProcessToken SID authentication.",
      dependencies: ["WP-M2-01"],
      artifacts: ["desktop/src-tauri/src/ipc.rs", "docs/architecture/ipc-spec.md"],
      logs: [
        "Named pipe \\\\.\\pipe\\caelus-ipc-{sid} connection established",
        "Caller token SID matched to S-1-5-21 domain principal",
        "16-byte framing packet protocol verified",
      ],
    },
    {
      id: "WP-M2-03",
      code: "WP-M2-03",
      title: "3D holographic companions and audited UI",
      phase: "Milestone M2: Interaction Surface",
      status: "ACTIVE",
      summary: "Four 3D holographic companions (Satura, Luna, Orbita, Thena) with quiet-chrome dashboard cockpit.",
      dependencies: ["WP-M2-02"],
      artifacts: [
        "desktop/src/components/characters/luna/LunaEllipticalCanvas.tsx",
        "desktop/src/components/characters/orbita/OrbitaGimbalCanvas.tsx",
        "desktop/src/components/characters/thena/ThenaPixelCanvas.tsx",
        "desktop/src/components/modals/CommandPaletteModal.tsx",
      ],
      logs: [
        "Luna 3D prolate ellipsoid + crescent halo active",
        "Orbita 3D singularity + tri-gimbal depth occlusion active",
        "Thena 3D feminine maiden + helical ribbons active",
        "Speech invariant verified: mouth neutral during TEXT_STREAMING",
      ],
    },
    {
      id: "WP-M2-04",
      code: "WP-M2-04",
      title: "Multi-window dual surface synchronization",
      phase: "Milestone M2: Interaction Surface",
      status: "PENDING",
      summary: "Cross-window event synchronization (caelus://set-character-family) between dashboard and companion.",
      dependencies: ["WP-M2-03"],
      artifacts: ["desktop/src/components/companion/CompanionWindow.tsx"],
      logs: [
        "Waiting for WP-M2-03 completion",
        "Broadcast character family command prepared in Tauri lib.rs",
      ],
    },
    {
      id: "WP-M2-05",
      code: "WP-M2-05",
      title: "Security approval modal Win32 IPC handshake",
      phase: "Milestone M2: Security Clearance",
      status: "PENDING",
      summary: "Operator confirmation modal dispatching caelus.submit_approval over Named Pipe for workspace actions.",
      dependencies: ["WP-M2-04"],
      artifacts: ["desktop/src/components/modals/SecurityClearanceModal.tsx"],
      logs: [
        "Awaiting integration of security gate handlers",
        "Modal ready with diff inspector and HMAC confirmation token",
      ],
    },
  ]);

  const filteredNodes = nodes.filter((n) => (filter === "ALL" ? true : n.status === filter));
  const selectedNode = nodes.find((n) => n.id === selectedNodeId) || nodes[0];

  const handleSimulateStep = () => {
    setIsSimulating(true);
    setTimeout(() => {
      setNodes((prev) =>
        prev.map((node) => {
          if (node.id === "WP-M2-03") {
            return {
              ...node,
              status: "COMPLETED",
              logs: [...node.logs, `[${new Date().toLocaleTimeString()}] Verification passed: 3D companions certified`],
            };
          }
          if (node.id === "WP-M2-04") {
            return {
              ...node,
              status: "ACTIVE",
              logs: [...node.logs, `[${new Date().toLocaleTimeString()}] Activated: Cross-window broadcast online`],
            };
          }
          return node;
        })
      );
      setSelectedNodeId("WP-M2-04");
      setIsSimulating(false);
    }, 650);
  };

  const filterLabels: Record<typeof filter, string> = {
    ALL: "All",
    COMPLETED: "Completed",
    ACTIVE: "Active",
    PENDING: "Pending",
  };

  return (
    <div className="page-container tasks-page">
      <div className="page-header-block flex-between">
        <div>
          <h2 className="page-title">Hierarchical task DAG execution</h2>
          <p className="page-subtitle">
            Structured multi-step plans, dependency resolution, and execution checkpoints
          </p>
        </div>

        <div className="dag-filter-strip">
          {(["ALL", "COMPLETED", "ACTIVE", "PENDING"] as const).map((tab) => (
            <button
              key={tab}
              className={`dag-filter-pill tabular-nums ${filter === tab ? "active" : ""}`}
              onClick={() => setFilter(tab)}
            >
              {filterLabels[tab]} ({nodes.filter((n) => (tab === "ALL" ? true : n.status === tab)).length})
            </button>
          ))}
        </div>
      </div>

      <div className="tasks-layout-grid">
        <div className="card-cockpit dag-view-card">
          <div className="card-header flex-between">
            <div className="flex-center-gap">
              <span className="card-badge">Milestone M2</span>
              <span className="status-pill online">Execution graph</span>
            </div>
            <button
              className="dag-simulate-btn flex-center-gap"
              disabled={isSimulating}
              onClick={handleSimulateStep}
            >
              <span>{isSimulating ? "Verifying step" : "Advance DAG step"}</span>
              <IconChevronRight size={13} />
            </button>
          </div>

          <div className="dag-node-timeline">
            {filteredNodes.map((node) => {
              const isSelected = node.id === selectedNodeId;
              return (
                <div
                  key={node.id}
                  className={`timeline-node ${node.status.toLowerCase()} ${isSelected ? "selected" : ""}`}
                  onClick={() => setSelectedNodeId(node.id)}
                >
                  <div className="node-marker">
                    {node.status === "COMPLETED" ? (
                      <IconCheck size={13} />
                    ) : node.status === "ACTIVE" ? (
                      <IconRefresh size={13} />
                    ) : (
                      <span className="node-dot-hollow" />
                    )}
                  </div>
                  <div className="node-detail">
                    <div className="node-header-row">
                      <span className="node-title">
                        <span className="font-mono text-muted">{node.code}</span> {node.title}
                      </span>
                      <span
                        className={`status-badge ${
                          node.status === "COMPLETED"
                            ? "operational"
                            : node.status === "ACTIVE"
                            ? "partial"
                            : "planned"
                        }`}
                      >
                        {node.status.charAt(0) + node.status.slice(1).toLowerCase()}
                      </span>
                    </div>
                    <span className="node-meta">{node.summary}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="card-cockpit dag-detail-card">
          <div className="card-header">
            <span className="card-badge">Step details</span>
            <span className="font-mono text-secondary">{selectedNode.code}</span>
          </div>

          <div className="dag-detail-body">
            <div className="detail-hero">
              <h3 className="detail-title">{selectedNode.title}</h3>
              <span className="detail-phase">{selectedNode.phase}</span>
              <p className="detail-summary">{selectedNode.summary}</p>
            </div>

            <div className="detail-section">
              <span className="section-label">Dependency prerequisites</span>
              <div className="dep-chips-row">
                {selectedNode.dependencies.map((dep, i) => (
                  <span key={i} className="dep-chip font-mono">
                    {dep}
                  </span>
                ))}
              </div>
            </div>

            <div className="detail-section">
              <span className="section-label">Verification artifacts</span>
              <div className="dag-artifacts-list">
                {selectedNode.artifacts.map((art, i) => (
                  <div key={i} className="artifact-item font-mono">
                    <span className="art-glyph">
                      <IconFile size={13} />
                    </span>
                    <span className="art-name">{art}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="detail-section">
              <span className="section-label">Execution log</span>
              <div className="dag-log-box font-mono">
                {selectedNode.logs.map((log, i) => (
                  <div key={i} className="dag-log-line">
                    {log}
                  </div>
                ))}
              </div>
            </div>

            <div className="character-banner-compact">
              <OrbitaCharacter size={52} />
              <div className="banner-info">
                <span className="banner-title">Orbita supervisory mesh</span>
                <p className="banner-p">
                  Validates execution checkpoint integrity before granting kernel execution handles.
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
