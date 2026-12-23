import React, { useEffect, useState } from "react";

interface GhostTarget {
  tool: string;
  x: number;
  y: number;
}

interface GuideOverlayPayload {
  mode?: string;
  tool?: string;
  label?: string;
  x?: number | null;
  y?: number | null;
  end_x?: number | null;
  end_y?: number | null;
}

type ActiveOverlay =
  | {
      kind: "approval";
      tool: string;
      x: number;
      y: number;
    }
  | {
      kind: "guide";
      tool: string;
      label: string;
      x?: number | null;
      y?: number | null;
      end_x?: number | null;
      end_y?: number | null;
    };

const hideNativeOverlay = () => {
  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
    import("@tauri-apps/api/core")
      .then(({ invoke }) => invoke("hide_overlay"))
      .catch(() => {});
  }
};

export const AnnotationOverlay: React.FC = () => {
  const [overlay, setOverlay] = useState<ActiveOverlay | null>(null);

  useEffect(() => {
    let cancelled = false;
    const unlisteners: (() => void)[] = [];

    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event").then(async ({ listen }) => {
        const u1 = await listen<GhostTarget>("caelus://overlay-annotate", (e) => {
          if (e.payload && typeof e.payload.x === "number" && typeof e.payload.y === "number") {
            setOverlay({
              kind: "approval",
              tool: e.payload.tool,
              x: e.payload.x,
              y: e.payload.y,
            });
          }
        });
        if (cancelled) { u1(); return; }
        unlisteners.push(u1);

        const uGuide = await listen<GuideOverlayPayload>("caelus://overlay-guide", (e) => {
          const p = e.payload || {};
          const tool = p.tool || "";
          const label = p.label || tool || "Next step";
          setOverlay({
            kind: "guide",
            tool,
            label,
            x: typeof p.x === "number" ? p.x : null,
            y: typeof p.y === "number" ? p.y : null,
            end_x: typeof p.end_x === "number" ? p.end_x : null,
            end_y: typeof p.end_y === "number" ? p.end_y : null,
          });
        });
        if (cancelled) { uGuide(); return; }
        unlisteners.push(uGuide);

        const clear = () => {
          setOverlay(null);
          hideNativeOverlay();
        };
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
    if (!overlay) return;
    const ttlMs = overlay.kind === "guide" ? 8000 : 32000;
    const ttl = setTimeout(() => {
      setOverlay(null);
      hideNativeOverlay();
    }, ttlMs);
    return () => clearTimeout(ttl);
  }, [overlay]);

  if (!overlay) return null;

  const dpr = window.devicePixelRatio || 1;
  const vw = window.innerWidth || 1920;
  const vh = window.innerHeight || 1080;

  if (overlay.kind === "approval") {
    const cssX = Math.round(overlay.x / dpr);
    const cssY = Math.round(overlay.y / dpr);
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
            left: Math.max(8, Math.min(vw - 260, cssX + 24)),
            top: Math.max(8, Math.min(vh - 36, cssY - 12)),
            padding: "3px 8px",
            borderRadius: "6px",
            background: "rgba(3, 14, 20, 0.88)",
            border: "1px solid rgba(34, 211, 238, 0.5)",
            color: "#22d3ee",
            fontFamily: "monospace",
            fontSize: "11px",
          }}
        >
          {overlay.tool} ({overlay.x}, {overlay.y})
        </div>
      </div>
    );
  }

  const hasCoords = typeof overlay.x === "number" && typeof overlay.y === "number";
  if (!hasCoords) {
    return (
      <div
        style={{
          position: "fixed",
          inset: 0,
          pointerEvents: "none",
          background: "transparent",
          display: "flex",
          justifyContent: "center",
          alignItems: "flex-start",
          paddingTop: "28px",
        }}
      >
        <div
          style={{
            padding: "8px 16px",
            borderRadius: "999px",
            background: "rgba(3, 14, 20, 0.92)",
            border: "1px solid #10b981",
            boxShadow: "0 0 20px rgba(16, 185, 129, 0.4)",
            color: "#6ee7b7",
            fontFamily: "ui-sans-serif, system-ui, sans-serif",
            fontSize: "13px",
            fontWeight: 600,
            letterSpacing: "0.02em",
          }}
        >
          GUIDE · {overlay.label}
        </div>
      </div>
    );
  }

  const cssX = Math.round((overlay.x as number) / dpr);
  const cssY = Math.round((overlay.y as number) / dpr);
  const hasEnd = typeof overlay.end_x === "number" && typeof overlay.end_y === "number";
  const endCssX = hasEnd ? Math.round((overlay.end_x as number) / dpr) : cssX;
  const endCssY = hasEnd ? Math.round((overlay.end_y as number) / dpr) : cssY;
  const pillLeft = Math.max(8, Math.min(vw - 280, cssX + 26));
  const pillTop = Math.max(8, Math.min(vh - 44, cssY - 14));

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        pointerEvents: "none",
        background: "transparent",
      }}
    >
      <style>{`
        @keyframes caelus-guide-pulse {
          0% { transform: scale(0.95); opacity: 0.95; }
          50% { transform: scale(1.16); opacity: 0.65; }
          100% { transform: scale(0.95); opacity: 0.95; }
        }
      `}</style>
      {hasEnd && (
        <svg
          width={vw}
          height={vh}
          style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
        >
          <defs>
            <marker
              id="caelus-guide-arrow"
              markerWidth="10"
              markerHeight="10"
              refX="8"
              refY="3"
              orient="auto"
            >
              <path d="M0,0 L0,6 L9,3 z" fill="#10b981" />
            </marker>
          </defs>
          <line
            x1={cssX}
            y1={cssY}
            x2={endCssX}
            y2={endCssY}
            stroke="#10b981"
            strokeWidth="2.5"
            strokeDasharray="6 5"
            markerEnd="url(#caelus-guide-arrow)"
          />
          <circle
            cx={endCssX}
            cy={endCssY}
            r="10"
            fill="rgba(16, 185, 129, 0.14)"
            stroke="#10b981"
            strokeWidth="2"
          />
        </svg>
      )}
      <div
        style={{
          position: "absolute",
          left: cssX - 20,
          top: cssY - 20,
          width: 40,
          height: 40,
          borderRadius: "50%",
          border: "2.5px solid #10b981",
          boxShadow: "0 0 18px rgba(16, 185, 129, 0.75)",
          background: "rgba(16, 185, 129, 0.16)",
          animation: "caelus-guide-pulse 1.6s ease-in-out infinite",
        }}
      />
      <div
        style={{
          position: "absolute",
          left: pillLeft,
          top: pillTop,
          maxWidth: 268,
          padding: "5px 10px",
          borderRadius: "8px",
          background: "rgba(3, 14, 20, 0.92)",
          border: "1px solid #10b981",
          boxShadow: "0 0 16px rgba(16, 185, 129, 0.35)",
          color: "#6ee7b7",
          fontFamily: "ui-sans-serif, system-ui, sans-serif",
          fontSize: "12px",
          fontWeight: 600,
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        GUIDE · {overlay.label}
      </div>
    </div>
  );
};
