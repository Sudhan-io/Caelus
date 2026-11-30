/**
 * CAELUS — LUNA: Realistic 3D Lunar Sphere with Rotating Maria, Craters & Armillary Rings
 *
 * Combines authentic lunar cartography with exotic orbital armillary rings:
 * - Rotating 3D lunar sphere with 7 basaltic Maria (Mare Imbrium, Tranquillitatis, Serenitatis, etc.)
 * - 18 foreshortened 3D impact craters (Tycho, Copernicus, Plato, etc.) with sunlit rims,
 *   inner shadow bowls, and radial ejecta rays
 * - Real-time Lambertian terminator shadow + Earthshine ambient illumination
 * - Preserved dual razor-thin 3D tilted armillary rings with Z-occlusion and orbiting moonlet pearl
 */

import React, { useRef, useEffect } from "react";
import {
  createCanvasVisibilityController,
  getGlowSprite,
  getQuantizedRgba,
  getTargetFrameIntervalMs,
} from "../canvasPerf";

export interface LunaEllipticalCanvasProps {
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

interface DustPinprick {
  angle: number;
  radiusMult: number;
  tilt: number;
  speed: number;
  size: number;
  alpha: number;
}

interface LunarMare {
  lat: number;
  lon: number;
  rx: number;
  ry: number;
  rot: number;
  darkness: number;
}

interface LunarCrater {
  lat: number;
  lon: number;
  r: number;
  hasRays?: boolean;
}

const DUST_FIELD: DustPinprick[] = Array.from({ length: 28 }, (_, i) => ({
  angle: (i / 28) * Math.PI * 2 + (i % 5) * 0.2,
  radiusMult: 1.28 + ((i * 7) % 13) * 0.035,
  tilt: ((i % 9) - 4) * 0.14,
  speed: 0.12 + (i % 4) * 0.04,
  size: 0.6 + (i % 3) * 0.35,
  alpha: 0.25 + (i % 5) * 0.12,
}));

// Authentic major lunar maria coordinates (radians)
const LUNAR_MARIA: LunarMare[] = [
  { lat: 0.55, lon: -0.35, rx: 0.36, ry: 0.28, rot: 0.2, darkness: 0.28 },   // Mare Imbrium
  { lat: 0.45, lon: 0.28, rx: 0.24, ry: 0.20, rot: -0.1, darkness: 0.26 },   // Mare Serenitatis
  { lat: 0.14, lon: 0.52, rx: 0.26, ry: 0.19, rot: 0.3, darkness: 0.27 },    // Mare Tranquillitatis
  { lat: 0.28, lon: 0.92, rx: 0.14, ry: 0.16, rot: 0.0, darkness: 0.30 },    // Mare Crisium
  { lat: 0.18, lon: -0.78, rx: 0.40, ry: 0.34, rot: -0.3, darkness: 0.24 },  // Oceanus Procellarum
  { lat: -0.26, lon: 0.56, rx: 0.16, ry: 0.14, rot: 0.1, darkness: 0.25 },   // Mare Nectaris
  { lat: -0.40, lon: -0.62, rx: 0.18, ry: 0.15, rot: -0.2, darkness: 0.24 }, // Mare Humorum
  { lat: 0.32, lon: 2.40, rx: 0.28, ry: 0.22, rot: 0.15, darkness: 0.25 },   // Far-side Moscoviense
  { lat: -0.35, lon: -2.20, rx: 0.34, ry: 0.28, rot: -0.2, darkness: 0.27 }, // South Pole-Aitken
];

// Authentic impact craters (Tycho, Copernicus, Plato, Kepler, Aristarchus, etc.)
const LUNAR_CRATERS: LunarCrater[] = [
  { lat: -0.75, lon: -0.19, r: 0.085, hasRays: true },  // Tycho
  { lat: 0.17, lon: -0.35, r: 0.095, hasRays: true },   // Copernicus
  { lat: 0.14, lon: -0.66, r: 0.055, hasRays: true },   // Kepler
  { lat: 0.90, lon: -0.16, r: 0.075 },                  // Plato
  { lat: 0.41, lon: -0.82, r: 0.05 },                   // Aristarchus
  { lat: -0.32, lon: 0.05, r: 0.07 },                   // Ptolemaeus
  { lat: -0.52, lon: -0.14, r: 0.065 },                 // Clavius / Maginus
  { lat: 0.65, lon: 0.48, r: 0.06 },                    // Aristoteles
  { lat: -0.18, lon: 0.72, r: 0.055 },                  // Langrenus
  { lat: 0.08, lon: 1.45, r: 0.08, hasRays: true },     // Giordano Bruno
  { lat: -0.45, lon: 1.95, r: 0.07 },
  { lat: 0.28, lon: -1.65, r: 0.065 },
  { lat: -0.22, lon: 2.75, r: 0.09 },
  { lat: 0.55, lon: -2.45, r: 0.06 },
  { lat: -0.62, lon: 0.95, r: 0.05 },
  { lat: 0.12, lon: 0.15, r: 0.042 },
  { lat: -0.10, lon: -0.18, r: 0.038 },
  { lat: 0.48, lon: -0.05, r: 0.045 },
];

export const LunaEllipticalCanvas: React.FC<LunaEllipticalCanvasProps> = ({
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
    let ringPhase = 0;
    let moonSpin = 0.25;
    let gazeX = 0;
    let gazeY = 0;

    const cx = (size * dpr) / 2;
    const cy = (size * dpr) / 2;
    const moonR = size * 0.245 * dpr;
    const focalLength = moonR * 7.5;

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
      const isEntryActive = entryElapsed < 1.2;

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

      const entryRaw = Math.max(0, Math.min(1, entryElapsed / 1.15));
      const entryEase = 1 - Math.pow(1 - entryRaw, 3);

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // State-reactive pacing & lunar palette
      let speedMult = 1.0;
      let pearlLight = "#f5f1e8";
      const pearlMid = "#c8c4bc";
      let rimColor = "#d4a574";
      let ringStroke = "rgba(212, 165, 116, ";
      let crescentOffset = 0.34;
      let orbAlpha = 1.0;

      if (curState === "THINKING") {
        speedMult = 2.3;
        rimColor = "#a5b4fc";
        ringStroke = "rgba(165, 180, 252, ";
        crescentOffset = 0.26 + 0.12 * Math.sin(t * 2.5);
      } else if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        speedMult = 1.65;
        pearlLight = "#fbf8f2";
        rimColor = "#e07d5b";
        crescentOffset = 0.20 + 0.08 * Math.sin(t * 5);
      } else if (curState === "LISTENING") {
        speedMult = 0.85;
        rimColor = "#7dd3fc";
        ringStroke = "rgba(125, 211, 252, ";
        crescentOffset = 0.18;
      } else if (curState === "WORKING") {
        speedMult = 2.1;
        rimColor = "#e07d5b";
        ringStroke = "rgba(224, 125, 91, ";
      } else if (curState === "WAITING") {
        speedMult = 0.35;
        orbAlpha = 0.72;
        crescentOffset = 0.52;
      } else if (curState === "APPROVAL") {
        speedMult = 0.7;
        rimColor = "#fbbf24";
        ringStroke = "rgba(251, 191, 36, ";
      } else if (curState === "SUCCESS") {
        speedMult = 1.2;
        rimColor = "#6ca882";
        ringStroke = "rgba(108, 168, 130, ";
        crescentOffset = 0.10;
      } else if (curState === "ERROR") {
        speedMult = 0.4;
        pearlLight = "#f5d0d0";
        rimColor = "#d66c6c";
        ringStroke = "rgba(214, 108, 108, ";
        crescentOffset = 0.46;
      }

      ringPhase += 0.55 * speedMult * dt;
      moonSpin += 0.18 * speedMult * dt;

      gazeX += (mouseRef.current.x - gazeX) * 0.08;
      gazeY += (mouseRef.current.y - gazeY) * 0.08;

      const floatY = Math.sin(t * 1.5) * (size * 0.02 * dpr);
      const centerX = cx + gazeX * (size * 0.03 * dpr);
      const centerY = cy + floatY + gazeY * (size * 0.03 * dpr);

      const projectRingPt = (radius: number, theta: number, tiltX: number, tiltZ: number) => {
        const lx = radius * Math.cos(theta);
        const ly = radius * Math.sin(theta);
        const tx = tiltX + gazeY * 0.35;
        const tz = tiltZ + gazeX * 0.35;
        const y1 = ly * Math.cos(tx);
        const z1 = ly * Math.sin(tx);
        const x2 = lx * Math.cos(tz) - y1 * Math.sin(tz);
        const y2 = lx * Math.sin(tz) + y1 * Math.cos(tz);
        const scale = focalLength / Math.max(10, focalLength - z1);
        return { x: centerX + x2 * scale, y: centerY + y2 * scale, z: z1, scale };
      };

      const drawRingHalf = (
        radius: number,
        rot: number,
        tiltX: number,
        tiltZ: number,
        drawFront: boolean,
        colorPrefix: string
      ) => {
        const steps = 56;
        ctx.save();
        ctx.lineCap = "round";
        let prev = projectRingPt(radius, rot, tiltX, tiltZ);
        for (let s = 1; s <= steps; s++) {
          const theta = rot + (s / steps) * Math.PI * 2;
          const pt = projectRingPt(radius, theta, tiltX, tiltZ);
          const avgZ = (prev.z + pt.z) * 0.5;
          const isFront = avgZ > 0;
          if (isFront === drawFront) {
            const normZ = avgZ / radius;
            const alpha = isFront ? 0.45 + normZ * 0.45 : Math.max(0.08, 0.24 + normZ * 0.16);
            ctx.strokeStyle = getQuantizedRgba(colorPrefix, alpha);
            ctx.lineWidth = (isFront ? 1.25 : 0.75) * dpr;
            ctx.beginPath();
            ctx.moveTo(prev.x, prev.y);
            ctx.lineTo(pt.x, pt.y);
            ctx.stroke();
          }
          prev = pt;
        }
        ctx.restore();
      };

      // Helper: project a lunar surface (lat, lon) onto the 3D moon hemisphere
      const projectLunarSurface = (lat: number, lon: number) => {
        const actualLon = lon + moonSpin + gazeX * 0.45;
        const tiltLat = lat + gazeY * 0.25;
        const cosLat = Math.cos(tiltLat);
        const nx = cosLat * Math.sin(actualLon);
        const ny = -Math.sin(tiltLat);
        const nz = cosLat * Math.cos(actualLon);
        return {
          x: centerX + nx * moonR,
          y: centerY + ny * moonR,
          nx,
          ny,
          nz,
        };
      };

      ctx.save();
      ctx.globalAlpha = orbAlpha * entryEase;

      // LISTENING state: expanding moonlight sonar corona
      if (curState === "LISTENING") {
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const p = (t * 0.8 + rIdx * 0.5) % 1;
          ctx.save();
          ctx.strokeStyle = rimColor;
          ctx.globalAlpha = (1 - p) * 0.36;
          ctx.lineWidth = 1.1 * dpr;
          ctx.beginPath();
          ctx.arc(centerX, centerY, moonR * (1.15 + p * 0.85), 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      // Star-Glittering Entry Effect (1.15s)
      if (entryRaw < 1) {
        for (let g = 0; g < 10; g++) {
          const ga = (g / 10) * Math.PI * 2 + entryEase * 1.4;
          const gr = moonR * (0.6 + entryEase * (1.1 + (g % 3) * 0.25));
          const gx = centerX + Math.cos(ga) * gr;
          const gy = centerY + Math.sin(ga) * gr;
          const sr = (2.6 - entryEase * 1.6) * dpr * (0.7 + 0.3 * Math.sin(t * 20 + g));
          ctx.save();
          ctx.globalAlpha = (1 - entryRaw) * 0.95;
          ctx.fillStyle = "#faf6ef";
          ctx.beginPath();
          ctx.moveTo(gx, gy - sr);
          ctx.quadraticCurveTo(gx, gy, gx + sr, gy);
          ctx.quadraticCurveTo(gx, gy, gx, gy + sr);
          ctx.quadraticCurveTo(gx, gy, gx - sr, gy);
          ctx.quadraticCurveTo(gx, gy, gx, gy - sr);
          ctx.fill();
          ctx.restore();
        }
      }

      // 1. Back Half of Dual Armillary Rings (z <= 0)
      const r1 = moonR * 1.56;
      const r2 = moonR * 1.86;
      drawRingHalf(r1, ringPhase, 1.12, -0.36 + Math.sin(t * 0.4) * 0.08, false, ringStroke);
      drawRingHalf(r2, -ringPhase * 0.7, 0.92, 0.48 + Math.cos(t * 0.35) * 0.08, false, "rgba(226, 222, 214, ");

      // Back Stardust
      for (const d of DUST_FIELD) {
        const ang = d.angle + ringPhase * d.speed;
        const pt = projectRingPt(moonR * d.radiusMult, ang, 1.05 + d.tilt, 0.2);
        if (pt.z <= 0) {
          ctx.fillStyle = getQuantizedRgba("rgba(245, 241, 232, ", d.alpha * 0.45);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, d.size * dpr * 0.8, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // 2. Soft Lunar Corona
      const corona = ctx.createRadialGradient(centerX, centerY, moonR * 0.7, centerX, centerY, moonR * 1.6);
      corona.addColorStop(0, `${ringStroke}0.20)`);
      corona.addColorStop(0.6, `${ringStroke}0.05)`);
      corona.addColorStop(1, "transparent");
      ctx.fillStyle = corona;
      ctx.beginPath();
      ctx.arc(centerX, centerY, moonR * 1.6, 0, Math.PI * 2);
      ctx.fill();

      // 3. Sculpted 3D Moon Core with Real Maria, Craters, Rays & Terminator
      ctx.save();
      ctx.beginPath();
      ctx.arc(centerX, centerY, moonR, 0, Math.PI * 2);
      ctx.clip();

      // 3a. Base Highlands Regolith Gradient
      const lightX = centerX - moonR * 0.45;
      const lightY = centerY - moonR * 0.35;
      const sphereGrad = ctx.createRadialGradient(lightX, lightY, moonR * 0.06, centerX, centerY, moonR * 1.12);
      sphereGrad.addColorStop(0, pearlLight);
      sphereGrad.addColorStop(0.55, pearlMid);
      sphereGrad.addColorStop(1, "#6b6862");
      ctx.fillStyle = sphereGrad;
      ctx.fillRect(centerX - moonR, centerY - moonR, moonR * 2, moonR * 2);

      // 3b. Rotating 3D Lunar Maria (Basaltic Plains)
      for (const mare of LUNAR_MARIA) {
        const pt = projectLunarSurface(mare.lat, mare.lon);
        if (pt.nz <= -0.15) continue;
        const foreshorten = Math.max(0.12, pt.nz);
        const limbFade = Math.min(1, Math.max(0, (pt.nz + 0.15) * 1.4));
        const angleToCenter = Math.atan2(pt.ny, pt.nx);

        ctx.save();
        ctx.translate(pt.x, pt.y);
        ctx.rotate(angleToCenter + mare.rot);
        ctx.fillStyle = getQuantizedRgba("rgba(68, 66, 62, ", mare.darkness * limbFade);
        ctx.beginPath();
        ctx.ellipse(0, 0, moonR * mare.rx * foreshorten, moonR * mare.ry, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 3c. Rotating 3D Impact Craters (Bowls + Sunlit Rims + Ejecta Rays)
      for (const crater of LUNAR_CRATERS) {
        const pt = projectLunarSurface(crater.lat, crater.lon);
        if (pt.nz <= 0.05) continue;
        const foreshorten = Math.max(0.18, pt.nz);
        const limbFade = Math.min(1, (pt.nz - 0.05) * 1.8);
        const angleToCenter = Math.atan2(pt.ny, pt.nx);
        const cr = moonR * crater.r;

        ctx.save();
        ctx.translate(pt.x, pt.y);
        ctx.rotate(angleToCenter);
        ctx.scale(foreshorten, 1);

        // Ejecta rays (Tycho, Copernicus, Kepler)
        if (crater.hasRays) {
          ctx.strokeStyle = getQuantizedRgba("rgba(252, 249, 242, ", 0.22 * limbFade);
          ctx.lineWidth = 0.7 * dpr;
          for (let ray = 0; ray < 7; ray++) {
            const ra = (ray / 7) * Math.PI * 2 + 0.3;
            ctx.beginPath();
            ctx.moveTo(Math.cos(ra) * cr, Math.sin(ra) * cr);
            ctx.lineTo(Math.cos(ra) * cr * 2.8, Math.sin(ra) * cr * 2.8);
            ctx.stroke();
          }
        }

        // Inner excavated shadow bowl
        ctx.fillStyle = getQuantizedRgba("rgba(52, 50, 46, ", 0.34 * limbFade);
        ctx.beginPath();
        ctx.arc(0, 0, cr, 0, Math.PI * 2);
        ctx.fill();

        // Sunlit crater rim arc
        ctx.strokeStyle = getQuantizedRgba("rgba(255, 252, 245, ", 0.45 * limbFade);
        ctx.lineWidth = Math.max(0.6, 0.9 * dpr);
        ctx.beginPath();
        ctx.arc(0, 0, cr, -0.4, Math.PI * 0.95);
        ctx.stroke();

        ctx.restore();
      }

      // 3d. Dynamic Terminator Shadow & Earthshine
      const shadowShiftX = centerX + moonR * (0.58 - crescentOffset * 0.55);
      const shadowGrad = ctx.createRadialGradient(
        shadowShiftX,
        centerY + moonR * 0.08,
        moonR * (0.52 - crescentOffset * 0.25),
        shadowShiftX,
        centerY + moonR * 0.08,
        moonR * 1.22
      );
      shadowGrad.addColorStop(0, "rgba(20, 19, 18, 0.92)");
      shadowGrad.addColorStop(0.64, "rgba(24, 22, 20, 0.68)");
      shadowGrad.addColorStop(1, "transparent");
      ctx.fillStyle = shadowGrad;
      ctx.fillRect(centerX - moonR, centerY - moonR, moonR * 2, moonR * 2);

      // Subtle atmospheric rim highlight
      ctx.strokeStyle = rimColor;
      ctx.lineWidth = 1.2 * dpr;
      ctx.globalAlpha = 0.55;
      ctx.beginPath();
      ctx.arc(centerX, centerY, moonR - 0.7 * dpr, Math.PI * 0.65, Math.PI * 1.75);
      ctx.stroke();
      ctx.restore();

      // 4. Front Half of Dual Armillary Rings (z > 0)
      drawRingHalf(r1, ringPhase, 1.12, -0.36 + Math.sin(t * 0.4) * 0.08, true, ringStroke);
      drawRingHalf(r2, -ringPhase * 0.7, 0.92, 0.48 + Math.cos(t * 0.35) * 0.08, true, "rgba(226, 222, 214, ");

      // Orbiting Moonlet Pearl via glow sprite (zero shadowBlur pass)
      const moonletPt = projectRingPt(r2, -ringPhase * 1.4, 0.92, 0.48 + Math.cos(t * 0.35) * 0.08);
      ctx.save();
      ctx.globalAlpha = moonletPt.z > 0 ? 0.95 : 0.35;
      const moonletGlowR = 6 * dpr * moonletPt.scale;
      ctx.drawImage(
        getGlowSprite(rimColor),
        moonletPt.x - moonletGlowR,
        moonletPt.y - moonletGlowR,
        moonletGlowR * 2,
        moonletGlowR * 2
      );
      ctx.fillStyle = "#faf6ef";
      ctx.beginPath();
      ctx.arc(moonletPt.x, moonletPt.y, 2.3 * dpr * moonletPt.scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // Front Stardust
      for (const d of DUST_FIELD) {
        const ang = d.angle + ringPhase * d.speed;
        const pt = projectRingPt(moonR * d.radiusMult, ang, 1.05 + d.tilt, 0.2);
        if (pt.z > 0) {
          ctx.fillStyle = getQuantizedRgba("rgba(250, 246, 239, ", d.alpha);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, d.size * dpr * pt.scale, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // THINKING state: orbiting astral thought nodes + scanning arc
      if (curState === "THINKING") {
        ctx.save();
        const scanAng = t * 3.8;
        ctx.strokeStyle = "#a5b4fc";
        ctx.globalAlpha = 0.8;
        ctx.lineWidth = 1.5 * dpr;
        ctx.beginPath();
        ctx.arc(centerX, centerY, moonR * 1.42, scanAng, scanAng + Math.PI * 0.45);
        ctx.stroke();
        for (let k = 0; k < 3; k++) {
          const ka = t * 2.6 + (k / 3) * Math.PI * 2;
          const kx = centerX + Math.cos(ka) * moonR * 1.32;
          const ky = centerY + Math.sin(ka) * moonR * 0.55 - moonR * 0.15;
          ctx.fillStyle = "#e0e7ff";
          ctx.globalAlpha = 0.85;
          ctx.beginPath();
          ctx.arc(kx, ky, 2.2 * dpr, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // TEXT_STREAMING / AUDIO_SPEAKING state: rhythmic acoustic speaking equalizer
      if (curState === "TEXT_STREAMING" || curState === "AUDIO_SPEAKING" || curStreaming) {
        ctx.save();
        const barCount = 7;
        const barSpacing = 4.0 * dpr;
        const startX = centerX - ((barCount - 1) * barSpacing) / 2;
        const barBaseY = centerY + moonR * 1.48;
        ctx.strokeStyle = rimColor;
        ctx.lineWidth = 1.7 * dpr;
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.88;
        for (let b = 0; b < barCount; b++) {
          const amp = 0.35 + 0.65 * Math.abs(Math.sin(t * 11.0 + b * 0.9));
          const bh = moonR * 0.24 * amp;
          const bx = startX + b * barSpacing;
          ctx.beginPath();
          ctx.moveTo(bx, barBaseY - bh);
          ctx.lineTo(bx, barBaseY + bh);
          ctx.stroke();
        }
        ctx.restore();
      }

      ctx.restore();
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
      className={`luna-elliptical-canvas ${className}`}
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
