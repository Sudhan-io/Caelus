/**
 * CAELUS — ORBITA: 3D Holographic Mechanical Gyroscopic Orrery & Singularity Core
 *
 * Implements a true 3D volumetric mechanical celestial entity matching Satura's depth:
 * - 3D Fibonacci particle singularity core (150 nodes) with acoustic pulse deformation
 * - Triple concentric 3D articulating gimbal rings with unified Z-depth sorting
 * - Perspective projection with interactive 3D mouse gaze tilt
 * - Embedded vernier joint LEDs and graduated 32-tick outer azimuth dial
 * - Rotating laser diagnostic rangefinder sweep with blooming lead photon flare
 */

import React, { useRef, useEffect } from "react";
import {
  createCanvasVisibilityController,
  getGlowSprite,
  getQuantizedRgba,
  getTargetFrameIntervalMs,
  sortByZInPlace,
} from "../canvasPerf";

export interface OrbitaGimbalCanvasProps {
  size?: number;
  state?: string;
  isStreaming?: boolean;
  interactive?: boolean;
  entryKey?: number;
  className?: string;
  onClick?: () => void;
  onDoubleClick?: () => void;
  onMouseDown?: (e: React.MouseEvent<HTMLCanvasElement>) => void;
}

interface CorePoint {
  x: number;
  y: number;
  z: number;
}

interface GimbalSpec {
  radiusMult: number;
  tiltX: number;
  tiltZ: number;
  speed: number;
  nodeCount: number;
  thickness: number;
}

function generateCorePoints(count: number): CorePoint[] {
  const pts: CorePoint[] = [];
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = 1 - (2 * (i + 0.5)) / count;
    const radAtY = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = i * goldenAngle;
    pts.push({
      x: Math.cos(theta) * radAtY,
      y,
      z: Math.sin(theta) * radAtY,
    });
  }
  return pts;
}

const CORE_DEFAULT = generateCorePoints(150);
const CORE_COMPACT = generateCorePoints(95);

export const OrbitaGimbalCanvas: React.FC<OrbitaGimbalCanvasProps> = ({
  size = 80,
  state = "IDLE",
  isStreaming = false,
  interactive = false,
  entryKey = 0,
  className = "",
  onClick,
  onDoubleClick,
  onMouseDown,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const mouseRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const isHoveredRef = useRef(false);
  const stateRef = useRef(state);
  const isStreamingRef = useRef(isStreaming);
  stateRef.current = state;
  isStreamingRef.current = isStreaming;

  // Assigned on first visible rAF frame so entry animation never starts before window appears or gets negative elapsed time.
  const mountTimeRef = useRef<number | null>(null);

  useEffect(() => {
    mountTimeRef.current = null;
  }, [entryKey]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;

    let animId = 0;
    let lastTime = performance.now();
    let lastDrawTime = 0;
    let gazeX = 0;
    let gazeY = 0;
    let coreSpin = 0;
    const ringAngles = [0, 0, 0];

    const corePoints = size < 70 ? CORE_COMPACT : CORE_DEFAULT;
    const cx = (size * dpr) / 2;
    const cy = (size * dpr) / 2;
    const coreRadius = size * 0.145 * dpr;
    const focalLength = coreRadius * 11.0;

    const gimbals: GimbalSpec[] = [
      { radiusMult: 2.35, tiltX: 0.24, tiltZ: 0.12, speed: 0.72, nodeCount: 16, thickness: 2.2 },
      { radiusMult: 1.88, tiltX: 0.78, tiltZ: -0.45, speed: -1.05, nodeCount: 12, thickness: 1.8 },
      { radiusMult: 1.42, tiltX: 1.28, tiltZ: 0.58, speed: 1.45, nodeCount: 8, thickness: 1.4 },
    ];

    interface RenderItem {
      kind: "point" | "segment";
      z: number;
      x: number;
      y: number;
      x2: number;
      y2: number;
      size: number;
      color: string;
      alpha: number;
      glow: boolean;
    }

    const SEGMENTS = 48;
    const gimbalItemCount = gimbals.reduce((acc, g) => acc + SEGMENTS + g.nodeCount, 0);
    const totalItems = corePoints.length + gimbalItemCount;
    const itemsPool: RenderItem[] = Array.from({ length: totalItems }, () => ({
      kind: "point",
      z: 0,
      x: 0,
      y: 0,
      x2: 0,
      y2: 0,
      size: 1,
      color: "#fbbf24",
      alpha: 1,
      glow: false,
    }));

    let visCtrl: ReturnType<typeof createCanvasVisibilityController>;

    const scheduleFrame = () => {
      if (animId === 0 && visCtrl.isVisible()) {
        lastTime = performance.now();
        animId = requestAnimationFrame(render);
      }
    };

    const render = (now: number) => {
      animId = 0;
      if (!visCtrl.isVisible()) return;

      if (mountTimeRef.current === null) {
        mountTimeRef.current = now;
      }

      const curState = stateRef.current;
      const curStreaming = isStreamingRef.current;
      const entryElapsed = Math.max(0, (now - mountTimeRef.current) / 1000);
      const isEntryActive = entryElapsed < 1.15;

      const targetInterval = getTargetFrameIntervalMs(
        curState,
        curStreaming,
        isHoveredRef.current,
        isEntryActive
      );
      if (lastDrawTime !== 0 && now - lastDrawTime < targetInterval - 1.5) {
        animId = requestAnimationFrame(render);
        return;
      }
      lastDrawTime = now;

      const dt = Math.max(0, Math.min(0.08, (now - lastTime) / 1000));
      lastTime = now;
      const t = now * 0.001;

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // Sci-Fi Gyroscopic Lock-in Entry (1.1s)
      const entryRaw = Math.max(0, Math.min(1, entryElapsed / 1.1));
      const entryEase = 1 - Math.pow(1 - entryRaw, 3);

      // State-reactive multipliers & multi-spectral stellar core palette
      // Orbita's core always shines like a star (reddish-yellow-blue) fueling the rings!
      let speedMult = 1.0;
      const starCenter = "#fffbeb"; // White-hot stellar center
      let starRedYellow = "#f59e0b"; // Solar amber-gold
      let starRedFlare = "rgba(239, 68, 68, 0.72)"; // Fiery reddish plasma
      let starBlueCorona = "rgba(56, 189, 248, 0.55)"; // Electric blue outer plasma
      let brightCol = "#fef3c7";
      let midCol = "#f59e0b";
      let dimCol = "#38bdf8";
      let ringStroke = "rgba(56, 189, 248, ";
      let photonCol = "#fbbf24";

      if (curState === "THINKING") {
        speedMult = 2.5;
        starRedYellow = "#a78bfa";
        starRedFlare = "rgba(99, 102, 241, 0.75)";
        starBlueCorona = "rgba(56, 189, 248, 0.75)";
        brightCol = "#eef2ff";
        midCol = "#818cf8";
        dimCol = "#38bdf8";
        ringStroke = "rgba(129, 140, 248, ";
        photonCol = "#a5b4fc";
      } else if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        speedMult = 1.75;
        starRedYellow = "#fbbf24";
        starRedFlare = "rgba(249, 115, 22, 0.8)";
        starBlueCorona = "rgba(34, 211, 238, 0.72)";
        brightCol = "#ffffff";
        midCol = "#fbbf24";
        dimCol = "#38bdf8";
        ringStroke = "rgba(103, 232, 249, ";
        photonCol = "#67e8f9";
      } else if (curState === "LISTENING") {
        speedMult = 0.85;
        starRedYellow = "#fde047";
        starBlueCorona = "rgba(56, 189, 248, 0.8)";
        brightCol = "#e0f2fe";
        midCol = "#38bdf8";
        photonCol = "#38bdf8";
      } else if (curState === "WORKING") {
        speedMult = 2.4;
        starRedYellow = "#f97316";
        starRedFlare = "rgba(220, 38, 38, 0.82)";
        starBlueCorona = "rgba(59, 130, 246, 0.65)";
        photonCol = "#f97316";
        ringStroke = "rgba(217, 119, 87, ";
      } else if (curState === "WAITING") {
        speedMult = 0.3;
        starRedYellow = "#d4a574";
        starBlueCorona = "rgba(148, 163, 184, 0.45)";
        ringStroke = "rgba(148, 163, 184, ";
        photonCol = "#94a3b8";
      } else if (curState === "APPROVAL") {
        speedMult = 0.7;
        starRedYellow = "#fbbf24";
        starRedFlare = "rgba(245, 158, 11, 0.85)";
        brightCol = "#fef3c7";
        midCol = "#f59e0b";
        dimCol = "#78350f";
        ringStroke = "rgba(245, 158, 11, ";
        photonCol = "#fbbf24";
      } else if (curState === "SUCCESS") {
        speedMult = 1.3;
        starRedYellow = "#34d399";
        starRedFlare = "rgba(250, 204, 21, 0.65)";
        starBlueCorona = "rgba(45, 212, 191, 0.75)";
        brightCol = "#d1fae5";
        midCol = "#34d399";
        dimCol = "#064e3b";
        ringStroke = "rgba(52, 211, 153, ";
        photonCol = "#34d399";
      } else if (curState === "ERROR") {
        speedMult = 0.4;
        starRedYellow = "#ef4444";
        starRedFlare = "rgba(225, 29, 72, 0.9)";
        starBlueCorona = "rgba(251, 146, 60, 0.6)";
        brightCol = "#ffe4e6";
        midCol = "#f43f5e";
        dimCol = "#881337";
        ringStroke = "rgba(244, 63, 94, ";
        photonCol = "#f87171";
      }

      coreSpin += 0.9 * speedMult * dt;
      for (let i = 0; i < gimbals.length; i++) {
        let s = gimbals[i].speed * speedMult;
        if (curState === "WORKING") {
          s *= Math.floor(t * 4) % 2 === 0 ? 1.8 : 0.45;
        }
        ringAngles[i] += s * dt;
      }

      gazeX += (mouseRef.current.x - gazeX) * 0.08;
      gazeY += (mouseRef.current.y - gazeY) * 0.08;

      const globalYaw = gazeX * 0.65;
      const globalPitch = gazeY * 0.45;
      const cosGY = Math.cos(globalYaw), sinGY = Math.sin(globalYaw);
      const cosGP = Math.cos(globalPitch), sinGP = Math.sin(globalPitch);

      const isVoiceActive =
        curState === "LISTENING" ||
        curState === "TEXT_STREAMING" ||
        curState === "AUDIO_SPEAKING" ||
        curStreaming;
      const waveAmp = isVoiceActive ? 0.18 + 0.1 * Math.sin(t * 8) : 0.05;
      const breathing = 1 + 0.04 * Math.sin(t * 2.5);

      const projectGlobal = (lx: number, ly: number, lz: number) => {
        const x1 = lx * cosGY + lz * sinGY;
        const z1 = -lx * sinGY + lz * cosGY;
        const y2 = ly * cosGP - z1 * sinGP;
        const z2 = ly * sinGP + z1 * cosGP;
        const scale = focalLength / Math.max(10, focalLength - z2);
        return { x: cx + x1 * scale, y: cy + y2 * scale, z: z2, scale };
      };

      const glowSprite = getGlowSprite(photonCol);

      // 1. Outer Azimuth Telemetry Dial & Laser Sweep
      const dialR = coreRadius * 2.68;
      ctx.save();
      ctx.strokeStyle = `${ringStroke}0.24)`;
      ctx.lineWidth = 1 * dpr;
      ctx.setLineDash([3 * dpr, 5 * dpr]);
      ctx.beginPath();
      ctx.arc(cx, cy, dialR, 0, Math.PI * 2);
      ctx.stroke();

      ctx.setLineDash([]);
      ctx.globalAlpha = 0.3;
      for (let d = 0; d < 32; d++) {
        const rad = (d / 32) * Math.PI * 2;
        const tickLen = d % 8 === 0 ? 4.5 * dpr : 2 * dpr;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(rad) * (dialR - tickLen), cy + Math.sin(rad) * (dialR - tickLen));
        ctx.lineTo(cx + Math.cos(rad) * dialR, cy + Math.sin(rad) * dialR);
        ctx.stroke();
      }

      // Rotating diagnostic laser arc + lead flare via glow sprite
      const sweepAngle = t * 2.6 * speedMult;
      ctx.lineWidth = 1.8 * dpr;
      ctx.globalAlpha = 0.9;
      ctx.strokeStyle = photonCol;
      ctx.beginPath();
      ctx.arc(cx, cy, dialR, sweepAngle - 0.45, sweepAngle);
      ctx.stroke();

      const leadX = cx + Math.cos(sweepAngle) * dialR;
      const leadY = cy + Math.sin(sweepAngle) * dialR;
      const leadGlowR = 7 * dpr;
      ctx.drawImage(glowSprite, leadX - leadGlowR, leadY - leadGlowR, leadGlowR * 2, leadGlowR * 2);
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(leadX, leadY, 2.2 * dpr, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // 2. Radiant Multi-Spectral Stellar Star Core (Red-Yellow-Blue Plasma fueling the rings)
      const starScale = Math.max(0.05, entryEase) * (1 + 0.06 * Math.sin(t * 4.5));
      const starGradRadius = Math.max(1, coreRadius * 1.85 * starScale);
      const glowGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, starGradRadius);
      glowGrad.addColorStop(0, starCenter);
      glowGrad.addColorStop(0.24, starRedYellow);
      glowGrad.addColorStop(0.50, starRedFlare);
      glowGrad.addColorStop(0.76, starBlueCorona);
      glowGrad.addColorStop(1, "transparent");
      ctx.fillStyle = glowGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, starGradRadius, 0, Math.PI * 2);
      ctx.fill();

      // LISTENING state: expanding telemetry sonar rings
      if (curState === "LISTENING") {
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const p = (t * 0.85 + rIdx * 0.5) % 1;
          ctx.save();
          ctx.strokeStyle = photonCol;
          ctx.globalAlpha = (1 - p) * 0.42;
          ctx.lineWidth = 1.2 * dpr;
          ctx.beginPath();
          ctx.arc(cx, cy, coreRadius * (1.8 + p * 1.2), 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      // 3. Populate Pre-Allocated Pool (Singularity Particles + Gimbal Segments + Joint LEDs)
      let poolIdx = 0;

      // 3a. 3D Singularity Core Particles
      const cosCS = Math.cos(coreSpin), sinCS = Math.sin(coreSpin);
      for (let i = 0; i < corePoints.length; i++) {
        const p = corePoints[i];
        const band = Math.sin(p.y * 6 - t * 6) * 0.5 + Math.cos(Math.atan2(p.z, p.x) * 4 + t * 4) * 0.5;
        const r = coreRadius * breathing * (1 + waveAmp * band);

        const rx = (p.x * cosCS + p.z * sinCS) * r;
        const rz = (-p.x * sinCS + p.z * cosCS) * r;
        const ry = p.y * r;

        const pt = projectGlobal(rx, ry, rz);
        const normZ = pt.z / coreRadius;
        const alpha = normZ <= 0 ? Math.max(0.18, 0.4 + normZ * 0.2) : Math.min(1, 0.65 + normZ * 0.35);

        const slot = itemsPool[poolIdx++];
        slot.kind = "point";
        slot.z = pt.z;
        slot.x = pt.x;
        slot.y = pt.y;
        slot.size = Math.max(0.8, dpr * (normZ > 0 ? 1.35 * pt.scale : 0.85));
        slot.color = normZ > 0.4 ? brightCol : normZ > 0 ? midCol : dimCol;
        slot.alpha = alpha;
        slot.glow = normZ > 0.35;
      }

      // 3b. 3D Gimbal Rings (Segments + Embedded Joint Nodes)
      for (let idx = 0; idx < gimbals.length; idx++) {
        const g = gimbals[idx];
        const r = coreRadius * g.radiusMult * (0.45 + 0.55 * entryEase);
        const rot = ringAngles[idx] + (1 - entryEase) * (idx + 1) * 2.5;
        const tx = (g.tiltX + Math.sin(t * 0.45 + idx) * 0.18) * entryEase;
        const tz = (g.tiltZ + Math.cos(t * 0.35 + idx) * 0.14) * entryEase;
        const cosX = Math.cos(tx), sinX = Math.sin(tx);
        const cosZ = Math.cos(tz), sinZ = Math.sin(tz);

        const transformRingPt = (theta: number) => {
          const lx = r * Math.cos(theta);
          const ly = r * Math.sin(theta);
          const y1 = ly * cosX;
          const z1 = ly * sinX;
          const x2 = lx * cosZ - y1 * sinZ;
          const y2 = lx * sinZ + y1 * cosZ;
          return projectGlobal(x2, y2, z1);
        };

        let prev = transformRingPt(rot);
        for (let s = 1; s <= SEGMENTS; s++) {
          const theta = rot + (s / SEGMENTS) * Math.PI * 2;
          const pt = transformRingPt(theta);
          const avgZ = (prev.z + pt.z) * 0.5;
          const normZ = avgZ / r;
          const alpha = normZ <= 0 ? Math.max(0.16, 0.34 + normZ * 0.18) : Math.min(0.95, 0.55 + normZ * 0.42);

          const slot = itemsPool[poolIdx++];
          slot.kind = "segment";
          slot.z = avgZ;
          slot.x = prev.x;
          slot.y = prev.y;
          slot.x2 = pt.x;
          slot.y2 = pt.y;
          slot.size = g.thickness * dpr * (normZ > 0 ? 1.0 : 0.72);
          slot.color = getQuantizedRgba(ringStroke, alpha);
          slot.alpha = alpha;
          slot.glow = false;
          prev = pt;
        }

        // Joint LED Nodes along the ring
        for (let n = 0; n < g.nodeCount; n++) {
          const theta = rot + (n / g.nodeCount) * Math.PI * 2;
          const pt = transformRingPt(theta);
          const normZ = pt.z / r;
          const isMajor = n % 4 === 0;
          const slot = itemsPool[poolIdx++];
          slot.kind = "point";
          slot.z = pt.z + 0.5;
          slot.x = pt.x;
          slot.y = pt.y;
          slot.size = (isMajor ? 2.1 : 1.2) * dpr * (normZ > 0 ? pt.scale : 0.78);
          slot.color = isMajor && normZ > 0 ? "#ffffff" : photonCol;
          slot.alpha = normZ <= 0 ? 0.28 : 0.92;
          slot.glow = isMajor && normZ > 0;
        }
      }

      // Unified Painter's Algorithm Z-sort
      sortByZInPlace(itemsPool);

      ctx.lineCap = "round";
      const nodeGlowR = 6 * dpr;
      for (let i = 0; i < totalItems; i++) {
        const it = itemsPool[i];
        if (it.kind === "segment") {
          ctx.globalAlpha = 1;
          ctx.strokeStyle = it.color;
          ctx.lineWidth = it.size;
          ctx.beginPath();
          ctx.moveTo(it.x, it.y);
          ctx.lineTo(it.x2, it.y2);
          ctx.stroke();
        } else {
          ctx.globalAlpha = it.alpha;
          if (it.glow) {
            ctx.drawImage(glowSprite, it.x - nodeGlowR, it.y - nodeGlowR, nodeGlowR * 2, nodeGlowR * 2);
          }
          ctx.fillStyle = it.color;
          ctx.beginPath();
          ctx.arc(it.x, it.y, it.size, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;

      if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        ctx.save();
        const barCount = 7;
        const barSpacing = 4.0 * dpr;
        const startX = cx - ((barCount - 1) * barSpacing) / 2;
        const barBaseY = cy + coreRadius * 2.45;
        ctx.strokeStyle = photonCol;
        ctx.lineWidth = 1.7 * dpr;
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.88;
        for (let b = 0; b < barCount; b++) {
          const amp = 0.35 + 0.65 * Math.abs(Math.sin(t * 11.5 + b * 0.9));
          const bh = coreRadius * 0.38 * amp;
          const bx = startX + b * barSpacing;
          ctx.beginPath();
          ctx.moveTo(bx, barBaseY - bh);
          ctx.lineTo(bx, barBaseY + bh);
          ctx.stroke();
        }
        ctx.restore();
      }

      animId = requestAnimationFrame(render);
    };

    visCtrl = createCanvasVisibilityController(canvas, scheduleFrame);
    if (visCtrl.isVisible()) {
      animId = requestAnimationFrame(render);
    }

    let cachedRect = canvas.getBoundingClientRect();
    const refreshRect = () => {
      cachedRect = canvas.getBoundingClientRect();
    };

    const handleMouseMove = (e: MouseEvent) => {
      if (!interactive || cachedRect.width === 0) return;
      const nx = ((e.clientX - cachedRect.left) / cachedRect.width - 0.5) * 2;
      const ny = ((e.clientY - cachedRect.top) / cachedRect.height - 0.5) * 2;
      mouseRef.current = {
        x: Math.max(-1, Math.min(1, nx)),
        y: Math.max(-1, Math.min(1, ny)),
      };
    };

    const handleMouseEnter = () => {
      isHoveredRef.current = true;
      refreshRect();
    };

    const handleMouseLeave = () => {
      isHoveredRef.current = false;
      mouseRef.current = { x: 0, y: 0 };
    };

    canvas.addEventListener("mouseenter", handleMouseEnter);
    canvas.addEventListener("mouseleave", handleMouseLeave);
    if (interactive) {
      window.addEventListener("mousemove", handleMouseMove, { passive: true });
      window.addEventListener("resize", refreshRect, { passive: true });
    }

    return () => {
      if (animId !== 0) cancelAnimationFrame(animId);
      visCtrl.destroy();
      canvas.removeEventListener("mouseenter", handleMouseEnter);
      canvas.removeEventListener("mouseleave", handleMouseLeave);
      if (interactive) {
        window.removeEventListener("mousemove", handleMouseMove);
        window.removeEventListener("resize", refreshRect);
      }
    };
  // state and isStreaming read via refs so GPU backing store never reallocates on state change.
  }, [size, interactive]);

  return (
    <canvas
      ref={canvasRef}
      className={`orbita-gimbal-canvas ${className}`}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      onMouseDown={onMouseDown}
      style={{
        display: "block",
        cursor: interactive ? "grab" : "default",
      }}
    />
  );
};
