/**
 * CAELUS — Interactive Plain-English Help & User Guide
 */

import React from "react";
import { DashboardRoute } from "../Sidebar";
import type { SettingsCategory } from "./SettingsPage";

interface GuidePageProps {
  onNavigate?: (route: DashboardRoute) => void;
  onOpenSettings?: (cat?: SettingsCategory) => void;
}

interface GuideCardSpec {
  index: string;
  title: string;
  whatItDoes: string;
  howToUse: string;
  example: string;
  route?: DashboardRoute;
  settingsCategory?: SettingsCategory;
  ctaLabel?: string;
}

const GUIDE_SECTIONS: GuideCardSpec[] = [
  {
    index: "01 · CHAT",
    title: "Ask, Brainstorm & Reference Files",
    whatItDoes: "Your main space to talk with your chosen companion (Satura, Thena, Luna, or Orbita).",
    howToUse: "Type naturally, click @ File to attach any file from your project folder, or click Voice to speak.",
    example: "Try asking: \"Summarize @README.md in 3 simple bullet points\"",
    route: "chat",
    ctaLabel: "Open Chat",
  },
  {
    index: "02 · KNOWLEDGE",
    title: "Obsidian Vault, Research & Memory",
    whatItDoes: "Connects CAELUS to your local Obsidian markdown folder, Scholar research synthesis, and Continuum Memory.",
    howToUse: "Select your Obsidian folder once, explore Knowledge Graph connections, or replay saved workflows.",
    example: "Links like [[Project Ideas]] automatically draw constellation connections.",
    route: "knowledge",
    ctaLabel: "Open Knowledge",
  },
  {
    index: "03 · TASKS",
    title: "Task Planner & Project Files",
    whatItDoes: "Lets you break big goals into step-by-step plans, browse project files, or run safe build/test checks.",
    howToUse: "Enter a goal to create a step-by-step plan, or switch to Workspace Files to reference files in Chat.",
    example: "Use \"Desktop build\" or \"Run pytest\" to verify code safely in a sandbox.",
    route: "tasks",
    ctaLabel: "Open Tasks",
  },
  {
    index: "04 · MODELS",
    title: "Local AI vs Optional Cloud",
    whatItDoes: "Controls which AI brain answers you — your private local model on this PC, or optional cloud APIs you add.",
    howToUse: "Keep \"Private Local\" if you never want data leaving your PC, or add OpenRouter / Gemini / NVIDIA keys for larger models.",
    example: "Smart Hybrid tries local first and only uses cloud when needed.",
    settingsCategory: "models",
    ctaLabel: "Open Model Settings",
  },
  {
    index: "05 · SAFETY",
    title: "Approvals & Protected Sandbox",
    whatItDoes: "CAELUS never edits files or runs terminal commands behind your back — risky actions pause and ask you first.",
    howToUse: "When a permission prompt pops up, review the exact action and click Approve or Deny.",
    example: "You can inspect audit logs or run a safety check anytime in Settings → Security & Observatory.",
    settingsCategory: "security",
    ctaLabel: "Open Security Settings",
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

export const GuidePage: React.FC<GuidePageProps> = ({ onNavigate, onOpenSettings }) => {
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
            {item.ctaLabel && (item.route || item.settingsCategory) && (
              <div>
                <button
                  type="button"
                  className="noir-btn-secondary"
                  style={{ padding: "7px 14px", fontSize: "12px" }}
                  onClick={() => {
                    if (item.settingsCategory && onOpenSettings) {
                      onOpenSettings(item.settingsCategory);
                    } else if (item.route && onNavigate) {
                      onNavigate(item.route);
                    }
                  }}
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
