/**
 * CAELUS — Models & Gateway Policies Viewport
 */

import React, { useState, useEffect } from "react";
import { IconLock, IconSpark, IconCloud } from "../../ui/Icons";
import type { CloudProviderId } from "../../onboarding/OnboardingFlow";
import {
  classifyCloudTestResult,
  formatProviderTabBadge,
  shouldShowLocalOnlyCloudWarning,
  type CloudTestUiState,
} from "../../../utils/cloudProviderUi";

interface ModelsPageProps {
  gatewayPolicy: string;
  onUpdateGatewayPolicy?: (policy: string) => void;
}

interface ProviderTestResult {
  testing: boolean;
  status: "idle" | "online" | "offline";
  latencyMs?: number;
  message?: string;
  checkedAt?: string;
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

const CLOUD_PROVIDER_DEFS: Array<{
  id: CloudProviderId;
  name: string;
  hostLabel: string;
  defaultModel: string;
  placeholderKey: string;
}> = [
  {
    id: "openrouter",
    name: "OpenRouter",
    hostLabel: "openrouter.ai/api/v1",
    defaultModel: "google/gemini-2.5-flash",
    placeholderKey: "sk-or-v1-...",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    hostLabel: "generativelanguage.googleapis.com",
    defaultModel: "gemini-2.5-flash",
    placeholderKey: "AIzaSy...",
  },
  {
    id: "nvidia",
    name: "NVIDIA NIM",
    hostLabel: "integrate.api.nvidia.com/v1",
    defaultModel: "meta/llama-3.1-70b-instruct",
    placeholderKey: "nvapi-...",
  },
  {
    id: "freellmapi",
    name: "FreeLLMAPI",
    hostLabel: "custom /v1 endpoint",
    defaultModel: "auto",
    placeholderKey: "freellmapi-...",
  },
];

const CTX_MAP: Record<string, number> = {
  "4K": 4096,
  "8K": 8192,
  "16K": 16384,
  "32K": 32768,
};

function ctxToLabel(numCtx?: number): string {
  if (!numCtx) return "4K";
  if (numCtx >= 32768) return "32K";
  if (numCtx >= 16384) return "16K";
  if (numCtx >= 8192) return "8K";
  return "4K";
}

export const ModelsPage: React.FC<ModelsPageProps> = ({
  gatewayPolicy,
  onUpdateGatewayPolicy,
}) => {
  const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  const [localPolicy, setLocalPolicy] = useState(gatewayPolicy);
  const activePolicy = onUpdateGatewayPolicy ? gatewayPolicy : localPolicy;
  const isLocalOnly = activePolicy.toLowerCase() === "local_only";

  const [pendingConsentPolicy, setPendingConsentPolicy] = useState<string | null>(null);
  const [ollamaResult, setOllamaResult] = useState<ProviderTestResult>({ testing: false, status: "idle" });
  const [cloudTestStatus, setCloudTestStatus] = useState<Record<string, CloudTestUiState>>({});

  const [temperature, setTemperature] = useState(0.7);
  const [contextWindow, setContextWindow] = useState("4K");
  const [maxTokens, setMaxTokens] = useState(2048);
  const [allowCloudVision, setAllowCloudVision] = useState(false);
  const [allowCloudVault, setAllowCloudVault] = useState(false);
  const [roleModels, setRoleModels] = useState<Record<string, string>>({});
  const [resourceStatus, setResourceStatus] = useState<{
    pressure_level?: string;
    ram_used_percent?: number;
    vram_total_gb?: number;
    vram_free_gb?: number;
    active_gpu_model?: string | null;
    running_models?: Array<Record<string, unknown>>;
  } | null>(null);
  const [usageSummary, setUsageSummary] = useState<{
    calls: number;
    prompt_tokens: number;
    completion_tokens: number;
    cached_tokens: number;
    estimated_cost_usd: number;
  } | null>(null);
  const [unloadingModel, setUnloadingModel] = useState(false);
  const [unloadError, setUnloadError] = useState("");

  const [installedModels, setInstalledModels] = useState<string[]>([]);
  const [selectedModel, setSelectedModel] = useState<string>("llama3.2:3b");
  const [startingOllama, setStartingOllama] = useState(false);

  const [pullModelInput, setPullModelInput] = useState("llama3.2:3b");
  const [pullingModel, setPullingModel] = useState(false);
  const [pullStatusText, setPullStatusText] = useState("");
  const [pullPercent, setPullPercent] = useState<number | null>(null);

  const [hwProfile, setHwProfile] = useState<HardwareProfile | null>(null);
  const [activeCloudProvider, setActiveCloudProvider] = useState<CloudProviderId>("openrouter");
  const [cloudModels, setCloudModels] = useState<Record<string, string>>({
    openrouter: "google/gemini-2.5-flash",
    gemini: "gemini-2.5-flash",
    nvidia: "meta/llama-3.1-70b-instruct",
    freellmapi: "auto",
  });
  const [freeLlmBaseUrl, setFreeLlmBaseUrl] = useState("http://localhost:3001/v1");
  const [configuredMap, setConfiguredMap] = useState<Record<string, boolean>>({});
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [paramSaveStatus, setParamSaveStatus] = useState("");
  const [keepAlive, setKeepAlive] = useState("15m");
  const [errorMsg, setErrorMsg] = useState("");

  const refreshHardwareAndState = async () => {
    if (!isTauri) return;
    setErrorMsg("");
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      try {
        const hw = await invoke<HardwareProfile>("get_hardware_profile");
        setHwProfile(hw);
        if (hw?.recommended_model && installedModels.length === 0) {
          setPullModelInput(hw.recommended_model);
        }
      } catch (err) {
        setErrorMsg((prev) => prev || `Hardware profile unavailable: ${String(err)}`);
      }
      try {
        const st = await invoke<{
          local_model?: string;
          cloud_provider?: string;
          cloud_models?: Record<string, string>;
          freellmapi_base_url?: string;
          configured_providers?: Record<string, boolean>;
          allow_cloud_vision?: boolean;
          allow_cloud_vault?: boolean;
          role_models?: Record<string, string>;
          inference?: { temperature?: number; num_ctx?: number; max_tokens?: number | null; keep_alive?: string };
        }>("get_onboarding_state");
        if (st.local_model) setSelectedModel(st.local_model);
        if (st.cloud_provider) setActiveCloudProvider(st.cloud_provider as CloudProviderId);
        if (st.cloud_models) setCloudModels(st.cloud_models);
        if (st.freellmapi_base_url) setFreeLlmBaseUrl(st.freellmapi_base_url);
        if (st.configured_providers) setConfiguredMap(st.configured_providers);
        if (st.allow_cloud_vision !== undefined) setAllowCloudVision(Boolean(st.allow_cloud_vision));
        if (st.allow_cloud_vault !== undefined) setAllowCloudVault(Boolean(st.allow_cloud_vault));
        if (st.role_models) setRoleModels(st.role_models);
        if (st.inference) {
          if (typeof st.inference.temperature === "number") setTemperature(st.inference.temperature);
          if (typeof st.inference.num_ctx === "number") setContextWindow(ctxToLabel(st.inference.num_ctx));
          if (typeof st.inference.max_tokens === "number") setMaxTokens(st.inference.max_tokens);
          if (typeof st.inference.keep_alive === "string" && st.inference.keep_alive) {
            setKeepAlive(st.inference.keep_alive);
          }
        }
      } catch (err) {
        setErrorMsg((prev) => prev || `Failed to load model state: ${String(err)}`);
      }
      try {
        const [resStat, usg] = await Promise.all([
          invoke<{
            pressure_level?: string;
            ram_used_percent?: number;
            vram_total_gb?: number;
            vram_free_gb?: number;
            active_gpu_model?: string | null;
            running_models?: Array<Record<string, unknown>>;
          }>("get_resource_status"),
          invoke<{
            calls: number;
            prompt_tokens: number;
            completion_tokens: number;
            cached_tokens: number;
            estimated_cost_usd: number;
          }>("get_usage_summary", { sinceTs: null }),
        ]);
        setResourceStatus(resStat);
        setUsageSummary(usg);
      } catch (err) {
        setErrorMsg((prev) => prev || `Resource telemetry unavailable: ${String(err)}`);
      }
    } catch (err) {
      setErrorMsg(`Failed to initialize models view: ${String(err)}`);
    }
  };

  const refreshOllamaModels = async () => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const active = await invoke<string>("get_local_model");
      if (active) setSelectedModel(active);
      const models = await invoke<string[]>("list_ollama_models", {});
      setInstalledModels(models);
      if (models.length > 0 && !models.includes(active)) {
        setSelectedModel(models[0]);
      }
      setOllamaResult((prev) => ({
        ...prev,
        status: "online",
        message: `${models.length} chat model(s) ready`,
      }));
    } catch (err) {
      setOllamaResult((prev) => ({
        ...prev,
        status: "offline",
        message: `Ollama check failed: ${String(err)}`,
      }));
    }
  };

  useEffect(() => {
    void (async () => {
      await refreshHardwareAndState();
      await refreshOllamaModels();
    })();
  }, []);

  useEffect(() => {
    if (!isTauri) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen<{ model?: string; status?: string; percent?: number | null }>(
        "caelus://model-pull-progress",
        (ev) => {
          if (cancelled || !ev.payload) return;
          setPullStatusText(ev.payload.status || "Pulling...");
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

  const handleStartOllama = async () => {
    setStartingOllama(true);
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ status: string; message?: string }>("start_ollama", {});
        if (res.status === "online") {
          await refreshOllamaModels();
          await refreshHardwareAndState();
        } else {
          setOllamaResult({
            testing: false,
            status: "offline",
            message: res.message || "Could not start Ollama",
            checkedAt: new Date().toLocaleTimeString(),
          });
        }
      }
    } catch (err) {
      setOllamaResult({
        testing: false,
        status: "offline",
        message: String(err),
        checkedAt: new Date().toLocaleTimeString(),
      });
    } finally {
      setStartingOllama(false);
    }
  };

  const handlePullModel = async () => {
    const target = pullModelInput.trim();
    if (!target || !isTauri) return;
    setPullingModel(true);
    setPullStatusText(`Downloading ${target}...`);
    setPullPercent(0);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("pull_ollama_model", { model: target });
      setPullStatusText(`${target} installed.`);
      setPullPercent(100);
      await refreshOllamaModels();
    } catch (err) {
      setPullStatusText(`Pull failed: ${String(err)}`);
    } finally {
      setPullingModel(false);
    }
  };

  const handleSelectModel = async (model: string) => {
    setSelectedModel(model);
    if (isTauri) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke<string>("set_local_model", { model });
        setOllamaResult((prev) => ({ ...prev, message: `Active model: ${model}` }));
        await refreshHardwareAndState();
      } catch (err) {
        console.warn("Failed to set local model:", err);
      }
    }
  };

  const commitPolicyChange = async (newPolicy: string) => {
    const previousPolicy = activePolicy;
    let previousStoredPolicy: string | null = null;
    try {
      previousStoredPolicy = localStorage.getItem("caelus_gateway_policy");
    } catch {}
    setLocalPolicy(newPolicy);
    onUpdateGatewayPolicy?.(newPolicy);
    try {
      localStorage.setItem("caelus_gateway_policy", newPolicy);
    } catch {}
    if (isTauri) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_gateway_policy", { policy: newPolicy });
      } catch (err) {
        setLocalPolicy(previousPolicy);
        onUpdateGatewayPolicy?.(previousPolicy);
        try {
          if (previousStoredPolicy === null) {
            localStorage.removeItem("caelus_gateway_policy");
          } else {
            localStorage.setItem("caelus_gateway_policy", previousStoredPolicy);
          }
        } catch {}
        setParamSaveStatus(`Failed saving policy: ${String(err)}`);
      }
    }
  };

  const handleSelectPolicy = (newPolicy: string) => {
    const curLower = activePolicy.toLowerCase();
    const nextLower = newPolicy.toLowerCase();
    if (curLower === nextLower) return;
    // OD-04 Option A: require explicit confirmation when enabling external cloud transmission
    if (curLower === "local_only" && nextLower !== "local_only") {
      setPendingConsentPolicy(newPolicy);
      return;
    }
    void commitPolicyChange(newPolicy);
  };

  const handleTestOllama = async () => {
    setOllamaResult({ testing: true, status: "idle" });
    const startTime = performance.now();
    try {
      if (isTauri) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ status: string; latency_ms?: number; error?: string }>(
          "check_provider_status",
          { url: "" }
        );
        const elapsed = Math.round(res.latency_ms ?? (performance.now() - startTime));
        const isOnline = res.status === "online";
        setOllamaResult({
          testing: false,
          status: isOnline ? "online" : "offline",
          latencyMs: elapsed,
          message: isOnline ? "Ollama responding" : (res.error || "Endpoint unreachable"),
          checkedAt: new Date().toLocaleTimeString(),
        });
      }
    } catch (err) {
      setOllamaResult({
        testing: false,
        status: "offline",
        latencyMs: Math.round(performance.now() - startTime),
        message: String(err),
        checkedAt: new Date().toLocaleTimeString(),
      });
    }
  };

  const handleSaveAndTestCloud = async () => {
    const pid = activeCloudProvider;
    const enteredKey = apiKeyDraft.trim();
    setCloudTestStatus((prev) => ({
      ...prev,
      [pid]: { testing: true, msg: "Validating..." },
    }));
    try {
      if (!isTauri) {
        setCloudTestStatus((prev) => ({
          ...prev,
          [pid]: { testing: false, ok: true, kind: "ok", msg: "Preview mode ready" },
        }));
        return;
      }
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
        setApiKeyDraft("");
      }
      setCloudTestStatus((prev) => ({ ...prev, [pid]: uiState }));
    } catch (err) {
      setCloudTestStatus((prev) => ({
        ...prev,
        [pid]: { testing: false, ok: false, kind: "network_error", msg: String(err) },
      }));
    }
  };

  const handlePersistInference = async (patch: {
    temperature?: number;
    num_ctx?: number;
    max_tokens?: number;
    keep_alive?: string;
    allow_cloud_vision?: boolean;
    allow_cloud_vault?: boolean;
  }) => {
    if (!isTauri) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("update_inference_config", { params: patch });
      setParamSaveStatus("Saved to config.json");
      setTimeout(() => setParamSaveStatus(""), 2500);
    } catch (err) {
      setParamSaveStatus(`Save error: ${String(err)}`);
    }
  };

  const activeProviderMeta = CLOUD_PROVIDER_DEFS.find((p) => p.id === activeCloudProvider) || CLOUD_PROVIDER_DEFS[0];
  const activeTestState = cloudTestStatus[activeCloudProvider];
  const [showAdvancedTuning, setShowAdvancedTuning] = useState(false);

  return (
    <div className="page-container models-page">
      <div className="page-header-block">
        <h2 className="page-title">Models &amp; Cloud</h2>
        <p className="page-subtitle">
          Choose whether CAELUS runs privately on your PC or connects to optional cloud AI providers
        </p>
      </div>

      {errorMsg && (
        <div
          className="card-cockpit"
          style={{
            marginBottom: "16px",
            padding: "10px 14px",
            borderColor: "rgba(244, 63, 94, 0.4)",
            color: "#fda4af",
            fontSize: "12px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "12px",
          }}
        >
          <span>{errorMsg}</span>
          <button
            type="button"
            className="noir-btn-secondary"
            style={{ padding: "4px 10px", fontSize: "var(--text-xs)" }}
            onClick={() => setErrorMsg("")}
          >
            Dismiss
          </button>
        </div>
      )}

      {hwProfile && (
        <div className="card-cockpit" style={{ marginBottom: "16px", padding: "14px 18px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
            <div>
              <span className="card-badge">{hwProfile.label}</span>
              <div className="control-sub" style={{ marginTop: "6px" }}>
                Memory: <strong>{hwProfile.ram_total_gb} GB RAM</strong> ({hwProfile.ram_available_gb} GB free)
                {hwProfile.gpu_name ? ` · GPU: ${hwProfile.gpu_name} (${hwProfile.vram_total_gb} GB VRAM)` : " · CPU inference mode"}
              </div>
            </div>
            <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "#22d3ee" }}>
              Recommended: {hwProfile.recommended_model} ({Math.round(hwProfile.num_ctx / 1024)}K ctx)
            </div>
          </div>
          {hwProfile.vram_warning && (
            <div style={{ marginTop: "8px", fontSize: "12px", color: "#fbbf24" }}>
              ⚠ {hwProfile.vram_warning}
            </div>
          )}
        </div>
      )}

      {(resourceStatus || usageSummary) && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "14px", marginBottom: "16px" }}>
          {resourceStatus && (
            <div className="card-cockpit" style={{ padding: "14px 18px" }}>
              <div className="card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="card-badge">Resource governor</span>
                <span className="status-pill">{String(resourceStatus.pressure_level || "normal")}</span>
              </div>
              <div className="control-sub" style={{ marginTop: "6px" }}>
                RAM Used: <strong>{resourceStatus.ram_used_percent ?? 0}%</strong> ·
                VRAM Free: <strong>{resourceStatus.vram_free_gb ?? 0} / {resourceStatus.vram_total_gb ?? 0} GB</strong>
              </div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "8px", gap: "8px" }}>
                <span style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-secondary)" }}>
                  Resident GPU: {resourceStatus.active_gpu_model || ((resourceStatus.running_models || [])[0]?.name as string) || "idle"}
                </span>
                <button
                  type="button"
                  className="provider-action-btn"
                  disabled={unloadingModel}
                  onClick={async () => {
                    if (!isTauri) return;
                    setUnloadingModel(true);
                    setUnloadError("");
                    try {
                      const { invoke } = await import("@tauri-apps/api/core");
                      await invoke("unload_local_model", { model: selectedModel });
                      await refreshHardwareAndState();
                    } catch (err) {
                      setUnloadError(`Unload failed: ${String(err)}`);
                    } finally {
                      setUnloadingModel(false);
                    }
                  }}
                >
                  {unloadingModel ? "Unloading..." : "Unload VRAM"}
                </button>
              </div>
              {unloadError && (
                <div className="sub-caption" style={{ color: "#fb7185", marginTop: "6px" }}>
                  {unloadError}
                </div>
              )}
            </div>
          )}
          {usageSummary && (
            <div className="card-cockpit" style={{ padding: "14px 18px" }}>
              <div className="card-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="card-badge">Cost ledger (usage.db)</span>
                <span style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "#22d3ee" }}>
                  ${usageSummary.estimated_cost_usd.toFixed(4)}
                </span>
              </div>
              <div className="control-sub" style={{ marginTop: "6px" }}>
                Calls: <strong>{usageSummary.calls}</strong> · Prompt: <strong>{usageSummary.prompt_tokens}</strong> ·
                Completion: <strong>{usageSummary.completion_tokens}</strong>
              </div>
              <div style={{ fontFamily: "var(--font-ui)", fontSize: "var(--text-xs)", color: "var(--text-muted)", marginTop: "6px" }}>
                Cached tokens: {usageSummary.cached_tokens}
              </div>
            </div>
          )}
        </div>
      )}

      <div className="models-grid">
        <div className="card-cockpit policy-status-card">
          <div className="card-header">
            <span className="card-badge">Gateway policy</span>
            <span className={`status-pill ${isLocalOnly ? "local" : "hybrid"}`}>
              {activePolicy}
            </span>
          </div>

          <div className="policy-selector-section">
            <span className="section-label">Operational policy</span>
            <div className="policy-toggle-grid">
              <button
                className={`policy-toggle-btn ${activePolicy.toLowerCase() === "local_only" ? "active" : ""}`}
                onClick={() => handleSelectPolicy("local_only")}
              >
                <div className="policy-btn-top">
                  <span className="policy-glyph"><IconLock size={15} /></span>
                  <span className="policy-title">local_only</span>
                </div>
                <span className="policy-desc">
                  Strict zero-cloud invariant. Inference stays strictly on localhost.
                </span>
              </button>

              <button
                className={`policy-toggle-btn ${activePolicy.toLowerCase() === "auto_fallback" ? "active" : ""}`}
                onClick={() => handleSelectPolicy("auto_fallback")}
              >
                <div className="policy-btn-top">
                  <span className="policy-glyph"><IconSpark size={15} /></span>
                  <span className="policy-title">auto_fallback</span>
                </div>
                <span className="policy-desc">
                  Local-first execution with authenticated {activeProviderMeta.name} fallback on failure.
                </span>
              </button>

              <button
                className={`policy-toggle-btn ${activePolicy.toLowerCase() === "cloud_only" ? "active" : ""}`}
                onClick={() => handleSelectPolicy("cloud_only")}
              >
                <div className="policy-btn-top">
                  <span className="policy-glyph"><IconCloud size={15} /></span>
                  <span className="policy-title">cloud_only</span>
                </div>
                <span className="policy-desc">
                  Route directly to {activeProviderMeta.name} bypassing local hardware constraints.
                </span>
              </button>
            </div>
          </div>

          <div className="policy-spec-grid">
            <div className="policy-spec-item">
              <span className="spec-title">Active gateway policy</span>
              <span className="spec-val">{activePolicy}</span>
              <span className="spec-desc">Persisted in config &amp; enforced in daemon router</span>
            </div>

            <div className="policy-spec-item">
              <span className="spec-title">Cloud authorization</span>
              <span className={`spec-val ${isLocalOnly ? "text-emerald" : "text-amber"}`}>
                {isLocalOnly ? "Prohibited by policy" : `${activeProviderMeta.name} permitted`}
              </span>
              <label style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "6px", fontSize: "var(--text-xs)", cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={allowCloudVision}
                  onChange={(e) => {
                    const next = e.target.checked;
                    setAllowCloudVision(next);
                    void handlePersistInference({ allow_cloud_vision: next });
                  }}
                />
                <span>Permit cloud Vision screenshot upload</span>
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "6px", fontSize: "var(--text-xs)", cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={allowCloudVault}
                  onChange={(e) => {
                    const next = e.target.checked;
                    setAllowCloudVault(next);
                    void handlePersistInference({ allow_cloud_vault: next });
                  }}
                />
                <span>Permit sending Obsidian vault &amp; memory context to cloud (DLP)</span>
              </label>
            </div>
          </div>
        </div>

        <div className="card-cockpit providers-table-card">
          <div className="card-header">
            <span className="card-badge">Configured providers</span>
            <span className="card-subtitle">Local + Multi-Cloud</span>
          </div>

          <table className="providers-table">
            <thead>
              <tr>
                <th>Provider</th>
                <th>Model / Endpoint</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <strong>Ollama local engine</strong>
                  <div className="sub-caption">
                    Active: <span>{selectedModel}</span>
                  </div>
                  <div style={{ marginTop: "6px", display: "flex", gap: "6px", flexWrap: "wrap" }}>
                    <select
                      className="param-pill"
                      value={selectedModel}
                      onChange={(e) => void handleSelectModel(e.target.value)}
                      disabled={installedModels.length === 0}
                      style={{ maxWidth: "210px", padding: "5px 10px", fontSize: "var(--text-sm)" }}
                    >
                      {installedModels.length === 0 ? (
                        <option value={selectedModel}>{selectedModel} (Start Ollama)</option>
                      ) : (
                        installedModels.map((m) => <option key={m} value={m}>{m}</option>)
                      )}
                    </select>
                  </div>
                  <div style={{ marginTop: "8px", display: "flex", gap: "6px", alignItems: "center" }}>
                    <input
                      type="text"
                      value={pullModelInput}
                      onChange={(e) => setPullModelInput(e.target.value)}
                      placeholder="Pull tag (e.g. qwen2.5:7b)"
                      className="onboarding-input"
                      style={{ padding: "5px 8px", fontSize: "var(--text-sm)", maxWidth: "180px" }}
                    />
                    <button
                      className="provider-action-btn"
                      disabled={pullingModel}
                      onClick={() => void handlePullModel()}
                    >
                      {pullingModel ? "Pulling..." : "Pull"}
                    </button>
                  </div>
                  {pullStatusText && (
                    <div style={{ fontSize: "var(--text-xs)", color: "#22d3ee", marginTop: "4px" }}>
                      {pullStatusText}{pullPercent !== null ? ` (${pullPercent}%)` : ""}
                    </div>
                  )}
                </td>
                <td>Configured Ollama</td>
                <td>
                  {ollamaResult.status === "online" ? (
                    <span className="status-badge operational tabular-nums">
                      Online{ollamaResult.latencyMs !== undefined ? ` (${ollamaResult.latencyMs} ms)` : ""}
                    </span>
                  ) : ollamaResult.status === "offline" ? (
                    <span className="status-badge error">Offline</span>
                  ) : (
                    <span className="status-badge partial">Checking</span>
                  )}
                </td>
                <td>
                  <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                    <button
                      className="provider-action-btn"
                      disabled={ollamaResult.testing}
                      onClick={() => {
                        void handleTestOllama();
                        void refreshOllamaModels();
                      }}
                    >
                      {ollamaResult.testing ? "Pinging" : "Test"}
                    </button>
                    <button
                      className="provider-action-btn"
                      disabled={startingOllama || ollamaResult.status === "online"}
                      onClick={() => void handleStartOllama()}
                    >
                      {startingOllama ? "Starting..." : ollamaResult.status === "online" ? "Running" : "Start Ollama"}
                    </button>
                  </div>
                  {ollamaResult.message && <div className="provider-test-sub">{ollamaResult.message}</div>}
                </td>
              </tr>

              <tr>
                <td colSpan={4}>
                  <div style={{ display: "flex", flexDirection: "column", gap: "10px", paddingTop: "6px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                      <strong>Cloud API Provider</strong>
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                        {CLOUD_PROVIDER_DEFS.map((p) => (
                          <button
                            key={p.id}
                            type="button"
                            className={`param-pill ${activeCloudProvider === p.id ? "active" : ""}`}
                            onClick={() => {
                              setActiveCloudProvider(p.id);
                              setApiKeyDraft("");
                            }}
                          >
                            {p.name} {formatProviderTabBadge(configuredMap[p.id], cloudTestStatus[p.id])}
                          </button>
                        ))}
                      </div>
                    </div>

                    {activeCloudProvider === "freellmapi" && (
                      <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                        <span className="sub-caption" style={{ minWidth: "85px" }}>Endpoint URL</span>
                        <input
                          type="text"
                          value={freeLlmBaseUrl}
                          onChange={(e) => setFreeLlmBaseUrl(e.target.value)}
                          placeholder="http://localhost:3001/v1"
                          className="onboarding-input"
                        />
                      </div>
                    )}

                    <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" }}>
                      <input
                        type="password"
                        value={apiKeyDraft}
                        onChange={(e) => setApiKeyDraft(e.target.value)}
                        placeholder={
                          configuredMap[activeCloudProvider]
                            ? `${activeProviderMeta.name} key stored in Keyring (enter to update)`
                            : `Enter ${activeProviderMeta.name} API key (${activeProviderMeta.placeholderKey})`
                        }
                        className="onboarding-input"
                        style={{ flex: 2, minWidth: "220px" }}
                      />
                      <input
                        type="text"
                        value={cloudModels[activeCloudProvider] ?? activeProviderMeta.defaultModel}
                        onChange={(e) =>
                          setCloudModels((prev) => ({ ...prev, [activeCloudProvider]: e.target.value }))
                        }
                        placeholder={activeProviderMeta.defaultModel}
                        className="onboarding-input"
                        style={{ flex: 1, minWidth: "180px" }}
                      />
                      <button
                        className="provider-action-btn"
                        disabled={activeTestState?.testing}
                        onClick={() => void handleSaveAndTestCloud()}
                      >
                        {activeTestState?.testing ? "Testing..." : "Save & Test"}
                      </button>
                    </div>

                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: "8px", fontSize: "var(--text-xs)" }}>
                      <span style={{ color: "var(--text-muted)" }}>
                        Host: {activeCloudProvider === "freellmapi" ? freeLlmBaseUrl : activeProviderMeta.hostLabel}
                        {configuredMap[activeCloudProvider] ? " · Keyring: Configured" : " · Keyring: Not set"}
                      </span>
                      {activeTestState?.msg && (
                        <span
                          role="status"
                          style={{
                            color: activeTestState.ok === true ? "#2dd4bf" : activeTestState.ok === false ? "#fb7185" : "var(--text-muted)",
                            wordBreak: "break-word",
                          }}
                        >
                          {activeTestState.msg}
                        </span>
                      )}
                    </div>

                    {shouldShowLocalOnlyCloudWarning(activePolicy, activeTestState) && (
                      <div
                        role="alert"
                        style={{
                          marginTop: "4px",
                          padding: "10px 12px",
                          borderRadius: "8px",
                          border: "1px solid rgba(251, 191, 36, 0.45)",
                          background: "rgba(120, 53, 15, 0.22)",
                          display: "flex",
                          flexDirection: "column",
                          gap: "8px",
                          fontSize: "12px",
                          color: "#fde68a",
                        }}
                      >
                        <span>
                          Connected, but Routing Policy is currently Local Only — chat will not use this Cloud API until you switch.
                        </span>
                        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className="provider-action-btn"
                            onClick={() => void commitPolicyChange("auto_fallback")}
                          >
                            Switch to Hybrid (Auto Fallback)
                          </button>
                          <button
                            type="button"
                            className="provider-action-btn"
                            onClick={() => void commitPolicyChange("cloud_only")}
                          >
                            Switch to Cloud Only
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </td>
              </tr>
            </tbody>
          </table>

          <div className="model-params-card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
              <div>
                <span className="section-label">Advanced model tuning</span>
                <div style={{ fontSize: "12px", color: "var(--text-muted)", marginTop: "2px" }}>
                  Optional controls for creativity, memory length, and reply size
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                {paramSaveStatus && (
                  <span style={{ fontSize: "var(--text-xs)", color: "#2dd4bf" }}>
                    {paramSaveStatus}
                  </span>
                )}
                <button
                  type="button"
                  className="provider-action-btn"
                  onClick={() => setShowAdvancedTuning((v) => !v)}
                >
                  {showAdvancedTuning ? "Hide Advanced" : "Show Advanced"}
                </button>
              </div>
            </div>
            {showAdvancedTuning && (
            <div className="params-control-row" style={{ marginTop: "14px" }}>
              <div className="param-slider-group">
                <div className="param-label-row">
                  <span>Creativity (Temperature)</span>
                  <span className="text-cyan tabular-nums">{temperature.toFixed(2)}</span>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={temperature}
                  onChange={(e) => {
                    const val = parseFloat(e.target.value);
                    setTemperature(val);
                  }}
                  onMouseUp={() => void handlePersistInference({ temperature })}
                  onTouchEnd={() => void handlePersistInference({ temperature })}
                  className="caelus-range-slider"
                />
              </div>

              <div className="param-select-group">
                <span className="param-title">Chat memory size</span>
                <div className="param-pill-row">
                  {["4K", "8K", "16K", "32K"].map((ctx) => (
                    <button
                      key={ctx}
                      className={`param-pill ${contextWindow === ctx ? "active" : ""}`}
                      onClick={() => {
                        setContextWindow(ctx);
                        void handlePersistInference({ num_ctx: CTX_MAP[ctx] || 4096 });
                      }}
                    >
                      {ctx}
                    </button>
                  ))}
                </div>
              </div>

              <div className="param-select-group">
                <span className="param-title">Max reply length</span>
                <div className="param-pill-row">
                  {[1024, 2048, 4096, 8192].map((tok) => (
                    <button
                      key={tok}
                      className={`param-pill tabular-nums ${maxTokens === tok ? "active" : ""}`}
                      onClick={() => {
                        setMaxTokens(tok);
                        void handlePersistInference({ max_tokens: tok });
                      }}
                    >
                      {tok}
                    </button>
                  ))}
                </div>
              </div>

              <div className="param-select-group">
                <span className="param-title">Model residency (keep_alive)</span>
                <div className="param-pill-row">
                  {[
                    { label: "5m", value: "5m" },
                    { label: "15m", value: "15m" },
                    { label: "30m", value: "30m" },
                    { label: "Never unload", value: "-1" },
                  ].map((opt) => (
                    <button
                      key={opt.value}
                      className={`param-pill ${keepAlive === opt.value ? "active" : ""}`}
                      onClick={() => {
                        setKeepAlive(opt.value);
                        void handlePersistInference({ keep_alive: opt.value });
                      }}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="param-select-group" style={{ gridColumn: "1 / -1" }}>
                <span className="param-title">Specialist role model overrides</span>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "8px", marginTop: "6px" }}>
                  {(["companion", "scholar", "architect", "advisor"] as const).map((rId) => (
                    <div key={rId} style={{ display: "flex", gap: "6px", alignItems: "center" }}>
                      <span style={{ fontSize: "var(--text-xs)", fontWeight: 500, minWidth: "74px" }}>{rId.charAt(0).toUpperCase() + rId.slice(1)}</span>
                      <input
                        type="text"
                        className="onboarding-input"
                        style={{ padding: "5px 8px", fontSize: "var(--text-sm)" }}
                        placeholder="default model"
                        value={roleModels[rId] || ""}
                        onChange={(e) => setRoleModels((prev) => ({ ...prev, [rId]: e.target.value }))}
                        onBlur={async (e) => {
                          if (!isTauri) return;
                          try {
                            const { invoke } = await import("@tauri-apps/api/core");
                            await invoke("set_role_model", { roleId: rId, model: e.target.value.trim() || null });
                            setParamSaveStatus(`Saved ${rId} model override`);
                          } catch (err) {
                            setParamSaveStatus(`Failed saving ${rId} model: ${String(err)}`);
                          }
                        }}
                      />
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
          </div>
        </div>
      </div>

      {/* Explicit Cloud Consent Modal */}
      {pendingConsentPolicy && (
        <div className="onboarding-overlay" style={{ zIndex: 1200 }}>
          <div className="card-cockpit" style={{ maxWidth: "480px", padding: "24px" }}>
            <span className="card-badge">Cloud Permission</span>
            <h3 className="page-title" style={{ marginTop: "10px", fontSize: "var(--text-heading)" }}>
              Allow {pendingConsentPolicy === "cloud_only" ? "Cloud-Only" : "Auto-Fallback"} AI?
            </h3>
            <p className="page-subtitle" style={{ marginTop: "8px", lineHeight: 1.5 }}>
              Switching to this mode lets CAELUS send your messages to{" "}
              <strong>{activeProviderMeta.name}</strong> when needed. Cloud replies are always marked
              with a Cloud badge.
            </p>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: "10px", marginTop: "18px" }}>
              <button
                type="button"
                className="provider-action-btn"
                onClick={() => setPendingConsentPolicy(null)}
              >
                Keep Local Only
              </button>
              <button
                type="button"
                className="ribbon-action-btn"
                onClick={() => {
                  const chosen = pendingConsentPolicy;
                  setPendingConsentPolicy(null);
                  void commitPolicyChange(chosen);
                }}
              >
                Confirm & Enable
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
