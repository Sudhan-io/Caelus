/**
 * CAELUS Celestial Pixel Engine — Core Rasterizer & Physics
 *
 * High-performance 2D canvas software rasterizer featuring:
 * - Flat typed array grid buffers (Int8Array levels, Uint8Array figure mask)
 * - Ordered 4x4 Bayer dither threshold matrix for holographic emitter fade
 * - Algorithmic single-pass perimeter outline detector
 * - Damped harmonic oscillator Spring physics engine
 */

export interface GridBuffer {
  x0: number;
  y0: number;
  w: number;
  h: number;
  lv: Int8Array;
  fig: Uint8Array;
}

export const clamp = (v: number, min: number, max: number): number =>
  v < min ? min : v > max ? max : v;

export const lerp = (a: number, b: number, t: number): number =>
  a + (b - a) * t;

export const damp = (a: number, b: number, lambda: number, dt: number): number =>
  lerp(a, b, 1 - Math.exp(-lambda * dt));

/**
 * 1D Damped Harmonic Oscillator for inertia, squashes, bounces, and antenna/hair sways.
 */
export class Spring {
  public x: number = 0;
  public v: number = 0;
  public k: number;
  public c: number;

  constructor(k: number = 170, c: number = 10) {
    this.k = k;
    this.c = c;
  }

  update(dt: number, target: number = 0): number {
    const clampedDt = Math.min(dt, 0.05);
    this.v += (-this.k * (this.x - target) - this.c * this.v) * clampedDt;
    this.x += this.v * clampedDt;
    return this.x;
  }

  kick(v: number): void {
    this.v += v;
  }
}

/**
 * 4x4 Ordered Bayer Dither Matrix for holographic bottom fade and depth shading.
 */
const BAYER4_RAW = [
  0,  8,  2, 10,
 12,  4, 14,  6,
  3, 11,  1,  9,
 15,  7, 13,  5,
];

export const bayer4 = (gx: number, gy: number): number => {
  const x = (gx & 3);
  const y = (gy & 3);
  return (BAYER4_RAW[y * 4 + x] + 0.5) / 16;
};

/**
 * Creates a bounded pixel grid buffer.
 */
export const createGrid = (x0: number, y0: number, w: number, h: number): GridBuffer => ({
  x0,
  y0,
  w,
  h,
  lv: new Int8Array(w * h).fill(-1),
  fig: new Uint8Array(w * h),
});

export const gridIndex = (G: GridBuffer, gx: number, gy: number): number => {
  const x = gx - G.x0;
  const y = gy - G.y0;
  return x < 0 || y < 0 || x >= G.w || y >= G.h ? -1 : y * G.w + x;
};

export const setPixel = (
  G: GridBuffer,
  gx: number,
  gy: number,
  level: number,
  isFigure: boolean = false
): void => {
  const idx = gridIndex(G, gx, gy);
  if (idx >= 0) {
    G.lv[idx] = level;
    if (isFigure) G.fig[idx] = 1;
  }
};

export const getPixel = (G: GridBuffer, gx: number, gy: number): number => {
  const idx = gridIndex(G, gx, gy);
  return idx < 0 ? -1 : G.lv[idx];
};

/**
 * Stamps an array of ASCII row strings into the grid buffer.
 * Supports horizontal mirroring for symmetrical character designs.
 */
export const stamp = (
  G: GridBuffer,
  rows: string[],
  gx: number,
  gy: number,
  mirror: boolean = false,
  isFigure: boolean = false
): void => {
  for (let j = 0; j < rows.length; j++) {
    const row = rows[j];
    for (let i = 0; i < row.length; i++) {
      const ch = row[i];
      if (ch === "." || ch === " ") continue;
      const lvl = Number(ch);
      if (!isNaN(lvl)) {
        setPixel(G, mirror ? gx - i : gx + i, gy + j, lvl, isFigure);
      }
    }
  }
};

/**
 * Algorithmic single-pass perimeter outline detector.
 * Wraps every figure pixel with a dark boundary (level 0).
 */
export const applyOutline = (G: GridBuffer, filter?: (gy: number) => boolean): void => {
  const outIndices: number[] = [];
  for (let y = 0; y < G.h; y++) {
    const gy = G.y0 + y;
    if (filter && !filter(gy)) continue;

    for (let x = 0; x < G.w; x++) {
      const i = y * G.w + x;
      if (G.lv[i] >= 0) continue; // Cell is already colored

      // Check 4-connected neighbors for figure cells
      const hasNeighbor =
        (x + 1 < G.w && G.fig[y * G.w + (x + 1)] === 1) ||
        (x - 1 >= 0 && G.fig[y * G.w + (x - 1)] === 1) ||
        (y + 1 < G.h && G.fig[(y + 1) * G.w + x] === 1) ||
        (y - 1 >= 0 && G.fig[(y - 1) * G.w + x] === 1);

      if (hasNeighbor) {
        outIndices.push(i);
      }
    }
  }

  for (let k = 0; k < outIndices.length; k++) {
    G.lv[outIndices[k]] = 0; // Dark outline perimeter
  }
};

export type RGB = [number, number, number];

/**
 * Blits the GridBuffer to a Canvas2D rendering context.
 * Scales logical pixel cells to device pixels using pixel size `pixelScale`.
 */
export const blitGridToCanvas = (
  ctx: CanvasRenderingContext2D,
  G: GridBuffer,
  palette: RGB[],
  pixelScale: number,
  offsetX: number = 0,
  offsetY: number = 0
): void => {
  for (let y = 0; y < G.h; y++) {
    for (let x = 0; x < G.w; x++) {
      const i = y * G.w + x;
      const lvl = G.lv[i];
      if (lvl < 0) continue; // Transparent cell

      const color = palette[clamp(lvl, 0, palette.length - 1)];
      ctx.fillStyle = `rgb(${color[0]},${color[1]},${color[2]})`;
      ctx.fillRect(
        offsetX + (G.x0 + x) * pixelScale,
        offsetY + (G.y0 + y) * pixelScale,
        pixelScale,
        pixelScale
      );
    }
  }
};
