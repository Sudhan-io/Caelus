import React, { useEffect, useState } from "react";

interface GhostTarget {
  tool: string;
  x: number;
  y: number;
}

export const AnnotationOverlay: React.FC = () => {
  const [target, setTarget] = useState<GhostTarget | null>(null);

  useEffect(() => {
    let cancelled = false;
    const unlisteners: (() => void)[] = [];

    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event").then(async ({ listen }) => {
        const u1 = await listen<GhostTarget>("caelus://overlay-annotate", (e) => {
          if (e.payload && typeof e.payload.x === "number" && typeof e.payload.y === "number") {
            setTarget(e.payload);
          }
        });
        if (cancelled) { u1(); return; }
        unlisteners.push(u1);

        const clear = () => setTarget(null);
        const u2 = await listen("caelus://approval-resolved", clear);
        if (cancelled) { u2(); return; }
        unlisteners.push(u2);

        const u3 = await listen("caelus://emergency-abort", clear);
        if (cancelled) { u3(); return; }
        unlisteners.push(u3);
      });
    }

    return () => {
      cancelled = true;
      unlisteners.forEach((fn) => fn());
    };
  }, []);

  useEffect(() => {
    if (!target) return;
    const ttl = setTimeout(() => setTarget(null), 32000);
    return () => clearTimeout(ttl);
  }, [target]);

  if (!target) return null;

  const dpr = window.devicePixelRatio || 1;
  const cssX = Math.round(target.x / dpr);
  const cssY = Math.round(target.y / dpr);

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        pointerEvents: "none",
        background: "transparent",
      }}
    >
      <div
        style={{
          position: "absolute",
          left: cssX - 18,
          top: cssY - 18,
          width: 36,
          height: 36,
          borderRadius: "50%",
          border: "2px solid #22d3ee",
          boxShadow: "0 0 14px rgba(34, 211, 238, 0.75)",
          background: "rgba(34, 211, 238, 0.12)",
        }}
      />
      <div
        style={{
          position: "absolute",
          left: cssX + 24,
          top: cssY - 12,
          padding: "3px 8px",
          borderRadius: "6px",
          background: "rgba(3, 14, 20, 0.88)",
          border: "1px solid rgba(34, 211, 238, 0.5)",
          color: "#22d3ee",
          fontFamily: "monospace",
          fontSize: "11px",
        }}
      >
        {target.tool} ({target.x}, {target.y})
      </div>
    </div>
  );
};
