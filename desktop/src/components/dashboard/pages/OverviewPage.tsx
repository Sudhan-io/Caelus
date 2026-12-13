import React, { useEffect, useState } from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  ThenaCharacter,
  LunaCharacter,
  OrbitaCharacter,
} from "../../characters/CelestialCharacters";
import { CompanionVisualState } from "../../companion/CompanionOrb";
import { DashboardRoute } from "../Sidebar";

interface OverviewPageProps {
  daemonConnected: boolean;
  userSid: string;
  gatewayPolicy: string;
  selectedFamily?: CharacterFamily;
  onSelectFamily?: (fam: CharacterFamily) => void;
  onNavigate?: (route: DashboardRoute) => void;
  onNavigateToChat: () => void;
  onNavigateToObservatory: () => void;
  onNavigateToGuide?: () => void;
}

interface CompanionProfile {
  id: CharacterFamily;
  name: string;
  archetype: string;
  voice: string;
}

const COMPANION_PROFILES: CompanionProfile[] = [
  { id: "satura", name: "Satura", archetype: "Calm & strategic", voice: "Heart" },
  { id: "thena", name: "Thena", archetype: "Warm & curious", voice: "Sky" },
  { id: "luna", name: "Luna", archetype: "Reflective & deep", voice: "Bella" },
  { id: "orbita", name: "Orbita", archetype: "Direct & pragmatic", voice: "Adam" },
];

const PREVIEW_STATES: { state: CompanionVisualState; label: string }[] = [
  { state: "IDLE", label: "Idle" },
  { state: "THINKING", label: "Thinking" },
  { state: "TEXT_STREAMING", label: "Speaking" },
  { state: "LISTENING", label: "Listening" },
];

function getTimeGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  daemonConnected,
  gatewayPolicy,
  selectedFamily,
  onSelectFamily,
  onNavigate,
  onNavigateToChat,
  onNavigateToObservatory,
  onNavigateToGuide,
}) => {
  const [featuredCompanion, setFeaturedCompanion] = useState<CharacterFamily>(selectedFamily || "satura");
  const [previewState, setPreviewState] = useState<CompanionVisualState>("IDLE");

  useEffect(() => {
    if (selectedFamily) setFeaturedCompanion(selectedFamily);
  }, [selectedFamily]);

  const activeProfile =
    COMPANION_PROFILES.find((p) => p.id === featuredCompanion) || COMPANION_PROFILES[0];

  const renderHeroCompanion = () => {
    const streaming = previewState === "TEXT_STREAMING";
    switch (featuredCompanion) {
      case "thena":
        return <ThenaCharacter size={168} state={previewState} isStreaming={streaming} interactive={true} />;
      case "luna":
        return <LunaCharacter size={168} state={previewState} isStreaming={streaming} interactive={true} />;
      case "orbita":
        return <OrbitaCharacter size={168} state={previewState} isStreaming={streaming} interactive={true} />;
      case "satura":
      default:
        return <SaturaCharacter size={168} state={previewState} isStreaming={streaming} interactive={true} />;
    }
  };

  return (
    <div className="page-container overview-page noir-overview">
      <div className="noir-overview-inner">
        {/* Asymmetric Editorial Hero Card */}
        <section className="noir-hero-card">
          <div className="noir-hero-copy">
            <div className="noir-status-pill">
              <span className={`noir-dot ${daemonConnected ? "online" : "offline"}`} />
              <span className="font-mono">
                {daemonConnected
                  ? "Ready · Private on your PC"
                  : `Offline · ${gatewayPolicy.replace("_", " ")}`}
              </span>
            </div>

            <h1 className="noir-hero-title">
              {getTimeGreeting()}, <em>welcome back</em>
            </h1>

            <p className="noir-hero-subtitle">
              {activeProfile.name} is ready to help privately. Start a conversation, work with your
              files, or summon your companion from anywhere.
            </p>

            <div className="noir-hero-actions">
              <button className="noir-btn-primary" onClick={onNavigateToChat}>
                Start Chatting
              </button>
              {onNavigateToGuide && (
                <button className="noir-btn-secondary" onClick={onNavigateToGuide}>
                  Quick Guide
                </button>
              )}
            </div>

            {/* Quiet Companion Switcher */}
            <div className="noir-companion-strip" aria-label="Select companion">
              <span className="noir-micro-label font-mono">COMPANION</span>
              <div className="noir-chip-row">
                {COMPANION_PROFILES.map((c) => {
                  const active = featuredCompanion === c.id;
                  return (
                    <button
                      key={c.id}
                      type="button"
                      className={`noir-chip ${active ? "active" : ""}`}
                      onClick={() => {
                        setFeaturedCompanion(c.id);
                        if (onSelectFamily) onSelectFamily(c.id);
                      }}
                      title={`${c.name} — ${c.archetype}`}
                    >
                      {c.name}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Existing Animated Companion Stage — Untouched Visuals */}
          <div className="noir-hero-stage">
            <div className="noir-orb-frame">{renderHeroCompanion()}</div>
            <div className="noir-state-pills">
              {PREVIEW_STATES.map((item) => (
                <button
                  key={item.state}
                  type="button"
                  className={`noir-state-pill ${previewState === item.state ? "active" : ""}`}
                  onClick={() => setPreviewState(item.state)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* Three Calm Architectural Cards */}
        <section className="noir-cards-grid">
          <article
            className="noir-card"
            style={{ cursor: onNavigate ? "pointer" : "default" }}
            onClick={() => onNavigate && onNavigate("models")}
          >
            <span className="noir-card-index font-mono">01 · AI ENGINE</span>
            <h2 className="noir-card-title">
              {daemonConnected ? "Private Local" : "Standby"}
            </h2>
            <p className="noir-card-desc">
              Runs on your own machine with optional cloud providers in Models.
            </p>
          </article>

          <article
            className="noir-card"
            style={{ cursor: "pointer" }}
            onClick={() => (onNavigate ? onNavigate("observatory") : onNavigateToObservatory())}
          >
            <span className="noir-card-index font-mono">02 · PROTECTION</span>
            <h2 className="noir-card-title">Ask Before Acting</h2>
            <p className="noir-card-desc">
              File edits and commands always ask your permission first.
            </p>
          </article>

          <article
            className="noir-card"
            style={{ cursor: onNavigate ? "pointer" : "default" }}
            onClick={() => onNavigate && onNavigate("memory")}
          >
            <span className="noir-card-index font-mono">03 · KNOWLEDGE &amp; VOICE</span>
            <h2 className="noir-card-title">Memory &amp; Ctrl+Space</h2>
            <p className="noir-card-desc">
              Explore saved memories and Knowledge Graph, or hold Ctrl+Shift+Space to speak with {activeProfile.name}.
            </p>
          </article>
        </section>
      </div>
    </div>
  );
};
