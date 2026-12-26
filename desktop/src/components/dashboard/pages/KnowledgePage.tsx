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
  const tabs: KnowledgeTab[] = ["vault", "research", "memory"];
  const onTabKeyDown = (event: React.KeyboardEvent) => {
    const idx = tabs.indexOf(activeTab);
    let next: KnowledgeTab | undefined;
    if (event.key === "ArrowRight") next = tabs[(idx + 1) % tabs.length];
    else if (event.key === "ArrowLeft") next = tabs[(idx - 1 + tabs.length) % tabs.length];
    else if (event.key === "Home") next = tabs[0];
    else if (event.key === "End") next = tabs[tabs.length - 1];
    if (next) {
      event.preventDefault();
      onSelectTab(next);
      document.getElementById(`knowledge-tab-${next}`)?.focus();
    }
  };
  const tabProps = (tab: KnowledgeTab) => ({
    role: "tab" as const,
    id: `knowledge-tab-${tab}`,
    "aria-selected": activeTab === tab,
    "aria-controls": `knowledge-panel-${tab}`,
    tabIndex: activeTab === tab ? 0 : -1,
    onKeyDown: onTabKeyDown,
  });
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
            {...tabProps("vault")}
            onClick={() => onSelectTab("vault")}
          >
            Notes &amp; Graph
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "research" ? "active" : ""}`}
            {...tabProps("research")}
            onClick={() => onSelectTab("research")}
          >
            Scholar Research
          </button>
          <button
            type="button"
            className={`caelus-tab-btn ${activeTab === "memory" ? "active" : ""}`}
            {...tabProps("memory")}
            onClick={() => onSelectTab("memory")}
          >
            Memory &amp; Workflows
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflowY: "auto" }} role="tabpanel" id={`knowledge-panel-${activeTab}`} aria-labelledby={`knowledge-tab-${activeTab}`}>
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
