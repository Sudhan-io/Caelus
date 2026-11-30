/**
 * CAELUS Celestial Definitions — Original Pixel Art Matrices
 *
 * Defines the four approved celestial character families:
 * 1. Stellars (Star Nymphs / Astrolabe Beings)
 * 2. Orbitals (Chrono-Planetary Organisms & Moons)
 * 3. Organics (Luminous Cosmic Nebula Organisms)
 * 4. Mechanicals (Astrolabe Sentinels & Job Object Supervisors)
 *
 * Each family provides:
 * - 5-level RGB luminance palette
 * - ASCII body matrix with semantic layers (h/H hair, s/S skin/core, c/C hull, t/T swinging nodes, etc.)
 * - Modular eye expression maps (open, wide, shut, happy, dizzy)
 * - Modular mouth phoneme sets (closed, talk1, talk2, o, frown, grin, flat)
 */

import { RGB } from "./PixelEngine";

export type CharacterFamily = "satura" | "luna" | "orbita" | "thena";

export interface CelestialSpriteDefinition {
  id: string;
  name: string;
  palette: RGB[];
  matrix: {
    w: number;
    cy: number;
    fade: number;
    eye: [number, number]; // [X offset from center, Y row]
    mouth: number | null;   // Mouth Y row (or null for visor/mechanical sensor)
    swingNodes?: [number, number]; // [topRow, endRow] for spring sway
    rows: string[];
    patch?: [number, number, string][]; // Asymmetric patches [row, col, string]
  };
  eyes: {
    open: string[];
    wide: string[];
    shut: string[];
    happy: string[];
    dizzy: string[];
  };
  mouths?: {
    closed: string[];
    talk1: string[];
    talk2: string[];
    o: string[];
    frown: string[];
    grin: string[];
    flat: string[];
  };
}

export const SEMANTIC_LEVELS: Record<string, number> = {
  h: 1, // hair / antenna / base shell
  H: 2, // hair highlight
  s: 3, // skin / energy core
  S: 4, // bright core highlight
  z: 2, // shadow crease
  c: 2, // chassis / gear ring
  C: 1, // chassis shadow
  k: 3, // specular edge
  w: 4, // starlight white
  t: 1, // dynamic swinging appendage (low level)
  T: 2, // dynamic swinging appendage (high level)
  "0": 0,
  "1": 1,
  "2": 2,
  "3": 3,
  "4": 4,
};

export const SWING_CHARS = new Set(["t", "T"]);

/**
 * 1. STELLARS — Star-like celestial nymphs with star-horns and radiant obsidian visor
 */
export const StellarDefinition: CelestialSpriteDefinition = {
  id: "stellars",
  name: "Stellar Astrolabe",
  palette: [
    [4, 16, 28],    // 0: Deep space border
    [14, 90, 140],  // 1: Subtle stellar shadow
    [56, 189, 248], // 2: Acoustic starlight cyan
    [186, 230, 253],// 3: Radiant aura blue
    [255, 255, 255],// 4: Pure starlight white
  ],
  matrix: {
    w: 27,
    cy: 14,
    fade: 4,
    eye: [3, 11],
    mouth: 17,
    swingNodes: [1, 9], // Horns sway
    rows: [
      ".......t.....", // Star ear tips
      "......tTt....",
      ".....tTTTt...",
      "....tTTTTTt..",
      "....tTThhTt..",
      "...tTThhhht..",
      "..tThhhhhhht.",
      "..tThhhhhhhh.",
      "...hhhhhhhhhh",
      "...hhhhhhhhhh",
      "...hhsssssssh", // Visor level
      "...hsssssssss",
      "...hsssssssss",
      "...hsssssssss",
      "...hsssssssss",
      "...hhsssssssh",
      "...hhhhhhhhhh", // Chin
      "....hhsssshh.",
      "....cccccccc.",
      "...kcccccccck",
      "..kkcccccccck",
      "..kccccccccc.",
      "..kccccccccc.",
      "..kccccccccc.",
      "..kccccccccc.",
      "...ccccccccc.",
      "....ccccccc..",
    ],
  },
  eyes: {
    open: [
      "44..",
      "444.",
      ".44.",
    ],
    wide: [
      "44..",
      "444.",
      "444.",
      ".44.",
    ],
    shut: [
      "....",
      "333.",
      "....",
    ],
    happy: [
      ".44.",
      "4..4",
      "....",
    ],
    dizzy: [
      "4.4.",
      ".4..",
      "4.4.",
    ],
  },
  mouths: {
    closed: [".33."],
    talk1: [".33.", "3..3", ".33."],
    talk2: ["3333", "3..3", "3..3", "3333"],
    o: [".44.", "4..4", ".44."],
    frown: [".33.", "3..3"],
    grin: ["4..4", ".44."],
    flat: ["3333"],
  },
};

/**
 * 2. ORBITALS — Planetary organisms with floating asteroid rings and a satellite moon
 */
export const OrbitalDefinition: CelestialSpriteDefinition = {
  id: "orbitals",
  name: "Orbital Chrono-Sphere",
  palette: [
    [5, 20, 25],    // 0: Deep abyssal void
    [8, 145, 178],  // 1: Oceanic teal
    [34, 211, 238], // 2: Luminescent cyan
    [165, 243, 252],// 3: Atmosphere frost
    [240, 253, 250],// 4: Planetary highlight
  ],
  matrix: {
    w: 29,
    cy: 14,
    fade: 4,
    eye: [3, 12],
    mouth: null, // Visor scanner communicates
    swingNodes: [12, 17], // Rings sway
    rows: [
      "...........cc.",
      "........cccccc",
      "......cccccccc",
      "....ccccccksss",
      "...cccccksssss",
      "..ccckssssssss",
      "..ccksssssssss",
      ".cckssssssssss",
      ".cksssssssssss",
      "ckssssssssssss",
      "cksssss0000000", // Scanner equator
      "ckssss00000000",
      "ckssss00000000",
      "ckssss00000000",
      "cksssss0000000",
      "ckssssssssssss",
      ".cksssssssssss",
      ".cckssssssssss",
      "..ccksssssssss",
      "..ccckssssssss",
      "...cccccksssss",
      "....ccccccksss",
      "......cccccccc",
      "........cccccc",
      "...........cc.",
      "..............",
      "..............",
    ],
  },
  eyes: {
    open: [
      "2442",
      "4444",
      "2442",
    ],
    wide: [
      "3443",
      "4444",
      "4444",
      "3443",
    ],
    shut: [
      "....",
      "2222",
      "....",
    ],
    happy: [
      ".44.",
      "4..4",
      "....",
    ],
    dizzy: [
      "4..4",
      ".44.",
      "4..4",
    ],
  },
};

/**
 * 4. MECHANICALS — Living astronomical astrolabe with rotating brass gear teeth
 */
export const MechanicalDefinition: CelestialSpriteDefinition = {
  id: "mechanicals",
  name: "Living Astrolabe Sentinel",
  palette: [
    [20, 18, 16],   // 0: Obsidian iron
    [113, 63, 18],  // 1: Patina bronze
    [202, 138, 4],  // 2: Astrolabe gold
    [253, 224, 71], // 3: Radiant brass
    [254, 240, 138],// 4: Sensor laser highlight
  ],
  matrix: {
    w: 29,
    cy: 14,
    fade: 4,
    eye: [0, 11], // Single central optical sensor
    mouth: null, // Scanner aperture
    swingNodes: [1, 7], // Antenna array
    rows: [
      "......t......", // Antenna tip
      ".....tTt.....",
      ".....tTt.....",
      "....ccttcc...",
      "...ccccccccc.",
      "..ccccccccsc.",
      ".cccccccccsss",
      ".ccckksssssss",
      "cccckssssssss",
      "ccckksss00000", // Sensor aperture
      "ccckssss00000",
      "ccckssss00000",
      "ccckssss00000",
      "ccckksss00000",
      "cccckssssssss",
      ".ccckksssssss",
      ".cccccccccsss",
      "..ccccccccsc.",
      "...ccccccccc.",
      "....cc..cc...",
      ".....k..k....", // Thruster nozzle mounts
      "....kk..kk...",
      "....kk..kk...",
      "....kk..kk...",
      ".....k..k....",
      "..............",
      "..............",
    ],
  },
  eyes: {
    open: [
      ".3443.",
      "444444",
      "444444",
      ".3443.",
    ],
    wide: [
      "344443",
      "444444",
      "444444",
      "344443",
    ],
    shut: [
      "......",
      "222222",
      "......",
    ],
    happy: [
      "..44..",
      ".4..4.",
      "4....4",
    ],
    dizzy: [
      "4....4",
      ".4..4.",
      "..44..",
      ".4..4.",
      "4....4",
    ],
  },
};

export const CELESTIAL_DEFINITIONS: Record<string, CelestialSpriteDefinition> = {
  stellars: StellarDefinition,
  orbitals: OrbitalDefinition,
  mechanicals: MechanicalDefinition,
};
