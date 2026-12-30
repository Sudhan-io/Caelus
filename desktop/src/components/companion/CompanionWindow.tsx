/**
 * CAELUS Floating Companion & Tactical Cockpit Window
 *
 * Implements the native companion interface inspired by SATURA holographic AI,
 * tactical cybernetic terminals, and the Roamies particle sphere architecture.
 *
 * Capabilities:
 * - 3D Golden-spiral SATURA particle sphere with acoustic wave ripples
 * - Minimal mode with floating interactive prompt bar
 * - Expanded 380x520 px tactical observatory cockpit
 * - Synchronized Named Pipe IPC turn streaming
 * - Zero emoji dependency — pure monospace / cybernetic glyph hierarchy
 */

import React, { useState, useEffect, useRef } from "react";
import "../../companion.css";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
  CharacterFamily,
} from "../characters/CelestialCharacters";
import { SaturaParticleCanvas } from "../characters/satura/SaturaParticleCanvas";
import { MarkdownText } from "../common/MarkdownText";
import { parseCompanionPrompt } from "../../utils/markdownTable";
import { getCharacterAccent } from "../ui/Icons";
import { CompanionVisualState } from "./CompanionOrb";

export interface CompanionMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  isInterrupted?: boolean;
}

export interface PendingApproval {
  id: string;
  toolName: string;
  reason: string;
  requiresDoubleConfirm: boolean;
}

export const APPROVAL_ARM_DELAY_MS = 500;

export function extractResolvedApprovalId(
  payload: { id?: string; request_id?: string } | null | undefined,
): string {
  return String(payload?.id || payload?.request_id || "").trim();
}

export function enqueuePendingApproval(
  queue: PendingApproval[],
  nextItem: PendingApproval,
): { queue: PendingApproval[]; replaced: boolean; becameHead: boolean } {
  const idx = queue.findIndex((item) => item.id === nextItem.id);
  if (idx >= 0) {
    return {
      queue: queue.map((item, i) => (i === idx ? nextItem : item)),
      replaced: true,
      becameHead: false,
    };
  }
  return {
    queue: [...queue, nextItem],
    replaced: false,
    becameHead: queue.length === 0,
  };
}

export function removePendingApproval(
  queue: PendingApproval[],
  targetId: string,
): { queue: PendingApproval[]; removed: boolean; removedHead: boolean } {
  if (!targetId) {
    return { queue, removed: false, removedHead: false };
  }
  const idx = queue.findIndex((item) => item.id === targetId);
  if (idx < 0) {
    return { queue, removed: false, removedHead: false };
  }
  return {
    queue: queue.filter((item) => item.id !== targetId),
    removed: true,
    removedHead: idx === 0,
  };
}

export const CompanionWindow: React.FC = () => {
  const [mode, setMode] = useState<"expanded" | "minimal">("minimal");
  const [characterFamily, setCharacterFamily] = useState<CharacterFamily>(() => {
    try {
      const saved = localStorage.getItem("caelus_character_family");
      if (saved && ["satura", "luna", "orbita", "thena"].includes(saved)) {
        return saved as CharacterFamily;
      }
    } catch {}
    return "satura";
  });
  const [companionState, setCompanionState] = useState<CompanionVisualState>("IDLE");
  const [approvalQueue, setApprovalQueue] = useState<PendingApproval[]>([]);
  const pendingApproval = approvalQueue[0] ?? null;
  const [approvalBusy, setApprovalBusy] = useState(false);
  const [armedApprovalId, setArmedApprovalId] = useState<string | null>(null);
  const approvalArmed = pendingApproval !== null && armedApprovalId === pendingApproval.id;
  const [liveStatusText, setLiveStatusText] = useState<string>("");
  const [speechBubbleText, setSpeechBubbleText] = useState(
    "CAELUS Core operational. Tactical quantum runtime online."
  );
  const [promptPillOpen, setPromptPillOpen] = useState(false);
  const [pillView, setPillView] = useState<"input" | "response">("input");
  const [lastResponse, setLastResponse] = useState<string>("");
  const [messages, setMessages] = useState<CompanionMessage[]>([
    {
      id: "cm_init",
      role: "assistant",
      content: "CAELUS tactical cockpit active. Ready for instructions.",
      timestamp: "READY",
    },
  ]);
  const [inputValue, setInputValue] = useState("");
  const [isGenerating, setIsGenerating] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [entryKey, setEntryKey] = useState(1);
  const [orbFlash, setOrbFlash] = useState(false);
  const [companionOpacity, setCompanionOpacity] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("caelus_companion_opacity"));
      return Number.isFinite(v) && v >= 30 && v <= 100 ? v : 90;
    } catch {
      return 90;
    }
  });
  const [animationIntensity, setAnimationIntensity] = useState<string>(() => {
    try {
      return localStorage.getItem("caelus_animation_intensity") || "cinematic";
    } catch {
      return "cinematic";
    }
  });
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const minimalInputRef = useRef<HTMLInputElement | null>(null);
  const lastActivityRef = useRef<number>(Date.now());
  const activeRequestIdRef = useRef<number>(0);
  const isGeneratingRef = useRef<boolean>(false);
  isGeneratingRef.current = isGenerating;
  const approvalQueueRef = useRef<PendingApproval[]>([]);
  const armedApprovalIdRef = useRef<string | null>(null);
  const characterFamilyRef = useRef<CharacterFamily>(characterFamily);
  characterFamilyRef.current = characterFamily;
  const companionStateRef = useRef<CompanionVisualState>(companionState);
  companionStateRef.current = companionState;

  // Anti-clickjacking 500ms arm delay for inline orb approval buttons (re-arms on each head ID)
  useEffect(() => {
    armedApprovalIdRef.current = null;
    setArmedApprovalId(null);
    const activeId = pendingApproval?.id;
    if (!activeId) return;
    const timer = window.setTimeout(() => {
      armedApprovalIdRef.current = activeId;
      setArmedApprovalId(activeId);
    }, APPROVAL_ARM_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [pendingApproval?.id]);

  const markActivity = () => {
    lastActivityRef.current = Date.now();
  };

  // Auto-scroll chat history
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streamingText]);

  // Trigger orb summon flash when entryKey increments (companion re-summoned via hotkey)
  useEffect(() => {
    if (entryKey <= 1) return; // skip initial mount
    setOrbFlash(true);
    const timer = setTimeout(() => setOrbFlash(false), 400);
    return () => clearTimeout(timer);
  }, [entryKey]);

  // Listen to Tauri events (stream deltas, tray mode changes, hotkey triggers)
  useEffect(() => {
    let cancelled = false;
    const unlisteners: (() => void)[] = [];

    const reg = async <T,>(event: string, handler: (e: { payload: T }) => void) => {
      const { listen } = await import("@tauri-apps/api/event");
      const unlisten = await listen<T>(event, handler);
      if (cancelled) {
        unlisten();
      } else {
        unlisteners.push(unlisten);
      }
    };

    async function setupListeners() {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        try {
          await reg<{ delta: string; sessionId?: string }>("caelus://stream-delta", (event) => {
            const sid = event.payload?.sessionId;
            if (sid && sid !== "companion-pill" && sid !== "voice-ptt") return;
            if (sid !== "voice-ptt" && !isGeneratingRef.current) return;
            const delta = event.payload?.delta || "";
            if (delta) setLiveStatusText("");
            setCompanionState("TEXT_STREAMING");
            setStreamingText((prev) => prev + delta);
          });
          await reg<{
            event?: string;
            kind?: string;
            sessionId?: string;
            tool_name?: string;
            message?: string;
          }>("caelus://turn-event", (event) => {
            if (event.payload?.sessionId && event.payload.sessionId !== "companion-pill") return;
            const kind = event.payload?.event || event.payload?.kind;
            if (kind === "reset") {
              setStreamingText("");
            } else if (kind === "tool_executed") {
              setLiveStatusText("Synthesizing...");
            } else if (kind === "model_loading") {
              setLiveStatusText(event.payload?.message || "Waking up local model...");
            } else if (kind === "tool_requested" || event.payload?.tool_name) {
              setCompanionState("WORKING");
              setLiveStatusText(`Running ${event.payload?.tool_name || "tool"}...`);
            }
          });
          await reg("caelus://companion-summoned", () => {
            markActivity();
            setEntryKey((k) => k + 1);
          });
          await reg("caelus://toggle-prompt-pill", () => {
            markActivity();
            setEntryKey((k) => k + 1);
            setPromptPillOpen((prev) => {
              const next = !prev;
              if (next) {
                setPillView("input");
                setTimeout(() => minimalInputRef.current?.focus(), 50);
              }
              return next;
            });
          });
          await reg<"expanded" | "minimal">("caelus://set-companion-mode", (event) => {
            setMode(event.payload);
          });
          await reg<string>("caelus://set-character-family", (event) => {
            if (event.payload && ["satura", "luna", "orbita", "thena"].includes(event.payload)) {
              const next = event.payload as CharacterFamily;
              characterFamilyRef.current = next;
              setCharacterFamily(next);
              try { localStorage.setItem("caelus_character_family", next); } catch {}
            }
          });
          // Hydrate orb companion from daemon single source of truth on startup
          import("@tauri-apps/api/core").then(({ invoke }) => {
            invoke<{ active_companion?: string }>("get_daemon_health")
              .then((h) => {
                const active = h?.active_companion;
                if (active && ["satura", "luna", "orbita", "thena"].includes(active)) {
                  const fam = active as CharacterFamily;
                  characterFamilyRef.current = fam;
                  setCharacterFamily(fam);
                  try { localStorage.setItem("caelus_character_family", fam); } catch {}
                }
              })
              .catch(() => {});
          });
          await reg("caelus://cycle-companion", () => {
            markActivity();
            cycleFamily();
          });
          await reg("caelus://ptt-triggered", () => {
            markActivity();
            companionStateRef.current = "LISTENING";
            setCompanionState("LISTENING");
          });
          await reg("caelus://ptt-released", () => {
            markActivity();
            if (companionStateRef.current === "LISTENING") {
              companionStateRef.current = "THINKING";
              setCompanionState("THINKING");
              setLiveStatusText("Transcribing voice...");
              setSpeechBubbleText((bubble) => (bubble === "Listening..." ? "Transcribing..." : bubble));
            }
          });
          await reg<{ state?: string; level?: number; transcript?: string; error?: string; stage?: string }>("caelus://voice-state", (event) => {
            const p = event.payload || {};
            const vs = p.state;
            if (vs === "listening") {
              companionStateRef.current = "LISTENING";
              setCompanionState("LISTENING");
            } else if (vs === "transcribing") {
              companionStateRef.current = "THINKING";
              setCompanionState("THINKING");
              setSpeechBubbleText("Transcribing speech...");
            } else if (vs === "thinking") {
              companionStateRef.current = "THINKING";
              setCompanionState("THINKING");
              if (p.transcript) setSpeechBubbleText(`Voice: "${p.transcript}"`);
            } else if (vs === "speaking") {
              companionStateRef.current = "AUDIO_SPEAKING";
              setCompanionState("AUDIO_SPEAKING");
            } else if (vs === "error") {
              companionStateRef.current = "ERROR";
              setCompanionState("ERROR");
              setLiveStatusText("");
              setSpeechBubbleText(`Voice error${p.stage ? ` (${p.stage})` : ""}: ${p.error || "failed"}`);
            } else if (vs === "idle") {
              if (
                companionStateRef.current === "LISTENING" ||
                companionStateRef.current === "AUDIO_SPEAKING" ||
                companionStateRef.current === "THINKING"
              ) {
                companionStateRef.current = "IDLE";
                setCompanionState("IDLE");
                setLiveStatusText("");
              }
            }
          });
          await reg<{ transcript?: string; text?: string; session_id?: string; auto_sent?: boolean } | string>(
            "caelus://voice-transcript",
            (event) => {
              const p = event.payload;
              const transcript =
                typeof p === "string" ? p.trim() : String(p?.transcript || p?.text || "").trim();
              const autoSent = typeof p === "object" && p !== null && Boolean(p.auto_sent);
              if (!transcript) return;
              markActivity();
              setSpeechBubbleText(`Voice: "${transcript}"`);
              if (!autoSent) {
                setCompanionState("IDLE");
                setInputValue((prev) => (prev.trim() ? `${prev.trim()} ${transcript}` : transcript));
                setPromptPillOpen(true);
                setPillView("input");
                setTimeout(() => minimalInputRef.current?.focus(), 50);
              }
            },
          );
          await reg<{ reply?: string; session_id?: string }>("caelus://voice-reply", (event) => {
            const reply = String(event.payload?.reply || "").trim();
            if (!reply) return;
            markActivity();
            setSpeechBubbleText(reply.slice(0, 140) + (reply.length > 140 ? "..." : ""));
          });
          await reg<{
            id?: string;
            approval_id?: string;
            tool_name?: string;
            explanation?: string;
            requires_double_confirmation?: boolean;
          }>("caelus://approval-request", (event) => {
            const p = event.payload || {};
            const id = String(p.approval_id || p.id || "").trim();
            if (!id) return;
            const toolName = String(p.tool_name || "workspace action");
            const reason = String(p.explanation || "Interactive authorization required.");
            const requiresDoubleConfirm = Boolean(p.requires_double_confirmation);
            const nextApproval: PendingApproval = { id, toolName, reason, requiresDoubleConfirm };
            markActivity();
            const enqueued = enqueuePendingApproval(approvalQueueRef.current, nextApproval);
            approvalQueueRef.current = enqueued.queue;
            setApprovalQueue((prev) => {
              const next = enqueuePendingApproval(prev, nextApproval).queue;
              approvalQueueRef.current = next;
              return next;
            });
            if (enqueued.becameHead) {
              setApprovalBusy(false);
            }
            if (enqueued.queue[0]?.id === id) {
              setSpeechBubbleText(`Approval required: ${toolName}`);
            }
            setPromptPillOpen(true);
            setPillView("response");
            setCompanionState("APPROVAL");
            if (requiresDoubleConfirm) {
              import("@tauri-apps/api/core")
                .then(({ invoke }) => invoke("focus_main_dashboard"))
                .catch(() => {});
            }
          });
          await reg<{ id?: string; request_id?: string }>("caelus://approval-resolved", (event) => {
            const resolvedId = extractResolvedApprovalId(event.payload);
            if (!resolvedId) return;
            const res = removePendingApproval(approvalQueueRef.current, resolvedId);
            if (!res.removed) return;
            approvalQueueRef.current = res.queue;
            setApprovalQueue((prev) => {
              const next = removePendingApproval(prev, resolvedId).queue;
              approvalQueueRef.current = next;
              return next;
            });
            if (res.removedHead) {
              armedApprovalIdRef.current = null;
              setArmedApprovalId(null);
              setApprovalBusy(false);
              const nextHead = res.queue[0];
              if (nextHead) {
                setPromptPillOpen(true);
                setPillView("response");
                setCompanionState("APPROVAL");
                setSpeechBubbleText(`Approval required: ${nextHead.toolName}`);
              } else {
                setCompanionState((prev) =>
                  prev === "APPROVAL" ? (isGeneratingRef.current ? "THINKING" : "IDLE") : prev
                );
              }
            }
          });
          await reg<{ quarantine_mode?: boolean; quarantine_reason?: string }>("caelus://quarantine", (event) => {
            if (event.payload?.quarantine_mode) {
              setCompanionState("ERROR");
              setSpeechBubbleText(`QUARANTINE: ${event.payload?.quarantine_reason || "Integrity lock active"}`);
            } else {
              setCompanionState("IDLE");
            }
          });
          await reg("caelus://emergency-abort", () => {
            activeRequestIdRef.current += 1;
            isGeneratingRef.current = false;
            approvalQueueRef.current = [];
            armedApprovalIdRef.current = null;
            setIsGenerating(false);
            setApprovalQueue([]);
            setArmedApprovalId(null);
            setApprovalBusy(false);
            setLiveStatusText("");
            companionStateRef.current = "IDLE";
            setCompanionState("IDLE");
            setSpeechBubbleText("Emergency abort triggered (Ctrl+Alt+Esc).");
          });
          await reg<{ companionOpacity?: number; animationIntensity?: string; theme?: string }>(
            "caelus://preferences-updated",
            (event) => {
              const p = event.payload;
              if (typeof p?.companionOpacity === "number") setCompanionOpacity(p.companionOpacity);
              if (p?.animationIntensity) setAnimationIntensity(p.animationIntensity);
              if (p?.theme) document.documentElement.dataset.theme = p.theme;
            },
          );
        } catch (e) {
          console.warn("[Companion] Event listener registration notice:", e);
        }
      }
    }
    setupListeners();
    const handleStorage = (ev: StorageEvent) => {
      if (ev.key === "caelus_companion_opacity" && ev.newValue) {
        const n = Number(ev.newValue);
        if (Number.isFinite(n)) setCompanionOpacity(n);
      } else if (ev.key === "caelus_animation_intensity" && ev.newValue) {
        setAnimationIntensity(ev.newValue);
      } else if (ev.key === "caelus_theme" && ev.newValue) {
        document.documentElement.dataset.theme = ev.newValue;
      }
    };
    window.addEventListener("storage", handleStorage);
    const handleVisChange = () => {
      if (!document.hidden) {
        markActivity();
        setEntryKey((k) => k + 1);
      }
    };
    document.addEventListener("visibilitychange", handleVisChange);
    return () => {
      cancelled = true;
      window.removeEventListener("storage", handleStorage);
      document.removeEventListener("visibilitychange", handleVisChange);
      unlisteners.forEach((u) => u());
    };
  }, []);

  useEffect(() => {
    document.documentElement.dataset.animationIntensity = animationIntensity;
    try {
      const savedTheme = localStorage.getItem("caelus_theme");
      if (savedTheme === "light" || savedTheme === "dark") {
        document.documentElement.dataset.theme = savedTheme;
      }
    } catch {}
  }, [animationIntensity]);

  // Keyboard shortcut listener for prompt pill, chat focus, and listening mode
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      markActivity();
      if ((e.ctrlKey && e.key === "Tab") || (e.altKey && e.key === "ArrowRight")) {
        e.preventDefault();
        cycleFamily();
      } else if (e.ctrlKey && !e.altKey && !e.getModifierState("AltGraph") && (e.key === "l" || e.key === "L")) {
        e.preventDefault();
        setCompanionState((prev) => {
          const next = prev === "LISTENING" ? "IDLE" : "LISTENING";
          if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
            import("@tauri-apps/api/core")
              .then(({ invoke }) =>
                next === "LISTENING"
                  ? invoke("voice_ptt_start", { sessionId: "companion-pill" })
                  : invoke("voice_ptt_stop")
              )
              .catch((err) => {
                setCompanionState("IDLE");
                setSpeechBubbleText(`Voice PTT error: ${String(err)}`);
              });
          }
          return next;
        });
      } else if (
        !e.altKey &&
        !e.getModifierState("AltGraph") &&
        ((e.ctrlKey && e.key === "Enter") ||
          (!(typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) &&
            ((e.ctrlKey && e.code === "Space") ||
              (e.ctrlKey && e.shiftKey && (e.key === "c" || e.key === "C")))))
      ) {
        e.preventDefault();
        setEntryKey((k) => k + 1);
        setPromptPillOpen((prev) => {
          const next = e.key === "Enter" ? true : !prev;
          if (next) {
            setPillView("input");
            setTimeout(() => minimalInputRef.current?.focus(), 50);
          }
          return next;
        });
      } else if (e.key === "Escape") {
        if (isGenerating) {
          handleInterrupt();
          return;
        }
        if (pillView === "response") {
          setPillView("input");
        } else {
          setPromptPillOpen(false);
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [promptPillOpen, pillView, isGenerating]);

  // 10-second inactivity auto-hide timer (minimal mode, IDLE, pill closed)
  useEffect(() => {
    const onPointer = () => markActivity();
    const onFocus = () => {
      markActivity();
      setEntryKey((k) => k + 1);
    };
    window.addEventListener("mousemove", onPointer);
    window.addEventListener("mousedown", onPointer);
    window.addEventListener("focus", onFocus);

    const idleInterval = setInterval(() => {
      if (
        mode === "minimal" &&
        !promptPillOpen &&
        !isGenerating &&
        companionState === "IDLE" &&
        Date.now() - lastActivityRef.current >= 10000
      ) {
        if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
          getCurrentWindow().hide().catch(() => {});
        }
      }
    }, 1000);

    return () => {
      window.removeEventListener("mousemove", onPointer);
      window.removeEventListener("mousedown", onPointer);
      window.removeEventListener("focus", onFocus);
      clearInterval(idleInterval);
    };
  }, [mode, promptPillOpen, isGenerating, companionState]);

  // Restore saved companion position (clamped to monitor bounds) or center on startup
  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core").then(async ({ invoke }) => {
        try {
          const saved = await invoke<{ x: number; y: number } | null>("load_companion_position");
          if (saved && saved.x > -16000 && saved.y > -16000) {
            const { PhysicalPosition } = await import("@tauri-apps/api/dpi");
            await getCurrentWindow().setPosition(new PhysicalPosition(saved.x, saved.y));
            await invoke("clamp_companion");
            return;
          }
        } catch {}
        invoke("center_companion").catch(() => {});
      });
    }
  }, []);

  const isDraggingRef = useRef(false);
  const dragStartPos = useRef<{ x: number; y: number } | null>(null);
  const clickTimeoutRef = useRef<number | null>(null);

  const togglePromptPill = () => {
    setPromptPillOpen((prev) => {
      const next = !prev;
      if (next) {
        setPillView("input");
        setTimeout(() => minimalInputRef.current?.focus(), 50);
      }
      return next;
    });
  };

  const handleOrbMouseDown = (e: React.MouseEvent<HTMLElement>) => {
    if (e.button !== 0) return; // Only primary left mouse button
    e.stopPropagation();

    isDraggingRef.current = false;
    dragStartPos.current = { x: e.screenX, y: e.screenY };

    const cleanup = () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", handleMouseUp);
      window.removeEventListener("blur", cleanup);
      dragStartPos.current = null;
    };

    const handleMouseMove = (moveEvent: MouseEvent) => {
      if (!dragStartPos.current) return;
      const dx = Math.abs(moveEvent.screenX - dragStartPos.current.x);
      const dy = Math.abs(moveEvent.screenY - dragStartPos.current.y);

      // Movement past 4px threshold triggers native OS window dragging once
      if (dx > 4 || dy > 4) {
        isDraggingRef.current = true;
        cleanup();
        getCurrentWindow()
          .startDragging()
          .catch(() => {})
          .finally(() => {
            if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
              import("@tauri-apps/api/core")
                .then(({ invoke }) => invoke("clamp_companion"))
                .catch(() => {});
            }
            window.setTimeout(() => {
              isDraggingRef.current = false;
            }, 250);
          });
      }
    };

    const handleMouseUp = () => {
      cleanup();
    };

    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", handleMouseUp);
    window.addEventListener("blur", cleanup);
  };

  const handleOrbClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    markActivity();
    if (isDraggingRef.current) return; // Ignore drag release
    // Single click immediately opens/toggles chat prompt pill (no 280ms delay)
    togglePromptPill();
  };

  const handleOrbDoubleClick = async (e?: React.MouseEvent) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (clickTimeoutRef.current !== null) {
      clearTimeout(clickTimeoutRef.current);
      clickTimeoutRef.current = null;
    }
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("focus_main_dashboard");
      } catch {}
    }
  };

  const handleToggleMode = async (newMode: "expanded" | "minimal") => {
    setMode(newMode);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_companion_mode", { mode: newMode });
      } catch (err) {
        console.warn("Failed to set companion mode:", err);
      }
    }
  };

  const handleOpenDashboard = async (targetRoute?: string) => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        const { emit } = await import("@tauri-apps/api/event");
        if (targetRoute) {
          try {
            localStorage.setItem("caelus_pending_route", targetRoute);
          } catch {}
          await emit("caelus://navigate", { route: targetRoute });
        }
        await invoke("focus_main_dashboard");
      } catch (err) {
        console.warn("Failed to focus main dashboard:", err);
      }
    }
  };

  const handleCloseWindow = async () => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("toggle_companion");
      } catch (err) {
        console.warn("Failed to hide companion:", err);
      }
    }
  };

  const lastPromptRef = useRef<string>("");

  const handleSendMessage = async (textToSend?: string) => {
    const rawText = (textToSend || inputValue).trim();
    if (!rawText || isGenerating) return;
    const parsedPrompt = parseCompanionPrompt(rawText);
    const isBtw = parsedPrompt.ephemeral;
    const text = parsedPrompt.text;
    if (!text) return;
    lastPromptRef.current = text;

    const userMsg: CompanionMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: text,
      timestamp: "TRANS",
    };

    const reqId = activeRequestIdRef.current + 1;
    activeRequestIdRef.current = reqId;
    setMessages((prev) => [...prev, userMsg]);
    setInputValue("");
    isGeneratingRef.current = true;
    setIsGenerating(true);
    setStreamingText("");
    setLiveStatusText("");
    setPillView("response");
    setLastResponse("");
    setCompanionState("THINKING");
    setSpeechBubbleText(`Processing turn: "${text.slice(0, 35)}..."`);

    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        let savedRole: string | undefined;
        try {
          const r = localStorage.getItem("caelus_specialist_role");
          if (r && ["companion", "scholar", "architect", "advisor"].includes(r)) {
            savedRole = r;
          }
        } catch {}
        const reply = await invoke<string>("send_prompt", {
          prompt: text,
          companionId: characterFamily,
          roleId: savedRole,
          sessionId: "companion-pill",
          ephemeral: isBtw,
        });
        if (activeRequestIdRef.current !== reqId) return;
        setCompanionState("SUCCESS");
        setMessages((prev) => [
          ...prev,
          {
            id: `asst_${Date.now()}`,
            role: "assistant",
            content: reply,
            timestamp: "RECV",
          },
        ]);
        setLastResponse(reply);
        setSpeechBubbleText(reply);
        setTimeout(() => {
          if (activeRequestIdRef.current === reqId) setCompanionState("IDLE");
        }, 1800);
      } else {
        // Simulated local dev response
        setTimeout(() => {
          if (activeRequestIdRef.current !== reqId) return;
          setCompanionState("TEXT_STREAMING");
          const reply = `Acknowledged: "${text}". Turn processed by local intelligence runtime.`;
          setMessages((prev) => [
            ...prev,
            {
              id: `asst_${Date.now()}`,
              role: "assistant",
              content: reply,
              timestamp: "RECV",
            },
          ]);
          setLastResponse(reply);
          setSpeechBubbleText(reply);
          setCompanionState("SUCCESS");
          setTimeout(() => {
            if (activeRequestIdRef.current === reqId) setCompanionState("IDLE");
          }, 2000);
        }, 1000);
      }
    } catch (err) {
      if (activeRequestIdRef.current !== reqId) return;
      setCompanionState("ERROR");
      const errStr = String(err);
      if (errStr.includes("Failed to connect") || errStr.includes("cannot find the file")) {
        const offlineNotice = "CAELUS Core daemon is currently quiescent. Start with 'caelus daemon start' for live cognition.";
        setLastResponse(offlineNotice);
        setSpeechBubbleText(offlineNotice);
        setMessages((prev) => [
          ...prev,
          {
            id: `err_${Date.now()}`,
            role: "assistant",
            content: `[NOTICE] ${offlineNotice}`,
            timestamp: "QUIESCENT",
          },
        ]);
      } else {
        const msg = `Execution error: ${err}`;
        setLastResponse(msg);
        setSpeechBubbleText(msg);
      }
    } finally {
      if (activeRequestIdRef.current === reqId) {
        isGeneratingRef.current = false;
        setIsGenerating(false);
        setStreamingText("");
        setLiveStatusText("");
      }
    }
  };

  const handleOrbApproval = async (decision: "allow_once" | "deny") => {
    const target = approvalQueueRef.current[0] ?? pendingApproval;
    if (!target || approvalBusy) return;
    if (armedApprovalIdRef.current !== target.id) return;
    if (decision === "allow_once" && target.requiresDoubleConfirm) return;
    const reqId = target.id;
    setApprovalBusy(true);
    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("submit_security_approval", {
          id: reqId,
          decision,
          approved: decision === "allow_once",
          doubleConfirmed: false,
        });
      }
      const res = removePendingApproval(approvalQueueRef.current, reqId);
      approvalQueueRef.current = res.queue;
      setApprovalQueue((prev) => {
        const next = removePendingApproval(prev, reqId).queue;
        approvalQueueRef.current = next;
        return next;
      });
      if (res.removedHead) {
        armedApprovalIdRef.current = null;
        setArmedApprovalId(null);
      }
      setApprovalBusy(false);
      if (res.removed) {
        const nextHead = res.queue[0];
        if (nextHead) {
          setPromptPillOpen(true);
          setPillView("response");
          setCompanionState("APPROVAL");
          setSpeechBubbleText(`Approval required: ${nextHead.toolName}`);
        } else {
          setLiveStatusText(
            decision === "allow_once"
              ? `Approved ${target.toolName}...`
              : `Denied ${target.toolName}`
          );
          setCompanionState((prev) =>
            prev === "APPROVAL" ? (isGeneratingRef.current ? "THINKING" : "IDLE") : prev
          );
        }
      }
    } catch (err) {
      setSpeechBubbleText(`Approval failed: ${String(err)}`);
      setApprovalBusy(false);
    }
  };

  const handleInterrupt = () => {
    if (!isGenerating) return;
    const partial = streamingText.trim();
    activeRequestIdRef.current += 1;
    isGeneratingRef.current = false;
    setIsGenerating(false);
    setStreamingText("");
    setLiveStatusText("");
    setCompanionState("IDLE");
    setMessages((prev) => [
      ...prev,
      {
        id: `asst_int_${Date.now()}`,
        role: "assistant",
        content: partial || "Turn cancelled by operator.",
        timestamp: "HALTED",
        isInterrupted: true,
      },
    ]);
    setLastResponse(partial || "Stream halted.");
    setSpeechBubbleText("Stream halted.");
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core")
        .then(({ invoke }) => invoke("cancel_turn", { sessionId: "companion-pill" }))
        .catch((err) => {
          setSpeechBubbleText(`Cancel turn failed: ${String(err)}`);
        });
    }
  };

  const handlePinBtwToChat = async () => {
    const promptText = lastPromptRef.current;
    const replyText = lastResponse;
    if (!promptText || !replyText) return;
    const pinPayload = { prompt: promptText, reply: replyText, companion: characterFamily };
    try {
      const existing = JSON.parse(localStorage.getItem("caelus_pending_btw_pins") || "[]");
      existing.push(pinPayload);
      localStorage.setItem("caelus_pending_btw_pins", JSON.stringify(existing.slice(-10)));
    } catch {}
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { emit } = await import("@tauri-apps/api/event");
        await emit("caelus://pin-btw-to-chat", pinPayload);
        setSpeechBubbleText("Pinned /btw exchange to main chat.");
      } catch {}
    }
  };

  const getStatusLabel = () => {
    switch (companionState) {
      case "IDLE":
        return "IDLE";
      case "LISTENING":
        return "LISTENING";
      case "THINKING":
        return "THINKING";
      case "TEXT_STREAMING":
        return "STREAMING";
      case "AUDIO_SPEAKING":
        return "SPEAKING";
      case "WORKING":
        return "WORKING";
      case "WAITING":
        return "WAITING";
      case "APPROVAL":
        return "APPROVAL REQUIRED";
      case "SUCCESS":
        return "SUCCESS";
      case "ERROR":
        return "ERROR";
    }
  };

  const cycleFamily = async () => {
    const families: CharacterFamily[] = ["satura", "thena", "luna", "orbita"];
    const cur = characterFamilyRef.current;
    const idx = (families.indexOf(cur) + 1) % families.length;
    const nextFam = families[idx];
    characterFamilyRef.current = nextFam;
    setCharacterFamily(nextFam);
    try {
      localStorage.setItem("caelus_character_family", nextFam);
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("broadcast_character_family", { family: nextFam });
      }
    } catch {}
  };

  const renderActiveCharacter = (sizePx: number) => {
    const isStreaming = companionState === "TEXT_STREAMING" || companionState === "AUDIO_SPEAKING";
    switch (characterFamily) {
      case "satura":
        return (
          <SaturaParticleCanvas
            size={sizePx}
            state={companionState}
            isStreaming={isStreaming}
            interactive={true}
            entryKey={entryKey}
            onDoubleClick={handleOrbDoubleClick}
          />
        );
      case "luna":
        return (
          <LunaCharacter
            size={sizePx}
            state={companionState}
            isStreaming={isStreaming}
            interactive={true}
            entryKey={entryKey}
            onDoubleClick={handleOrbDoubleClick}
          />
        );
      case "orbita":
        return (
          <OrbitaCharacter
            size={sizePx}
            state={companionState}
            isStreaming={isStreaming}
            interactive={true}
            entryKey={entryKey}
            onDoubleClick={handleOrbDoubleClick}
          />
        );
      case "thena":
        return (
          <ThenaCharacter
            size={sizePx}
            state={companionState}
            isStreaming={isStreaming}
            interactive={true}
            entryKey={entryKey}
            onDoubleClick={handleOrbDoubleClick}
          />
        );
      default:
        return (
          <SaturaParticleCanvas
            size={sizePx}
            state={companionState}
            isStreaming={isStreaming}
            interactive={true}
            entryKey={entryKey}
            onDoubleClick={handleOrbDoubleClick}
          />
        );
    }
  };

  // Minimal Mode: Standalone Frameless 3D Saturnian Orb with Unified Prompt & Response Box
  if (mode === "minimal") {
    return (
      <div
        className="companion-window-root minimal-mode"
        data-accent={getCharacterAccent(characterFamily)}
        style={{ opacity: companionOpacity / 100 }}
      >
        <div className="minimal-floating-container">
          {/* Standalone Frameless Orb (No border, No card background, Pure 3D Sphere) */}
          <div
            className={`minimal-frameless-orb${orbFlash ? " orb-summon-flash" : ""}`}
            onMouseDown={handleOrbMouseDown}
            onClick={handleOrbClick}
            onDoubleClick={handleOrbDoubleClick}
            title={`${characterFamily.toUpperCase()} • Drag to reposition • Double-click or Ctrl+Space for Chat`}
          >
            {renderActiveCharacter(104)}
          </div>

          {/* Unified Prompt & Response Pill (Single Box) */}
          {promptPillOpen && (
            <div
              className={`minimal-prompt-pill ${pillView === "response" || isGenerating || pendingApproval ? "response-mode" : ""}`}
              onMouseDown={(e) => {
                if (e.button === 0 && !(e.target as HTMLElement).closest("input, button")) {
                  handleOrbMouseDown(e);
                }
              }}
            >
              <span
                className={`pill-dot ${isGenerating ? "pulsing" : companionState.toLowerCase()}`}
              />

              {pillView === "response" || isGenerating || pendingApproval ? (
                <div className="pill-response-wrapper">
                  {pendingApproval ? (
                    <div className="pill-approval-bar">
                      <div className="pill-approval-info">
                        <div className="pill-approval-title">
                          Approval required{approvalQueue.length > 1 ? ` (1/${approvalQueue.length})` : ""}: {pendingApproval.toolName}
                        </div>
                        <div className="pill-approval-reason">{pendingApproval.reason}</div>
                      </div>
                      <div className="pill-approval-actions">
                        {pendingApproval.requiresDoubleConfirm ? (
                          <>
                            <button
                              type="button"
                              className="pill-approval-btn approve"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOpenDashboard();
                              }}
                            >
                              Open Dashboard
                            </button>
                            <button
                              type="button"
                              className="pill-approval-btn deny"
                              disabled={approvalBusy || !approvalArmed}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOrbApproval("deny");
                              }}
                            >
                              Deny
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="pill-approval-btn approve"
                              disabled={approvalBusy || !approvalArmed}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOrbApproval("allow_once");
                              }}
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              className="pill-approval-btn deny"
                              disabled={approvalBusy || !approvalArmed}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOrbApproval("deny");
                              }}
                            >
                              Deny
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  ) : (
                    <>
                      <div
                        className="pill-response-text"
                        onClick={() => {
                          const sel = typeof window !== "undefined" ? window.getSelection()?.toString() : "";
                          if (sel && sel.trim().length > 0) return;
                          if (!isGenerating) {
                            setPillView("input");
                            setTimeout(() => minimalInputRef.current?.focus(), 50);
                          }
                        }}
                        title="Click to ask another question"
                      >
                        <MarkdownText
                          content={isGenerating ? (streamingText || liveStatusText || "Synthesizing...") : (lastResponse || speechBubbleText)}
                          compact
                        />
                        {isGenerating && <span className="blinking-cursor">_</span>}
                      </div>
                      <div className="pill-action-group">
                        {isGenerating ? (
                          <button
                            className="pill-action-btn halt"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleInterrupt();
                              setPillView("input");
                            }}
                            title="Halt synthesis"
                          >
                            ✕
                          </button>
                        ) : (
                          <>
                            {lastResponse && lastPromptRef.current && (
                              <button
                                className="pill-action-btn edit"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handlePinBtwToChat();
                                }}
                                title="Pin /btw exchange to main chat"
                              >
                                📌
                              </button>
                            )}
                            <button
                              className="pill-action-btn edit"
                              onClick={(e) => {
                                e.stopPropagation();
                                setPillView("input");
                                setTimeout(() => minimalInputRef.current?.focus(), 50);
                              }}
                              title="Ask follow-up (Click to type)"
                            >
                              ✎
                            </button>
                            <button
                              className="pill-action-btn close"
                              onClick={(e) => {
                                e.stopPropagation();
                                setLastResponse("");
                                setPillView("input");
                              }}
                              title="Clear response"
                            >
                              ✕
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  )}
                </div>
              ) : (
                <>
                  <input
                    ref={minimalInputRef}
                    type="text"
                    className="pill-input"
                    placeholder={
                      companionState === "LISTENING"
                        ? "Listening... (speak or type)"
                        : "Ask anything..."
                    }
                    value={inputValue}
                    disabled={isGenerating}
                    onChange={(e) => setInputValue(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        handleSendMessage();
                      } else if (e.key === "Escape") {
                        setPromptPillOpen(false);
                      }
                    }}
                  />
                  <button
                    className="pill-send-btn"
                    onClick={() => handleSendMessage()}
                    disabled={!inputValue.trim() || isGenerating}
                    title="Send Prompt (Enter)"
                  >
                    ↵
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    );
  }

  // Expanded Cockpit Mode: Full 380x520 px Cybernetic HUD Terminal (Images 2, 4, 5, 6, 7 style)
  return (
    <div
      className="companion-window-root expanded-cockpit"
      data-accent={getCharacterAccent(characterFamily)}
      style={{ opacity: companionOpacity / 100 }}
    >
      {/* Tactical Header */}
      <header
        className="cockpit-header"
        onMouseDown={(e) => {
          if (e.button === 0 && !(e.target as HTMLElement).closest("button")) {
            handleOrbMouseDown(e);
          }
        }}
      >
        <div className="cockpit-title-group">
          <span className="cockpit-reticle-glyph">⌖</span>
          <div className="cockpit-title-text">
            <span className="cockpit-brand">■ CAELUS CORE v2.0.0</span>
            <span className="cockpit-sub">PROFILE A [512MB] • WIN32 PIPE</span>
          </div>
        </div>

        <div className="cockpit-actions">
          <button
            className="cockpit-btn-glyph"
            onClick={() => handleOpenDashboard()}
            title="Open Main Workspace Dashboard"
          >
            [DASHBOARD]
          </button>
          <button
            className="cockpit-btn-glyph"
            onClick={() => handleToggleMode("minimal")}
            title="Minimize to Floating Orb"
          >
            [—]
          </button>
          <button
            className="cockpit-btn-glyph close"
            onClick={handleCloseWindow}
            title="Dismiss Companion (Ctrl+Space to Summon)"
          >
            [✕]
          </button>
        </div>
      </header>

      {/* Holographic SATURA Saturnian Particle Viewport & Telemetry Strip */}
      <section className="cockpit-character-strip" data-tauri-drag-region>
        <div
          className="cockpit-avatar-anchor"
          onClick={cycleFamily}
          title={`Active Model: ${characterFamily.toUpperCase()} (Click to cycle)`}
        >
          {renderActiveCharacter(92)}
          <div className="cockpit-avatar-tag">[{characterFamily.toUpperCase()}]</div>
        </div>

        <div className="cockpit-speech-preview">
          <div className="cockpit-state-badge">
            <span className={`status-indicator ${companionState.toLowerCase()}`} />
            <span className="status-label">■ {getStatusLabel()}</span>
          </div>
          <div className="cockpit-speech-text"><MarkdownText content={speechBubbleText} compact /></div>
        </div>
      </section>

      {/* Monospace Dialogue Stream */}
      <section className="cockpit-chat-thread">
        {messages.map((m) => (
          <div key={m.id} className={`cockpit-msg-bubble ${m.role}`}>
            <div className="msg-meta">
              <span className="msg-role">{m.role === "user" ? "OPERATOR ›" : "CAELUS ›"}</span>
              <span className="msg-time">{m.timestamp}</span>
            </div>
            <div className="msg-text">
              {m.role === "assistant" ? <MarkdownText content={m.content} compact /> : m.content}
              {m.isInterrupted && (
                <span className="msg-interrupted-tag"> [DISPLAY HALTED]</span>
              )}
            </div>
          </div>
        ))}
        {isGenerating && (
          <div className="cockpit-msg-bubble assistant streaming">
            <div className="msg-meta">
              <span className="msg-role">CAELUS (STREAMING) ›</span>
            </div>
            <div className="msg-text"><MarkdownText content={streamingText || "Synthesizing..."} compact /></div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </section>

      {/* Quick Capability Pills */}
      <div className="cockpit-quick-chips">
        <button
          className="quick-chip"
          onClick={() => handleOpenDashboard("observatory")}
          title="Open Observatory in Main Workspace"
        >
          <span>[ ⌖ OBSERVATORY ]</span>
        </button>
        <button
          className="quick-chip"
          onClick={() => handleOpenDashboard("models")}
          title="Open Model Gateway in Main Workspace"
        >
          <span>[ ⌬ MODELS ]</span>
        </button>
        <button
          className="quick-chip"
          onClick={() => handleOpenDashboard("tasks")}
          title="Open Task DAGs in Main Workspace"
        >
          <span>[ ☵ TASKS ]</span>
        </button>
      </div>

      {/* Tactical Rounded Pill Composer (Image 1 & 2 style) */}
      <footer className="cockpit-composer-bar">
        <input
          type="text"
          className="cockpit-input-field"
          placeholder={isGenerating ? "Synthesizing response tokens..." : "Type your prompt... (Enter to send)"}
          value={inputValue}
          disabled={isGenerating}
          onChange={(e) => setInputValue(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleSendMessage();
            }
          }}
        />
        {isGenerating ? (
          <button
            className="cockpit-send-btn interrupt"
            onClick={handleInterrupt}
            title="Halt stream display"
          >
            [HALT]
          </button>
        ) : (
          <button
            className="cockpit-send-btn"
            onClick={() => handleSendMessage()}
            disabled={!inputValue.trim()}
            title="Dispatch Turn over Win32 Named Pipe"
          >
            [SEND]
          </button>
        )}
      </footer>
    </div>
  );
};
