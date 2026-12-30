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
  step?: number | string | null;
  step_index?: number | null;
}

type ActiveOverlay =
  | {
      kind: "approval";
      seq: number;
      tool: string;
      x: number;
      y: number;
    }
  | {
      kind: "guide";
      seq: number;
      tool: string;
      label: string;
      stepBadge: string | null;
      x?: number | null;
      y?: number | null;
      end_x?: number | null;
      end_y?: number | null;
    };

const GUIDE_TTL_MS = 8000;
const APPROVAL_TTL_MS = 32000;
const TARGET_RADIUS = 20;
const PILL_MAX_WIDTH = 272;
const PILL_EST_HEIGHT = 44;
const VIEWPORT_PAD = 12;

const clamp = (value: number, min: number, max: number): number =>
  Math.max(min, Math.min(max, value));

const isFiniteCoord = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

const formatStepBadge = (payload: GuideOverlayPayload): string | null => {
  const rawStep = payload.step;
  if (typeof rawStep === "number" && Number.isFinite(rawStep) && rawStep >= 1) {
    return `STEP ${Math.floor(rawStep)}`;
  }
  if (typeof rawStep === "string") {
    const trimmed = rawStep.trim();
    if (trimmed) {
      return /^step\b/i.test(trimmed) ? trimmed.toUpperCase() : `STEP ${trimmed}`;
    }
  }
  const idx = payload.step_index;
  if (typeof idx === "number" && Number.isFinite(idx) && idx >= 0) {
    return `STEP ${Math.floor(idx) + 1}`;
  }
  return null;
};

const computeCalloutAnchor = (
  targetX: number,
  targetY: number,
  pillLeft: number,
  pillTop: number,
  pillWidth: number,
  pillHeight: number,
): { x1: number; y1: number; x2: number; y2: number } => {
  const pillCx = pillLeft + pillWidth / 2;
  const pillCy = pillTop + pillHeight / 2;
  const x1 = clamp(targetX, pillLeft, pillLeft + pillWidth);
  const y1 = clamp(targetY, pillTop, pillTop + pillHeight);
  const dx = targetX - pillCx;
  const dy = targetY - pillCy;
  const dist = Math.hypot(dx, dy) || 1;
  const x2 = targetX - (dx / dist) * (TARGET_RADIUS + 4);
  const y2 = targetY - (dy / dist) * (TARGET_RADIUS + 4);
  return { x1, y1, x2, y2 };
};

const hideNativeOverlay = () => {
  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
    import("@tauri-apps/api/core")
      .then(({ invoke }) => invoke("hide_overlay"))
      .catch(() => {});
  }
};

const OverlayStyles: React.FC = () => (
  <style>{`
    @keyframes caelus-guide-pulse {
      0% { transform: scale(0.95); opacity: 0.95; }
      50% { transform: scale(1.16); opacity: 0.65; }
      100% { transform: scale(0.95); opacity: 0.95; }
    }
    @keyframes caelus-ttl-shrink {
      from { transform: scaleX(1); }
      to { transform: scaleX(0); }
    }
  `}</style>
);

export const AnnotationOverlay: React.FC = () => {
  const [overlay, setOverlay] = useState<ActiveOverlay | null>(null);

  useEffect(() => {
    let cancelled = false;
    let seq = 0;
    const unlisteners: (() => void)[] = [];

    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      import("@tauri-apps/api/event")
        .then(async ({ listen }) => {
          const u1 = await listen<GhostTarget>("caelus://overlay-annotate", (e) => {
            if (e.payload && isFiniteCoord(e.payload.x) && isFiniteCoord(e.payload.y)) {
              seq += 1;
              setOverlay({
                kind: "approval",
                seq,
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
            seq += 1;
            setOverlay({
              kind: "guide",
              seq,
              tool,
              label,
              stepBadge: formatStepBadge(p),
              x: isFiniteCoord(p.x) ? p.x : null,
              y: isFiniteCoord(p.y) ? p.y : null,
              end_x: isFiniteCoord(p.end_x) ? p.end_x : null,
              end_y: isFiniteCoord(p.end_y) ? p.end_y : null,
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
        })
        .catch((e) => {
          console.warn("[AnnotationOverlay] Event listener registration failed:", e);
        });
    }

    return () => {
      cancelled = true;
      unlisteners.forEach((fn) => fn());
    };
  }, []);

  useEffect(() => {
    if (!overlay) return;
    const ttlMs = overlay.kind === "guide" ? GUIDE_TTL_MS : APPROVAL_TTL_MS;
    const ttl = setTimeout(() => {
      setOverlay(null);
      hideNativeOverlay();
    }, ttlMs);
    return () => clearTimeout(ttl);
  }, [overlay]);

  if (!overlay) return null;

  const dpr = Number.isFinite(window.devicePixelRatio) && window.devicePixelRatio > 0 ? window.devicePixelRatio : 1;
  const vw = window.innerWidth || 1920;
  const vh = window.innerHeight || 1080;
  const ttlMs = overlay.kind === "guide" ? GUIDE_TTL_MS : APPROVAL_TTL_MS;

  if (overlay.kind === "approval") {
    const cssX = clamp(Math.round(overlay.x / dpr), TARGET_RADIUS + 4, Math.max(TARGET_RADIUS + 4, vw - TARGET_RADIUS - 4));
    const cssY = clamp(Math.round(overlay.y / dpr), TARGET_RADIUS + 4, Math.max(TARGET_RADIUS + 4, vh - TARGET_RADIUS - 4));
    const pillLeft = clamp(cssX + 24, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vw - 268));
    const pillTop = clamp(cssY - 12, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vh - 40));
    return (
      <div style={{ position: "fixed", inset: 0, pointerEvents: "none", background: "transparent" }}>
        <OverlayStyles />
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
          key={`approval-pill-${overlay.seq}`}
          style={{
            position: "absolute",
            left: pillLeft,
            top: pillTop,
            padding: "4px 8px 6px",
            borderRadius: "6px",
            background: "rgba(3, 14, 20, 0.9)",
            border: "1px solid rgba(34, 211, 238, 0.5)",
            color: "#22d3ee",
            fontFamily: "var(--font-mono)",
            fontSize: "var(--text-code)",
            overflow: "hidden",
          }}
        >
          <span>{overlay.tool} ({overlay.x}, {overlay.y})</span>
          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              height: 2,
              background: "#22d3ee",
              transformOrigin: "left center",
              animation: `caelus-ttl-shrink ${ttlMs}ms linear forwards`,
            }}
          />
        </div>
      </div>
    );
  }

  const hasCoords = isFiniteCoord(overlay.x) && isFiniteCoord(overlay.y);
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
        <OverlayStyles />
        <div
          key={`guide-banner-${overlay.seq}`}
          style={{
            position: "relative",
            padding: "8px 16px 10px",
            borderRadius: "10px",
            background: "rgba(3, 14, 20, 0.94)",
            border: "1px solid #10b981",
            boxShadow: "0 0 20px rgba(16, 185, 129, 0.4)",
            color: "#6ee7b7",
            fontFamily: "var(--font-ui)",
            fontSize: "var(--text-sm)",
            fontWeight: 500,
            display: "flex",
            alignItems: "center",
            gap: "8px",
            overflow: "hidden",
          }}
        >
          {overlay.stepBadge && (
            <span
              style={{
                padding: "2px 6px",
                borderRadius: "4px",
                background: "rgba(16, 185, 129, 0.2)",
                border: "1px solid rgba(16, 185, 129, 0.55)",
                color: "#a7f3d0",
                fontSize: "10px",
                fontWeight: 700,
                letterSpacing: "0.06em",
              }}
            >
              {overlay.stepBadge}
            </span>
          )}
          <span>Guide · {overlay.label}</span>
          <div
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              bottom: 0,
              height: 2,
              background: "#10b981",
              transformOrigin: "left center",
              animation: `caelus-ttl-shrink ${ttlMs}ms linear forwards`,
            }}
          />
        </div>
      </div>
    );
  }

  const cssX = clamp(Math.round((overlay.x as number) / dpr), TARGET_RADIUS + VIEWPORT_PAD, Math.max(TARGET_RADIUS + VIEWPORT_PAD, vw - TARGET_RADIUS - VIEWPORT_PAD));
  const cssY = clamp(Math.round((overlay.y as number) / dpr), TARGET_RADIUS + VIEWPORT_PAD, Math.max(TARGET_RADIUS + VIEWPORT_PAD, vh - TARGET_RADIUS - VIEWPORT_PAD));
  const hasEnd = isFiniteCoord(overlay.end_x) && isFiniteCoord(overlay.end_y);
  const endCssX = hasEnd ? clamp(Math.round((overlay.end_x as number) / dpr), VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vw - VIEWPORT_PAD)) : cssX;
  const endCssY = hasEnd ? clamp(Math.round((overlay.end_y as number) / dpr), VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vh - VIEWPORT_PAD)) : cssY;

  const preferLeft = cssX > vw - PILL_MAX_WIDTH - 76;
  const rawPillLeft = preferLeft ? cssX - PILL_MAX_WIDTH - 48 : cssX + 48;
  const pillLeft = clamp(rawPillLeft, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vw - PILL_MAX_WIDTH - VIEWPORT_PAD));
  const pillTop = clamp(cssY - Math.round(PILL_EST_HEIGHT / 2), VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vh - PILL_EST_HEIGHT - VIEWPORT_PAD));
  const calloutArrow = computeCalloutAnchor(cssX, cssY, pillLeft, pillTop, PILL_MAX_WIDTH, PILL_EST_HEIGHT);

  return (
    <div style={{ position: "fixed", inset: 0, pointerEvents: "none", background: "transparent" }}>
      <OverlayStyles />
      <svg width={vw} height={vh} style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        <defs>
          <marker id="caelus-guide-arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
            <path d="M0,0 L0,6 L9,3 z" fill="#10b981" />
          </marker>
          <marker id="caelus-callout-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
            <path d="M0,0 L0,6 L7,3 z" fill="#34d399" />
          </marker>
        </defs>
        <line
          x1={calloutArrow.x1}
          y1={calloutArrow.y1}
          x2={calloutArrow.x2}
          y2={calloutArrow.y2}
          stroke="#34d399"
          strokeWidth="2"
          strokeLinecap="round"
          markerEnd="url(#caelus-callout-arrow)"
        />
        {hasEnd && (
          <>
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
            <circle cx={endCssX} cy={endCssY} r="10" fill="rgba(16, 185, 129, 0.14)" stroke="#10b981" strokeWidth="2" />
          </>
        )}
      </svg>
      <div
        style={{
          position: "absolute",
          left: cssX - TARGET_RADIUS,
          top: cssY - TARGET_RADIUS,
          width: TARGET_RADIUS * 2,
          height: TARGET_RADIUS * 2,
          borderRadius: "50%",
          border: "2.5px solid #10b981",
          boxShadow: "0 0 18px rgba(16, 185, 129, 0.75)",
          background: "rgba(16, 185, 129, 0.16)",
          animation: "caelus-guide-pulse 1.6s ease-in-out infinite",
        }}
      />
      <div
        key={`guide-pill-${overlay.seq}`}
        style={{
          position: "absolute",
          left: pillLeft,
          top: pillTop,
          width: PILL_MAX_WIDTH,
          padding: "7px 10px 9px",
          borderRadius: "8px",
          background: "rgba(3, 14, 20, 0.94)",
          border: "1px solid #10b981",
          boxShadow: "0 0 16px rgba(16, 185, 129, 0.35)",
          color: "#6ee7b7",
          fontFamily: "var(--font-ui)",
          fontSize: "var(--text-xs)",
          fontWeight: 500,
          display: "flex",
          flexDirection: "column",
          gap: "2px",
          overflow: "hidden",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          {overlay.stepBadge && (
            <span
              style={{
                padding: "1px 5px",
                borderRadius: "4px",
                background: "rgba(16, 185, 129, 0.22)",
                border: "1px solid rgba(16, 185, 129, 0.55)",
                color: "#a7f3d0",
                fontSize: "10px",
                fontWeight: 700,
                letterSpacing: "0.06em",
                flexShrink: 0,
              }}
            >
              {overlay.stepBadge}
            </span>
          )}
          <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
            Guide · {overlay.label}
          </span>
        </div>
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            bottom: 0,
            height: 2,
            background: "#10b981",
            transformOrigin: "left center",
            animation: `caelus-ttl-shrink ${ttlMs}ms linear forwards`,
          }}
        />
      </div>
    </div>
  );
};
