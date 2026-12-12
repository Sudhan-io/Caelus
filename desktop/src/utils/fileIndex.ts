/**
 * Time-sliced workspace FileIndex for CommandPalette (Ctrl+K) and @file mentions.
 * Scores candidates in 4ms budget slices to preserve 60fps UI responsiveness.
 */

export interface ScoredFile {
  path: string;
  score: number;
}

export async function fetchWorkspaceFiles(maxResults = 1000): Promise<string[]> {
  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const res = await invoke<{ files?: string[] }>("list_workspace_files", {
        maxResults,
      });
      return Array.isArray(res?.files) ? res.files : [];
    } catch {
      return [];
    }
  }
  return [];
}

export function scoreFileMatch(filePath: string, rawQuery: string): number {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return 1;

  const lower = filePath.toLowerCase();
  const slashIdx = lower.lastIndexOf("/");
  const base = slashIdx >= 0 ? lower.slice(slashIdx + 1) : lower;

  if (base === q) return 1000;
  if (base.startsWith(q)) return Math.max(10, 800 - (base.length - q.length));
  const baseIdx = base.indexOf(q);
  if (baseIdx >= 0) return Math.max(10, 600 - baseIdx * 2 - (base.length - q.length));

  const pathIdx = lower.indexOf(q);
  if (pathIdx >= 0) return Math.max(10, 400 - pathIdx);

  // Subsequence fuzzy match
  let qi = 0;
  let gaps = 0;
  let lastMatch = -1;
  for (let i = 0; i < lower.length && qi < q.length; i++) {
    if (lower[i] === q[qi]) {
      if (lastMatch >= 0) gaps += i - lastMatch - 1;
      lastMatch = i;
      qi++;
    }
  }
  if (qi === q.length) {
    return Math.max(10, 200 - gaps * 2);
  }
  return 0;
}

export async function searchFilesTimeSliced(
  files: string[],
  query: string,
  limit = 12,
  signal?: AbortSignal,
): Promise<ScoredFile[]> {
  const q = query.trim();
  if (!files.length) return [];
  if (!q) {
    return files.slice(0, limit).map((path) => ({ path, score: 1 }));
  }

  const SLICE_BUDGET_MS = 4;
  const matches: ScoredFile[] = [];
  let idx = 0;

  while (idx < files.length) {
    if (signal?.aborted) return [];
    const sliceStart = performance.now();
    while (idx < files.length) {
      const p = files[idx++];
      const score = scoreFileMatch(p, q);
      if (score > 0) {
        matches.push({ path: p, score });
      }
      if ((idx & 31) === 0 && performance.now() - sliceStart >= SLICE_BUDGET_MS) {
        break;
      }
    }
    if (idx < files.length) {
      await new Promise<void>((resolve) => setTimeout(resolve, 0));
    }
  }

  if (signal?.aborted) return [];
  matches.sort((a, b) => b.score - a.score || a.path.localeCompare(b.path));
  return matches.slice(0, limit);
}
