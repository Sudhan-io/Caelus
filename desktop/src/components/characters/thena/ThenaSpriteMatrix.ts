/**
 * CAELUS — THENA: Expressive Feminine Celestial Sprite Definitions
 *
 * Defines the logical 32x32 pixel matrices for Thena's rounded celestial silhouette,
 * ordered Bayer dither matrices, modular eye expression states, and mouth phonemes.
 *
 * Speech Invariant: Mouth remains neutral during TEXT_STREAMING. Phoneme articulation
 * is strictly isolated to real AUDIO_SPEAKING events.
 */

export type RGB = [number, number, number];

export interface ThenaSpriteMatrixDef {
  gridSize: number;
  palette: RGB[];
  // Body matrix: 32 rows of 32 characters
  // ' ' = transparent
  // '.' = corona highlight (0)
  // 's' = midtone hull/skin (1)
  // 'd' = shadow dither (2)
  // 'o' = dark obsidian base (3)
  // 'w' = pure white (4)
  // 'c' = cyan glow (5)
  // 'b' = blush (6)
  bodyRows: string[];
  eyeLeftOrigin: [number, number];  // [row, col]
  eyeRightOrigin: [number, number]; // [row, col]
  mouthOrigin: [number, number];    // [row, col]
}

export const THENA_PALETTE: RGB[] = [
  [240, 253, 250], // 0: Highlight Corona (Lunar Opal)
  [103, 232, 249], // 1: Midtone Skin/Hull (Celestial Cyan)
  [8, 47, 73],     // 2: Shadow Dither (Starfield Navy)
  [2, 6, 23],      // 3: Visor/Obsidian Base
  [255, 255, 255], // 4: White Eye Sparkle
  [34, 211, 238],  // 5: Cyan Glow
  [56, 189, 248],  // 6: Cheek Blush
];

// 4x4 Ordered Bayer Dither Matrix for soft celestial shadow and depth shading
export const THENA_BAYER_4X4: number[][] = [
  [ 0,  8,  2, 10],
  [12,  4, 14,  6],
  [ 3, 11,  1,  9],
  [15,  7, 13,  5],
];

export const getThenaBayerValue = (col: number, row: number): number => {
  return (THENA_BAYER_4X4[row & 3][col & 3] + 0.5) / 16;
};

// 32x32 Rounded Celestial Being Body
export const THENA_BODY_ROWS: string[] = [
  "            ........            ",
  "         ..............         ",
  "       ...ssssssssssss...       ",
  "      ..ssssssssssssssss..      ",
  "     ..ssssssssssssssssss..     ",
  "    ..ssssssssssssssssssss..    ",
  "   ..ssssssssssssssssssssss..   ",
  "   .ssssssssssssssssssssssss.   ",
  "  ..ssssssssssssssssssssssss..  ",
  "  .ssssssssssssssssssssssssss.  ",
  " ..ssssssssssssssssssssssssss.. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " .ssssssssssssssssssssssssssss. ",
  " ..ssssssssssssssssssssssssss.. ",
  "  .ssssssssssssssssssssssssss.  ",
  "  ..ssssssddddddddddddssssss..  ",
  "   .sssssddddddddddddddsssss.   ",
  "   ..sssssddddddddddddsssss..   ",
  "    ..ssssssddddddddssssss..    ",
  "     ..ssssssssssssssssss..     ",
  "      ..ssssssssssssssss..      ",
  "       ...ssssssssssss...       ",
  "         ..............         ",
  "            ........            ",
  "                                ",
];

// Eye states (each is 5 cols x 6 rows)
export type ThenaEyeState = "open" | "half" | "shut" | "happy" | "thinking" | "concerned" | "wide";

export const THENA_EYE_MATRICES: Record<ThenaEyeState, string[]> = {
  open: [
    " ccc ",
    "cwwwc",
    "cwwwc",
    "cwwwc",
    " ccc ",
    "     ",
  ],
  half: [
    "     ",
    " ccc ",
    "cwwwc",
    " ccc ",
    "     ",
    "     ",
  ],
  shut: [
    "     ",
    "     ",
    "ccccc",
    "     ",
    "     ",
    "     ",
  ],
  happy: [
    " ccc ",
    "c   c",
    "     ",
    "     ",
    "     ",
    "     ",
  ],
  thinking: [
    " ccc ",
    "cw  c",
    "cw  c",
    " ccc ",
    "     ",
    "     ",
  ],
  concerned: [
    " c   ",
    "  ccc",
    " cwww",
    "  ccc",
    "     ",
    "     ",
  ],
  wide: [
    "ccccc",
    "cwwwc",
    "cwwwc",
    "cwwwc",
    "ccccc",
    "     ",
  ],
};

// Mouth states (each is 6 cols x 3 rows)
export type ThenaMouthState = "neutral" | "smile" | "thinking" | "talk1" | "talk2" | "o" | "concerned";

export const THENA_MOUTH_MATRICES: Record<ThenaMouthState, string[]> = {
  neutral: [
    "      ",
    " cccc ",
    "      ",
  ],
  smile: [
    "c    c",
    " cccc ",
    "      ",
  ],
  thinking: [
    "      ",
    "  ccc ",
    "      ",
  ],
  talk1: [
    " cccc ",
    "c    c",
    " cccc ",
  ],
  talk2: [
    "  cc  ",
    " c  c ",
    "  cc  ",
  ],
  o: [
    "  cc  ",
    " c  c ",
    "  cc  ",
  ],
  concerned: [
    "      ",
    " cccc ",
    "c    c",
  ],
};

export const ThenaSpriteDefinition: ThenaSpriteMatrixDef = {
  gridSize: 32,
  palette: THENA_PALETTE,
  bodyRows: THENA_BODY_ROWS,
  eyeLeftOrigin: [11, 7],   // row 11, col 7
  eyeRightOrigin: [11, 20], // row 11, col 20
  mouthOrigin: [20, 13],    // row 20, col 13
};
