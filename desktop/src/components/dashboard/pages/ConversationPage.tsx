import React, { useState, useRef, useEffect } from "react";
import { IconCheck } from "../../ui/Icons";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  isInterrupted?: boolean;
}

export interface ChatThread {
  id: string;
  title: string;
  companion: CharacterFamily;
  createdAt: string;
  updatedAt: number;
  messages: ChatMessage[];
}

interface ConversationPageProps {
  messages: ChatMessage[];
  onSendMessage: (text: string) => Promise<void>;
  isGenerating: boolean;
  onInterruptStream: () => void;
  userSid?: string;
  threads: ChatThread[];
  activeThreadId: string;
  onSelectThread: (threadId: string) => void;
  onNewThread: () => void;
  onDeleteThread: (threadId: string) => void;
  selectedFamily: CharacterFamily;
  onSelectFamily: (family: CharacterFamily) => void;
}

const COMPANION_OPTIONS: { id: CharacterFamily; label: string; tagline: string }[] = [
  { id: "satura", label: "Satura", tagline: "Calm & strategic" },
  { id: "thena", label: "Thena", tagline: "Warm & curious" },
  { id: "luna", label: "Luna", tagline: "Reflective & deep" },
  { id: "orbita", label: "Orbita", tagline: "Direct & pragmatic" },
];

const STARTER_PROMPTS = [
  "What can you help me with today?",
  "Help me brainstorm and organize an idea",
  "Summarize my recent notes and priorities",
];

export const ConversationPage: React.FC<ConversationPageProps> = ({
  messages,
  onSendMessage,
  isGenerating,
  onInterruptStream,
  threads,
  activeThreadId,
  onSelectThread,
  onNewThread,
  onDeleteThread,
  selectedFamily,
  onSelectFamily,
}) => {
  const [inputText, setInputText] = useState("");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isGenerating]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, Math.max(44, el.scrollHeight))}px`;
  }, [inputText]);

  const handleSubmit = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!inputText.trim() || isGenerating) return;
    const text = inputText.trim();
    setInputText("");
    onSendMessage(text);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    } else if (e.key === "Escape" && isGenerating) {
      e.preventDefault();
      onInterruptStream();
    }
  };

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const activeMeta = COMPANION_OPTIONS.find((c) => c.id === selectedFamily) || COMPANION_OPTIONS[0];
  const hasUserMessages = messages.some((m) => m.role === "user");

  const renderAvatar = (size: number, streaming = false) => {
    const state = streaming ? "TEXT_STREAMING" : "IDLE";
    switch (selectedFamily) {
      case "thena":
        return <ThenaCharacter size={size} state={state} isStreaming={streaming} />;
      case "luna":
        return <LunaCharacter size={size} state={state} isStreaming={streaming} />;
      case "orbita":
        return <OrbitaCharacter size={size} state={state} isStreaming={streaming} />;
      case "satura":
      default:
        return <SaturaCharacter size={size} state={state} isStreaming={streaming} />;
    }
  };

  return (
    <div
      className="page-container conversation-page"
      style={{ display: "flex", flexDirection: "row", height: "100%", overflow: "hidden", padding: 0 }}
    >
      {/* Left Chat History Sidebar */}
      <aside
        style={{
          width: "248px",
          minWidth: "220px",
          borderRight: "1px solid rgba(255,255,255,0.08)",
          background: "rgba(9, 13, 21, 0.65)",
          display: "flex",
          flexDirection: "column",
          padding: "14px 12px",
          gap: "12px",
        }}
      >
        <button
          onClick={onNewThread}
          style={{
            width: "100%",
            padding: "10px 12px",
            borderRadius: "10px",
            border: "1px solid rgba(34, 211, 238, 0.35)",
            background: "rgba(34, 211, 238, 0.12)",
            color: "#e0f2fe",
            fontSize: "13px",
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          + New Chat
        </button>

        <div className="font-mono" style={{ fontSize: "10px", opacity: 0.5, letterSpacing: "0.08em", padding: "0 4px" }}>
          HISTORY ({threads.length})
        </div>

        <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: "4px" }}>
          {threads.map((t) => {
            const isActive = t.id === activeThreadId;
            return (
              <div
                key={t.id}
                onClick={() => onSelectThread(t.id)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "6px",
                  padding: "9px 10px",
                  borderRadius: "9px",
                  cursor: "pointer",
                  background: isActive ? "rgba(255, 255, 255, 0.08)" : "transparent",
                  border: isActive ? "1px solid rgba(255, 255, 255, 0.14)" : "1px solid transparent",
                }}
              >
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div
                    style={{
                      fontSize: "13px",
                      fontWeight: isActive ? 600 : 400,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {t.title}
                  </div>
                  <div style={{ fontSize: "11px", opacity: 0.5, marginTop: "2px" }}>
                    {t.companion.charAt(0).toUpperCase() + t.companion.slice(1)} · {t.createdAt}
                  </div>
                </div>
                {threads.length > 1 && (
                  <button
                    title="Delete chat"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteThread(t.id);
                    }}
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "inherit",
                      opacity: 0.45,
                      cursor: "pointer",
                      fontSize: "14px",
                      padding: "2px 5px",
                    }}
                  >
                    ×
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </aside>

      {/* Main Chat Area */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", height: "100%", minWidth: 0 }}>
        {/* Companion Top Bar */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: "10px 22px",
            borderBottom: "1px solid rgba(255,255,255,0.07)",
            background: "rgba(10, 14, 22, 0.35)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            {renderAvatar(34, isGenerating)}
            <div>
              <div style={{ fontSize: "14px", fontWeight: 600 }}>{activeMeta.label}</div>
              <div style={{ fontSize: "11.5px", opacity: 0.6 }}>{activeMeta.tagline}</div>
            </div>
          </div>

          <div style={{ display: "flex", gap: "6px", background: "rgba(255,255,255,0.03)", padding: "4px", borderRadius: "10px", border: "1px solid rgba(255,255,255,0.07)" }}>
            {COMPANION_OPTIONS.map((c) => {
              const sel = selectedFamily === c.id;
              return (
                <button
                  key={c.id}
                  onClick={() => onSelectFamily(c.id)}
                  style={{
                    padding: "5px 12px",
                    borderRadius: "7px",
                    border: "none",
                    cursor: "pointer",
                    fontSize: "12px",
                    fontWeight: sel ? 600 : 400,
                    background: sel ? "rgba(34, 211, 238, 0.16)" : "transparent",
                    color: sel ? "#e0f2fe" : "rgba(255,255,255,0.65)",
                  }}
                >
                  {c.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Messages Stream */}
        <div style={{ flex: 1, overflowY: "auto", padding: "24px 28px" }}>
          <div style={{ maxWidth: "740px", margin: "0 auto", display: "flex", flexDirection: "column", gap: "16px" }}>
            {!hasUserMessages && (
              <div style={{ textAlign: "center", padding: "28px 16px 12px", display: "flex", flexDirection: "column", alignItems: "center", gap: "12px" }}>
                {renderAvatar(76, false)}
                <div style={{ fontSize: "20px", fontWeight: 600 }}>
                  Chat with {activeMeta.label}
                </div>
                <p style={{ fontSize: "13.5px", opacity: 0.7, maxWidth: "420px", margin: 0 }}>
                  {activeMeta.tagline}. Everything stays private on your machine.
                </p>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", justifyContent: "center", marginTop: "8px" }}>
                  {STARTER_PROMPTS.map((sp, i) => (
                    <button
                      key={i}
                      onClick={() => onSendMessage(sp)}
                      style={{
                        padding: "8px 14px",
                        borderRadius: "999px",
                        border: "1px solid rgba(255,255,255,0.12)",
                        background: "rgba(255,255,255,0.03)",
                        color: "inherit",
                        fontSize: "12.5px",
                        cursor: "pointer",
                      }}
                    >
                      {sp}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => {
              const isUser = msg.role === "user";
              return (
                <div
                  key={msg.id}
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: isUser ? "flex-end" : "flex-start",
                    gap: "4px",
                  }}
                >
                  <div
                    style={{
                      maxWidth: isUser ? "78%" : "88%",
                      padding: "12px 16px",
                      borderRadius: isUser ? "16px 16px 4px 16px" : "16px 16px 16px 4px",
                      background: isUser ? "rgba(34, 211, 238, 0.14)" : "rgba(255, 255, 255, 0.04)",
                      border: isUser ? "1px solid rgba(34, 211, 238, 0.28)" : "1px solid rgba(255, 255, 255, 0.08)",
                      fontSize: "14px",
                      lineHeight: 1.6,
                      whiteSpace: "pre-wrap",
                    }}
                  >
                    {!isUser && (
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px", fontSize: "11.5px", opacity: 0.65 }}>
                        <span style={{ fontWeight: 600 }}>{activeMeta.label}</span>
                        <button
                          onClick={() => handleCopy(msg.id, msg.content)}
                          style={{
                            background: "transparent",
                            border: "none",
                            color: "inherit",
                            cursor: "pointer",
                            fontSize: "11px",
                            padding: 0,
                          }}
                        >
                          {copiedId === msg.id ? <IconCheck size={12} /> : "Copy"}
                        </button>
                      </div>
                    )}
                    <div>{msg.content}</div>
                    {msg.isInterrupted && (
                      <div style={{ fontSize: "11px", opacity: 0.55, marginTop: "6px" }}>Stopped</div>
                    )}
                  </div>
                </div>
              );
            })}

            {isGenerating && (
              <div
                style={{
                  alignSelf: "flex-start",
                  padding: "12px 16px",
                  borderRadius: "16px 16px 16px 4px",
                  background: "rgba(255, 255, 255, 0.04)",
                  border: "1px solid rgba(255, 255, 255, 0.08)",
                  fontSize: "13px",
                  opacity: 0.75,
                }}
              >
                {activeMeta.label} is thinking...
              </div>
            )}

            <div ref={endRef} />
          </div>
        </div>

        {/* Modern Floating Composer */}
        <div style={{ padding: "12px 24px 18px" }}>
          <div
            style={{
              maxWidth: "740px",
              margin: "0 auto",
              background: "rgba(255, 255, 255, 0.04)",
              border: "1px solid rgba(255, 255, 255, 0.12)",
              borderRadius: "14px",
              padding: "10px 12px",
              display: "flex",
              alignItems: "flex-end",
              gap: "10px",
            }}
          >
            <textarea
              ref={textareaRef}
              placeholder={`Message ${activeMeta.label}...`}
              rows={1}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              onKeyDown={handleKeyDown}
              style={{
                flex: 1,
                background: "transparent",
                border: "none",
                outline: "none",
                color: "inherit",
                fontSize: "14px",
                lineHeight: 1.5,
                resize: "none",
                fontFamily: "inherit",
                padding: "6px 4px",
              }}
            />
            {isGenerating ? (
              <button
                onClick={onInterruptStream}
                style={{
                  padding: "8px 14px",
                  borderRadius: "9px",
                  border: "1px solid rgba(244, 63, 94, 0.45)",
                  background: "rgba(244, 63, 94, 0.16)",
                  color: "#ffe4e6",
                  fontSize: "12.5px",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Stop
              </button>
            ) : (
              <button
                disabled={!inputText.trim()}
                onClick={() => handleSubmit()}
                style={{
                  padding: "8px 16px",
                  borderRadius: "9px",
                  border: "none",
                  background: inputText.trim() ? "#22d3ee" : "rgba(255,255,255,0.08)",
                  color: inputText.trim() ? "#06121e" : "rgba(255,255,255,0.35)",
                  fontSize: "12.5px",
                  fontWeight: 600,
                  cursor: inputText.trim() ? "pointer" : "default",
                }}
              >
                Send
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
