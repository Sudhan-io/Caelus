import React, { useState, useEffect } from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../../characters/CelestialCharacters";

interface SettingsPageProps {
  userSid: string;
  selectedFamily: CharacterFamily;
  onSelectFamily: (f: CharacterFamily) => void;
  companionOpacity: number;
  onChangeOpacity: (opacity: number) => void;
  animationIntensity: "minimal" | "balanced" | "cinematic";
  onChangeIntensity: (val: "minimal" | "balanced" | "cinematic") => void;
}

export const SettingsPage: React.FC<SettingsPageProps> = ({
  userSid,
  selectedFamily,
  onSelectFamily,
  companionOpacity,
  onChangeOpacity,
  animationIntensity,
  onChangeIntensity,
}) => {
  const [summonHotkey, setSummonHotkey] = useState("ctrl+space");
  const [cycleHotkey, setCycleHotkey] = useState("alt+shift+c");
  const [hotkeyStatus, setHotkeyStatus] = useState<string>("");

  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/core").then(async ({ invoke }) => {
        try {
          const hk = await invoke<{ summon_hotkey: string; cycle_hotkey: string }>("get_hotkeys");
          if (hk.summon_hotkey) setSummonHotkey(hk.summon_hotkey);
          if (hk.cycle_hotkey) setCycleHotkey(hk.cycle_hotkey);
        } catch {}
      });
    }
  }, []);

  const handleChangeSummonHotkey = async (nextKey: string) => {
    setSummonHotkey(nextKey);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_summon_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Summon hotkey saved: ${nextKey.toUpperCase()}`);
      } catch (err) {
        setHotkeyStatus(String(err));
      }
    }
  };

  const handleChangeCycleHotkey = async (nextKey: string) => {
    setCycleHotkey(nextKey);
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("set_cycle_hotkey", { hotkey: nextKey });
        setHotkeyStatus(`Cycle companion hotkey saved: ${nextKey.toUpperCase()}`);
      } catch (err) {
        setHotkeyStatus(String(err));
      }
    }
  };

  return (
    <div className="page-container settings-page">
      <div className="page-header-block">
        <h2 className="page-title">Platform and companion configuration</h2>
        <p className="page-subtitle">
          Configure desktop presentation, hotkey preferences, and visual fidelity
        </p>
      </div>

      <div className="settings-cards-stack">
        <div className="card-cockpit setting-group-card">
          <div className="card-header">
            <span className="card-badge">Companion presentation</span>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Global summon hotkey</span>
              <span className="control-sub">Keyboard shortcut to reveal or hide the floating companion</span>
            </div>
            <div className="control-widget">
              <select
                className="hotkey-display font-mono"
                value={summonHotkey}
                onChange={(e) => handleChangeSummonHotkey(e.target.value)}
                style={{ cursor: "pointer" }}
              >
                <option value="ctrl+space">Ctrl + Space</option>
                <option value="ctrl+shift+c">Ctrl + Shift + C</option>
                <option value="alt+space">Alt + Space</option>
                <option value="ctrl+alt+space">Ctrl + Alt + Space</option>
              </select>
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Cycle companion hotkey</span>
              <span className="control-sub">
                Switch between Satura, Thena, Luna, and Orbita (also Ctrl+Tab inside companion window)
                {hotkeyStatus ? ` · ${hotkeyStatus}` : ""}
              </span>
            </div>
            <div className="control-widget">
              <select
                className="hotkey-display font-mono"
                value={cycleHotkey}
                onChange={(e) => handleChangeCycleHotkey(e.target.value)}
                style={{ cursor: "pointer" }}
              >
                <option value="alt+shift+c">Alt + Shift + C</option>
                <option value="ctrl+alt+c">Ctrl + Alt + C</option>
                <option value="ctrl+shift+n">Ctrl + Shift + N</option>
              </select>
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Idle window opacity</span>
              <span className="control-sub">Transparency of the floating companion when idle ({companionOpacity}%)</span>
            </div>
            <div className="control-widget">
              <input
                type="range"
                min="30"
                max="100"
                value={companionOpacity}
                onChange={(e) => onChangeOpacity(Number(e.target.value))}
                className="opacity-slider"
              />
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Animation fidelity</span>
              <span className="control-sub">Motion density and 3D orbital particle count</span>
            </div>
            <div className="control-widget">
              <div className="segmented-selector">
                {(["minimal", "balanced", "cinematic"] as const).map((lvl) => (
                  <button
                    key={lvl}
                    className={`seg-btn ${animationIntensity === lvl ? "active" : ""}`}
                    onClick={() => onChangeIntensity(lvl)}
                  >
                    {lvl.charAt(0).toUpperCase() + lvl.slice(1)}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Active celestial companion</span>
              <span className="control-sub">Select the 3D holographic companion family</span>
            </div>
            <div className="control-widget">
              <div className="segmented-selector">
                {(["satura", "luna", "orbita", "thena"] as const).map((fam) => (
                  <button
                    key={fam}
                    className={`seg-btn ${selectedFamily === fam ? "active" : ""}`}
                    onClick={() => onSelectFamily(fam)}
                  >
                    {fam.charAt(0).toUpperCase() + fam.slice(1)}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Live Family Avatar Preview */}
          <div className="family-live-preview-card">
            <div className="preview-canvas-box">
              {selectedFamily === "satura" && <SaturaCharacter size={104} interactive={true} />}
              {selectedFamily === "luna" && <LunaCharacter size={104} interactive={true} />}
              {selectedFamily === "orbita" && <OrbitaCharacter size={104} interactive={true} />}
              {selectedFamily === "thena" && <ThenaCharacter size={104} interactive={true} />}
            </div>
            <div className="preview-info-box">
              <span className="preview-fam-title">
                {selectedFamily === "satura" && "Satura — 3D Saturnian particle sphere and rings"}
                {selectedFamily === "luna" && "Luna — 3D prolate lunar ellipsoid and crescent halo"}
                {selectedFamily === "orbita" && "Orbita — 3D mechanical gyroscopic orrery and singularity"}
                {selectedFamily === "thena" && "Thena — 3D holographic feminine maiden and seraphic ribbons"}
              </span>
              <p className="preview-fam-desc">
                {selectedFamily === "satura" &&
                  "Planetary AI core with 3D Fibonacci golden-spiral particle nodes, concentric Cassini-division orbital rings, and dynamic acoustic wave tracking."}
                {selectedFamily === "luna" &&
                  "Living prolate lunar entity with 3D geodesic meridian ribs, Fibonacci ellipsoid particles, and a counter-rotating crescent-phase stardust halo."}
                {selectedFamily === "orbita" &&
                  "3D Fibonacci particle singularity surrounded by triple concentric articulating gimbal rings with unified depth-sorted occlusion."}
                {selectedFamily === "thena" &&
                  "Sculpted 3D feminine silhouette with flowing celestial hair, almond eyes with Poisson blinking, orbiting starlight tiara, and helical silk ribbons."}
              </p>
            </div>
          </div>
        </div>

        {/* Identity & Process Token */}
        <div className="card-cockpit setting-group-card">
          <div className="card-header">
            <span className="card-badge">Authenticated identity</span>
          </div>

          <div className="setting-control-row">
            <div className="control-label-box">
              <span className="control-name">Win32 process user SID</span>
              <span className="control-sub">Resolved directly via OpenProcessToken and GetTokenInformation</span>
            </div>
            <div className="control-widget">
              <span className="font-mono sid-badge">{userSid || "Resolving"}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
