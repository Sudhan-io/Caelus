/**
 * CAELUS Celestial Pixel Canvas Component
 *
 * High-performance React component that mounts an HTML5 Canvas 2D context
 * to render original animated pixel-art celestial companions.
 *
 * Capabilities:
 * - High-DPI crisp pixelated rendering
 * - Damped harmonic spring physics for sway and squash
 * - Cursor gaze saccades (eyes follow pointer)
 * - Autonomous blinking engine
 * - Reactive lip-sync driven by token stream events or speech
 * - State-driven expressions (idle, listening, thinking, streaming, approval, error, success)
 */

import React, { useRef, useEffect } from "react";
import {
  CharacterFamily,
  CELESTIAL_DEFINITIONS,
  SEMANTIC_LEVELS,
  SWING_CHARS,
} from "./CelestialDefinitions";
import {
  createGrid,
  stamp,
  applyOutline,
  blitGridToCanvas,
  Spring,
  bayer4,
  clamp,
  setPixel,
} from "./PixelEngine";

export interface CelestialPixelCanvasProps {
  family: CharacterFamily;
  state?: string;
  size?: number; // Target display dimension in CSS pixels (e.g. 48, 64, 96)
  isStreaming?: boolean;
  interactive?: boolean;
  className?: string;
  onClick?: () => void;
  onDoubleClick?: () => void;
}

export const CelestialPixelCanvas: React.FC<CelestialPixelCanvasProps> = ({
  family = "stellars",
  state = "IDLE",
  size = 64,
  isStreaming = false,
  interactive = true,
  className = "",
  onClick,
  onDoubleClick,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    const def = CELESTIAL_DEFINITIONS[family] || CELESTIAL_DEFINITIONS.stellars;
    const { matrix, palette, eyes, mouths } = def;

    // Pre-mirror symmetric rows once
    const halfWidth = Math.ceil(matrix.w / 2);
    const fullRows = matrix.rows.map((row) => {
      if (row.length === matrix.w) return row;
      if (row.length === halfWidth) {
        const left = row.slice(0, -1);
        const center = row[row.length - 1];
        const right = left.split("").reverse().join("");
        return left + center + right;
      }
      return row.padEnd(matrix.w, ".");
    });

    // Apply any asymmetric patches
    if (matrix.patch) {
      for (const [r, c, str] of matrix.patch) {
        if (fullRows[r]) {
          fullRows[r] =
            fullRows[r].slice(0, c) + str + fullRows[r].slice(c + str.length);
        }
      }
    }

    // Animation & Physics State
    let animFrameId: number;
    let lastTime = performance.now();
    let globalTime = 0;

    // Springs
    const swaySpring = new Spring(140, 8); // Horns, tendrils, antennas
    const squashSpring = new Spring(180, 10); // Bounces and breathing

    // Blinking Engine
    let nextBlink = 2.5 + Math.random() * 2.5;
    let blinkProgress = -1; // -1 = not blinking, 0..1 = active blink

    // Gaze tracking
    let targetGazeX = 0;
    let targetGazeY = 0;
    let currentGazeX = 0;
    let currentGazeY = 0;

    // Lip sync
    let phonemeToggle = false;
    let lastPhonemeTime = 0;

    // Mouse listener for gaze tracking
    const handleMouseMove = (e: MouseEvent) => {
      if (!interactive || !canvas) return;
      const rect = canvas.getBoundingClientRect();
      const centerX = rect.left + rect.width / 2;
      const centerY = rect.top + rect.height / 2;
      const dx = (e.clientX - centerX) / (window.innerWidth / 2);
      const dy = (e.clientY - centerY) / (window.innerHeight / 2);
      targetGazeX = clamp(dx, -1, 1);
      targetGazeY = clamp(dy, -1, 1);
    };

    if (interactive) {
      window.addEventListener("mousemove", handleMouseMove, { passive: true });
    }

    // DPR setup
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pixelScale = Math.max(1, Math.floor((size / matrix.w) * dpr));
    const canvasPxWidth = (matrix.w + 4) * pixelScale;
    const canvasPxHeight = (fullRows.length + 4) * pixelScale;

    canvas.width = canvasPxWidth;
    canvas.height = canvasPxHeight;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;

    // Render loop
    const render = (now: number) => {
      const dt = Math.min((now - lastTime) / 1000, 0.05);
      lastTime = now;
      globalTime += dt;

      // 1. Update Blinking
      nextBlink -= dt;
      if (nextBlink <= 0 && blinkProgress < 0) {
        blinkProgress = 0;
      }
      if (blinkProgress >= 0) {
        blinkProgress += dt / 0.16; // 160ms blink duration
        if (blinkProgress >= 1) {
          blinkProgress = -1;
          nextBlink = 2.0 + Math.random() * 3.5;
        }
      }

      // 2. Update Gaze smoothing
      currentGazeX += (targetGazeX - currentGazeX) * Math.min(1, dt * 10);
      currentGazeY += (targetGazeY - currentGazeY) * Math.min(1, dt * 10);

      // 3. Update Lip Sync (Speech Invariant: phoneme mouth morphing strictly gated to AUDIO_SPEAKING)
      if (state === "AUDIO_SPEAKING") {
        if (now - lastPhonemeTime > 120) {
          phonemeToggle = !phonemeToggle;
          lastPhonemeTime = now;
        }
      }

      // 4. Update Physics Springs
      const ambientSway = Math.sin(globalTime * 2.2) * 1.2;
      const sway = swaySpring.update(dt, ambientSway);
      const breathSquash = Math.sin(globalTime * 1.8) * 0.4;
      const squash = squashSpring.update(dt, breathSquash);

      // 5. Build Grid Buffer
      const gridW = matrix.w + 4;
      const gridH = fullRows.length + 4;
      const G = createGrid(0, 0, gridW, gridH);

      const offsetX = 2;
      const offsetY = 2;
      const [swingTop, swingEnd] = matrix.swingNodes || [0, 1];
      const fadeStartRow = fullRows.length - matrix.fade;

      // Stamp base character rows with dynamic sway & Bayer dither fade
      for (let j = 0; j < fullRows.length; j++) {
        const row = fullRows[j];
        const isFadeRow = j >= fadeStartRow;
        const fadeRatio = isFadeRow
          ? (j - fadeStartRow + 1) / (matrix.fade + 1)
          : 0;

        for (let i = 0; i < row.length; i++) {
          const ch = row[i];
          if (ch === "." || ch === " ") continue;

          // Holographic bottom Bayer dither fade
          if (isFadeRow && fadeRatio > bayer4(offsetX + i, offsetY + j)) {
            continue;
          }

          // Dynamic spring-sway displacement for tagged appendage nodes
          let dx = 0;
          if (SWING_CHARS.has(ch) && swingEnd > swingTop) {
            const u = clamp((j - swingTop) / (swingEnd - swingTop), 0, 1);
            dx = Math.round(sway * u * u);
          }

          const lvl = SEMANTIC_LEVELS[ch] ?? 2;
          setPixel(G, offsetX + i + dx, offsetY + j, lvl, true);
        }
      }

      // 6. Eye Expression & Saccades
      const lookOffsetCellsX = Math.round(currentGazeX * 1.2);
      const lookOffsetCellsY = Math.round(currentGazeY * 0.8);

      let eyeSprite = eyes.open;
      if (blinkProgress >= 0) {
        eyeSprite = eyes.shut;
      } else if (state === "THINKING" || state === "LISTENING") {
        eyeSprite = eyes.wide;
      } else if (state === "SUCCESS") {
        eyeSprite = eyes.happy;
      } else if (state === "ERROR") {
        eyeSprite = eyes.dizzy;
      }

      const centerX = offsetX + Math.floor(matrix.w / 2);
      const eyeBaseY = offsetY + matrix.eye[1] + lookOffsetCellsY;
      const eyeXOffset = matrix.eye[0];

      if (eyeXOffset === 0) {
        // Single central eye (Mechanicals)
        stamp(
          G,
          eyeSprite,
          centerX + lookOffsetCellsX - Math.floor(eyeSprite[0].length / 2),
          eyeBaseY,
          false,
          false
        );
      } else {
        // Dual eyes (Stellars, Orbitals, Organics)
        stamp(
          G,
          eyeSprite,
          centerX + eyeXOffset + lookOffsetCellsX,
          eyeBaseY,
          false,
          false
        );
        stamp(
          G,
          eyeSprite,
          centerX - eyeXOffset + lookOffsetCellsX,
          eyeBaseY,
          true,
          false
        );
      }

      // 7. Mouth Expression & Lip Sync
      if (matrix.mouth !== null && mouths) {
        let mouthSprite = mouths.closed;
        if (state === "AUDIO_SPEAKING") {
          mouthSprite = phonemeToggle ? mouths.talk1 : mouths.talk2;
        } else if (state === "TEXT_STREAMING" || isStreaming) {
          // Strictly closed/neutral during text streaming — Speech Invariant strictly upheld
          mouthSprite = mouths.closed;
        } else if (state === "SUCCESS") {
          mouthSprite = mouths.grin;
        } else if (state === "ERROR" || state === "APPROVAL") {
          mouthSprite = mouths.frown;
        } else if (state === "LISTENING") {
          mouthSprite = mouths.o;
        }

        const mouthY = offsetY + matrix.mouth;
        const mouthX = centerX + lookOffsetCellsX - Math.floor(mouthSprite[0].length / 2);
        stamp(G, mouthSprite, mouthX, mouthY, false, false);
      }

      // 8. Single-pass perimeter outline (dark level 0 border)
      applyOutline(G, (gy) => gy < offsetY + fadeStartRow);

      // 9. Blit to HTML5 Canvas
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.imageSmoothingEnabled = false;

      // Apply subtle squash/stretch translation
      const squashOffsetY = Math.round(squash * pixelScale);
      blitGridToCanvas(ctx, G, palette, pixelScale, 0, squashOffsetY);

      animFrameId = requestAnimationFrame(render);
    };

    animFrameId = requestAnimationFrame(render);

    return () => {
      cancelAnimationFrame(animFrameId);
      if (interactive) {
        window.removeEventListener("mousemove", handleMouseMove);
      }
    };
  }, [family, state, size, isStreaming, interactive]);

  return (
    <canvas
      ref={canvasRef}
      className={`celestial-pixel-canvas ${className}`}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      style={{
        imageRendering: "pixelated",
        display: "block",
        cursor: onClick ? "pointer" : "default",
      }}
    />
  );
};
