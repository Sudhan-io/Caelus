export type TableAlign = "left" | "center" | "right" | undefined;

export interface ParsedMarkdownTable {
  headers: string[];
  rows: string[][];
}

const TABLE_SEP_CELL_RE = /^:?-{1,}:?$/;
const TABLE_FENCE_OPEN_RE = /^\s*```([a-zA-Z0-9_+-]*)\s*$/;
const TABLE_HEADING_RE = /^(#{1,6})\s+(.*)$/;
const TABLE_HR_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const BTW_PREFIX_RE = /^\/btw(?:\s+(.*))?$/is;

/** Splits a GFM pipe-table row on unescaped '|' delimiters and trims each cell. */
export function splitTableCells(line: string): string[] {
  let raw = (line || "").trim();
  if (raw.startsWith("|")) raw = raw.slice(1);
  if (raw.endsWith("|") && !raw.endsWith("\\|")) raw = raw.slice(0, -1);

  const cells: string[] = [];
  let buf = "";
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (ch === "\\" && i + 1 < raw.length && raw[i + 1] === "|") {
      buf += "|";
      i += 1;
      continue;
    }
    if (ch === "|") {
      cells.push(buf.trim());
      buf = "";
      continue;
    }
    buf += ch;
  }
  cells.push(buf.trim());
  return cells;
}

/** Parses GFM separator cells into column alignments, or returns null if invalid. */
export function parseTableAlignments(
  line: string,
  expectedCols?: number,
): TableAlign[] | null {
  if (!line || !line.includes("|")) return null;
  const cells = splitTableCells(line);
  if (cells.length === 0) return null;
  if (expectedCols !== undefined && cells.length !== expectedCols) return null;
  const aligns: TableAlign[] = [];
  for (const cell of cells) {
    if (!TABLE_SEP_CELL_RE.test(cell)) return null;
    const left = cell.startsWith(":");
    const right = cell.endsWith(":");
    if (left && right) aligns.push("center");
    else if (right) aligns.push("right");
    else if (left) aligns.push("left");
    else aligns.push(undefined);
  }
  return aligns;
}

/** Returns true for GFM separator lines such as `| --- | :---: | ---: |` or `---|---|---`. */
export function isTableSeparatorLine(line: string): boolean {
  return parseTableAlignments(line) !== null;
}

/** Parses a contiguous GFM pipe table starting at `startIndex`, or returns null if invalid. */
export function parseMarkdownTableAt(
  lines: string[],
  startIndex: number,
): { table: ParsedMarkdownTable; endIndex: number } | null {
  if (startIndex < 0 || startIndex + 1 >= lines.length) return null;
  const headerLine = lines[startIndex];
  const sepLine = lines[startIndex + 1];
  if (!headerLine || !headerLine.includes("|")) return null;

  const headers = splitTableCells(headerLine);
  if (headers.length < 2 || !parseTableAlignments(sepLine, headers.length)) return null;

  const rows: string[][] = [];
  let idx = startIndex + 2;
  while (
    idx < lines.length &&
    lines[idx].trim() !== "" &&
    lines[idx].includes("|") &&
    !TABLE_FENCE_OPEN_RE.test(lines[idx]) &&
    !TABLE_HEADING_RE.test(lines[idx]) &&
    !TABLE_HR_RE.test(lines[idx])
  ) {
    const cells = splitTableCells(lines[idx]);
    const normalized = cells.slice(0, headers.length);
    while (normalized.length < headers.length) normalized.push("");
    rows.push(normalized);
    idx += 1;
  }

  return {
    table: { headers, rows },
    endIndex: idx - 1,
  };
}

/** Parses a floating Orb prompt; only explicit `/btw` requests run ephemerally. */
export function parseCompanionPrompt(rawInput: string): { text: string; ephemeral: boolean } {
  const trimmed = (rawInput || "").trim();
  const match = BTW_PREFIX_RE.exec(trimmed);
  if (!match) {
    return { text: trimmed, ephemeral: false };
  }
  return { text: (match[1] || "").trim(), ephemeral: true };
}
