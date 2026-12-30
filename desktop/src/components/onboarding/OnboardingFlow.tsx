import React, { useEffect, useState } from "react";
import {
  CharacterFamily,
  LunaCharacter,
  OrbitaCharacter,
  SaturaCharacter,
  ThenaCharacter,
} from "../characters/CelestialCharacters";
import {
  FALLBACK_VOICE_PACKS,
  VoicePackInfo,
  VoicePackProgressPayload,
  formatVoicePackProgress,
  summarizeSelectedVoice,
} from "../../utils/ttsProviderUi";
import {
  classifyCloudTestResult,
  formatProviderTabBadge,
  type CloudTestUiState,
} from "../../utils/cloudProviderUi";

export type CloudProviderId = "openrouter" | "gemini" | "nvidia" | "freellmapi";

export interface OnboardingStatePayload {
  user_name: string;
  onboarding_completed: boolean;
  terms_version?: string | null;
  terms_accepted_at?: string | null;
  gateway_policy: string;
  local_model: string;
  ollama_url?: string;
  allow_cloud_vision?: boolean;
  cloud_provider: CloudProviderId | string;
  cloud_models: Record<string, string>;
  freellmapi_base_url: string;
  configured_providers: Record<string, boolean>;
  workspace_root: string;
  obsidian: {
    enabled: boolean;
    vault_path: string;
    caelus_folder?: string;
  };
  active_companion: string;
  voice_ready?: {
    kokoro_ready: boolean;
    tts_model_path?: string | null;
  };
}

interface HardwareProfile {
  ram_total_gb: number;
  ram_available_gb: number;
  gpu_name?: string | null;
  vram_total_gb: number;
  tier: string;
  label: string;
  recommended_model: string;
  num_ctx: number;
  vram_warning?: string | null;
}

interface DaemonBootDiag {
  status: string;
  error?: string | null;
  pid?: number | null;
  interpreter?: string | null;
}

interface OnboardingFlowProps {
  initialState: OnboardingStatePayload | null;
  bootDiag: DaemonBootDiag | null;
  isTauri: boolean;
  onRetryHealth: () => Promise<void>;
  onCompleted: (updated: OnboardingStatePayload) => void;
  canCancel?: boolean;
  onCancel?: () => void;
}

// Repository default local model (config.py `local_model`, hardware.py tier 1).
const DEFAULT_LOCAL_MODEL = "llama3.2:3b";

const PROVIDER_META: Array<{
  id: CloudProviderId;
  name: string;
  hint: string;
  placeholderKey: string;
  defaultModel: string;
  models: string[];
}> = [
  {
    id: "openrouter",
    name: "OpenRouter",
    hint: "Unified router across Claude, GPT, Gemini, and DeepSeek models",
    placeholderKey: "sk-or-v1-...",
    defaultModel: "google/gemini-2.5-flash",
    models: [
      "google/gemini-2.5-flash",
      "anthropic/claude-3.5-sonnet",
      "openai/gpt-4o-mini",
      "deepseek/deepseek-chat",
    ],
  },
  {
    id: "gemini",
    name: "Google Gemini",
    hint: "Direct Google AI Studio OpenAI-compatible endpoint",
    placeholderKey: "AIzaSy...",
    defaultModel: "gemini-2.5-flash",
    models: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
  },
  {
    id: "nvidia",
    name: "NVIDIA NIM",
    hint: "NVIDIA hosted inference catalog (integrate.api.nvidia.com)",
    placeholderKey: "nvapi-...",
    defaultModel: "meta/llama-3.1-70b-instruct",
    models: [
      "meta/llama-3.1-70b-instruct",
      "deepseek-ai/deepseek-r1",
      "qwen/qwen2.5-coder-32b-instruct",
    ],
  },
  {
    id: "freellmapi",
    name: "FreeLLMAPI",
    hint: "Self-hosted or hosted FreeLLMAPI router (OpenAI-compatible /v1)",
    placeholderKey: "freellmapi-...",
    defaultModel: "auto",
    models: ["auto"],
  },
];

const COMPANIONS: Array<{ id: CharacterFamily; name: string; role: string }> = [
  { id: "satura", name: "Satura", role: "Calm & strategic" },
  { id: "thena", name: "Thena", role: "Warm & curious" },
  { id: "luna", name: "Luna", role: "Reflective & deep" },
  { id: "orbita", name: "Orbita", role: "Direct & pragmatic" },
];

export const OnboardingFlow: React.FC<OnboardingFlowProps> = ({
  initialState,
  bootDiag,
  isTauri,
  onRetryHealth,
  onCompleted,
  canCancel = false,
  onCancel,
}) => {
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);
  const [userName, setUserName] = useState(initialState?.user_name || "");
  const [termsAccepted, setTermsAccepted] = useState(Boolean(initialState?.terms_accepted_at));

  // Step 2: AI Setup
  const [aiMode, setAiMode] = useState<"local_only" | "cloud_only" | "auto_fallback" | "later">(
    initialState?.gateway_policy === "cloud_only"
      ? "cloud_only"
      : initialState?.gateway_policy === "auto_fallback"
        ? "auto_fallback"
        : "local_only"
  );
  const [hwProfile, setHwProfile] = useState<HardwareProfile | null>(null);
  const [ollamaOnline, setOllamaOnline] = useState(false);
  const [startingOllama, setStartingOllama] = useState(false);
  const [installedModels, setInstalledModels] = useState<string[]>([]);
  const [localModel, setLocalModel] = useState(initialState?.local_model || DEFAULT_LOCAL_MODEL);
  const [pullModelName, setPullModelName] = useState(DEFAULT_LOCAL_MODEL);
  const [pullModelTouched, setPullModelTouched] = useState(false);
  const [pullingModel, setPullingModel] = useState(false);
  const [pullProgressText, setPullProgressText] = useState("");
  const [pullPercent, setPullPercent] = useState<number | null>(null);

  const [selectedCloud, setSelectedCloud] = useState<CloudProviderId>(
    (initialState?.cloud_provider as CloudProviderId) || "openrouter"
  );
  const [apiKeys, setApiKeys] = useState<Record<string, string>>({});
  const [configuredMap, setConfiguredMap] = useState<Record<string, boolean>>(
    initialState?.configured_providers || {}
  );
  const [cloudModels, setCloudModels] = useState<Record<string, string>>(
    initialState?.cloud_models || {
      openrouter: "google/gemini-2.5-flash",
      gemini: "gemini-2.5-flash",
      nvidia: "meta/llama-3.1-70b-instruct",
      freellmapi: "auto",
    }
  );
  const [freeLlmBaseUrl, setFreeLlmBaseUrl] = useState(
    initialState?.freellmapi_base_url || "http://localhost:3001/v1"
  );
  const [allowCloudVision, setAllowCloudVision] = useState(Boolean(initialState?.allow_cloud_vision));
  const [cloudTestStatus, setCloudTestStatus] = useState<Record<string, CloudTestUiState>>({});

  // Step 3: Folders, Obsidian, Companion & Voice
  const [workspaceRoot, setWorkspaceRoot] = useState(initialState?.workspace_root || "");
  const [obsidianEnabled, setObsidianEnabled] = useState(Boolean(initialState?.obsidian?.enabled));
  const [obsidianVaultPath, setObsidianVaultPath] = useState(initialState?.obsidian?.vault_path || "");
  const [obsidianPreview, setObsidianPreview] = useState<string>("");
  const [companionId, setCompanionId] = useState<CharacterFamily>(
    (initialState?.active_companion as CharacterFamily) || "satura"
  );
  const [voicePacks, setVoicePacks] = useState<VoicePackInfo[]>(FALLBACK_VOICE_PACKS);
  const [activeVoiceProvider, setActiveVoiceProvider] = useState<string>("builtin");
  const [installingPackId, setInstallingPackId] = useState<string | null>(null);
  const [voicePackProgress, setVoicePackProgress] = useState<VoicePackProgressPayload | null>(null);
  const [voicePackNotice, setVoicePackNotice] = useState<string>("");

  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    if (!initialState) return;
    setUserName((prev) => prev || initialState.user_name || "");
    setConfiguredMap(initialState.configured_providers || {});
    if (initialState.workspace_root && !workspaceRoot) {
      setWorkspaceRoot(initialState.workspace_root);
    }
    if (initialState.local_model) {
      setLocalModel(initialState.local_model);
    }
    if (initialState.cloud_provider) {
      setSelectedCloud(initialState.cloud_provider as CloudProviderId);
    }
    if (initialState.cloud_models) {
      setCloudModels((prev) => ({ ...prev, ...initialState.cloud_models }));
    }
    if (initialState.freellmapi_base_url) {
      setFreeLlmBaseUrl(initialState.freellmapi_base_url);
    }
    if (initialState.allow_cloud_vision !== undefined) {
      setAllowCloudVision(Boolean(initialState.allow_cloud_vision));
    }
    if (initialState.obsidian) {
      setObsidianEnabled(Boolean(initialState.obsidian.enabled));
      if (initialState.obsidian.vault_path) setObsidianVaultPath(initialState.obsidian.vault_path);
    }
    if (initialState.active_companion) {
      setCompanionId(initialState.active_companion as CharacterFamily);
    }
  }, [initialState]);

  const probeLocalEnvironment = async (preferredModel?: string) => {
    if (!isTauri) {
      // Browser preview: mirror hardware.py's tier 1 profile so it matches the default model.
      setHwProfile({
        ram_total_gb: 16,
        ram_available_gb: 10,
        gpu_name: "Preview GPU",
        vram_total_gb: 0,
        tier: "tier_1_compact",
        label: "Tier 1 — Compact / CPU-Friendly",
        recommended_model: DEFAULT_LOCAL_MODEL,
        num_ctx: 4096,
      });
      return;
    }
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      try {
        const hw = await invoke<HardwareProfile>("get_hardware_profile");
        setHwProfile(hw);
        if (hw?.recommended_model) {
          if (!pullModelTouched) setPullModelName(hw.recommended_model);
        }
      } catch {}
      try {
        const models = await invoke<string[]>("list_ollama_models", {});
        setInstalledModels(models);
        setOllamaOnline(true);
        const desired = preferredModel ?? localModel;
        if (models.length > 0 && !models.includes(desired)) {
          setLocalModel(models[0]);
        }
      } catch {
        setOllamaOnline(false);
      }
      try {
        const vpRes = await invoke<{ packs?: VoicePackInfo[]; active_provider?: string }>("list_voice_packs");
        if (Array.isArray(vpRes?.packs) && vpRes.packs.length > 0) {
          setVoicePacks(vpRes.packs);
        }
        if (typeof vpRes?.active_provider === "string" && vpRes.active_provider) {
          setActiveVoiceProvider(vpRes.active_provider);
        }
      } catch {}
    } catch {}
  };

  useEffect(() => {
    void probeLocalEnvironment();
  }, [bootDiag?.status]);

  useEffect(() => {
    if (!isTauri) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<{ model?: string; status?: string; percent?: number | null }>(
        "caelus://model-pull-progress",
        (ev) => {
          if (cancelled || !ev.payload) return;
          setPullProgressText(ev.payload.status || "Downloading...");
          setPullPercent(ev.payload.percent ?? null);
        }
      ).then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      });
    });
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
  }, [isTauri]);

  useEffect(() => {
    if (!isTauri) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<VoicePackProgressPayload>("caelus://voice-pack-progress", (ev) => {
        if (cancelled || !ev.payload) return;
        setVoicePackProgress(ev.payload);
      }).then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      });
    });
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
  }, [isTauri]);

  const handleInstallVoicePack = async (packId: string) => {
    if (installingPackId) return;
    if (!isTauri) {
      setVoicePackNotice("Voice pack download is only available in the desktop app.");
      return;
    }
    setInstallingPackId(packId);
    setVoicePackNotice("");
    setVoicePackProgress({ pack_id: packId, status: "downloading", percent: 0 });
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ packs?: VoicePackInfo[]; provider?: string }>("install_voice_pack", {
        packId,
        activate: true,
      });
      if (Array.isArray(res?.packs) && res.packs.length > 0) {
        setVoicePacks(res.packs);
      }
      if (typeof res?.provider === "string" && res.provider) {
        setActiveVoiceProvider(res.provider);
      }
      setVoicePackNotice("Voice pack installed and ready.");
      setVoicePackProgress(null);
    } catch (err) {
      setVoicePackNotice(`Voice pack install failed: ${String(err)}`);
    } finally {
      setInstallingPackId(null);
    }
  };

  const handleStartOllama = async () => {
    setStartingOllama(true);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ status: string; message?: string }>("start_ollama", {});
      if (res.status === "online") {
        await probeLocalEnvironment();
      } else {
        setErrorMsg(res.message || "Could not start Ollama automatically. Ensure Ollama is installed.");
      }
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setStartingOllama(false);
    }
  };

  const handlePullModel = async () => {
    const target = pullModelName.trim();
    if (!target) return;
    setPullingModel(true);
    setPullProgressText(`Starting download of ${target}...`);
    setPullPercent(0);
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("pull_ollama_model", { model: target });
      setPullProgressText(`${target} installed!`);
      setPullPercent(100);
      setLocalModel(target);
      await probeLocalEnvironment(target);
    } catch (err) {
      setErrorMsg(`Model pull failed: ${String(err)}`);
    } finally {
      setPullingModel(false);
    }
  };

  const handleSaveAndTestProvider = async (pid: CloudProviderId) => {
    const enteredKey = (apiKeys[pid] || "").trim();
    setCloudTestStatus((prev) => ({ ...prev, [pid]: { testing: true, msg: "Validating..." } }));
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        if (enteredKey) {
          await invoke("set_api_key", { provider: pid, apiKey: enteredKey });
          setConfiguredMap((prev) => ({ ...prev, [pid]: true }));
        }
        await invoke("set_cloud_provider", {
          provider: pid,
          model: cloudModels[pid] || null,
          baseUrl: pid === "freellmapi" ? freeLlmBaseUrl : null,
        });
        const res = await invoke<{ status: string; message?: string; model_count?: number }>(
          "test_cloud_provider",
          {
            provider: pid,
            model: cloudModels[pid] || null,
            baseUrl: pid === "freellmapi" ? freeLlmBaseUrl : null,
          }
        );
        const uiState = classifyCloudTestResult(res);
        if (uiState.ok === true && enteredKey) {
          setApiKeys((prev) => ({ ...prev, [pid]: "" }));
        }
        setCloudTestStatus((prev) => ({
          ...prev,
          [pid]: uiState,
        }));
      } else {
        setCloudTestStatus((prev) => ({
          ...prev,
          [pid]: { testing: false, ok: true, kind: "ok", msg: "Saved (preview mode)" },
        }));
      }
    } catch (err) {
      setCloudTestStatus((prev) => ({
        ...prev,
        [pid]: { testing: false, ok: false, kind: "network_error", msg: String(err) },
      }));
    }
  };

  const handleBrowseFolder = async (target: "workspace" | "obsidian") => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const picked = await invoke<string | null>("pick_folder", {
        title: target === "workspace" ? "Choose Default Workspace Folder" : "Select Your Obsidian Vault Folder",
      });
      if (picked) {
        if (target === "workspace") {
          setWorkspaceRoot(picked);
        } else {
          setObsidianVaultPath(picked);
          setObsidianEnabled(true);
          const info = await invoke<{ valid: boolean; note_count: number; has_obsidian_dir?: boolean }>(
            "preview_obsidian_vault",
            { path: picked }
          );
          setObsidianPreview(
            info.valid
              ? `Found ${info.note_count} Markdown note(s)${info.has_obsidian_dir ? " (.obsidian detected)" : ""}`
              : "Selected path is not a readable directory"
          );
        }
      }
    } catch (err) {
      setErrorMsg(String(err));
    }
  };

  const handleFinish = async () => {
    if (!termsAccepted) {
      setErrorMsg("Please accept the Terms & Conditions on Step 1 before launching.");
      setStep(1);
      return;
    }
    setSaving(true);
    setErrorMsg("");
    const effectivePolicy = aiMode === "later" ? "local_only" : aiMode;
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        const updated = await invoke<OnboardingStatePayload>("complete_onboarding", {
          payload: {
            user_name: userName.trim(),
            terms_accepted: true,
            terms_version: "2026-12-v1.0",
            gateway_policy: effectivePolicy,
            local_model: localModel,
            cloud_provider: selectedCloud,
            cloud_models: cloudModels,
            freellmapi_base_url: freeLlmBaseUrl,
            allow_cloud_vision: allowCloudVision,
            api_keys: apiKeys,
            workspace_root: workspaceRoot,
            obsidian: {
              enabled: obsidianEnabled && Boolean(obsidianVaultPath.trim()),
              vault_path: obsidianVaultPath.trim(),
            },
            companion_id: companionId,
          },
        });
        try {
          localStorage.setItem("caelus_character_family", companionId);
          await invoke("broadcast_character_family", { family: companionId });
        } catch {}
        onCompleted(updated);
      } else {
        onCompleted({
          user_name: userName.trim(),
          onboarding_completed: true,
          gateway_policy: effectivePolicy,
          local_model: localModel,
          cloud_provider: selectedCloud,
          cloud_models: cloudModels,
          freellmapi_base_url: freeLlmBaseUrl,
          configured_providers: configuredMap,
          workspace_root: workspaceRoot || "C:\\Users\\You\\Projects",
          obsidian: { enabled: obsidianEnabled, vault_path: obsidianVaultPath },
          active_companion: companionId,
        });
      }
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setSaving(false);
    }
  };

  if (isTauri && bootDiag?.status === "booting" && !initialState) {
    return (
      <div className="onboarding-overlay">
        <div className="onboarding-shell card-cockpit" style={{ maxWidth: "520px", textAlign: "center", padding: "36px" }}>
          <h2 className="page-title" style={{ marginBottom: "10px" }}>Starting CAELUS Core Engine</h2>
          <p className="page-subtitle">Initializing local memory, security ledger, and voice subsystems...</p>
          <div style={{ marginTop: "20px", fontSize: "var(--text-xs)", color: "#22d3ee" }}>
            Waiting for daemon Named Pipe handshake...
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="onboarding-overlay">
      <div className="onboarding-shell card-cockpit">
        <div className="onboarding-header">
          <div>
            <span className="card-badge">First-Time Setup · Step {step} of 4</span>
            <h2 className="page-title" style={{ marginTop: "8px", marginBottom: "4px" }}>
              {step === 1 && "Welcome to CAELUS"}
              {step === 2 && "Choose Your AI Engine & API Keys"}
              {step === 3 && "Connect Workspace, Obsidian & Companion"}
              {step === 4 && "Review & Launch"}
            </h2>
            <p className="page-subtitle" style={{ margin: 0 }}>
              Configure everything once — you can change any setting or API key anytime later.
            </p>
          </div>
          {canCancel && onCancel && (
            <button className="provider-action-btn" onClick={onCancel} type="button">
              Close Wizard
            </button>
          )}
        </div>

        <div className="onboarding-stepper">
          {[1, 2, 3, 4].map((num) => {
            const locked = num !== 1 && !termsAccepted;
            return (
              <button
                key={num}
                type="button"
                onClick={() => !locked && setStep(num as 1 | 2 | 3 | 4)}
                className={`onboarding-step-pill ${step === num ? "active" : step > num ? "done" : ""}`}
                aria-current={step === num ? "step" : undefined}
                aria-disabled={locked || undefined}
                title={locked ? "Accept the Terms to unlock this step" : undefined}
              >
                {num === 1 ? "1. Name & Terms" : num === 2 ? "2. AI & APIs" : num === 3 ? "3. Folders & Vault" : "4. Launch"}
              </button>
            );
          })}
        </div>

        {bootDiag?.status === "boot_error" && (
          <div className="onboarding-alert error" role="alert" aria-live="assertive">
            <div>
              <strong>Background Engine Warning:</strong> {bootDiag.error || "Daemon did not start."}
            </div>
            <button type="button" className="provider-action-btn" onClick={() => void onRetryHealth()}>
              Retry Connection
            </button>
          </div>
        )}

        {errorMsg && <div className="onboarding-alert error" role="alert" aria-live="assertive">{errorMsg}</div>}

        <div className="onboarding-body">
          {step === 1 && (
            <div className="onboarding-section">
              <label className="onboarding-field">
                <span className="control-name">What should CAELUS call you?</span>
                <span className="control-sub">Optional — personalizes greetings and system prompts.</span>
                <input
                  type="text"
                  value={userName}
                  onChange={(e) => setUserName(e.target.value)}
                  placeholder="Enter your name (optional)"
                  className="onboarding-input"
                  autoFocus
                />
              </label>

              <div className="onboarding-terms-box">
                <div className="control-name" style={{ marginBottom: "8px" }}>
                  Terms, Local Privacy & Execution Sandbox Notice (v2026-12-v1.0)
                </div>
                <div className="onboarding-terms-scroll">
                  <p>1. <strong>Local-First Storage:</strong> Your chats, memories, Obsidian index, and audit logs remain in your local user folder (<code>~/.caelus</code>).</p>
                  <p>2. <strong>Encrypted Credentials:</strong> Cloud API keys (OpenRouter, Google Gemini, NVIDIA NIM, FreeLLMAPI) are encrypted inside Windows Credential Manager — never stored in plaintext config files.</p>
                  <p>3. <strong>Controlled Tool Execution:</strong> File deletions, workspace edits, and build/test commands run through the Windows PathGuard & Job Object sandbox with interactive approval prompts for sensitive mutations.</p>
                  <p>4. <strong>Cloud Routing:</strong> Prompts are never sent to external APIs in <code>local_only</code> mode. When you select <code>auto_fallback</code> or <code>cloud_only</code>, prompts go only to the cloud provider you explicitly configure.</p>
                </div>
                <label className="onboarding-checkbox-row">
                  <input
                    type="checkbox"
                    checked={termsAccepted}
                    onChange={(e) => setTermsAccepted(e.target.checked)}
                  />
                  <span>I have read and accept the CAELUS Terms & Conditions and Local Privacy Notice.</span>
                </label>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="onboarding-section">
              <div className="onboarding-mode-grid">
                {[
                  { id: "local_only", title: "Local Only (Ollama)", desc: "100% private & offline using models on your GPU/CPU." },
                  { id: "cloud_only", title: "Cloud APIs", desc: "Use OpenRouter, Google Gemini, NVIDIA NIM, or FreeLLMAPI." },
                  { id: "auto_fallback", title: "Hybrid (Recommended)", desc: "Run locally first; fail over to your Cloud API if needed." },
                  { id: "later", title: "Choose Later", desc: "Skip AI configuration now and set up models/keys anytime in Models." },
                ].map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setAiMode(opt.id as typeof aiMode)}
                    className={`policy-toggle-btn ${aiMode === opt.id ? "active" : ""}`}
                  >
                    <div className="policy-title">{opt.title}</div>
                    <div className="policy-desc">{opt.desc}</div>
                  </button>
                ))}
              </div>

              {(aiMode === "local_only" || aiMode === "auto_fallback") && (
                <div className="onboarding-subcard">
                  <div className="onboarding-subcard-head">
                    <strong>Local Ollama Setup</strong>
                    <span className={`status-badge ${ollamaOnline ? "operational" : "partial"}`}>
                      {ollamaOnline ? "Ollama Running" : "Ollama Stopped"}
                    </span>
                  </div>
                  {hwProfile && (
                    <div className="control-sub" style={{ marginBottom: "10px" }}>
                      Detected Hardware: <strong>{hwProfile.ram_total_gb} GB RAM</strong>
                      {hwProfile.gpu_name ? ` · ${hwProfile.gpu_name} (${hwProfile.vram_total_gb} GB VRAM)` : " · CPU"}
                      {" — "}Recommended: <strong>{hwProfile.recommended_model}</strong>
                    </div>
                  )}
                  <div className="onboarding-inline-row">
                    <button
                      type="button"
                      className="provider-action-btn"
                      disabled={startingOllama || ollamaOnline}
                      onClick={handleStartOllama}
                    >
                      {startingOllama ? "Starting Ollama..." : ollamaOnline ? "Ollama Ready" : "1-Click Start Ollama"}
                    </button>
                    <select
                      className="onboarding-input"
                      style={{ maxWidth: "240px" }}
                      value={localModel}
                      onChange={(e) => setLocalModel(e.target.value)}
                    >
                      {installedModels.length === 0 ? (
                        <option value={localModel}>{localModel}</option>
                      ) : (
                        installedModels.map((m) => (
                          <option key={m} value={m}>{m}</option>
                        ))
                      )}
                    </select>
                  </div>
                  <div className="onboarding-inline-row" style={{ marginTop: "10px" }}>
                    <input
                      type="text"
                      value={pullModelName}
                      onChange={(e) => {
                        setPullModelTouched(true);
                        setPullModelName(e.target.value);
                      }}
                      placeholder="Model to download (e.g. llama3.2:3b)"
                      className="onboarding-input"
                    />
                    <button
                      type="button"
                      className="ribbon-action-btn"
                      disabled={pullingModel}
                      onClick={handlePullModel}
                    >
                      {pullingModel ? "Pulling..." : "Pull Model"}
                    </button>
                  </div>
                  {pullProgressText && (
                    <div style={{ fontSize: "var(--text-xs)", marginTop: "6px", color: "#22d3ee" }}>
                      {pullProgressText}{pullPercent !== null ? ` (${pullPercent}%)` : ""}
                    </div>
                  )}
                </div>
              )}

              {(aiMode === "cloud_only" || aiMode === "auto_fallback") && (
                <div className="onboarding-subcard">
                  <div className="onboarding-subcard-head">
                    <strong>Cloud API Credentials</strong>
                    <span className="control-sub">Add one or more providers — active default is highlighted</span>
                  </div>
                  <div className="onboarding-provider-tabs">
                    {PROVIDER_META.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => setSelectedCloud(p.id)}
                        className={`param-pill ${selectedCloud === p.id ? "active" : ""}`}
                      >
                        {p.name} {formatProviderTabBadge(configuredMap[p.id], cloudTestStatus[p.id])}
                      </button>
                    ))}
                  </div>

                  {PROVIDER_META.filter((p) => p.id === selectedCloud).map((spec) => {
                    const testState = cloudTestStatus[spec.id];
                    return (
                      <div key={spec.id} style={{ display: "flex", flexDirection: "column", gap: "10px", marginTop: "10px" }}>
                        <div className="control-sub">{spec.hint}</div>
                        {spec.id === "freellmapi" && (
                          <label className="onboarding-field">
                            <span className="param-title">FreeLLMAPI Base URL</span>
                            <input
                              type="text"
                              className="onboarding-input"
                              value={freeLlmBaseUrl}
                              onChange={(e) => setFreeLlmBaseUrl(e.target.value)}
                              placeholder="http://localhost:3001/v1"
                            />
                          </label>
                        )}
                        <div className="onboarding-inline-row">
                          <input
                            type="password"
                            className="onboarding-input"
                            value={apiKeys[spec.id] || ""}
                            onChange={(e) => setApiKeys((prev) => ({ ...prev, [spec.id]: e.target.value }))}
                            placeholder={configuredMap[spec.id] ? "Saved in Windows Keyring (enter new key to replace)" : spec.placeholderKey}
                          />
                          <input
                            type="text"
                            list={`models-${spec.id}`}
                            className="onboarding-input"
                            style={{ maxWidth: "240px" }}
                            value={cloudModels[spec.id] ?? spec.defaultModel}
                            onChange={(e) => setCloudModels((prev) => ({ ...prev, [spec.id]: e.target.value }))}
                            placeholder={spec.defaultModel}
                          />
                          <datalist id={`models-${spec.id}`}>
                            {spec.models.map((m) => <option key={m} value={m} />)}
                          </datalist>
                          <button
                            type="button"
                            className="ribbon-action-btn"
                            disabled={testState?.testing}
                            onClick={() => void handleSaveAndTestProvider(spec.id)}
                          >
                            {testState?.testing ? "Testing..." : "Save & Test"}
                          </button>
                        </div>
                        {testState?.msg && (
                          <div
                            role="status"
                            style={{
                              fontSize: "var(--text-xs)",
                              color: testState.ok === true ? "#2dd4bf" : testState.ok === false ? "#fb7185" : "var(--text-muted)",
                              wordBreak: "break-word",
                            }}
                          >
                            {testState.msg}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  <label className="onboarding-checkbox-row" style={{ marginTop: "10px" }}>
                    <input
                      type="checkbox"
                      checked={allowCloudVision}
                      onChange={(e) => setAllowCloudVision(e.target.checked)}
                    />
                    <span>Allow sending screen captures to my active Cloud API when Vision is requested (otherwise Vision stays strictly local).</span>
                  </label>
                </div>
              )}
            </div>
          )}

          {step === 3 && (
            <div className="onboarding-section">
              <div className="onboarding-subcard">
                <span className="control-name">Default Project / Workspace Folder</span>
                <span className="control-sub">CAELUS file tools & code search stay sandboxed inside this folder.</span>
                <div className="onboarding-inline-row" style={{ marginTop: "8px" }}>
                  <input
                    type="text"
                    className="onboarding-input font-mono"
                    value={workspaceRoot}
                    onChange={(e) => setWorkspaceRoot(e.target.value)}
                    placeholder="C:\\Users\\You\\Documents"
                  />
                  <button type="button" className="provider-action-btn" onClick={() => void handleBrowseFolder("workspace")}>
                    Browse...
                  </button>
                </div>
              </div>

              <div className="onboarding-subcard">
                <div className="onboarding-subcard-head">
                  <span className="control-name">Obsidian Vault Sync (Optional)</span>
                  <label className="onboarding-checkbox-row" style={{ margin: 0 }}>
                    <input
                      type="checkbox"
                      checked={obsidianEnabled}
                      onChange={(e) => setObsidianEnabled(e.target.checked)}
                    />
                    <span>Enable Obsidian Knowledge Sync</span>
                  </label>
                </div>
                <span className="control-sub">Point to your Obsidian vault folder so CAELUS can index notes into your knowledge graph and export insights cleanly into <code>_caelus/</code>.</span>
                <div className="onboarding-inline-row" style={{ marginTop: "8px" }}>
                  <input
                    type="text"
                    className="onboarding-input font-mono"
                    value={obsidianVaultPath}
                    onChange={(e) => {
                      setObsidianVaultPath(e.target.value);
                      if (e.target.value.trim()) setObsidianEnabled(true);
                    }}
                    placeholder="Select Obsidian Vault folder (or leave empty to skip)"
                  />
                  <button type="button" className="provider-action-btn" onClick={() => void handleBrowseFolder("obsidian")}>
                    Select Vault...
                  </button>
                </div>
                {obsidianPreview && (
                  <div style={{ fontSize: "var(--text-xs)", color: "#2dd4bf", marginTop: "6px" }}>
                    {obsidianPreview}
                  </div>
                )}
              </div>

              <div className="onboarding-subcard">
                <div className="onboarding-subcard-head">
                  <span className="control-name">Starter Companion & Offline Voice</span>
                  <span
                    className={`status-badge ${
                      voicePacks.some(
                        (p) => (p.id === "kokoro_neural" || p.id === "piper_en_us") && p.installed,
                      ) || initialState?.voice_ready?.kokoro_ready
                        ? "operational"
                        : "partial"
                    }`}
                  >
                    {voicePacks.some(
                      (p) => (p.id === "kokoro_neural" || p.id === "piper_en_us") && p.installed,
                    ) || initialState?.voice_ready?.kokoro_ready
                      ? "Voice Ready"
                      : "Built-in SAPI5 (0 MB)"}
                  </span>
                </div>
                <div className="onboarding-companion-row">
                  {COMPANIONS.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => setCompanionId(c.id)}
                      className={`policy-toggle-btn ${companionId === c.id ? "active" : ""}`}
                      style={{ flexDirection: "row", alignItems: "center", gap: "10px", padding: "10px" }}
                    >
                      {c.id === "satura" && <SaturaCharacter size={30} />}
                      {c.id === "thena" && <ThenaCharacter size={30} />}
                      {c.id === "luna" && <LunaCharacter size={30} />}
                      {c.id === "orbita" && <OrbitaCharacter size={30} />}
                      <div style={{ textAlign: "left" }}>
                        <div className="policy-title">{c.name}</div>
                        <div className="policy-desc">{c.role}</div>
                      </div>
                    </button>
                  ))}
                </div>
                <div style={{ marginTop: "12px", display: "grid", gap: "8px" }}>
                  <div className="param-title">Optional Offline Voice Packs (Choose Now or Later)</div>
                  {voicePacks
                    .filter(
                      (p) =>
                        p.id === "builtin_sapi5" ||
                        p.id === "kokoro_neural" ||
                        p.id === "piper_en_us",
                    )
                    .map((pack) => {
                      const isInstalling = installingPackId === pack.id;
                      const sizeLabel = pack.size_mb > 0 ? `~${pack.size_mb} MB` : "0 MB";
                      return (
                        <div
                          key={pack.id}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: "12px",
                            padding: "8px 10px",
                            borderRadius: "8px",
                            border: "1px solid rgba(148, 163, 184, 0.18)",
                            background: "rgba(15, 23, 42, 0.45)",
                          }}
                        >
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                              <span style={{ fontSize: "13px", fontWeight: 600 }}>{pack.name}</span>
                              <span className="font-mono" style={{ fontSize: "11px", opacity: 0.78 }}>
                                {sizeLabel}
                              </span>
                              {pack.recommended && (
                                <span className="status-badge operational" style={{ fontSize: "10px", padding: "1px 6px" }}>
                                  Recommended
                                </span>
                              )}
                            </div>
                            <div className="control-sub" style={{ fontSize: "11px", marginTop: "2px" }}>
                              {pack.description}
                            </div>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                            {pack.installed ? (
                              <>
                                <span className="status-badge operational">Ready</span>
                                {pack.active && (
                                  <span className="font-mono" style={{ fontSize: "11px", color: "#2dd4bf" }}>
                                    Active
                                  </span>
                                )}
                              </>
                            ) : pack.downloadable ? (
                              <button
                                type="button"
                                className="provider-action-btn"
                                disabled={installingPackId !== null}
                                onClick={() => void handleInstallVoicePack(pack.id)}
                              >
                                {isInstalling ? "Installing..." : "Download"}
                              </button>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  {installingPackId && voicePackProgress && (
                    <div style={{ display: "grid", gap: "4px" }}>
                      <div className="font-mono" style={{ fontSize: "11px", color: "#22d3ee" }}>
                        {formatVoicePackProgress(voicePackProgress)}
                      </div>
                      {typeof voicePackProgress.percent === "number" && (
                        <div
                          style={{
                            height: "4px",
                            borderRadius: "999px",
                            background: "rgba(148, 163, 184, 0.2)",
                            overflow: "hidden",
                          }}
                        >
                          <div
                            style={{
                              width: `${Math.max(0, Math.min(100, voicePackProgress.percent))}%`,
                              height: "100%",
                              background: "#22d3ee",
                              transition: "width 150ms linear",
                            }}
                          />
                        </div>
                      )}
                    </div>
                  )}
                  {voicePackNotice && (
                    <div
                      className="font-mono"
                      style={{
                        fontSize: "11px",
                        color: voicePackNotice.toLowerCase().includes("failed") ? "#fb7185" : "#2dd4bf",
                      }}
                    >
                      {voicePackNotice}
                    </div>
                  )}
                </div>
                <div className="control-sub" style={{ marginTop: "8px" }}>
                  Hold <code>Ctrl+Shift+Space</code> (or summon with <code>Ctrl+Space</code>) anytime for push-to-talk voice.
                </div>
              </div>
            </div>
          )}

          {step === 4 && (
            <div className="onboarding-section">
              <div className="onboarding-subcard" style={{ display: "grid", gap: "10px" }}>
                <div><strong>Name:</strong> {userName.trim() || "(Not set)"}</div>
                <div><strong>Terms Accepted:</strong> {termsAccepted ? "Yes (2026-12-v1.0)" : "No"}</div>
                <div>
                  <strong>AI Mode:</strong>{" "}
                  {aiMode === "later"
                    ? "Configure Later (defaulting safely to local_only)"
                    : aiMode}
                </div>
                {(aiMode === "local_only" || aiMode === "auto_fallback") && (
                  <div><strong>Local Model:</strong> {localModel}</div>
                )}
                {(aiMode === "cloud_only" || aiMode === "auto_fallback") && (
                  <div>
                    <strong>Active Cloud Provider:</strong> {selectedCloud} (
                    {cloudModels[selectedCloud]})
                  </div>
                )}
                <div><strong>Workspace Folder:</strong> <span className="font-mono">{workspaceRoot || "(Default)"}</span></div>
                <div>
                  <strong>Obsidian Vault:</strong>{" "}
                  {obsidianEnabled && obsidianVaultPath.trim() ? (
                    <span className="font-mono">{obsidianVaultPath}</span>
                  ) : (
                    "Skipped (can enable later)"
                  )}
                </div>
                <div><strong>Companion:</strong> {companionId.charAt(0).toUpperCase() + companionId.slice(1)}</div>
                <div><strong>Voice Engine:</strong> {summarizeSelectedVoice(voicePacks, activeVoiceProvider)}</div>
              </div>
            </div>
          )}
        </div>

        <div className="onboarding-footer">
          <button
            type="button"
            className="provider-action-btn"
            disabled={step === 1 || saving}
            onClick={() => setStep((s) => Math.max(1, s - 1) as 1 | 2 | 3 | 4)}
          >
            Back
          </button>
          <div style={{ display: "flex", gap: "8px" }}>
            {step === 2 && aiMode !== "later" && (
              <button
                type="button"
                className="provider-action-btn"
                onClick={() => {
                  setAiMode("later");
                  setStep(3);
                }}
              >
                Skip AI Setup for Later
              </button>
            )}
            {step < 4 ? (
              <button
                type="button"
                className="ribbon-action-btn"
                onClick={() => {
                  if (step === 1 && !termsAccepted) {
                    setErrorMsg("Please check 'I accept the Terms & Conditions' to continue.");
                    return;
                  }
                  setErrorMsg("");
                  setStep((s) => Math.min(4, s + 1) as 1 | 2 | 3 | 4);
                }}
              >
                Continue
              </button>
            ) : (
              <button
                type="button"
                className="ribbon-action-btn"
                disabled={saving}
                onClick={() => void handleFinish()}
              >
                {saving ? "Saving Setup..." : "Finish & Launch CAELUS"}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
