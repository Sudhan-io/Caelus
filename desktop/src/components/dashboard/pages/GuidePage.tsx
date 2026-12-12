/**
 * CAELUS — Interactive Plain-English Help & User Guide
 */

import React from "react";
import { DashboardRoute } from "../Sidebar";

interface GuidePageProps {
  onNavigate?: (route: DashboardRoute) => void;
}

interface GuideCardSpec {
  index: string;
  title: string;
  whatItDoes: string;
  howToUse: string;
  example: string;
  route?: DashboardRoute;
  ctaLabel?: string;
}

const GUIDE_SECTIONS: GuideCardSpec[] = [
  {
    index: "01 · CHAT",
    title: "Ask, Brainstorm & Reference Files",
    whatItDoes: "Your main space to talk with your chosen companion (Satura, Thena, Luna, or Orbita).",
    howToUse: "Type naturally, or type @ to attach any file from your project folder. Your chat stays private on your PC.",
    example: "Try asking: \"Summarize @README.md in 3 simple bullet points\"",
    route: "conversation",
    ctaLabel: "Open Chat",
  },
  {
    index: "02 · VAULT & GRAPH",
    title: "Obsidian Vault & Knowledge Graph",
    whatItDoes: "Connects CAELUS to your local Obsidian markdown folder so you can browse notes and see how ideas link together.",
    howToUse: "Select your Obsidian folder once, click any node in the Knowledge Graph to read it, or click \"Ask in Chat\" to discuss a note.",
    example: "Links like [[Project Ideas]] automatically draw constellation connections.",
    route: "vault",
    ctaLabel: "Open Vault",
  },
  {
    index: "03 · WORKSPACE",
    title: "Project Files & Task Planner",
    whatItDoes: "Lets you browse project files, run safe build/test checks, or break big goals into step-by-step plans.",
    howToUse: "Click any file to send it to Chat, or switch to the Task Planner sub-tab to turn a goal into trackable steps.",
    example: "Use \"Desktop build\" or \"Run pytest\" to verify code safely in a sandbox.",
    route: "projects",
    ctaLabel: "Open Workspace",
  },
  {
    index: "04 · MODELS",
    title: "Local AI vs Optional Cloud",
    whatItDoes: "Controls which AI brain answers you — your private local model on this PC, or optional cloud APIs you add.",
    howToUse: "Keep \"Private Local\" if you never want data leaving your PC, or add OpenRouter / Gemini / NVIDIA keys for larger models.",
    example: "Smart Hybrid tries local first and only uses cloud when needed.",
    route: "models",
    ctaLabel: "Open Models",
  },
  {
    index: "05 · SAFETY",
    title: "Approvals & Protected Sandbox",
    whatItDoes: "CAELUS never edits files or runs terminal commands behind your back — risky actions pause and ask you first.",
    howToUse: "When a permission prompt pops up, review the exact action and click Approve or Deny.",
    example: "You can inspect audit logs or run a safety check anytime in Settings → Security & Diagnostics.",
    route: "settings",
    ctaLabel: "Open Settings",
  },
];

const SHORTCUTS = [
  { keys: "Ctrl + Space", action: "Summon or hide the floating desktop companion anywhere" },
  { keys: "Ctrl + Shift + Space", action: "Push-to-talk voice input (speak to your companion)" },
  { keys: "Ctrl + K", action: "Open quick search & command palette" },
  { keys: "Ctrl + Tab", action: "Switch between Satura, Thena, Luna, and Orbita (in companion)" },
  { keys: "Ctrl + I", action: "Show or hide the System Details side panel" },
  { keys: "Ctrl + \\", action: "Collapse or expand the left navigation rail" },
];

export const GuidePage: React.FC<GuidePageProps> = ({ onNavigate }) => {
  return (
    <div className="page-container">
      <div className="page-header-block">
        <h2 className="page-title">Help &amp; Quick Guide</h2>
        <p className="page-subtitle">
          Plain-English guide to every section of CAELUS — no technical jargon required
        </p>
      </div>

      {/* Section Tour Cards */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))", gap: "14px", marginBottom: "22px" }}>
        {GUIDE_SECTIONS.map((item) => (
          <article key={item.index} className="noir-card" style={{ justifyContent: "space-between", gap: "12px" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
              <span className="noir-card-index font-mono">{item.index}</span>
              <h3 className="noir-card-title" style={{ fontSize: "22px" }}>{item.title}</h3>
              <p className="noir-card-desc" style={{ color: "var(--text-primary)" }}>{item.whatItDoes}</p>
              <p className="noir-card-desc">{item.howToUse}</p>
              <div
                className="font-mono"
                style={{
                  fontSize: "11px",
                  color: "var(--text-muted)",
                  padding: "8px 10px",
                  borderRadius: "8px",
                  background: "#000000",
                  border: "1px solid var(--border-subtle)",
                }}
              >
                {item.example}
              </div>
            </div>
            {onNavigate && item.route && item.ctaLabel && (
              <div>
                <button
                  type="button"
                  className="noir-btn-secondary"
                  style={{ padding: "7px 14px", fontSize: "12px" }}
                  onClick={() => onNavigate(item.route!)}
                >
                  {item.ctaLabel} →
                </button>
              </div>
            )}
          </article>
        ))}
      </div>

      {/* Keyboard Shortcuts */}
      <section className="noir-card" style={{ maxWidth: "820px" }}>
        <span className="noir-card-index font-mono">KEYBOARD SHORTCUTS</span>
        <h3 className="noir-card-title" style={{ fontSize: "22px", marginBottom: "8px" }}>
          Quick Keys
        </h3>
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          {SHORTCUTS.map((s) => (
            <div
              key={s.keys}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "12px",
                padding: "8px 0",
                borderBottom: "1px solid var(--border-subtle)",
                flexWrap: "wrap",
              }}
            >
              <span style={{ fontSize: "13px", color: "var(--text-secondary)" }}>{s.action}</span>
              <kbd className="search-kbd" style={{ fontSize: "11px", padding: "4px 8px" }}>{s.keys}</kbd>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
