/**
 * CAELUS SATURA 3D Holographic Saturnian Particle Sphere & Orbital Ring Engine
 *
 * Implements a high-fidelity 3D Saturnian planetary system inspired by
 * astronomical telemetry cartography, holographic HUD reticles, and the
 * reference celestial sphere with luminous Cassini-division rings.
 *
 * Capabilities:
 * - 3D Fibonacci golden-spiral planetary particle sphere (260-380 nodes)
 * - Concentric counter-rotating Saturnian particle rings (Inner Ring, Cassini Gap, Outer Ring)
 * - Full 3D depth-sorted occlusion (back rings render behind core, front rings render in front)
 * - Tilted equatorial orbital plane (28° astronomical inclination)
 * - Projected astrolabe HUD reticles and diagnostic telemetry dials
 * - Acoustic wave displacement modulated by audio and IPC token deltas
 * - Responsive 3D gaze-tracking parallax
 */

import React, { useRef, useEffect } from "react";
import {
  createCanvasVisibilityController,
  getGlowSprite,
  getTargetFrameIntervalMs,
  sortByZInPlace,
} from "../canvasPerf";

export interface SaturaParticleCanvasProps {
  size?: number; // Canvas size in CSS pixels (e.g. 64, 80, 96, 120, 140)
  state?: string; // IDLE, LISTENING, THINKING, TEXT_STREAMING, AUDIO_SPEAKING, APPROVAL, SUCCESS, ERROR
  isStreaming?: boolean;
  interactive?: boolean;
  entryKey?: number;
  className?: string;
  onClick?: () => void;
  onDoubleClick?: () => void;
  onMouseDown?: (e: React.MouseEvent<HTMLCanvasElement>) => void;
}

// Generate points spread evenly over a 3D sphere via Fibonacci golden spiral
function generateSpherePoints(count: number): [number, number, number][] {
  const points: [number, number, number][] = [];
  const goldenAngle = Math.PI * (3 - Math.sqrt(5)); // ~2.3999632 rad
  for (let i = 0; i < count; i++) {
    const y = 1 - (2 * (i + 0.5)) / count; // y from 1 down to -1
    const radiusAtY = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = i * goldenAngle;
    const x = Math.cos(theta) * radiusAtY;
    const z = Math.sin(theta) * radiusAtY;
    points.push([x, y, z]);
  }
  return points;
}

interface RingParticleDef {
  r: number;        // radius multiplier relative to sphere
  theta: number;    // angle in ring plane
  band: number;     // 0 = inner dense ring, 1 = outer fine ring
  speed: number;    // individual particle orbital velocity
  brightness: number;
  size: number;
}

function generateSaturnRingParticles(count: number): RingParticleDef[] {
  const particles: RingParticleDef[] = [];
  for (let i = 0; i < count; i++) {
    // 60% inner ring (1.30 to 1.56), 40% outer ring (1.68 to 1.96)
    const isInner = (i % 5) < 3;
    const band = isInner ? 0 : 1;
    const r = isInner 
      ? 1.30 + (i % 23) / 23 * 0.26 
      : 1.68 + (i % 19) / 19 * 0.28;
    const theta = (i / count) * Math.PI * 2 + ((i * 17) % 100) * 0.01;
    const speed = isInner ? 0.32 + ((i % 7) * 0.03) : 0.20 + ((i % 5) * 0.02);
    const brightness = 0.45 + ((i % 11) / 11) * 0.55;
    const size = 0.65 + ((i % 9) / 9) * 0.75;
    particles.push({ r, theta, band, speed, brightness, size });
  }
  return particles;
}

const SPHERE_POINTS_DEFAULT = generateSpherePoints(320);
const SPHERE_POINTS_COMPACT = generateSpherePoints(190);
const RING_PARTICLES_DEFAULT = generateSaturnRingParticles(210);
const RING_PARTICLES_COMPACT = generateSaturnRingParticles(130);

export const SaturaParticleCanvas: React.FC<SaturaParticleCanvasProps> = ({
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

    // High-DPI crisp rendering
    const dpr = window.devicePixelRatio || 1;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;

    let animId = 0;
    let startTime = performance.now();
    let lastDrawTime = 0;
    let spinAngle = 0;
    let ringAngle = 0;
    let gazeX = 0;
    let gazeY = 0;

    const spherePoints = size < 70 ? SPHERE_POINTS_COMPACT : SPHERE_POINTS_DEFAULT;
    const ringParticles = size < 70 ? RING_PARTICLES_COMPACT : RING_PARTICLES_DEFAULT;

    interface RenderPoint {
      x: number;
      y: number;
      z: number;
      size: number;
      color: string;
      alpha: number;
      isRing: boolean;
    }

    // Pre-allocate pooled render buffer once per mount (zero per-frame GC allocations)
    const totalPoints = spherePoints.length + ringParticles.length;
    const allRenderPoints: RenderPoint[] = Array.from({ length: totalPoints }, () => ({
      x: 0,
      y: 0,
      z: 0,
      size: 1,
      color: "#22d3ee",
      alpha: 1,
      isRing: false,
    }));
    
    // Scale sphere so the rings fit gracefully within the canvas boundaries
    const baseRadius = (size * 0.26) * dpr;
    const cx = (size * dpr) / 2;
    const cy = (size * dpr) / 2;

    const ringTilt = 0.48; // 27.5° fixed astronomical ring inclination
    const cosTilt = Math.cos(ringTilt);
    const sinTilt = Math.sin(ringTilt);

    let visCtrl: ReturnType<typeof createCanvasVisibilityController>;

    const scheduleFrame = () => {
      if (animId === 0 && visCtrl.isVisible()) {
        startTime = performance.now();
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

      const dt = Math.max(0, Math.min(0.08, (now - startTime) / 1000));
      startTime = now;
      const t = now * 0.001;

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // Rotational speeds modulated by state
      let sphereSpeed = 0.40;
      let ringSpeed = 0.65;
      if (curState === "THINKING") {
        sphereSpeed = 2.4;
        ringSpeed = 3.2;
      } else if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING") {
        sphereSpeed = 1.0;
        ringSpeed = 1.6;
      } else if (curState === "LISTENING") {
        sphereSpeed = 0.65;
        ringSpeed = 0.9;
      }

      spinAngle += sphereSpeed * dt;
      ringAngle += ringSpeed * dt;

      // Smooth mouse gaze tracking interpolation
      gazeX += (mouseRef.current.x - gazeX) * 0.08;
      gazeY += (mouseRef.current.y - gazeY) * 0.08;

      const yaw = spinAngle + gazeX * 0.55;
      const pitch = -0.28 + gazeY * 0.35;

      const cosYaw = Math.cos(yaw);
      const sinYaw = Math.sin(yaw);
      const cosPitch = Math.cos(pitch);
      const sinPitch = Math.sin(pitch);

      // Acoustic wave activity
      const isVoiceActive = curState === "LISTENING" || curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming;
      const waveAmplitude = isVoiceActive ? (0.20 + 0.14 * Math.sin(t * 8)) : 0.04;
      const breathing = 1 + 0.025 * Math.sin(t * 2);

      // Cosmic Big-Bang / Spiral Entry Progress (1.1s)
      const entryRaw = Math.max(0, Math.min(1, entryElapsed / 1.1));
      const entryEase = 1 - Math.pow(1 - entryRaw, 3);
      const entryScatter = 1 + (1 - entryEase) * 1.35;
      const entryTwist = (1 - entryEase) * 2.8;

      // Palette definition
      let coreColor = "#22d3ee";
      let pointBright = "#ecfeff";
      let pointMid = "#38bdf8";
      let pointDim = "#0284c7";
      let ringGlow = "rgba(34, 211, 238, 0.45)";

      if (curState === "THINKING") {
        coreColor = "#818cf8";
        pointBright = "#e0e7ff";
        pointMid = "#6366f1";
        pointDim = "#3730a3";
        ringGlow = "rgba(129, 140, 248, 0.55)";
      } else if (curState === "APPROVAL") {
        coreColor = "#f59e0b";
        pointBright = "#fef3c7";
        pointMid = "#d97706";
        pointDim = "#78350f";
        ringGlow = "rgba(245, 158, 11, 0.55)";
      } else if (curState === "ERROR") {
        coreColor = "#f43f5e";
        pointBright = "#ffe4e6";
        pointMid = "#e11d48";
        pointDim = "#881337";
        ringGlow = "rgba(244, 63, 94, 0.55)";
      } else if (curState === "SUCCESS") {
        coreColor = "#10b981";
        pointBright = "#d1fae5";
        pointMid = "#059669";
        pointDim = "#064e3b";
        ringGlow = "rgba(16, 185, 129, 0.55)";
      }

      // -------------------------------------------------------------
      // 1. PROJECT SPHERE POINTS INTO PRE-ALLOCATED POOL
      // -------------------------------------------------------------
      const cYaw = Math.cos(yaw + entryTwist);
      const sYaw = Math.sin(yaw + entryTwist);
      let poolIdx = 0;

      for (let i = 0; i < spherePoints.length; i++) {
        const p = spherePoints[i];

        // Acoustic surface deformation
        const band = Math.sin(p[1] * 7 - t * (isVoiceActive ? 9 : 3)) * 0.5 +
                     Math.sin(Math.atan2(p[2], p[0]) * 5 + t * 4) * 0.5;
        const r = baseRadius * breathing * entryScatter * (1 + waveAmplitude * band);

        // Rotate sphere (Yaw then Pitch) + cosmic entry twist
        const sx = p[0] * cYaw + p[2] * sYaw;
        let sz = -p[0] * sYaw + p[2] * cYaw;
        const sy = p[1] * cosPitch - sz * sinPitch;
        sz = p[1] * sinPitch + sz * cosPitch;

        // Lambertian lighting calculation
        const lambert = Math.max(0, Math.min(1, -sx * 0.4 - sy * 0.5 + sz * 0.7));
        const lum = Math.max(0.2, Math.min(1, 0.3 + lambert * 0.7 + (sz > 0 ? 0.25 : 0)));

        const alpha = sz <= 0 
          ? Math.max(0.12, 0.38 + sz * 0.28) 
          : Math.min(1, 0.55 + lum * 0.45);
        
        const ptColor = sz <= 0 
          ? pointDim 
          : (lum > 0.72 ? pointBright : pointMid);

        const ptSize = sz <= 0
          ? Math.max(0.8, dpr * 0.85 * (1 + sz * 0.25))
          : Math.max(1.1, dpr * 1.25 * (1 + sz * 0.35));

        const slot = allRenderPoints[poolIdx++];
        slot.x = cx + sx * r;
        slot.y = cy + sy * r;
        slot.z = sz * r;
        slot.size = ptSize;
        slot.color = ptColor;
        slot.alpha = alpha;
        slot.isRing = false;
      }

      // -------------------------------------------------------------
      // 2. PROJECT SATURNIAN RING PARTICLES (Tilted 3D Orbital Plane)
      // -------------------------------------------------------------
      for (let i = 0; i < ringParticles.length; i++) {
        const rp = ringParticles[i];

        // Ring angular position with counter-rotation for outer band
        const orbitalDir = rp.band === 0 ? 1 : -0.75;
        const phi = rp.theta + (ringAngle * rp.speed * orbitalDir);
        
        // Ring radius with voice wave radial ripple
        const ringRipple = isVoiceActive ? (Math.sin(phi * 4 - t * 7) * 0.05) : 0;
        const ringR = baseRadius * rp.r * breathing * (1 + ringRipple);

        // Position on 2D orbital plane tilted around X axis
        const rx0 = ringR * Math.cos(phi);
        const ry0 = -ringR * Math.sin(phi) * sinTilt;
        const rz0 = ringR * Math.sin(phi) * cosTilt;

        // Apply interactive gaze pitch and yaw to the ring plane
        const rx = rx0 * cosYaw + rz0 * sinYaw;
        let rz = -rx0 * sinYaw + rz0 * cosYaw;
        const ry = ry0 * cosPitch - rz * sinPitch;
        rz = ry0 * sinPitch + rz * cosPitch;

        // Ring lighting: highlight the forward front rim
        const ringLum = Math.max(0.25, Math.min(1, 0.4 + (rz > 0 ? 0.45 : 0) + (rx0 * 0.15)));
        const ringAlpha = rz <= 0
          ? Math.max(0.18, 0.35 * rp.brightness)
          : Math.min(1.0, 0.65 + 0.35 * rp.brightness);

        const pColor = rz > 0 && ringLum > 0.65 ? pointBright : (rp.band === 0 ? pointMid : coreColor);
        const pSize = Math.max(0.8, dpr * rp.size * (rz > 0 ? 1.25 : 0.9));

        const slot = allRenderPoints[poolIdx++];
        slot.x = cx + rx;
        slot.y = cy + ry;
        slot.z = rz;
        slot.size = pSize;
        slot.color = pColor;
        slot.alpha = ringAlpha;
        slot.isRing = true;
      }

      // Sort all elements (sphere + ring particles) strictly back-to-front (Z ascending)
      sortByZInPlace(allRenderPoints);

      // -------------------------------------------------------------
      // 3. RENDER BACK HEMISPHERE & BACK RING ARC (Z <= 0)
      // -------------------------------------------------------------
      for (let i = 0; i < totalPoints; i++) {
        const pt = allRenderPoints[i];
        if (pt.z > 0) continue;
        ctx.fillStyle = pt.color;
        ctx.globalAlpha = pt.alpha;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, pt.size, 0, Math.PI * 2);
        ctx.fill();
      }

      // -------------------------------------------------------------
      // 4. RENDER CENTRAL QUANTUM SINGULARITY & PLANETARY RETICLE
      // -------------------------------------------------------------
      const corePulse = (0.24 + (isVoiceActive ? 0.12 * Math.sin(t * 12) : 0.04 * Math.sin(t * 2))) * baseRadius;
      const coreX = cx + gazeX * baseRadius * 0.12;
      const coreY = cy + gazeY * baseRadius * 0.10;

      // Soft planetary inner body glow
      const planetBodyGrad = ctx.createRadialGradient(coreX, coreY, baseRadius * 0.2, coreX, coreY, baseRadius * 0.95);
      planetBodyGrad.addColorStop(0, "rgba(2, 28, 38, 0.7)");
      planetBodyGrad.addColorStop(0.7, "rgba(3, 16, 24, 0.4)");
      planetBodyGrad.addColorStop(1, "transparent");
      ctx.globalAlpha = 0.85;
      ctx.fillStyle = planetBodyGrad;
      ctx.beginPath();
      ctx.arc(coreX, coreY, baseRadius * 0.95, 0, Math.PI * 2);
      ctx.fill();

      // Central Quantum Heart / Core Singularity
      const coreGrad = ctx.createRadialGradient(coreX, coreY, 0, coreX, coreY, corePulse * 1.8);
      coreGrad.addColorStop(0, pointBright);
      coreGrad.addColorStop(0.35, coreColor);
      coreGrad.addColorStop(0.75, pointMid);
      coreGrad.addColorStop(1, "transparent");

      ctx.globalAlpha = 0.92;
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(coreX, coreY, corePulse * 1.8, 0, Math.PI * 2);
      ctx.fill();

      // Holographic Astrolabe Dial Circles projected on planetary core
      ctx.save();
      ctx.strokeStyle = coreColor;
      ctx.lineWidth = 1 * dpr;
      ctx.globalAlpha = 0.35;
      ctx.beginPath();
      ctx.arc(coreX, coreY, baseRadius * 0.65, 0, Math.PI * 2);
      ctx.stroke();

      // Internal telemetry crosshair ticks
      ctx.globalAlpha = 0.45;
      const reticleAngle = spinAngle * 0.3;
      for (let i = 0; i < 4; i++) {
        const a = reticleAngle + (i * Math.PI) / 2;
        const x1 = coreX + Math.cos(a) * (baseRadius * 0.52);
        const y1 = coreY + Math.sin(a) * (baseRadius * 0.52);
        const x2 = coreX + Math.cos(a) * (baseRadius * 0.72);
        const y2 = coreY + Math.sin(a) * (baseRadius * 0.72);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
      ctx.restore();

      // -------------------------------------------------------------
      // 5. RENDER FOREGROUND SPHERE & FOREGROUND SATURN RINGS (Z > 0)
      // -------------------------------------------------------------
      for (let i = 0; i < totalPoints; i++) {
        const pt = allRenderPoints[i];
        if (pt.z <= 0) continue;
        ctx.fillStyle = pt.color;
        ctx.globalAlpha = pt.alpha;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, pt.size, 0, Math.PI * 2);
        ctx.fill();

        // Extra glow bloom on prominent front ring particles
        if (pt.isRing && pt.size > 1.2 * dpr) {
          ctx.fillStyle = ringGlow;
          ctx.globalAlpha = 0.35;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.size * 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // -------------------------------------------------------------
      // 6. THINKING / SCANNER RADAR BEAM SWEEP
      // -------------------------------------------------------------
      if (curState === "THINKING") {
        ctx.save();
        ctx.globalAlpha = 0.85;
        ctx.strokeStyle = pointBright;
        ctx.lineWidth = 1.6 * dpr;
        ctx.beginPath();
        const sweepAngle = t * 4.5;
        ctx.arc(cx, cy, baseRadius * 1.85, sweepAngle, sweepAngle + Math.PI * 0.35);
        ctx.stroke();

        // Lead photon orb with baked glow sprite (zero shadowBlur pass)
        const leadX = cx + Math.cos(sweepAngle + Math.PI * 0.35) * baseRadius * 1.85;
        const leadY = cy + Math.sin(sweepAngle + Math.PI * 0.35) * baseRadius * 1.85;
        const glowR = 8 * dpr;
        ctx.drawImage(getGlowSprite(pointBright), leadX - glowR, leadY - glowR, glowR * 2, glowR * 2);
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(leadX, leadY, 2.8 * dpr, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // -------------------------------------------------------------
      // 7. CORNER RETICLE TICKS (Tactical Cybernetic Framing)
      // -------------------------------------------------------------
      const bracketRadius = baseRadius * 2.15;
      ctx.globalAlpha = 0.32;
      ctx.strokeStyle = coreColor;
      ctx.lineWidth = 1 * dpr;
      for (let i = 0; i < 4; i++) {
        const ang = (i * Math.PI) / 2 + Math.PI / 4 + (spinAngle * 0.08);
        const bx = cx + Math.cos(ang) * bracketRadius;
        const by = cy + Math.sin(ang) * bracketRadius;
        ctx.beginPath();
        ctx.arc(bx, by, 1.8 * dpr, 0, Math.PI * 2);
        ctx.stroke();
      }

      ctx.globalAlpha = 1.0;
      // LISTENING state: expanding cosmic sonar rings
      if (curState === "LISTENING") {
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const p = (t * 0.85 + rIdx * 0.5) % 1;
          ctx.save();
          ctx.strokeStyle = coreColor;
          ctx.globalAlpha = (1 - p) * 0.38;
          ctx.lineWidth = 1.2 * dpr;
          ctx.beginPath();
          ctx.arc(cx, cy, baseRadius * (1.1 + p * 0.8), 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      // TEXT_STREAMING / AUDIO_SPEAKING state: rhythmic acoustic speaking equalizer & wave ring
      if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        ctx.save();
        const barCount = 7;
        const barSpacing = 4.2 * dpr;
        const startX = cx - ((barCount - 1) * barSpacing) / 2;
        const barBaseY = cy + baseRadius * 1.48;
        ctx.strokeStyle = pointBright;
        ctx.lineWidth = 1.8 * dpr;
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.88;
        for (let b = 0; b < barCount; b++) {
          const amp = 0.35 + 0.65 * Math.abs(Math.sin(t * 11.5 + b * 0.9));
          const bh = baseRadius * 0.24 * amp;
          const bx = startX + b * barSpacing;
          ctx.beginPath();
          ctx.moveTo(bx, barBaseY - bh);
          ctx.lineTo(bx, barBaseY + bh);
          ctx.stroke();
        }
        ctx.restore();
      }

      // Cosmic entry shockwave ring
      if (entryRaw < 1) {
        ctx.save();
        ctx.strokeStyle = pointBright;
        ctx.globalAlpha = (1 - entryEase) * 0.65;
        ctx.lineWidth = 1.6 * dpr;
        ctx.beginPath();
        ctx.arc(cx, cy, baseRadius * (0.4 + entryEase * 1.55), 0, Math.PI * 2);
        ctx.stroke();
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
      mouseRef.current = { x: Math.max(-1, Math.min(1, nx)), y: Math.max(-1, Math.min(1, ny)) };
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
      className={`satura-particle-canvas ${className}`}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      onMouseDown={onMouseDown}
      style={{
        display: "block",
        cursor: interactive ? "grab" : "default",
        imageRendering: "auto",
      }}
    />
  );
};

