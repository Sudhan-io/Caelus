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

      // State-reactive multipliers & ancient deep-space mechanical obsidian palette
      // Matte black mechanical cluster sitting in the void for centuries with cold ice-white/silver electric sparks
      let speedMult = 0.45; // Slow ancient drift in IDLE
      const coreVoid = "#040406";
      const coreObsidian = "#0D0E12";
      const coreSteel = "#1C1E26";
      let sparkCol = "#E2E8F0"; // Cold ice-white/silver
      let arcCol = "rgba(226, 232, 240, 0.78)";
      let coronaCol = "rgba(226, 232, 240, 0.07)";
      let brightCol = "#FFFFFF";
      let midCol = "#52525B";
      let dimCol = "#18181B";
      let ringStroke = "rgba(212, 212, 216, ";
      let photonCol = "#F8FAFC";
      let sparkIntensity = 0.28;
      let arcCount = 1;

      if (curState === "THINKING") {
        speedMult = 2.45;
        sparkCol = "#BAE6FD";
        arcCol = "rgba(224, 242, 254, 0.92)";
        coronaCol = "rgba(186, 230, 253, 0.16)";
        brightCol = "#FFFFFF";
        midCol = "#94A3B8";
        dimCol = "#27272A";
        ringStroke = "rgba(226, 232, 240, ";
        photonCol = "#E0F2FE";
        sparkIntensity = 0.95;
        arcCount = 5;
      } else if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        speedMult = 1.65;
        sparkCol = "#FFFFFF";
        arcCol = "rgba(255, 255, 255, 0.85)";
        coronaCol = "rgba(255, 255, 255, 0.14)";
        brightCol = "#FFFFFF";
        midCol = "#A1A1AA";
        dimCol = "#27272A";
        ringStroke = "rgba(244, 244, 245, ";
        photonCol = "#FFFFFF";
        sparkIntensity = 0.72;
        arcCount = 3;
      } else if (curState === "LISTENING") {
        speedMult = 0.9;
        sparkCol = "#E0F2FE";
        arcCol = "rgba(224, 242, 254, 0.75)";
        coronaCol = "rgba(224, 242, 254, 0.12)";
        brightCol = "#F8FAFC";
        midCol = "#71717A";
        dimCol = "#18181B";
        ringStroke = "rgba(226, 232, 240, ";
        photonCol = "#BAE6FD";
        sparkIntensity = 0.55;
        arcCount = 2;
      } else if (curState === "WORKING") {
        speedMult = 2.2;
        sparkCol = "#F4F4F5";
        coronaCol = "rgba(244, 244, 245, 0.12)";
        photonCol = "#E4E4E7";
        sparkIntensity = 0.75;
        arcCount = 4;
      } else if (curState === "WAITING") {
        speedMult = 0.25;
        sparkIntensity = 0.15;
        arcCount = 0;
      } else if (curState === "APPROVAL") {
        speedMult = 0.65;
        sparkCol = "#FDE68A";
        arcCol = "rgba(253, 230, 138, 0.75)";
        coronaCol = "rgba(251, 191, 36, 0.12)";
        photonCol = "#FDE68A";
        sparkIntensity = 0.55;
        arcCount = 2;
      } else if (curState === "SUCCESS") {
        speedMult = 1.1;
        sparkCol = "#A7F3D0";
        arcCol = "rgba(167, 243, 208, 0.8)";
        coronaCol = "rgba(52, 211, 153, 0.14)";
        photonCol = "#A7F3D0";
        sparkIntensity = 0.6;
        arcCount = 2;
      } else if (curState === "ERROR") {
        speedMult = 0.35;
        sparkCol = "#FECDD3";
        arcCol = "rgba(251, 113, 133, 0.85)";
        coronaCol = "rgba(244, 63, 94, 0.16)";
        photonCol = "#FDA4AF";
        sparkIntensity = 0.65;
        arcCount = 3;
      }

      coreSpin += (curState === "THINKING" ? -1.2 : 0.7) * speedMult * dt;
      for (let i = 0; i < gimbals.length; i++) {
        let s = gimbals[i].speed * speedMult;
        if (curState === "THINKING") {
          s *= i % 2 === 0 ? 1.4 : -1.55; // Counter-rotating gimbal lock
        } else if (curState === "WORKING") {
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

      // 2. Ancient Deep-Space Obsidian Mechanical Cluster Core + Electric Void Corona
      const starScale = Math.max(0.05, entryEase) * (1 + (isVoiceActive ? 0.055 : 0.025) * Math.sin(t * (curState === "THINKING" ? 7 : 3.2)));
      const starGradRadius = Math.max(1, coreRadius * 1.95 * starScale);
      const glowGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, starGradRadius);
      glowGrad.addColorStop(0, coreVoid);
      glowGrad.addColorStop(0.42, coreObsidian);
      glowGrad.addColorStop(0.62, coreSteel);
      glowGrad.addColorStop(0.78, coronaCol);
      glowGrad.addColorStop(1, "transparent");
      ctx.fillStyle = glowGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, starGradRadius, 0, Math.PI * 2);
      ctx.fill();

      // Matte obsidian mechanical hull ring seam
      ctx.save();
      ctx.strokeStyle = `rgba(255, 255, 255, ${0.12 + sparkIntensity * 0.16})`;
      ctx.lineWidth = 1.1 * dpr;
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius * 0.96 * starScale, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // LISTENING state: inward-pulling silver-white intake sonar rings
      if (curState === "LISTENING") {
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const p = (t * 0.85 + rIdx * 0.5) % 1;
          ctx.save();
          ctx.strokeStyle = sparkCol;
          ctx.globalAlpha = p * 0.45;
          ctx.lineWidth = 1.2 * dpr;
          ctx.beginPath();
          ctx.arc(cx, cy, coreRadius * (2.6 - p * 1.4), 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      // 3. Populate Pre-Allocated Pool (Singularity Particles + Gimbal Segments + Joint LEDs)
      let poolIdx = 0;

      // 3a. 3D Mechanical Cluster Core Nodes + Flickering Electric Micro-Sparks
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
        const sparkGate = Math.sin(i * 19.7 + t * (curState === "THINKING" ? 18 : 6.5));
        const isSparking = normZ > 0.1 && sparkGate > 1.0 - sparkIntensity * 0.55;
        const alpha = isSparking
          ? 0.96
          : normZ <= 0
            ? Math.max(0.2, 0.38 + normZ * 0.18)
            : Math.min(0.88, 0.52 + normZ * 0.34);

        const slot = itemsPool[poolIdx++];
        slot.kind = "point";
        slot.z = pt.z;
        slot.x = pt.x;
        slot.y = pt.y;
        slot.size = Math.max(0.8, dpr * (isSparking ? 1.55 * pt.scale : normZ > 0 ? 1.15 * pt.scale : 0.8));
        slot.color = isSparking ? sparkCol : normZ > 0.45 ? brightCol : normZ > 0 ? midCol : dimCol;
        slot.alpha = alpha;
        slot.glow = isSparking;
      }

      // 3b. 3D Gimbal Rings (Segments + Embedded Joint Nodes)
      const listenAlign = curState === "LISTENING" ? 0.35 : 1.0;
      const speakWave = curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming ? 0.28 : 0.14;
      for (let idx = 0; idx < gimbals.length; idx++) {
        const g = gimbals[idx];
        const r = coreRadius * g.radiusMult * (0.45 + 0.55 * entryEase);
        const rot = ringAngles[idx] + (1 - entryEase) * (idx + 1) * 2.5;
        const tx = (g.tiltX * listenAlign + Math.sin(t * 0.65 + idx * 1.3) * speakWave) * entryEase;
        const tz = (g.tiltZ * listenAlign + Math.cos(t * 0.45 + idx * 1.1) * speakWave) * entryEase;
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

      // 4. Electric Arc Sparks (ancient mechanical core discharging into rings)
      if (arcCount > 0) {
        ctx.save();
        ctx.strokeStyle = arcCol;
        ctx.lineWidth = 1.05 * dpr;
        ctx.lineCap = "round";
        for (let a = 0; a < arcCount; a++) {
          const phase = Math.floor(t * (curState === "THINKING" ? 16 : 6)) * 13.7 + a * 41.3;
          const baseAng = (Math.sin(phase) * 0.5 + 0.5) * Math.PI * 2;
          const rStart = coreRadius * 0.78;
          const rEnd = coreRadius * (curState === "THINKING" ? 2.1 : 1.55);
          ctx.globalAlpha = 0.35 + 0.5 * ((Math.sin(phase * 1.7) + 1) * 0.5);
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(baseAng) * rStart, cy + Math.sin(baseAng) * rStart);
          const midAng = baseAng + Math.sin(phase * 3.1) * 0.28;
          const rMid = (rStart + rEnd) * 0.5;
          ctx.lineTo(cx + Math.cos(midAng) * rMid, cy + Math.sin(midAng) * rMid);
          const endAng = baseAng + Math.cos(phase * 2.3) * 0.22;
          ctx.lineTo(cx + Math.cos(endAng) * rEnd, cy + Math.sin(endAng) * rEnd);
          ctx.stroke();
        }
        ctx.restore();
      }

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
