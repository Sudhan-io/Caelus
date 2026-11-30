import React from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";

interface PlannedModulePageProps {
  moduleId: "projects" | "agents" | "memory" | "research" | "integrations";
}

const MODULE_SPECS: Record<
  string,
  {
    title: string;
    milestone: string;
    character: CharacterFamily;
    summary: string;
    dependencies: string[];
    capabilities: string[];
  }
> = {
  projects: {
    title: "Project Workspaces & Symbol Indexing",
    milestone: "Milestone M4 (Coding & Project Assistance Engine)",
    character: "orbita",
    summary:
      "Tree-sitter AST repository indexing, context-aware multi-file code synthesis, and PathGuard-mediated repository boundaries.",
    dependencies: [
      "Milestone M1 Job Object Profile B (2048 MB Build Sandbox)",
      "Tree-sitter Parser Integration",
      "Atomic Patch Rollback Manager",
    ],
    capabilities: [
      "Repository symbol definition and reference indexing",
      "Multi-file diff and edit synthesis with atomic rollback",
      "Profile B sandboxed test runner (cargo, npm, pytest)",
    ],
  },
  agents: {
    title: "Multi-Agent Swarm Topology",
    milestone: "Milestone M2/M4 Expansion",
    character: "thena",
    summary:
      "Hierarchical agent delegation, specialized role shards, and real-time subagent message board inspection over Named Pipe.",
    dependencies: [
      "AgentOrchestrator Role Supervisor",
      "Subagent IPC Telemetry Endpoint",
      "Cognitive Context Compactor",
    ],
    capabilities: [
      "Visual swarm delegation graph with live agent status",
      "Per-agent memory slice inspection",
      "Independent worker termination and restart controls",
    ],
  },
  memory: {
    title: "Continuum Memory Subsystem",
    milestone: "Milestone M3 (Continuum Memory & Cryptographic Erasure)",
    character: "satura",
    summary:
      "Multi-tier memory architecture: working memory, episodic task history, semantic entity graphs, and cryptographically auditable deletions.",
    dependencies: [
      "Milestone M1 Core Daemon",
      "SQLite Append-Only Deletion Ledger (memory_deletions.db)",
      "HKCU Registry Sync-Root Anchor",
      "Fail-Closed Quarantine Mode",
    ],
    capabilities: [
      "Semantic entity relationship graph visualization",
      "Sleep-cycle background memory consolidation",
      "Right-to-erasure cryptographic proof of deletion",
      "Quarantine mode tamper detection and recovery",
    ],
  },
  research: {
    title: "Autonomous Research & Citation Graph",
    milestone: "Milestone M4 Expansion",
    character: "luna",
    summary:
      "Deep scientific literature retrieval, multi-source evidence synthesis, and offline knowledge graph construction.",
    dependencies: [
      "Domain Science Tools & Citation Indexer",
      "Local Document Embeddings",
      "Research Plan Evaluator",
    ],
    capabilities: [
      "Paper metadata and full-text citation network visualization",
      "Claim validation against verified local literature",
      "Synthesis report generation with verifiable provenance",
    ],
  },
  integrations: {
    title: "MCP Servers & Tool Integrations",
    milestone: "Milestone M2/M4 Expansion",
    character: "orbita",
    summary:
      "Standardized Model Context Protocol (MCP) tool connectivity, dynamic CLI toolhooks, and external capability management.",
    dependencies: [
      "Model Context Protocol (MCP) Client",
      "Tool Execution Firewall",
      "AuditLedger Sensitive Argument Scrubber",
    ],
    capabilities: [
      "MCP server discovery, authentication, and status monitoring",
      "Risk-adaptive permission assignment per tool",
      "Live tool invocation telemetry and execution history",
    ],
  },
};

export const PlannedModulePage: React.FC<PlannedModulePageProps> = ({ moduleId }) => {
  const spec = MODULE_SPECS[moduleId];
  if (!spec) return <div>Module not found</div>;

  const renderCharacter = () => {
    switch (spec.character) {
      case "satura":
        return <SaturaCharacter size={96} />;
      case "luna":
        return <LunaCharacter size={96} />;
      case "orbita":
        return <OrbitaCharacter size={96} />;
      case "thena":
        return <ThenaCharacter size={96} />;
    }
  };

  return (
    <div className="page-container planned-module-page">
      <div className="page-header-block">
        <div className="milestone-pill-tag">{spec.milestone.toUpperCase()}</div>
        <h2 className="page-title">{spec.title}</h2>
        <p className="page-subtitle">{spec.summary}</p>
      </div>

      <div className="planned-card-grid">
        <div className="card-cockpit character-hero-card">
          <div className="char-hero-display">
            {renderCharacter()}
            <div className="char-hero-text">
              <span className="char-family-name">Family: {spec.character.toUpperCase()}</span>
              <span className="char-status-note">Architectural Specification Defined</span>
            </div>
          </div>
          <div className="truthful-banner">
            <span>[INFO] This module is intentionally unavailable in current build. It will activate once backend milestone requirements are complete.</span>
          </div>
        </div>

        <div className="card-cockpit capabilities-spec-card">
          <div className="card-header">
            <span className="card-badge">TARGET CAPABILITIES</span>
          </div>
          <ul className="caps-list">
            {spec.capabilities.map((cap, i) => (
              <li key={i}>
                <span className="cap-pip">›</span>
                <span>{cap}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="card-cockpit dependencies-card">
          <div className="card-header">
            <span className="card-badge">ARCHITECTURAL PREREQUISITES</span>
          </div>
          <ul className="deps-list">
            {spec.dependencies.map((dep, i) => (
              <li key={i}>
                <span className="dep-pip">■</span>
                <span>{dep}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
};
