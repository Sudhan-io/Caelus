/**
 * CAELUS — Models & Gateway Policies Viewport
 */

import React, { useState, useEffect } from "react";
import { IconLock, IconSpark, IconCloud } from "../../ui/Icons";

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

export const ModelsPage: React.FC<ModelsPageProps> = ({
  gatewayPolicy,
  onUpdateGatewayPolicy,
}) => {
  const [localPolicy, setLocalPolicy] = useState(gatewayPolicy);
  const activePolicy = onUpdateGatewayPolicy ? gatewayPolicy : localPolicy;
  const isLocalOnly = activePolicy.toLowerCase() === "local_only";

  const [ollamaResult, setOllamaResult] = useState<ProviderTestResult>({
    testing: false,
    status: "idle",
  });
  const [openRouterResult, setOpenRouterResult] = useState<ProviderTestResult>({
    testing: false,
    status: "idle",
  });

  const [temperature, setTemperature] = useState(0.2);
  const [contextWindow, setContextWindow] = useState("8K");
  const [maxTokens, setMaxTokens] = useState(2048);
  const [installedModels, setInstalledModels] = useState<string[]>([]);
  const [selectedModel, setSelectedModel] = useState<string>("llama3.2:3b");
  const [startingOllama, setStartingOllama] = useState(false);

  const refreshOllamaModels = async () => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const active = await invoke<string>("get_local_model");
      if (active) setSelectedModel(active);
      const models = await invoke<string[]>("list_ollama_models");
      setInstalledModels(models);
      if (models.length > 0 && !models.includes(active)) {
        setSelectedModel(models[0]);
      }
      setOllamaResult((prev) => ({ ...prev, status: "online", message: `${models.length} model(s) ready` }));
    } catch {
      setOllamaResult((prev) => ({ ...prev, status: "offline" }));
    }
  };

  useEffect(() => {
    refreshOllamaModels();
  }, []);

  const handleStartOllama = async () => {
    setStartingOllama(true);
    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ status: string; message?: string }>("start_ollama");
        if (res.status === "online") {
          await refreshOllamaModels();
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

  const handleSelectModel = async (model: string) => {
    setSelectedModel(model);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke<string>("set_local_model", { model });
        setOllamaResult((prev) => ({ ...prev, message: `Active model: ${model}` }));
      } catch (err) {
        console.warn("Failed to set local model:", err);
      }
    }
  };

  const handleSelectPolicy = (newPolicy: string) => {
    setLocalPolicy(newPolicy);
    if (onUpdateGatewayPolicy) {
      onUpdateGatewayPolicy(newPolicy);
    }
    try {
      localStorage.setItem("caelus_gateway_policy", newPolicy);
    } catch {}
  };

  const handleTestOllama = async () => {
    setOllamaResult({ testing: true, status: "idle" });
    const startTime = performance.now();

    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ status: string; latency_ms?: number; message?: string }>(
          "check_provider_status",
          { url: "http://127.0.0.1:11434" }
        );
        const elapsed = Math.round(res.latency_ms ?? (performance.now() - startTime));
        const isOnline = res.status === "online";
        setOllamaResult({
          testing: false,
          status: isOnline ? "online" : "offline",
          latencyMs: elapsed,
          message: isOnline ? "Ollama responding" : (res.message || "Endpoint unreachable"),
          checkedAt: new Date().toLocaleTimeString(),
        });
      } else {
        await new Promise((r) => setTimeout(r, 420));
        setOllamaResult({
          testing: false,
          status: "online",
          latencyMs: 14,
          message: "Ollama local engine online (simulated)",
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

  const handleTestOpenRouter = async () => {
    if (isLocalOnly) {
      setOpenRouterResult({
        testing: false,
        status: "offline",
        message: "Blocked by local_only invariant",
        checkedAt: new Date().toLocaleTimeString(),
      });
      return;
    }

    setOpenRouterResult({ testing: true, status: "idle" });
    const startTime = performance.now();

    try {
      if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
        const { invoke } = await import("@tauri-apps/api/core");
        const res = await invoke<{ status: string; latency_ms?: number; message?: string }>(
          "check_provider_status",
          { url: "https://openrouter.ai/api/v1/models" }
        );
        const elapsed = Math.round(res.latency_ms ?? (performance.now() - startTime));
        const isConfigured = res.status === "online" || res.status === "configured";
        setOpenRouterResult({
          testing: false,
          status: isConfigured ? "online" : "offline",
          latencyMs: elapsed,
          message:
            res.status === "online"
              ? "Cloud gateway reachable"
              : res.status === "configured"
              ? "Cloud endpoint configured (active when API key set)"
              : "Cloud timeout",
          checkedAt: new Date().toLocaleTimeString(),
        });
      } else {
        await new Promise((r) => setTimeout(r, 550));
        setOpenRouterResult({
          testing: false,
          status: "online",
          latencyMs: 78,
          message: "OpenRouter gateway reachable (simulated)",
          checkedAt: new Date().toLocaleTimeString(),
        });
      }
    } catch (err) {
      setOpenRouterResult({
        testing: false,
        status: "offline",
        latencyMs: Math.round(performance.now() - startTime),
        message: String(err),
        checkedAt: new Date().toLocaleTimeString(),
      });
    }
  };

  return (
    <div className="page-container models-page">
      <div className="page-header-block">
        <h2 className="page-title">Model gateway and routing policies</h2>
        <p className="page-subtitle">
          Configure local inference providers and inspect strict local-first routing invariants
        </p>
      </div>

      <div className="models-grid">
        <div className="card-cockpit policy-status-card">
          <div className="card-header">
            <span className="card-badge">Gateway policy</span>
            <span className={`status-pill font-mono ${isLocalOnly ? "local" : "hybrid"}`}>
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
                  <span className="policy-title font-mono">local_only</span>
                </div>
                <span className="policy-desc">
                  Strict zero-cloud invariant. Sockets restricted to 127.0.0.1 loopback.
                </span>
              </button>

              <button
                className={`policy-toggle-btn ${activePolicy.toLowerCase() === "auto_fallback" ? "active" : ""}`}
                onClick={() => handleSelectPolicy("auto_fallback")}
              >
                <div className="policy-btn-top">
                  <span className="policy-glyph"><IconSpark size={15} /></span>
                  <span className="policy-title font-mono">auto_fallback</span>
                </div>
                <span className="policy-desc">
                  Local-first execution with authenticated cloud fallback on failure.
                </span>
              </button>

              <button
                className={`policy-toggle-btn ${activePolicy.toLowerCase() === "cloud_only" ? "active" : ""}`}
                onClick={() => handleSelectPolicy("cloud_only")}
              >
                <div className="policy-btn-top">
                  <span className="policy-glyph"><IconCloud size={15} /></span>
                  <span className="policy-title font-mono">cloud_only</span>
                </div>
                <span className="policy-desc">
                  Direct remote orchestration bypassing local hardware constraints.
                </span>
              </button>
            </div>
          </div>

          <div className="policy-spec-grid">
            <div className="policy-spec-item">
              <span className="spec-title">Active gateway policy</span>
              <span className="spec-val font-mono">{activePolicy}</span>
              <span className="spec-desc">Enforced via Win32 Named Pipe router</span>
            </div>

            <div className="policy-spec-item">
              <span className="spec-title">Cloud authorization</span>
              <span className={`spec-val ${isLocalOnly ? "text-emerald" : "text-amber"}`}>
                {isLocalOnly ? "Prohibited by policy" : "Fallback permitted"}
              </span>
              <span className="spec-desc">
                {isLocalOnly ? "Cloud endpoints rejected at router layer" : "Allowed on local inference failure"}
              </span>
            </div>

            <div className="policy-spec-item">
              <span className="spec-title">Loopback boundary</span>
              <span className="spec-val text-emerald font-mono">127.0.0.1</span>
              <span className="spec-desc">Kernel-level local socket quarantine</span>
            </div>
          </div>
        </div>

        <div className="card-cockpit providers-table-card">
          <div className="card-header">
            <span className="card-badge">Configured providers</span>
            <span className="card-subtitle">Inference endpoints</span>
          </div>

          <table className="providers-table">
            <thead>
              <tr>
                <th>Provider</th>
                <th>Target host</th>
                <th>Priority</th>
                <th>Status</th>
                <th>Diagnostics</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <strong>Ollama local engine</strong>
                  <div className="sub-caption">
                    Active: <span className="font-mono">{selectedModel}</span>
                  </div>
                  <div style={{ marginTop: "6px" }}>
                    <select
                      className="param-pill font-mono"
                      value={selectedModel}
                      onChange={(e) => handleSelectModel(e.target.value)}
                      disabled={installedModels.length === 0}
                      style={{ maxWidth: "220px", padding: "4px 8px" }}
                      title="Choose installed local Ollama model"
                    >
                      {installedModels.length === 0 ? (
                        <option value={selectedModel}>{selectedModel} (Start Ollama to load)</option>
                      ) : (
                        installedModels.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))
                      )}
                    </select>
                  </div>
                </td>
                <td className="font-mono">http://127.0.0.1:11434</td>
                <td>Primary (1)</td>
                <td>
                  {ollamaResult.status === "online" ? (
                    <span className="status-badge operational tabular-nums">
                      Online{ollamaResult.latencyMs !== undefined ? ` (${ollamaResult.latencyMs} ms)` : ""}
                    </span>
                  ) : ollamaResult.status === "offline" ? (
                    <span className="status-badge error">Quiescent</span>
                  ) : (
                    <span className="status-badge operational">Configured</span>
                  )}
                </td>
                <td>
                  <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                    <button
                      className="provider-action-btn"
                      disabled={ollamaResult.testing}
                      onClick={() => {
                        handleTestOllama();
                        refreshOllamaModels();
                      }}
                    >
                      {ollamaResult.testing ? "Pinging" : "Test"}
                    </button>
                    <button
                      className="provider-action-btn"
                      disabled={startingOllama || ollamaResult.status === "online"}
                      onClick={handleStartOllama}
                      title="Launch local Ollama server"
                    >
                      {startingOllama ? "Starting..." : ollamaResult.status === "online" ? "Running" : "Start Ollama"}
                    </button>
                  </div>
                  {ollamaResult.message && (
                    <div className="provider-test-sub">{ollamaResult.message}</div>
                  )}
                </td>
              </tr>

              <tr>
                <td>
                  <strong>OpenRouter fallback</strong>
                  <div className="sub-caption">Claude 3.5 Sonnet / GPT-4o</div>
                </td>
                <td className="font-mono">api.openrouter.ai</td>
                <td>Secondary (2)</td>
                <td>
                  {isLocalOnly ? (
                    <span className="status-badge planned">Locked</span>
                  ) : openRouterResult.status === "online" ? (
                    <span className="status-badge operational tabular-nums">
                      Reachable ({openRouterResult.latencyMs} ms)
                    </span>
                  ) : openRouterResult.status === "offline" ? (
                    <span className="status-badge error">Timeout</span>
                  ) : (
                    <span className="status-badge partial">Standby</span>
                  )}
                </td>
                <td>
                  <button
                    className="provider-action-btn"
                    disabled={openRouterResult.testing || isLocalOnly}
                    onClick={handleTestOpenRouter}
                    title={isLocalOnly ? "Prohibited in local_only" : "Test endpoint reachability"}
                  >
                    {openRouterResult.testing ? "Pinging" : "Test connectivity"}
                  </button>
                  {openRouterResult.message && (
                    <div className="provider-test-sub">{openRouterResult.message}</div>
                  )}
                </td>
              </tr>
            </tbody>
          </table>

          <div className="model-params-card">
            <span className="section-label">Runtime inference parameters</span>
            <div className="params-control-row">
              <div className="param-slider-group">
                <div className="param-label-row">
                  <span>Temperature</span>
                  <span className="font-mono text-cyan tabular-nums">{temperature.toFixed(2)}</span>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={temperature}
                  onChange={(e) => setTemperature(parseFloat(e.target.value))}
                  className="caelus-range-slider"
                />
              </div>

              <div className="param-select-group">
                <span className="param-title">Context window</span>
                <div className="param-pill-row">
                  {["4K", "8K", "16K", "32K"].map((ctx) => (
                    <button
                      key={ctx}
                      className={`param-pill ${contextWindow === ctx ? "active" : ""}`}
                      onClick={() => setContextWindow(ctx)}
                    >
                      {ctx}
                    </button>
                  ))}
                </div>
              </div>

              <div className="param-select-group">
                <span className="param-title">Max tokens</span>
                <div className="param-pill-row">
                  {[1024, 2048, 4096].map((tok) => (
                    <button
                      key={tok}
                      className={`param-pill tabular-nums ${maxTokens === tok ? "active" : ""}`}
                      onClick={() => setMaxTokens(tok)}
                    >
                      {tok}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
