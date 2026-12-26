/**
 * CAELUS — Unified Knowledge Hub (Notes & Graph, Scholar Research, Memory & Workflows)
 */

import React from "react";
import { handleTabKeyDown } from "../../../utils/tabKeyboard";
import { VaultPage } from "./VaultPage";
import { ResearchPage } from "./ResearchPage";
import { MemoryPage } from "./MemoryPage";

export type KnowledgeTab = "vault" | "research" | "memory";

const KNOWLEDGE_TABS: readonly KnowledgeTab[] = ["vault", "research", "memory"];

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
        <div
          className="caelus-tab-strip"
          role="tablist"
          onKeyDown={(e) => handleTabKeyDown(e, KNOWLEDGE_TABS, activeTab, onSelectTab, "knowledge-tab")}
        >
          <button
            type="button"
            role="tab"
            id="knowledge-tab-vault"
            aria-selected={activeTab === "vault"}
            aria-controls="knowledge-tabpanel"
            tabIndex={activeTab === "vault" ? 0 : -1}
            className={`caelus-tab-btn ${activeTab === "vault" ? "active" : ""}`}
            onClick={() => onSelectTab("vault")}
          >
            Notes &amp; Graph
          </button>
          <button
            type="button"
            role="tab"
            id="knowledge-tab-research"
            aria-selected={activeTab === "research"}
            aria-controls="knowledge-tabpanel"
            tabIndex={activeTab === "research" ? 0 : -1}
            className={`caelus-tab-btn ${activeTab === "research" ? "active" : ""}`}
            onClick={() => onSelectTab("research")}
          >
            Scholar Research
          </button>
          <button
            type="button"
            role="tab"
            id="knowledge-tab-memory"
            aria-selected={activeTab === "memory"}
            aria-controls="knowledge-tabpanel"
            tabIndex={activeTab === "memory" ? 0 : -1}
            className={`caelus-tab-btn ${activeTab === "memory" ? "active" : ""}`}
            onClick={() => onSelectTab("memory")}
          >
            Memory &amp; Workflows
          </button>
        </div>
      </div>

      <div
        role="tabpanel"
        id="knowledge-tabpanel"
        aria-labelledby={`knowledge-tab-${activeTab}`}
        style={{ flex: 1, overflowY: "auto" }}
      >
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
