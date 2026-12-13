/**
 * CAELUS — Unified Knowledge Hub (Notes & Graph, Scholar Research, Memory & Workflows)
 */

import React from "react";
import { VaultPage } from "./VaultPage";
import { ResearchPage } from "./ResearchPage";
import { MemoryPage } from "./MemoryPage";

export type KnowledgeTab = "vault" | "research" | "memory";

interface KnowledgePageProps {
  daemonConnected: boolean;
  sessionId: string;
  activeTab: KnowledgeTab;
  onSelectTab: (tab: KnowledgeTab) => void;
  onAskAboutNote?: (prompt: string) => void;
}

export const KnowledgePage: React.FC<KnowledgePageProps> = ({
  daemonConnected,
  sessionId,
  activeTab,
  onSelectTab,
  onAskAboutNote,
}) => {
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div
        style={{
          padding: "10px 24px 0",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
          flexWrap: "wrap",
        }}
      >
        <div className="caelus-tab-strip" role="tablist">
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "vault" ? "active" : ""}`}
            onClick={() => onSelectTab("vault")}
          >
            Notes &amp; Graph
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "research" ? "active" : ""}`}
            onClick={() => onSelectTab("research")}
          >
            Scholar Research
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "memory" ? "active" : ""}`}
            onClick={() => onSelectTab("memory")}
          >
            Memory &amp; Workflows
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflowY: "auto" }}>
        {activeTab === "vault" && (
          <VaultPage onAskAboutNote={onAskAboutNote} />
        )}
        {activeTab === "research" && (
          <ResearchPage daemonConnected={daemonConnected} sessionId={sessionId} />
        )}
        {activeTab === "memory" && (
          <MemoryPage daemonConnected={daemonConnected} />
        )}
      </div>
    </div>
  );
};
