import { useState, useEffect } from "react";
import "./App.css";
import { Sidebar, DashboardRoute } from "./components/dashboard/Sidebar";
import { Header } from "./components/dashboard/Header";
import { OverviewPage } from "./components/dashboard/pages/OverviewPage";
import { ConversationPage, ChatMessage, ChatThread } from "./components/dashboard/pages/ConversationPage";
import { ModelsPage } from "./components/dashboard/pages/ModelsPage";
import { ObservatoryPage } from "./components/dashboard/pages/ObservatoryPage";
import { TasksPage } from "./components/dashboard/pages/TasksPage";
import { SettingsPage } from "./components/dashboard/pages/SettingsPage";
import { GuidePage } from "./components/dashboard/pages/GuidePage";
import { PlannedModulePage } from "./components/dashboard/pages/PlannedModulePage";
import { ContextualInspector } from "./components/dashboard/ContextualInspector";
import { CompanionOrb, CompanionVisualState } from "./components/companion/CompanionOrb";
import { SpeechBubble } from "./components/companion/SpeechBubble";
import { StateSelector } from "./components/companion/StateSelector";
import { SecurityClearanceModal, ApprovalRequest } from "./components/modals/SecurityClearanceModal";
import { CommandPaletteModal } from "./components/modals/CommandPaletteModal";
import { CharacterFamily } from "./components/characters/CelestialCharacters";

export default function App() {
  // Navigation & Layout State (restore pending route if main window was rebuilt from tray/companion)
  const [activeRoute, setActiveRoute] = useState<DashboardRoute>(() => {
    try {
      const pending = localStorage.getItem("caelus_pending_route") as DashboardRoute | null;
      if (pending) {
        localStorage.removeItem("caelus_pending_route");
        return pending;
      }
    } catch {}
    return "overview";
  });
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [companionVisible, setCompanionVisible] = useState(true);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);

  // Companion Entity State
  const [companionState, setCompanionState] = useState<CompanionVisualState>("IDLE");
  const [characterFamily, setCharacterFamily] = useState<CharacterFamily>(() => {
    try {
      const saved = localStorage.getItem("caelus_character_family");
      if (saved && ["satura", "luna", "orbita", "thena"].includes(saved)) {
        return saved as CharacterFamily;
      }
    } catch {}
    return "satura";
  });
  const [devMode, setDevMode] = useState(false);
  const [speechBubbleText, setSpeechBubbleText] = useState(
    "CAELUS Core online. Ready to orchestrate workspace operations."
  );
  const [showSpeechBubble, setShowSpeechBubble] = useState(true);
  const [companionOpacity, setCompanionOpacity] = useState(90);
  const [animationIntensity, setAnimationIntensity] = useState<"minimal" | "balanced" | "cinematic">("cinematic");

  // Backend Daemon Health & Telemetry State
  const [daemonConnected, setDaemonConnected] = useState(false);
  const [userSid, setUserSid] = useState("");
  const [gatewayPolicy, setGatewayPolicy] = useState("local_only");
  const [mutexHeld, setMutexHeld] = useState(true);
  const [auditLocked, setAuditLocked] = useState(false);

  // Conversation Stream State — always starts with a fresh chat on each launch, preserving past threads
  const createGreetingMessage = (fam: CharacterFamily): ChatMessage => ({
    id: `m_init_${Date.now()}`,
    role: "assistant",
    content: `${fam.charAt(0).toUpperCase() + fam.slice(1)} online. Connected to local intelligence runtime via 16-byte binary Named Pipe.`,
    timestamp: "Just now",
  });

  const [initialThread] = useState<ChatThread>(() => ({
    id: `chat_${Date.now()}`,
    title: "New chat",
    companion: characterFamily,
    createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    updatedAt: Date.now(),
    messages: [createGreetingMessage(characterFamily)],
  }));

  const [threads, setThreads] = useState<ChatThread[]>(() => {
    try {
      const raw = localStorage.getItem("caelus_chat_threads");
      if (raw) {
        const parsed = JSON.parse(raw) as ChatThread[];
        const nonEmpty = parsed.filter((t) => t.messages && t.messages.some((m) => m.role === "user"));
        return [initialThread, ...nonEmpty];
      }
    } catch {}
    return [initialThread];
  });
  const [activeThreadId, setActiveThreadId] = useState<string>(initialThread.id);
  const activeThread = threads.find((t) => t.id === activeThreadId) || threads[0];
  const messages = activeThread?.messages || [];

  const setMessages = (updater: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => {
    setThreads((prevThreads) => {
      const nextThreads = prevThreads.map((t) => {
        if (t.id !== activeThreadId) return t;
        const nextMsgs = typeof updater === "function" ? updater(t.messages) : updater;
        const firstUser = nextMsgs.find((m) => m.role === "user");
        const nextTitle = firstUser
          ? firstUser.content.slice(0, 36) + (firstUser.content.length > 36 ? "..." : "")
          : t.title;
        return {
          ...t,
          title: nextTitle,
          companion: characterFamily,
          updatedAt: Date.now(),
          messages: nextMsgs,
        };
      });
      try {
        const persistable = nextThreads.filter((t) => t.messages.some((m) => m.role === "user"));
        localStorage.setItem("caelus_chat_threads", JSON.stringify(persistable.slice(0, 40)));
      } catch {}
      return nextThreads;
    });
  };

  const handleNewThread = () => {
    const fresh: ChatThread = {
      id: `chat_${Date.now()}`,
      title: "New chat",
      companion: characterFamily,
      createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      updatedAt: Date.now(),
      messages: [createGreetingMessage(characterFamily)],
    };
    setThreads((prev) => [fresh, ...prev]);
    setActiveThreadId(fresh.id);
  };

  const handleSelectThread = (threadId: string) => {
    setActiveThreadId(threadId);
    const found = threads.find((t) => t.id === threadId);
    if (found && found.companion && found.companion !== characterFamily) {
      handleSelectFamily(found.companion);
    }
  };

  const handleDeleteThread = (threadId: string) => {
    setThreads((prev) => {
      const remaining = prev.filter((t) => t.id !== threadId);
      if (remaining.length === 0) {
        const fresh: ChatThread = {
          id: `chat_${Date.now()}`,
          title: "New chat",
          companion: characterFamily,
          createdAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          updatedAt: Date.now(),
          messages: [createGreetingMessage(characterFamily)],
        };
        setActiveThreadId(fresh.id);
        try {
          localStorage.removeItem("caelus_chat_threads");
        } catch {}
        return [fresh];
      }
      if (activeThreadId === threadId) {
        setActiveThreadId(remaining[0].id);
      }
      try {
        const persistable = remaining.filter((t) => t.messages.some((m) => m.role === "user"));
        localStorage.setItem("caelus_chat_threads", JSON.stringify(persistable.slice(0, 40)));
      } catch {}
      return remaining;
    });
  };
  const [isGenerating, setIsGenerating] = useState(false);

  // Security Clearance Modal State
  const [approvalRequest, setApprovalRequest] = useState<ApprovalRequest | null>(null);

  // Listen for navigation and character family events
  useEffect(() => {
    let unlistenNav: (() => void) | undefined;
    let unlistenFam: (() => void) | undefined;

    async function setupListeners() {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        try {
          const { listen } = await import("@tauri-apps/api/event");
          unlistenNav = await listen<{ route: DashboardRoute }>("caelus://navigate", (e) => {
            if (e.payload && e.payload.route) {
              setActiveRoute(e.payload.route);
            }
          });
          unlistenFam = await listen<string>("caelus://set-character-family", (e) => {
            if (e.payload && ["satura", "luna", "orbita", "thena"].includes(e.payload)) {
              setCharacterFamily(e.payload as CharacterFamily);
            }
          });
        } catch (e) {
          console.warn("[App] Event listener registration notice:", e);
        }
      }
    }
    setupListeners();
    return () => {
      if (unlistenNav) unlistenNav();
      if (unlistenFam) unlistenFam();
    };
  }, []);

  // Poll daemon health over Win32 Named Pipe via Tauri IPC if available
  const checkHealth = async () => {
    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{
          status: string;
          user_sid: string;
          gateway_policy: string;
          mutex_held: boolean;
          audit_ledger_locked: boolean;
          version: string;
        }>("get_daemon_health");

        setDaemonConnected(res.status === "running");
        setUserSid(res.user_sid || "");
        setGatewayPolicy(res.gateway_policy || "local_only");
        setMutexHeld(res.mutex_held ?? true);
        setAuditLocked(res.audit_ledger_locked ?? false);
      } else {
        // Browser Preview Mode
        setDaemonConnected(true);
        setUserSid("S-1-5-21-3817043645-2921212813-1398731593-1001");
        setGatewayPolicy("local_only");
        setMutexHeld(true);
        setAuditLocked(false);
      }
    } catch {
      setDaemonConnected(false);
    }
  };

  useEffect(() => {
    checkHealth();
    const timer = setInterval(() => {
      if (typeof document === "undefined" || !document.hidden) {
        checkHealth();
      }
    }, 5000);
    const onVisibility = () => {
      if (!document.hidden) {
        checkHealth();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  // Global Keyboard Shortcuts (Ctrl+Space for Companion, Ctrl+\ for Sidebar, Esc for interrupt)
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.code === "Space") {
        e.preventDefault();
        setCompanionVisible((prev) => !prev);
      } else if (e.ctrlKey && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        setCommandPaletteOpen((prev) => !prev);
      } else if (e.ctrlKey && e.key === "\\") {
        e.preventDefault();
        setSidebarCollapsed((prev) => !prev);
      } else if (e.ctrlKey && (e.key === "i" || e.key === "I")) {
        e.preventDefault();
        setInspectorOpen((prev) => !prev);
      } else if (e.ctrlKey && e.shiftKey && (e.key === "d" || e.key === "D")) {
        e.preventDefault();
        setDevMode((prev) => !prev);
      } else if (e.key === "Escape") {
        if (commandPaletteOpen) {
          e.preventDefault();
          setCommandPaletteOpen(false);
        } else if (isGenerating) {
          handleInterruptStream();
        }
      }
    };

    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [isGenerating]);

  // Turn Dispatch over Named Pipe
  const handleSendMessage = async (text: string) => {
    const userMsg: ChatMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: text,
      timestamp: "Just now",
    };
    setMessages((prev) => [...prev, userMsg]);
    setIsGenerating(true);
    setCompanionState("THINKING");
    setSpeechBubbleText(`Processing turn: "${text}"`);
    setShowSpeechBubble(true);

    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        setCompanionState("TEXT_STREAMING");
        const reply = await invoke<string>("send_prompt", {
          prompt: text,
          companionId: characterFamily,
        });
        setCompanionState("SUCCESS");
        setMessages((prev) => [
          ...prev,
          {
            id: `asst_${Date.now()}`,
            role: "assistant",
            content: reply,
            timestamp: "Just now",
          },
        ]);
        setSpeechBubbleText(reply.slice(0, 100) + (reply.length > 100 ? "..." : ""));
        setTimeout(() => setCompanionState("IDLE"), 2000);
      } else {
        // Simulated local dev response
        setTimeout(() => {
          setCompanionState("TEXT_STREAMING");
          const reply = `Acknowledged: "${text}". Turn executed by local intelligence runtime.`;
          setMessages((prev) => [
            ...prev,
            {
              id: `asst_${Date.now()}`,
              role: "assistant",
              content: reply,
              timestamp: "Just now",
            },
          ]);
          setSpeechBubbleText(reply);
          setCompanionState("SUCCESS");
          setTimeout(() => setCompanionState("IDLE"), 2500);
        }, 1200);
      }
    } catch (err) {
      setCompanionState("ERROR");
      setSpeechBubbleText(`Execution error: ${err}`);
    } finally {
      setIsGenerating(false);
    }
  };

  // Reconciled Client-Side Interrupt Contract
  const handleInterruptStream = () => {
    if (!isGenerating) return;
    setIsGenerating(false);
    setCompanionState("IDLE");
    setMessages((prev) => {
      const updated = [...prev];
      if (updated.length > 0 && updated[updated.length - 1].role === "assistant") {
        updated[updated.length - 1].isInterrupted = true;
      }
      return updated;
    });
    setSpeechBubbleText("Stream display halted. Server-side cancel frame is pending backend implementation.");
    setShowSpeechBubble(true);
  };

  // Companion State Change Handler
  const handleOrbClick = () => {
    const states: CompanionVisualState[] = [
      "IDLE",
      "LISTENING",
      "THINKING",
      "TEXT_STREAMING",
      "AUDIO_SPEAKING",
      "WORKING",
      "WAITING",
      "APPROVAL",
      "SUCCESS",
      "ERROR",
    ];
    const nextIdx = (states.indexOf(companionState) + 1) % states.length;
    const nextState = states[nextIdx];
    setCompanionState(nextState);

    const speechMap: Record<CompanionVisualState, string> = {
      IDLE: "Observing desktop state. Core ready.",
      LISTENING: "Acoustic ripple active. (Audio capture integration pending).",
      THINKING: "Synthesizing plan across cognitive modules...",
      TEXT_STREAMING: "Streaming response token chunks over Named Pipe...",
      AUDIO_SPEAKING: "Voice output active. (Voice synthesis integration pending).",
      WORKING: "Executing step in Task DAG sandbox...",
      WAITING: "Waiting on intermediate tool execution...",
      APPROVAL: "Sensitive action authorization required. Awaiting clearance.",
      SUCCESS: "Cognitive workflow completed cleanly.",
      ERROR: "Anomaly detected in execution pipeline.",
    };
    setSpeechBubbleText(speechMap[nextState]);
    setShowSpeechBubble(true);

    if (nextState === "APPROVAL") {
      triggerSampleApproval();
    }
  };

  const triggerSampleApproval = () => {
    setApprovalRequest({
      id: "req_sec_8019",
      tool_name: "caelus.security.filesystem.write_restricted",
      reason: "Agent requested modification of configuration file outside permitted workspace boundary.",
      parameters: {
        target_path: "D:\\PROJECTS\\CAELUS\\config.json",
        operation: "OVERWRITE",
        bytes: 1420,
        content_hash: "sha256:7f83b1657ff1fc53b92dc18148a1d65dfc2d4b1fa3d677284addd200126d9069",
      },
      risk_level: "HIGH",
    });
  };

  const handleSelectFamily = async (fam: CharacterFamily) => {
    setCharacterFamily(fam);
    try {
      localStorage.setItem("caelus_character_family", fam);
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("broadcast_character_family", { family: fam });
      }
    } catch (e) {
      console.warn("broadcast_character_family notice:", e);
    }
  };

  const handleApproveAction = async () => {
    const id = approvalRequest?.id || "";
    setApprovalRequest(null);
    setCompanionState("IDLE");
    setSpeechBubbleText("Action approved. Execution proceeding inside Profile B container.");
    setShowSpeechBubble(true);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window && id) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("submit_security_approval", { id, approved: true });
      } catch {}
    }
  };

  const handleDenyAction = async () => {
    const id = approvalRequest?.id || "";
    setApprovalRequest(null);
    setCompanionState("IDLE");
    setSpeechBubbleText("Action explicitly denied by operator. Operation halted.");
    setShowSpeechBubble(true);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window && id) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("submit_security_approval", { id, approved: false });
      } catch {}
    }
  };

  return (
    <div className="caelus-app-root">
      {/* Global Application Header */}
      <Header
        activeRoute={activeRoute}
        daemonConnected={daemonConnected}
        gatewayPolicy={gatewayPolicy}
        companionVisible={companionVisible}
        onToggleCompanion={() => setCompanionVisible(!companionVisible)}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        inspectorOpen={inspectorOpen}
        onToggleInspector={() => setInspectorOpen(!inspectorOpen)}
      />

      {/* Main Workspace Chassis */}
      <div className="dashboard-main-body">
        {/* Persistent 11-Route Collapsible Sidebar + Companion Switcher */}
        <Sidebar
          activeRoute={activeRoute}
          onRouteChange={setActiveRoute}
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed(!sidebarCollapsed)}
          selectedFamily={characterFamily}
          onSelectFamily={handleSelectFamily}
        />

        {/* Dynamic Route Viewport */}
        <main className="dashboard-viewport">
          {activeRoute === "overview" && (
            <OverviewPage
              daemonConnected={daemonConnected}
              userSid={userSid}
              gatewayPolicy={gatewayPolicy}
              onNavigateToChat={() => setActiveRoute("conversation")}
              onNavigateToObservatory={() => setActiveRoute("observatory")}
              onNavigateToGuide={() => setActiveRoute("guide")}
            />
          )}

          {activeRoute === "conversation" && (
            <ConversationPage
              messages={messages}
              onSendMessage={handleSendMessage}
              isGenerating={isGenerating}
              onInterruptStream={handleInterruptStream}
              userSid={userSid}
              threads={threads}
              activeThreadId={activeThreadId}
              onSelectThread={handleSelectThread}
              onNewThread={handleNewThread}
              onDeleteThread={handleDeleteThread}
              selectedFamily={characterFamily}
              onSelectFamily={handleSelectFamily}
            />
          )}

          {activeRoute === "models" && (
            <ModelsPage
              gatewayPolicy={gatewayPolicy}
              onUpdateGatewayPolicy={(p) => setGatewayPolicy(p)}
            />
          )}

          {activeRoute === "observatory" && (
            <ObservatoryPage
              daemonConnected={daemonConnected}
              userSid={userSid}
              gatewayPolicy={gatewayPolicy}
              mutexHeld={mutexHeld}
              auditLocked={auditLocked}
              onRecheckHealth={checkHealth}
            />
          )}

          {activeRoute === "tasks" && <TasksPage />}

          {activeRoute === "guide" && <GuidePage />}

          {activeRoute === "settings" && (
            <SettingsPage
              userSid={userSid}
              selectedFamily={characterFamily}
              onSelectFamily={handleSelectFamily}
              companionOpacity={companionOpacity}
              onChangeOpacity={setCompanionOpacity}
              animationIntensity={animationIntensity}
              onChangeIntensity={setAnimationIntensity}
            />
          )}

          {(activeRoute === "projects" ||
            activeRoute === "agents" ||
            activeRoute === "memory" ||
            activeRoute === "research" ||
            activeRoute === "integrations") && (
            <PlannedModulePage moduleId={activeRoute} />
          )}
        </main>

        {/* Contextual Right Inspector (300px) */}
        <ContextualInspector
          activeRoute={activeRoute}
          selectedFamily={characterFamily}
          daemonConnected={daemonConnected}
          userSid={userSid}
          gatewayPolicy={gatewayPolicy}
          isOpen={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
        />
      </div>

      {/* Floating Companion Entity (Surface B - Web Preview Fallback) */}
      {companionVisible && (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) && (
        <div
          className="companion-floating-anchor"
          style={{ opacity: companionOpacity / 100 }}
        >
          <CompanionOrb
            state={companionState}
            characterFamily={characterFamily}
            onClick={handleOrbClick}
            onDoubleClick={() => setActiveRoute("overview")}
          />

          {showSpeechBubble && (
            <SpeechBubble
              text={speechBubbleText}
              onDismiss={() => setShowSpeechBubble(false)}
            />
          )}
        </div>
      )}

      {/* State Switcher for Manual Testing (Debug Mode: Ctrl+Shift+D) */}
      {devMode && (
        <StateSelector
          activeState={companionState}
          onSelectState={(s) => {
            setCompanionState(s);
            if (s === "APPROVAL") triggerSampleApproval();
          }}
        />
      )}

      {/* Security Action Clearance Terminal */}
      {approvalRequest && (
        <SecurityClearanceModal
          request={approvalRequest}
          onApprove={handleApproveAction}
          onDeny={handleDenyAction}
        />
      )}

      {/* Cybernetic Command Palette Modal (Ctrl+K) */}
      <CommandPaletteModal
        isOpen={commandPaletteOpen}
        onClose={() => setCommandPaletteOpen(false)}
        onNavigate={(r) => setActiveRoute(r)}
        onSelectFamily={handleSelectFamily}
        onToggleInspector={() => setInspectorOpen(!inspectorOpen)}
        onToggleSidebar={() => setSidebarCollapsed(!sidebarCollapsed)}
        onSummonCompanion={async () => {
          if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
            try {
              const { invoke } = await import("@tauri-apps/api/core");
              await invoke("toggle_companion");
            } catch {}
          } else {
            setCompanionVisible(!companionVisible);
          }
        }}
      />
    </div>
  );
}
