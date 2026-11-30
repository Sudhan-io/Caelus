/**
 * CAELUS Shared Canvas Performance Governor & Cache Utilities
 *
 * Provides adaptive FPS throttling (60fps active, 30fps calm, 20fps waiting,
 * 0fps when hidden/offscreen), cached offscreen glow sprites (eliminating
 * per-frame ctx.shadowBlur Gaussian passes), and quantized RGBA color caching.
 */

export const FPS_ACTIVE_MS = 1000 / 60;
export const FPS_CALM_MS = 1000 / 30;
export const FPS_SLEEP_MS = 1000 / 20;

const ACTIVE_STATES = new Set([
  "THINKING",
  "TEXT_STREAMING",
  "AUDIO_SPEAKING",
  "LISTENING",
  "WORKING",
]);

/** Returns target frame interval in ms based on companion activity. */
export function getTargetFrameIntervalMs(
  state: string,
  isStreaming: boolean,
  isHovered: boolean,
  isEntryActive: boolean
): number {
  if (isEntryActive || isHovered || isStreaming || ACTIVE_STATES.has(state)) {
    return FPS_ACTIVE_MS;
  }
  if (state === "WAITING") {
    return FPS_SLEEP_MS;
  }
  return FPS_CALM_MS;
}

const glowSpriteCache = new Map<string, HTMLCanvasElement>();

/**
 * Returns a pre-rendered 32x32 radial glow sprite for the given CSS color.
 * Replaces expensive per-frame ctx.shadowBlur passes with a hardware drawImage blit.
 */
export function getGlowSprite(color: string): HTMLCanvasElement {
  const existing = glowSpriteCache.get(color);
  if (existing) return existing;

  if (glowSpriteCache.size >= 64) {
    const firstKey = glowSpriteCache.keys().next().value;
    if (firstKey !== undefined) glowSpriteCache.delete(firstKey);
  }

  const sprite = document.createElement("canvas");
  sprite.width = 32;
  sprite.height = 32;
  const sctx = sprite.getContext("2d");
  if (sctx) {
    const grad = sctx.createRadialGradient(16, 16, 0, 16, 16, 16);
    grad.addColorStop(0, color);
    grad.addColorStop(0.35, color);
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    sctx.globalAlpha = 0.72;
    sctx.fillStyle = grad;
    sctx.fillRect(0, 0, 32, 32);
  }

  glowSpriteCache.set(color, sprite);
  return sprite;
}

const rgbaCache = new Map<string, string>();

/**
 * Returns a cached RGBA string quantized to 0.04 alpha steps (0..25),
 * eliminating per-frame .toFixed() string allocations inside rAF loops.
 */
export function getQuantizedRgba(rgbPrefix: string, alpha: number): string {
  const step = Math.max(0, Math.min(25, Math.round(alpha * 25)));
  const key = `${rgbPrefix}|${step}`;
  const cached = rgbaCache.get(key);
  if (cached) return cached;

  if (rgbaCache.size >= 512) {
    const firstKey = rgbaCache.keys().next().value;
    if (firstKey !== undefined) rgbaCache.delete(firstKey);
  }

  const val = `${rgbPrefix}${(step / 25).toFixed(2)})`;
  rgbaCache.set(key, val);
  return val;
}

/**
 * In-place insertion sort on ascending `z`. Runs in ~O(N) with zero JS callback
 * overhead when particle depth ordering stays mostly unchanged between frames.
 */
export function sortByZInPlace<T extends { z: number }>(arr: T[]): void {
  const len = arr.length;
  for (let i = 1; i < len; i++) {
    const cur = arr[i];
    const curZ = cur.z;
    let j = i - 1;
    while (j >= 0 && arr[j].z > curZ) {
      arr[j + 1] = arr[j];
      j--;
    }
    arr[j + 1] = cur;
  }
}

export interface CanvasVisibilityController {
  isVisible: () => boolean;
  destroy: () => void;
}

/**
 * Pauses canvas animation when off-screen (IntersectionObserver) or when the
 * host document is hidden, waking immediately via onWake when visible again.
 */
export function createCanvasVisibilityController(
  canvas: HTMLCanvasElement,
  onWake: () => void
): CanvasVisibilityController {
  let isIntersecting = true;

  const isDocHidden = () =>
    typeof document !== "undefined" && document.hidden;

  const checkWake = () => {
    if (!isDocHidden() && isIntersecting) {
      onWake();
    }
  };

  let observer: IntersectionObserver | null = null;
  if (typeof IntersectionObserver !== "undefined") {
    observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          isIntersecting = entry.isIntersecting;
        }
        checkWake();
      },
      { threshold: 0.01 }
    );
    observer.observe(canvas);
  }

  document.addEventListener("visibilitychange", checkWake);
  window.addEventListener("focus", checkWake);

  return {
    isVisible: () => !isDocHidden() && isIntersecting,
    destroy: () => {
      if (observer) observer.disconnect();
      document.removeEventListener("visibilitychange", checkWake);
      window.removeEventListener("focus", checkWake);
    },
  };
}
