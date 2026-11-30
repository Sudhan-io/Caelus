import React, { useEffect, useRef, useState } from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  ThenaCharacter,
  LunaCharacter,
  OrbitaCharacter,
} from "../../characters/CelestialCharacters";
import { CompanionVisualState } from "../../companion/CompanionOrb";

interface OverviewPageProps {
  daemonConnected: boolean;
  userSid: string;
  gatewayPolicy: string;
  onNavigateToChat: () => void;
  onNavigateToObservatory: () => void;
  onNavigateToGuide?: () => void;
}

interface CompanionProfile {
  id: CharacterFamily;
  name: string;
  archetype: string;
  voice: string;
  desc: string;
  accent: string;
  nebulaInner: string;
  nebulaMid: string;
}

const COMPANION_PROFILES: CompanionProfile[] = [
  {
    id: "satura",
    name: "Satura",
    archetype: "Calm & strategic",
    voice: "Kokoro Heart",
    desc: "Your default partner. Focused, clear, and concise — cuts through noise and keeps your work moving.",
    accent: "#22d3ee",
    nebulaInner: "rgba(34, 211, 238, 0.18)",
    nebulaMid: "rgba(56, 189, 248, 0.08)",
  },
  {
    id: "thena",
    name: "Thena",
    archetype: "Warm & curious",
    voice: "Kokoro Sky",
    desc: "Encouraging and expressive. Great for brainstorming, learning new topics, and creative exploration.",
    accent: "#f472b6",
    nebulaInner: "rgba(244, 114, 182, 0.18)",
    nebulaMid: "rgba(168, 85, 247, 0.09)",
  },
  {
    id: "luna",
    name: "Luna",
    archetype: "Reflective & deep",
    voice: "Kokoro Bella",
    desc: "Measured and unhurried. Takes the time to think through nuance, writing, and big questions.",
    accent: "#d4a574",
    nebulaInner: "rgba(212, 165, 116, 0.18)",
    nebulaMid: "rgba(129, 140, 248, 0.08)",
  },
  {
    id: "orbita",
    name: "Orbita",
    archetype: "Direct & pragmatic",
    voice: "Kokoro Adam",
    desc: "An engineer's mindset. Plain-spoken, fast, and focused on diagnosing and solving problems.",
    accent: "#e07d5b",
    nebulaInner: "rgba(224, 125, 91, 0.18)",
    nebulaMid: "rgba(245, 158, 11, 0.08)",
  },
];

const PREVIEW_STATES: { state: CompanionVisualState; label: string }[] = [
  { state: "IDLE", label: "Idle" },
  { state: "THINKING", label: "Thinking" },
  { state: "TEXT_STREAMING", label: "Speaking" },
  { state: "LISTENING", label: "Listening" },
];

export const OverviewPage: React.FC<OverviewPageProps> = ({
  daemonConnected,
  gatewayPolicy,
  onNavigateToChat,
  onNavigateToGuide,
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const starCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const scrollProgressRef = useRef(0);
  const [featuredCompanion, setFeaturedCompanion] = useState<CharacterFamily>("satura");
  const [previewState, setPreviewState] = useState<CompanionVisualState>("IDLE");
  const [visibleSections, setVisibleSections] = useState<Record<string, boolean>>({
    hero: true,
  });

  const activeProfile =
    COMPANION_PROFILES.find((p) => p.id === featuredCompanion) || COMPANION_PROFILES[0];
  const profileRef = useRef(activeProfile);
  profileRef.current = activeProfile;

  // Multi-layer cosmic galaxy, spiral dust, parallax stars & occasional shooting star
  useEffect(() => {
    const canvas = starCanvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let animId = 0;
    const resize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      canvas.width = parent.clientWidth;
      canvas.height = parent.clientHeight;
    };
    resize();
    window.addEventListener("resize", resize);

    const stars = Array.from({ length: 150 }, (_, i) => ({
      x: Math.random(),
      y: Math.random(),
      depth: 0.25 + (i % 4) * 0.25,
      r: 0.55 + (i % 4) * 0.42,
      twinkle: i * 0.63,
      tint: i % 8 === 0 ? "#a5f3fc" : i % 13 === 0 ? "#fde68a" : "#e2e8f0",
    }));

    let meteor = { active: false, x: 0, y: 0, vx: 0, vy: 0, life: 0 };
    let nextMeteorAt = performance.now() + 2600;

    const render = (now: number) => {
      const w = canvas.width;
      const h = canvas.height;
      const t = now * 0.001;
      const scrollShift = scrollProgressRef.current;
      const prof = profileRef.current;

      ctx.clearRect(0, 0, w, h);

      // Deep space ambient nebula that shifts with active companion
      const cx = w * 0.5;
      const cy = h * 0.44 - scrollShift * 0.12;
      const neb = ctx.createRadialGradient(cx, cy, 12, cx, cy, Math.max(w, h) * 0.58);
      neb.addColorStop(0, prof.nebulaInner);
      neb.addColorStop(0.38, prof.nebulaMid);
      neb.addColorStop(0.75, "rgba(15, 23, 42, 0.12)");
      neb.addColorStop(1, "transparent");
      ctx.fillStyle = neb;
      ctx.fillRect(0, 0, w, h);

      // Subtle tilted galactic orbital rings behind the companion
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(-0.18 + Math.sin(t * 0.12) * 0.03);
      ctx.strokeStyle = "rgba(255, 255, 255, 0.045)";
      ctx.lineWidth = 1;
      for (let r = 1; r <= 3; r++) {
        ctx.beginPath();
        ctx.ellipse(0, 0, 170 * r, 52 * r, 0, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.restore();

      // Parallax drifting starfield
      for (const s of stars) {
        s.y -= 0.00025 * s.depth;
        if (s.y < -0.05) s.y = 1.05;
        const py = (s.y * h - scrollShift * s.depth * 0.18 + h) % h;
        const alpha = 0.28 + 0.62 * Math.abs(Math.sin(t * 1.2 + s.twinkle));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = s.tint;
        ctx.beginPath();
        ctx.arc(s.x * w, py, s.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // Occasional quiet shooting star
      if (!meteor.active && now > nextMeteorAt) {
        meteor = {
          active: true,
          x: w * (0.15 + Math.random() * 0.6),
          y: h * (0.08 + Math.random() * 0.25),
          vx: 7.5,
          vy: 3.2,
          life: 1.0,
        };
        nextMeteorAt = now + 4500 + Math.random() * 4000;
      }
      if (meteor.active) {
        ctx.globalAlpha = meteor.life * 0.7;
        const grad = ctx.createLinearGradient(
          meteor.x,
          meteor.y,
          meteor.x - meteor.vx * 10,
          meteor.y - meteor.vy * 10
        );
        grad.addColorStop(0, "#ffffff");
        grad.addColorStop(1, "transparent");
        ctx.strokeStyle = grad;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(meteor.x, meteor.y);
        ctx.lineTo(meteor.x - meteor.vx * 10, meteor.y - meteor.vy * 10);
        ctx.stroke();
        meteor.x += meteor.vx;
        meteor.y += meteor.vy;
        meteor.life -= 0.025;
        if (meteor.life <= 0) meteor.active = false;
      }

      ctx.globalAlpha = 1;
      animId = requestAnimationFrame(render);
    };

    animId = requestAnimationFrame(render);
    return () => {
      cancelAnimationFrame(animId);
      window.removeEventListener("resize", resize);
    };
  }, []);

  // Scroll-reveal observer for chapters
  useEffect(() => {
    const root = scrollRef.current;
    if (!root) return;
    const els = root.querySelectorAll<HTMLElement>("[data-reveal]");
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const key = entry.target.getAttribute("data-reveal");
          if (key && entry.isIntersecting) {
            setVisibleSections((prev) => (prev[key] ? prev : { ...prev, [key]: true }));
          }
        });
      },
      { root, threshold: 0.16 }
    );
    els.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);

  const renderHeroCompanion = () => {
    const streaming = previewState === "TEXT_STREAMING";
    switch (featuredCompanion) {
      case "thena":
        return <ThenaCharacter size={200} state={previewState} isStreaming={streaming} interactive={true} />;
      case "luna":
        return <LunaCharacter size={200} state={previewState} isStreaming={streaming} interactive={true} />;
      case "orbita":
        return <OrbitaCharacter size={200} state={previewState} isStreaming={streaming} interactive={true} />;
      case "satura":
      default:
        return <SaturaCharacter size={200} state={previewState} isStreaming={streaming} interactive={true} />;
    }
  };

  const revealStyle = (key: string): React.CSSProperties => ({
    opacity: visibleSections[key] ? 1 : 0,
    transform: visibleSections[key] ? "translateY(0px)" : "translateY(22px)",
    transition: "opacity 0.65s cubic-bezier(0.16, 1, 0.3, 1), transform 0.65s cubic-bezier(0.16, 1, 0.3, 1)",
  });

  return (
    <div
      ref={scrollRef}
      onScroll={(e) => {
        scrollProgressRef.current = e.currentTarget.scrollTop;
      }}
      className="page-container overview-page"
      style={{
        position: "relative",
        height: "100%",
        overflowY: "auto",
        overflowX: "hidden",
        padding: 0,
        background: "linear-gradient(180deg, #040712 0%, #070b18 55%, #050811 100%)",
        scrollBehavior: "smooth",
      }}
    >
      {/* Fixed Cosmic Backdrop behind scrollable story */}
      <div style={{ position: "sticky", top: 0, height: 0, zIndex: 0 }}>
        <div style={{ position: "relative", width: "100%", height: "100vh", pointerEvents: "none" }}>
          <canvas
            ref={starCanvasRef}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
          />
        </div>
      </div>

      {/* Chapter 1: Hero Stage */}
      <section
        style={{
          position: "relative",
          zIndex: 1,
          minHeight: "86vh",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          textAlign: "center",
          padding: "44px 28px 36px",
        }}
      >
        <div style={{ maxWidth: "680px", display: "flex", flexDirection: "column", alignItems: "center", gap: "18px" }}>
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "8px",
              padding: "5px 14px",
              borderRadius: "999px",
              background: "rgba(255,255,255,0.04)",
              border: "1px solid rgba(255,255,255,0.1)",
              backdropFilter: "blur(12px)",
              fontSize: "12px",
              color: "rgba(226, 232, 240, 0.88)",
            }}
          >
            <span
              style={{
                width: "7px",
                height: "7px",
                borderRadius: "50%",
                background: daemonConnected ? "#34d399" : activeProfile.accent,
                boxShadow: `0 0 8px ${daemonConnected ? "#34d399" : activeProfile.accent}`,
              }}
            />
            <span>
              {daemonConnected
                ? "Core running locally"
                : `Local-first mode (${gatewayPolicy.replace("_", " ")})`}
            </span>
          </div>

          {/* Centered Companion Stage */}
          <div
            style={{
              margin: "4px 0",
              filter: `drop-shadow(0 0 42px ${activeProfile.nebulaInner})`,
              transition: "filter 0.35s ease",
            }}
          >
            {renderHeroCompanion()}
          </div>

          {/* Live State Preview Controls */}
          <div
            style={{
              display: "inline-flex",
              gap: "4px",
              padding: "4px",
              borderRadius: "999px",
              background: "rgba(255,255,255,0.035)",
              border: "1px solid rgba(255,255,255,0.09)",
              backdropFilter: "blur(10px)",
            }}
          >
            {PREVIEW_STATES.map((item) => {
              const active = previewState === item.state;
              return (
                <button
                  key={item.state}
                  onClick={() => setPreviewState(item.state)}
                  style={{
                    padding: "4px 12px",
                    borderRadius: "999px",
                    border: "none",
                    cursor: "pointer",
                    fontSize: "11.5px",
                    fontWeight: active ? 600 : 400,
                    background: active ? "rgba(255,255,255,0.12)" : "transparent",
                    color: active ? "#ffffff" : "rgba(255,255,255,0.6)",
                  }}
                >
                  {item.label}
                </button>
              );
            })}
          </div>

          <h1
            style={{
              fontSize: "clamp(30px, 4.2vw, 48px)",
              fontWeight: 700,
              letterSpacing: "-0.025em",
              margin: "4px 0 0",
              lineHeight: 1.12,
              color: "#f8fafc",
            }}
          >
            A private AI companion that lives on your desktop.
          </h1>

          <p style={{ fontSize: "16px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.85)", maxWidth: "540px", margin: 0 }}>
            Summon {activeProfile.name} from anywhere with one shortcut. Your memories, notes, and conversations stay on your own machine and grow with how you work.
          </p>

          <div style={{ display: "flex", gap: "12px", marginTop: "6px", flexWrap: "wrap", justifyContent: "center" }}>
            <button
              onClick={onNavigateToChat}
              style={{
                padding: "11px 24px",
                borderRadius: "10px",
                border: "none",
                background: activeProfile.accent,
                color: "#041019",
                fontSize: "13.5px",
                fontWeight: 600,
                cursor: "pointer",
                boxShadow: `0 0 24px ${activeProfile.nebulaInner}`,
              }}
            >
              Open Chat
            </button>
            {onNavigateToGuide && (
              <button
                onClick={onNavigateToGuide}
                style={{
                  padding: "11px 20px",
                  borderRadius: "10px",
                  border: "1px solid rgba(255,255,255,0.14)",
                  background: "rgba(255,255,255,0.04)",
                  backdropFilter: "blur(10px)",
                  color: "#e2e8f0",
                  fontSize: "13.5px",
                  fontWeight: 500,
                  cursor: "pointer",
                }}
              >
                Read User Guide
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Chapter 2: Four Distinct Companions */}
      <section
        data-reveal="companions"
        style={{
          position: "relative",
          zIndex: 1,
          padding: "56px 32px",
          maxWidth: "1020px",
          margin: "0 auto",
          ...revealStyle("companions"),
        }}
      >
        <div style={{ marginBottom: "28px", maxWidth: "580px" }}>
          <h2 style={{ fontSize: "26px", fontWeight: 600, margin: "0 0 8px", color: "#f8fafc" }}>
            Four personalities, each with their own voice
          </h2>
          <p style={{ fontSize: "14.5px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.78)", margin: 0 }}>
            Pick the companion that fits your mood. Each learns your communication style over time and carries a distinct Kokoro voice.
          </p>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "14px" }}>
          {COMPANION_PROFILES.map((c) => {
            const active = featuredCompanion === c.id;
            return (
              <div
                key={c.id}
                onClick={() => setFeaturedCompanion(c.id)}
                style={{
                  cursor: "pointer",
                  padding: "20px",
                  borderRadius: "16px",
                  background: active ? "rgba(255,255,255,0.06)" : "rgba(255,255,255,0.025)",
                  border: active ? `1px solid ${c.accent}` : "1px solid rgba(255,255,255,0.08)",
                  backdropFilter: "blur(14px)",
                  display: "flex",
                  flexDirection: "column",
                  gap: "12px",
                  transition: "border-color 0.2s ease, background 0.2s ease",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
                  {c.id === "satura" && <SaturaCharacter size={50} state="IDLE" />}
                  {c.id === "thena" && <ThenaCharacter size={50} state="IDLE" />}
                  {c.id === "luna" && <LunaCharacter size={50} state="IDLE" />}
                  {c.id === "orbita" && <OrbitaCharacter size={50} state="IDLE" />}
                  <div>
                    <div style={{ fontSize: "15.5px", fontWeight: 600, color: "#f8fafc" }}>{c.name}</div>
                    <div style={{ fontSize: "12px", color: c.accent }}>{c.archetype}</div>
                  </div>
                </div>
                <p style={{ fontSize: "13px", lineHeight: 1.55, color: "rgba(203, 213, 225, 0.8)", margin: 0 }}>
                  {c.desc}
                </p>
                <div style={{ fontSize: "11.5px", color: "rgba(148, 163, 184, 0.75)" }}>
                  Voice: {c.voice}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Chapter 3: Asymmetric Bento — What CAELUS Does */}
      <section
        data-reveal="bento"
        style={{
          position: "relative",
          zIndex: 1,
          padding: "36px 32px 56px",
          maxWidth: "1020px",
          margin: "0 auto",
          ...revealStyle("bento"),
        }}
      >
        <div style={{ marginBottom: "24px", maxWidth: "560px" }}>
          <h2 style={{ fontSize: "26px", fontWeight: 600, margin: "0 0 8px", color: "#f8fafc" }}>
            Built for privacy, speed, and everyday flow
          </h2>
          <p style={{ fontSize: "14.5px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.78)", margin: 0 }}>
            Everything essential in one place, without cloud lock-in.
          </p>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
            gap: "14px",
          }}
        >
          {/* Primary Wide Glass Slab */}
          <div
            style={{
              gridColumn: "span 2",
              padding: "26px",
              borderRadius: "18px",
              background: "linear-gradient(135deg, rgba(34, 211, 238, 0.08) 0%, rgba(255,255,255,0.025) 100%)",
              border: "1px solid rgba(255,255,255,0.1)",
              backdropFilter: "blur(16px)",
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              gap: "12px",
            }}
          >
            <div style={{ fontSize: "18px", fontWeight: 600, color: "#f8fafc" }}>
              Private AI + Obsidian Second Brain
            </div>
            <p style={{ fontSize: "14px", lineHeight: 1.65, color: "rgba(203, 213, 225, 0.85)", margin: 0, maxWidth: "64ch" }}>
              CAELUS runs local models through Ollama on your own hardware and connects directly to your Obsidian vault. It indexes your notes into a local knowledge graph so answers stay grounded in what you actually know — never uploaded to third-party servers.
            </p>
          </div>

          <div
            style={{
              padding: "22px",
              borderRadius: "18px",
              background: "rgba(255,255,255,0.025)",
              border: "1px solid rgba(255,255,255,0.08)",
              backdropFilter: "blur(14px)",
            }}
          >
            <div style={{ fontSize: "15.5px", fontWeight: 600, marginBottom: "8px", color: "#e2e8f0" }}>
              Instant desktop summon
            </div>
            <p style={{ fontSize: "13.5px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.8)", margin: 0 }}>
              Press Ctrl+Space (or your custom shortcut in Settings) from any app to bring up your floating companion, ask a quick question, and get right back to work.
            </p>
          </div>

          <div
            style={{
              padding: "22px",
              borderRadius: "18px",
              background: "rgba(255,255,255,0.025)",
              border: "1px solid rgba(255,255,255,0.08)",
              backdropFilter: "blur(14px)",
            }}
          >
            <div style={{ fontSize: "15.5px", fontWeight: 600, marginBottom: "8px", color: "#e2e8f0" }}>
              Grows with your style
            </div>
            <p style={{ fontSize: "13.5px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.8)", margin: 0 }}>
              Your interactions shape each companion's memory — whether you prefer crisp answers, step-by-step explanations, or creative brainstorming.
            </p>
          </div>

          <div
            style={{
              padding: "22px",
              borderRadius: "18px",
              background: "rgba(255,255,255,0.025)",
              border: "1px solid rgba(255,255,255,0.08)",
              backdropFilter: "blur(14px)",
            }}
          >
            <div style={{ fontSize: "15.5px", fontWeight: 600, marginBottom: "8px", color: "#e2e8f0" }}>
              Safe before acting
            </div>
            <p style={{ fontSize: "13.5px", lineHeight: 1.6, color: "rgba(203, 213, 225, 0.8)", margin: 0 }}>
              Sandboxed execution and strict folder boundaries keep your files and system protected whenever tools run.
            </p>
          </div>
        </div>
      </section>

      {/* Chapter 4: How It Works (True Sequence) */}
      <section
        data-reveal="steps"
        style={{
          position: "relative",
          zIndex: 1,
          padding: "24px 32px 72px",
          maxWidth: "1020px",
          margin: "0 auto",
          ...revealStyle("steps"),
        }}
      >
        <div
          style={{
            padding: "28px",
            borderRadius: "18px",
            background: "rgba(255,255,255,0.02)",
            border: "1px solid rgba(255,255,255,0.08)",
            backdropFilter: "blur(14px)",
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            gap: "24px",
          }}
        >
          {[
            {
              num: "01",
              title: "Summon anywhere",
              text: "Hit Ctrl+Space to open the floating orb or chat right here in the dashboard.",
            },
            {
              num: "02",
              title: "Pick your companion",
              text: "Press Alt+Shift+C or Ctrl+Tab to switch between Satura, Thena, Luna, and Orbita.",
            },
            {
              num: "03",
              title: "Learn & evolve together",
              text: "Your notes, chats, and preferences stay local and make every session smarter.",
            },
          ].map((step) => (
            <div key={step.num} style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <span className="font-mono" style={{ fontSize: "12px", color: activeProfile.accent }}>
                {step.num}
              </span>
              <div style={{ fontSize: "15px", fontWeight: 600, color: "#f8fafc" }}>{step.title}</div>
              <p style={{ fontSize: "13px", lineHeight: 1.55, color: "rgba(203, 213, 225, 0.78)", margin: 0 }}>
                {step.text}
              </p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
