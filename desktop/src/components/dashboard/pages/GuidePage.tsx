import React, { useState } from "react";

interface GuideSection {
  id: string;
  title: string;
  tag: string;
  items: { heading: string; body: string }[];
}

const GUIDE_SECTIONS: GuideSection[] = [
  {
    id: "shortcuts",
    title: "Hotkeys & Floating Companion",
    tag: "BASICS",
    items: [
      {
        heading: "Summon or hide the floating companion",
        body: "Press Ctrl + Space (or Ctrl + Shift + C if Windows IME uses Ctrl+Space) from anywhere on your desktop to summon the floating companion orb and open the quick prompt box.",
      },
      {
        heading: "Switch between the 4 companions",
        body: "Press Alt + Shift + C anywhere, or Ctrl + Tab while the floating companion window is focused, to cycle through Satura, Thena, Luna, and Orbita. You can also click any companion in Chat or Settings.",
      },
      {
        heading: "Customize your hotkeys",
        body: "Open Settings in the left sidebar to choose your preferred Global Summon Hotkey and Cycle Companion Hotkey. Changes apply immediately and are saved automatically.",
      },
      {
        heading: "Drag & auto-hide",
        body: "Drag the floating orb anywhere on screen — its position is remembered. In minimal mode, it gently hides after 10 seconds of inactivity when idle.",
      },
    ],
  },
  {
    id: "companions",
    title: "Companions, Voices & Personality Growth",
    tag: "PERSONA",
    items: [
      {
        heading: "Satura (Default)",
        body: "Calm, analytical, and concise. Speaks with the Kokoro 'af_heart' voice. Ideal for focused daily work and clear answers.",
      },
      {
        heading: "Thena",
        body: "Warm, encouraging, and expressive. Speaks with the Kokoro 'af_sky' voice. Great for brainstorming, learning, and upbeat collaboration.",
      },
      {
        heading: "Luna",
        body: "Reflective, patient, and thoughtful. Speaks with the Kokoro 'af_bella' voice. Best for deeper exploration and unhurried thinking.",
      },
      {
        heading: "Orbita",
        body: "Pragmatic, direct, and engineering-focused. Speaks with the Kokoro 'am_adam' voice. Cuts straight to the solution.",
      },
      {
        heading: "Personality growth from your chats",
        body: "As you interact, CAELUS remembers your communication preferences (like whether you prefer brief answers or deep step-by-step walkthroughs) and feeds them into each companion's memory so they adapt to you over time.",
      },
    ],
  },
  {
    id: "models",
    title: "Local AI & Ollama Setup",
    tag: "MODELS",
    items: [
      {
        heading: "Starting Ollama from the Dashboard",
        body: "Go to Local Models in the left sidebar. If Ollama is quiescent, click 'Start Ollama' to launch it locally in the background without opening a terminal.",
      },
      {
        heading: "Choosing your local model",
        body: "Once Ollama is running, use the model dropdown in Local Models to pick any model you have pulled (for example llama3.2:3b or qwen). Your choice is saved and applied right away.",
      },
      {
        heading: "Privacy policies (local_only vs auto_fallback)",
        body: "In 'local_only' mode (default), CAELUS never sends data to the cloud. Switch to 'auto_fallback' in Local Models only if you want cloud fallback when local inference is unavailable.",
      },
    ],
  },
  {
    id: "memory",
    title: "Memory & Obsidian Vault",
    tag: "MEMORY",
    items: [
      {
        heading: "Persistent local memory",
        body: "CAELUS stores facts, preferences, and past context locally in SQLite so your companion remembers what matters across sessions.",
      },
      {
        heading: "Obsidian integration",
        body: "When enabled in config, CAELUS reads your Obsidian Markdown notes, builds a local Knowledge Graph of linked concepts, and exports curated memories to your vault's _caelus folder.",
      },
      {
        heading: "Chat history in Dashboard",
        body: "Every time you open CAELUS, Chat starts with a fresh conversation while keeping your previous threads in the left sidebar so you can revisit them anytime.",
      },
    ],
  },
  {
    id: "roadmap",
    title: "In Progress (Upcoming Updates)",
    tag: "STATUS",
    items: [
      {
        heading: "Live desktop voice conversation",
        body: "Kokoro TTS and Whisper STT engines are ready in the core backend. Next up: wiring live microphone capture and speaker playback directly into the floating companion window.",
      },
      {
        heading: "Interactive tool approval popups",
        body: "Bidirectional approval prompts over the Named Pipe are next so you can click Allow or Deny whenever a companion requests to edit files or run commands.",
      },
    ],
  },
];

export const GuidePage: React.FC = () => {
  const [activeId, setActiveId] = useState<string>("shortcuts");
  const [query, setQuery] = useState("");

  const filteredSections = GUIDE_SECTIONS.filter((sec) => {
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return (
      sec.title.toLowerCase().includes(q) ||
      sec.items.some(
        (it) => it.heading.toLowerCase().includes(q) || it.body.toLowerCase().includes(q)
      )
    );
  });

  const activeSection =
    filteredSections.find((s) => s.id === activeId) || filteredSections[0];

  return (
    <div
      className="page-container"
      style={{ display: "flex", flexDirection: "column", height: "100%", padding: "24px 28px", gap: "18px", overflow: "hidden" }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "16px", flexWrap: "wrap" }}>
        <div>
          <h2 className="page-title" style={{ margin: 0 }}>CAELUS User Guide</h2>
          <p className="page-subtitle" style={{ margin: "4px 0 0" }}>
            Plain-language handbook — updated automatically as new features ship
          </p>
        </div>
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search guide..."
          style={{
            background: "rgba(255,255,255,0.04)",
            border: "1px solid rgba(255,255,255,0.12)",
            borderRadius: "10px",
            padding: "8px 14px",
            color: "inherit",
            fontSize: "13px",
            width: "240px",
            outline: "none",
          }}
        />
      </div>

      <div style={{ display: "flex", gap: "20px", flex: 1, minHeight: 0 }}>
        {/* Topic Tabs */}
        <div style={{ width: "230px", display: "flex", flexDirection: "column", gap: "6px" }}>
          {filteredSections.map((sec) => {
            const isSel = activeSection?.id === sec.id;
            return (
              <button
                key={sec.id}
                onClick={() => setActiveId(sec.id)}
                style={{
                  textAlign: "left",
                  padding: "11px 13px",
                  borderRadius: "10px",
                  cursor: "pointer",
                  background: isSel ? "rgba(34, 211, 238, 0.12)" : "rgba(255,255,255,0.02)",
                  border: isSel ? "1px solid rgba(34, 211, 238, 0.35)" : "1px solid rgba(255,255,255,0.06)",
                  color: "inherit",
                  display: "flex",
                  flexDirection: "column",
                  gap: "3px",
                }}
              >
                <span className="font-mono" style={{ fontSize: "10px", opacity: 0.6 }}>{sec.tag}</span>
                <span style={{ fontSize: "13px", fontWeight: isSel ? 600 : 400 }}>{sec.title}</span>
              </button>
            );
          })}
        </div>

        {/* Guide Content */}
        <div style={{ flex: 1, overflowY: "auto", paddingRight: "6px", display: "flex", flexDirection: "column", gap: "12px" }}>
          {activeSection ? (
            activeSection.items.map((item, idx) => (
              <div
                key={idx}
                style={{
                  background: "rgba(255,255,255,0.025)",
                  border: "1px solid rgba(255,255,255,0.08)",
                  borderRadius: "12px",
                  padding: "16px 20px",
                }}
              >
                <div style={{ fontSize: "14.5px", fontWeight: 600, marginBottom: "6px", color: "#e2f1ff" }}>
                  {item.heading}
                </div>
                <div style={{ fontSize: "13.5px", lineHeight: 1.6, opacity: 0.84 }}>
                  {item.body}
                </div>
              </div>
            ))
          ) : (
            <div style={{ opacity: 0.6, padding: "24px" }}>No guide topics match "{query}".</div>
          )}
        </div>
      </div>
    </div>
  );
};
