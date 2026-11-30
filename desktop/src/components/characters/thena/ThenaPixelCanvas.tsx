/**
 * CAELUS — THENA: Minimalistic Feminine Holographic Anime Companion
 *
 * Richly animated vector-holographic anime girl with:
 * - Natural eye micro-saccades, Poisson blinking, and dynamic catchlight sparkles
 * - Rhythmic breathing, multi-frequency hair-lock & bang sway, and 3D mouse parallax
 * - Expressive anime overlays per state:
 *   - LISTENING: expanding acoustic halo ripples + attentive wide eyes
 *   - THINKING: orbiting thought dots + tilted brow + glancing eyes
 *   - WORKING: crisp energy sparkles + focused brows
 *   - APPROVAL: cute sweatdrop/glint + curious 'o' expression
 *   - SUCCESS: rising 4-point anime star sparkles + joyful ^ ^ eyes + blush pulse
 *   - ERROR: flustered head shake + > < eyes + wavy ~ mouth
 *   - WAITING: peaceful drowsy half-lidded eyes + slow breathing
 * - STRICT SPEECH INVARIANT: mouth remains neutral/non-speech during TEXT_STREAMING;
 *   phoneme-driven animation occurs strictly during AUDIO_SPEAKING.
 */

import React, { useRef, useEffect } from "react";
import {
  createCanvasVisibilityController,
  getGlowSprite,
  getTargetFrameIntervalMs,
} from "../canvasPerf";

export interface ThenaPixelCanvasProps {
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

export const ThenaPixelCanvas: React.FC<ThenaPixelCanvasProps> = ({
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
  // Blink & saccade state in refs so they persist across useEffect re-runs.
  const blinkRef = useRef({ nextBlinkTime: performance.now() + 2400 + Math.random() * 2400, isBlinking: false, blinkStartTime: 0 });
  const saccadeRef = useRef({ saccadeX: 0, saccadeY: 0, nextSaccadeTime: performance.now() + 1400 });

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
    let haloAngle = 0;

    const cx = (size * dpr) / 2;
    const cy = (size * dpr) / 2 + size * 0.03 * dpr;
    const u = size * 0.33 * dpr;

    const drawFourPointStar = (x: number, y: number, r: number, color: string, alpha: number) => {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(x, y - r);
      ctx.quadraticCurveTo(x, y, x + r, y);
      ctx.quadraticCurveTo(x, y, x, y + r);
      ctx.quadraticCurveTo(x, y, x - r, y);
      ctx.quadraticCurveTo(x, y, x, y - r);
      ctx.fill();
      ctx.restore();
    };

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
      const isEntryActive = entryElapsed < 1.1;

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

      const entryRaw = Math.max(0, Math.min(1, entryElapsed / 1.05));
      const entryEase = 1 - Math.pow(1 - entryRaw, 3);
      const isEntryWink = entryElapsed < 0.6;

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // Blink state (from ref — survives state changes)
      const blink = blinkRef.current;
      if (!blink.isBlinking && now >= blink.nextBlinkTime) {
        blink.isBlinking = true;
        blink.blinkStartTime = now;
      } else if (blink.isBlinking && now - blink.blinkStartTime > 140) {
        blink.isBlinking = false;
        blink.nextBlinkTime = now + 2000 + Math.random() * 2800;
      }
      const isBlinking = blink.isBlinking;

      // Saccade state (from ref — survives state changes)
      const sacc = saccadeRef.current;
      if (now >= sacc.nextSaccadeTime) {
        sacc.saccadeX = (Math.random() - 0.5) * 0.35;
        sacc.saccadeY = (Math.random() - 0.5) * 0.22;
        sacc.nextSaccadeTime = now + 900 + Math.random() * 1900;
      }
      const saccadeX = sacc.saccadeX;
      const saccadeY = sacc.saccadeY;

      gazeX += (mouseRef.current.x + saccadeX * 0.25 - gazeX) * 0.09;
      gazeY += (mouseRef.current.y + saccadeY * 0.25 - gazeY) * 0.09;

      // State-reactive palette & motion
      let speedMult = 1.0;
      let lineColor = "rgba(244, 198, 224, 0.90)";
      const hairGlow = "rgba(224, 125, 91, 0.28)";
      let irisTop = "#f472b6";
      let irisBot = "#a78bfa";
      let haloColor = "#f5d0fe";
      let blushAlpha = 0.26;
      let opacity = 1.0;

      if (curState === "THINKING") {
        speedMult = 2.1;
        lineColor = "rgba(196, 181, 253, 0.94)";
        irisTop = "#818cf8";
        irisBot = "#c084fc";
        haloColor = "#c4b5fd";
      } else if (curState === "TEXT_STREAMING" || curStreaming) {
        speedMult = 1.55;
        lineColor = "rgba(248, 212, 232, 0.95)";
        irisTop = "#ec4899";
        irisBot = "#38bdf8";
        haloColor = "#fbcfe8";
      } else if (curState === "AUDIO_SPEAKING") {
        speedMult = 1.75;
        irisTop = "#f43f5e";
        irisBot = "#f472b6";
        blushAlpha = 0.38;
      } else if (curState === "LISTENING") {
        speedMult = 0.95;
        lineColor = "rgba(186, 230, 253, 0.94)";
        irisTop = "#38bdf8";
        irisBot = "#818cf8";
        haloColor = "#bae6fd";
      } else if (curState === "WORKING") {
        speedMult = 2.3;
        lineColor = "rgba(253, 186, 116, 0.92)";
        irisTop = "#e07d5b";
        irisBot = "#f59e0b";
        haloColor = "#fed7aa";
      } else if (curState === "WAITING") {
        speedMult = 0.35;
        opacity = 0.74;
      } else if (curState === "APPROVAL") {
        speedMult = 0.85;
        lineColor = "rgba(253, 230, 138, 0.92)";
        irisTop = "#f59e0b";
        irisBot = "#d97706";
        haloColor = "#fde68a";
      } else if (curState === "SUCCESS") {
        speedMult = 1.3;
        lineColor = "rgba(167, 243, 208, 0.95)";
        irisTop = "#6ca882";
        irisBot = "#34d399";
        haloColor = "#a7f3d0";
        blushAlpha = 0.42 + 0.1 * Math.sin(t * 5);
      } else if (curState === "ERROR") {
        speedMult = 0.55;
        lineColor = "rgba(254, 205, 211, 0.92)";
        irisTop = "#fb7185";
        irisBot = "#e11d48";
        haloColor = "#fda4af";
      }

      haloAngle += 0.95 * speedMult * dt;

      const floatY = Math.sin(t * 1.9) * (size * 0.022 * dpr);
      const breathScale = 1 + Math.sin(t * 2.2) * 0.018;
      const errorShake = curState === "ERROR" ? Math.sin(t * 14) * 0.04 : 0;
      const headTilt =
        (curState === "LISTENING"
          ? 0.09 + gazeX * 0.05
          : curState === "THINKING"
          ? -0.07 + gazeX * 0.05
          : gazeX * 0.07) + errorShake;

      const fx = cx + gazeX * u * 0.14;
      const fy = cy + floatY + gazeY * u * 0.1;

      ctx.save();
      ctx.globalAlpha = opacity * entryEase;

      // Cute Pastel Starlight Entry Petals (1.05s)
      if (entryRaw < 1) {
        for (let p = 0; p < 7; p++) {
          const px = fx + Math.sin(p * 1.9 + entryEase * 3) * u * (0.75 + p * 0.08);
          const py = fy + u * 0.8 - entryEase * u * (1.5 + (p % 3) * 0.35);
          drawFourPointStar(px, py, (2.4 - entryEase * 1.1) * dpr, p % 2 === 0 ? "#fbcfe8" : "#fde68a", (1 - entryRaw) * 0.9);
        }
      }

      // 1. Soft Minimalist Holographic Aura
      const aura = ctx.createRadialGradient(fx, fy, u * 0.1, fx, fy, u * 1.55);
      aura.addColorStop(0, hairGlow);
      aura.addColorStop(0.6, "rgba(244, 114, 182, 0.06)");
      aura.addColorStop(1, "transparent");
      ctx.fillStyle = aura;
      ctx.beginPath();
      ctx.arc(fx, fy, u * 1.55, 0, Math.PI * 2);
      ctx.fill();

      // LISTENING state: expanding acoustic ripple rings
      if (curState === "LISTENING") {
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const p = ((t * 0.9 + rIdx * 0.5) % 1);
          ctx.save();
          ctx.strokeStyle = haloColor;
          ctx.globalAlpha = (1 - p) * 0.35;
          ctx.lineWidth = 1.1 * dpr;
          ctx.beginPath();
          ctx.arc(fx, fy, u * (0.95 + p * 0.55), 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      // 2. Back Half of Minimalist 3D Starlight Halo Ring
      const haloR = u * 1.05;
      const haloY = fy - u * 0.92;
      ctx.save();
      ctx.strokeStyle = haloColor;
      ctx.globalAlpha = 0.35;
      ctx.lineWidth = 1.1 * dpr;
      ctx.beginPath();
      ctx.ellipse(fx - gazeX * u * 0.08, haloY, haloR, haloR * 0.22, headTilt * 0.5, Math.PI, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // Apply graceful head tilt
      ctx.save();
      ctx.translate(fx, fy);
      ctx.rotate(headTilt);

      // 3. Minimalist Flowing Back Hair Locks (Multi-frequency sway)
      const sway1 = Math.sin(t * 2.1 * speedMult) * u * 0.055;
      const sway2 = Math.cos(t * 1.4 * speedMult) * u * 0.03;
      ctx.save();
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.35 * dpr;
      ctx.lineCap = "round";
      ctx.globalAlpha = 0.65;

      [-1, 1].forEach((dir) => {
        ctx.beginPath();
        ctx.moveTo(dir * u * 0.52, -u * 0.55);
        ctx.bezierCurveTo(
          dir * u * 0.92,
          -u * 0.1,
          dir * (u * 0.96 + (sway1 + sway2) * dir),
          u * 0.58,
          dir * (u * 0.68 + (sway1 * 1.45 - sway2) * dir),
          u * 1.02
        );
        ctx.stroke();

        ctx.beginPath();
        ctx.moveTo(dir * u * 0.68, -u * 0.25);
        ctx.quadraticCurveTo(
          dir * (u * 0.78 + sway1 * 0.85 * dir),
          u * 0.42,
          dir * (u * 0.52 + (sway1 + sway2) * dir),
          u * 0.88
        );
        ctx.stroke();
      });
      ctx.restore();

      // 4. Delicate Neck & Breathing Collarbone Hint
      ctx.save();
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.2 * dpr;
      ctx.globalAlpha = 0.52;
      ctx.beginPath();
      ctx.moveTo(-u * 0.14, u * 0.62);
      ctx.quadraticCurveTo(-u * 0.15, u * 0.82, -u * 0.34 * breathScale, u * 0.95);
      ctx.moveTo(u * 0.14, u * 0.62);
      ctx.quadraticCurveTo(u * 0.15, u * 0.82, u * 0.34 * breathScale, u * 0.95);
      ctx.stroke();
      ctx.restore();

      // 5. Anime Face Contour
      ctx.save();
      const faceGrad = ctx.createLinearGradient(0, -u * 0.75, 0, u * 0.65);
      faceGrad.addColorStop(0, "rgba(255, 245, 250, 0.08)");
      faceGrad.addColorStop(1, "rgba(244, 114, 182, 0.03)");
      ctx.fillStyle = faceGrad;
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.5 * dpr;
      ctx.lineJoin = "round";

      ctx.beginPath();
      ctx.moveTo(-u * 0.66, -u * 0.15);
      ctx.bezierCurveTo(-u * 0.68, -u * 0.88, u * 0.68, -u * 0.88, u * 0.66, -u * 0.15);
      ctx.bezierCurveTo(u * 0.64, u * 0.28, u * 0.32, u * 0.58, 0, u * 0.65);
      ctx.bezierCurveTo(-u * 0.32, u * 0.58, -u * 0.64, u * 0.28, -u * 0.66, -u * 0.15);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.restore();

      // 6. Sweeping Bangs & Cheek-Framing Side Locks
      ctx.save();
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.45 * dpr;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-u * 0.62, -u * 0.25);
      ctx.quadraticCurveTo(-u * 0.28, -u * 0.52, -u * 0.05, -u * 0.22);
      ctx.quadraticCurveTo(u * 0.12, -u * 0.52, u * 0.62, -u * 0.25);
      ctx.moveTo(-u * 0.06, -u * 0.52);
      ctx.quadraticCurveTo(u * 0.02 + sway2 * 0.4, -u * 0.32, sway2 * 0.6, -u * 0.18);
      ctx.moveTo(-u * 0.64, -u * 0.18);
      ctx.quadraticCurveTo(-u * 0.68, u * 0.28, -u * 0.44 + sway2 * 0.5, u * 0.62);
      ctx.moveTo(u * 0.64, -u * 0.18);
      ctx.quadraticCurveTo(u * 0.68, u * 0.28, u * 0.44 + sway2 * 0.5, u * 0.62);
      ctx.stroke();
      ctx.restore();

      // 7. Soft Anime Cheek Blush
      [-1, 1].forEach((dir) => {
        const bx = dir * u * 0.36 + gazeX * u * 0.08;
        const by = u * 0.22 + gazeY * u * 0.05;
        const bg = ctx.createRadialGradient(bx, by, 0, bx, by, u * 0.19);
        bg.addColorStop(0, `rgba(244, 114, 182, ${blushAlpha})`);
        bg.addColorStop(1, "transparent");
        ctx.fillStyle = bg;
        ctx.beginPath();
        ctx.arc(bx, by, u * 0.19, 0, Math.PI * 2);
        ctx.fill();
      });

      // 8. Expressive Anime Eyes & Eyebrows
      const eyeLookX = curState === "THINKING" ? u * 0.075 : gazeX * u * 0.08;
      const eyeLookY = curState === "THINKING" ? -u * 0.055 : gazeY * u * 0.06;
      const irisGlowSprite = getGlowSprite(irisTop);

      [-1, 1].forEach((dir) => {
        const ex = dir * u * 0.27 + gazeX * u * 0.06;
        const ey = u * 0.04 + gazeY * u * 0.04;
        const ew = u * 0.16;
        const eh = curState === "LISTENING" ? u * 0.205 : u * 0.185;

        // Eyebrows
        ctx.save();
        ctx.strokeStyle = lineColor;
        ctx.lineWidth = 1.25 * dpr;
        ctx.lineCap = "round";
        const browY = ey - eh * 1.4;
        ctx.beginPath();
        if (curState === "THINKING") {
          const tilt = dir === -1 ? -u * 0.035 : u * 0.045;
          ctx.moveTo(ex - ew * 0.75, browY + tilt);
          ctx.quadraticCurveTo(ex, browY - u * 0.04, ex + ew * 0.75, browY - tilt);
        } else if (curState === "WORKING") {
          ctx.moveTo(ex - ew * 0.75, browY - dir * u * 0.035);
          ctx.lineTo(ex + ew * 0.75, browY + dir * u * 0.045);
        } else if (curState === "ERROR") {
          ctx.moveTo(ex - ew * 0.7, browY + dir * u * 0.045);
          ctx.quadraticCurveTo(ex, browY - u * 0.05, ex + ew * 0.7, browY - dir * u * 0.045);
        } else if (curState === "LISTENING" || curState === "APPROVAL") {
          ctx.moveTo(ex - ew * 0.75, browY - u * 0.04);
          ctx.quadraticCurveTo(ex, browY - u * 0.10, ex + ew * 0.75, browY - u * 0.04);
        } else {
          ctx.moveTo(ex - ew * 0.75, browY);
          ctx.quadraticCurveTo(ex, browY - u * 0.05, ex + ew * 0.75, browY);
        }
        ctx.stroke();
        ctx.restore();

        // Eyes
        ctx.save();
        if (curState === "SUCCESS" || (isEntryWink && dir === 1)) {
          // Joyful anime ^ ^ eyes (layered glow stroke instead of shadowBlur)
          ctx.lineCap = "round";
          ctx.strokeStyle = irisTop;
          ctx.globalAlpha = 0.35;
          ctx.lineWidth = 4.2 * dpr;
          ctx.beginPath();
          ctx.arc(ex, ey + eh * 0.25, ew * 0.88, Math.PI * 1.15, Math.PI * 1.85);
          ctx.stroke();

          ctx.globalAlpha = 1;
          ctx.strokeStyle = "#ffffff";
          ctx.lineWidth = 2.0 * dpr;
          ctx.beginPath();
          ctx.arc(ex, ey + eh * 0.25, ew * 0.88, Math.PI * 1.15, Math.PI * 1.85);
          ctx.stroke();
        } else if (curState === "ERROR") {
          // Cute flustered > < eyes
          ctx.strokeStyle = "#ffffff";
          ctx.lineWidth = 1.8 * dpr;
          ctx.lineCap = "round";
          ctx.beginPath();
          if (dir === -1) {
            ctx.moveTo(ex - ew * 0.55, ey - eh * 0.45);
            ctx.lineTo(ex + ew * 0.55, ey);
            ctx.lineTo(ex - ew * 0.55, ey + eh * 0.45);
          } else {
            ctx.moveTo(ex + ew * 0.55, ey - eh * 0.45);
            ctx.lineTo(ex - ew * 0.55, ey);
            ctx.lineTo(ex + ew * 0.55, ey + eh * 0.45);
          }
          ctx.stroke();
        } else if (isBlinking || curState === "WAITING") {
          // Peaceful curved closed lash
          ctx.strokeStyle = lineColor;
          ctx.lineWidth = 1.7 * dpr;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.arc(ex, ey - eh * 0.08, ew * 0.85, 0.18 * Math.PI, 0.82 * Math.PI);
          ctx.stroke();
        } else {
          const ix = ex + eyeLookX * 0.45;
          const iy = ey + eyeLookY * 0.45;
          const eyeGlowR = Math.max(ew, eh) * 1.25;
          ctx.drawImage(irisGlowSprite, ix - eyeGlowR, iy - eyeGlowR, eyeGlowR * 2, eyeGlowR * 2);

          const irisGrad = ctx.createLinearGradient(ix, iy - eh * 0.7, ix, iy + eh * 0.7);
          irisGrad.addColorStop(0, irisTop);
          irisGrad.addColorStop(1, irisBot);

          ctx.fillStyle = irisGrad;
          ctx.beginPath();
          ctx.ellipse(ix, iy, ew * 0.72, eh * 0.85, 0, 0, Math.PI * 2);
          ctx.fill();

          ctx.fillStyle = "rgba(24, 18, 30, 0.65)";
          ctx.beginPath();
          ctx.ellipse(ix, iy, ew * 0.34, eh * 0.42, 0, 0, Math.PI * 2);
          ctx.fill();

          // Catchlights (sparkling pulse during TEXT_STREAMING / LISTENING)
          const sparklePulse =
            curState === "TEXT_STREAMING" || curState === "LISTENING"
              ? 1 + 0.18 * Math.sin(t * 7 + dir)
              : 1.0;
          ctx.fillStyle = "#ffffff";
          ctx.beginPath();
          ctx.arc(ix - ew * 0.26, iy - eh * 0.34, ew * 0.25 * sparklePulse, 0, Math.PI * 2);
          ctx.fill();
          ctx.beginPath();
          ctx.arc(ix + ew * 0.22, iy + eh * 0.32, ew * 0.13 * sparklePulse, 0, Math.PI * 2);
          ctx.fill();

          // Winged upper lash
          ctx.strokeStyle = "#ffffff";
          ctx.lineWidth = 1.9 * dpr;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.arc(ex, ey + eh * 0.12, ew * 0.96, Math.PI * 1.12, Math.PI * 1.88);
          ctx.stroke();

          ctx.lineWidth = 1.4 * dpr;
          ctx.beginPath();
          ctx.moveTo(ex + dir * ew * 0.88, ey - eh * 0.24);
          ctx.lineTo(ex + dir * ew * 1.26, ey - eh * 0.48);
          ctx.stroke();
        }
        ctx.restore();
      });

      // 9. Expressive Anime Overlay Glyphs (Minimalist & Clean)
      if (curState === "SUCCESS") {
        const s1 = (t * 0.8) % 1;
        const s2 = ((t * 0.8) + 0.5) % 1;
        drawFourPointStar(-u * 0.68, u * 0.1 - s1 * u * 0.3, u * 0.08, "#fde68a", (1 - s1) * 0.9);
        drawFourPointStar(u * 0.68, u * 0.05 - s2 * u * 0.3, u * 0.07, "#a7f3d0", (1 - s2) * 0.9);
      } else if (curState === "THINKING") {
        // Orbiting thought orbs + pulsing thought dots
        ctx.save();
        for (let d = 0; d < 3; d++) {
          const bounce = Math.sin(t * 5.5 - d * 0.9) * u * 0.06;
          const dotR = (2.1 + 0.5 * Math.sin(t * 5.5 - d * 0.9)) * dpr;
          ctx.fillStyle = haloColor;
          ctx.globalAlpha = 0.88;
          ctx.beginPath();
          ctx.arc(u * (0.56 + d * 0.16), -u * 0.56 + bounce, dotR, 0, Math.PI * 2);
          ctx.fill();
        }
        const orbitR = u * 1.12;
        for (let orb = 0; orb < 3; orb++) {
          const ang = t * 2.8 + (orb / 3) * Math.PI * 2;
          const ox = Math.cos(ang) * orbitR;
          const oy = Math.sin(ang) * orbitR * 0.35 - u * 0.15;
          ctx.globalAlpha = 0.78;
          ctx.fillStyle = "#c4b5fd";
          ctx.beginPath();
          ctx.arc(ox, oy, 2.2 * dpr, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      } else if (curState === "TEXT_STREAMING" || curStreaming) {
        // Acoustic speaking wave bars beside/below face while answer streams
        ctx.save();
        ctx.strokeStyle = haloColor;
        ctx.lineWidth = 1.6 * dpr;
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.82;
        for (let b = 0; b < 5; b++) {
          const amp = 0.35 + 0.65 * Math.abs(Math.sin(t * 11.5 + b * 0.95));
          const bh = u * 0.12 * amp;
          const bx = (b - 2) * 3.8 * dpr;
          const by = u * 0.72;
          ctx.beginPath();
          ctx.moveTo(bx, by - bh);
          ctx.lineTo(bx, by + bh);
          ctx.stroke();
        }
        ctx.restore();
      } else if (curState === "APPROVAL") {
        // Minimalist anime sweatdrop / glint
        const dropY = -u * 0.28 + ((t * 12) % 6) * dpr * 0.35;
        ctx.fillStyle = "rgba(186, 230, 253, 0.85)";
        ctx.beginPath();
        ctx.arc(u * 0.54, dropY, 1.8 * dpr, 0, Math.PI * 2);
        ctx.fill();
      } else if (curState === "WORKING") {
        drawFourPointStar(u * 0.62, -u * 0.42, u * 0.09 * (0.8 + 0.2 * Math.sin(t * 8)), "#fed7aa", 0.85);
      }

      // 10. Delicate Anime Mouth — animates during both AUDIO_SPEAKING and TEXT_STREAMING
      const mx = gazeX * u * 0.04;
      const my = u * 0.36 + gazeY * u * 0.03;
      ctx.save();
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 1.35 * dpr;
      ctx.lineCap = "round";
      if (curState === "AUDIO_SPEAKING" || curState === "TEXT_STREAMING" || curStreaming) {
        const openH = u * (0.035 + 0.07 * Math.abs(Math.sin(t * 11.5)));
        ctx.fillStyle = "rgba(244, 114, 182, 0.55)";
        ctx.beginPath();
        ctx.ellipse(mx, my, u * 0.08, openH, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      } else if (curState === "ERROR") {
        ctx.beginPath();
        ctx.moveTo(mx - u * 0.08, my);
        ctx.quadraticCurveTo(mx - u * 0.04, my - u * 0.03, mx, my);
        ctx.quadraticCurveTo(mx + u * 0.04, my + u * 0.03, mx + u * 0.08, my);
        ctx.stroke();
      } else if (curState === "APPROVAL") {
        ctx.beginPath();
        ctx.arc(mx, my + u * 0.01, u * 0.035, 0, Math.PI * 2);
        ctx.stroke();
      } else if (curState === "THINKING") {
        ctx.beginPath();
        ctx.moveTo(mx - u * 0.055, my);
        ctx.lineTo(mx + u * 0.055, my - u * 0.01);
        ctx.stroke();
      } else {
        // Serene neutral smile (IDLE, LISTENING, TEXT_STREAMING, WORKING, WAITING, SUCCESS)
        const smileWidth = curState === "SUCCESS" ? u * 0.11 : u * 0.085;
        ctx.beginPath();
        ctx.arc(mx, my - u * 0.04, smileWidth, 0.22 * Math.PI, 0.78 * Math.PI);
        ctx.stroke();
      }
      ctx.restore();

      ctx.restore(); // End head tilt

      // 11. Front Half of Minimalist 3D Starlight Halo + 5 Sparkle Motes
      ctx.save();
      ctx.strokeStyle = haloColor;
      ctx.globalAlpha = 0.75;
      ctx.lineWidth = 1.2 * dpr;
      ctx.beginPath();
      ctx.ellipse(fx - gazeX * u * 0.08, haloY, haloR, haloR * 0.22, headTilt * 0.5, 0, Math.PI);
      ctx.stroke();

      const haloGlowSprite = getGlowSprite(haloColor);
      const moteGlowR = 5.5 * dpr;
      for (let i = 0; i < 5; i++) {
        const ang = haloAngle + (i / 5) * Math.PI * 2;
        const sx = fx - gazeX * u * 0.08 + Math.cos(ang) * haloR;
        const sy = haloY + Math.sin(ang) * haloR * 0.22;
        const isFront = Math.sin(ang) > 0;
        ctx.globalAlpha = isFront ? 0.95 : 0.35;
        if (isFront) {
          ctx.drawImage(haloGlowSprite, sx - moteGlowR, sy - moteGlowR, moteGlowR * 2, moteGlowR * 2);
        }
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(sx, sy, (isFront ? 1.8 : 1.1) * dpr, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();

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
      className={`thena-pixel-canvas ${className}`}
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
