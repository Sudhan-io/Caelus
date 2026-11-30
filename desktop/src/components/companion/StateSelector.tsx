import React from "react";
import { CompanionVisualState } from "./CompanionOrb";

interface StateSelectorProps {
  activeState: CompanionVisualState;
  onSelectState: (s: CompanionVisualState) => void;
}

const ALL_STATES: CompanionVisualState[] = [
  "IDLE",
  "LISTENING",
  "THINKING",
  "TEXT_STREAMING",
  "AUDIO_SPEAKING",
  "WORKING",
  "WAITING",
  "APPROVAL",
  "SUCCESS",
  "ERROR",
];

export const StateSelector: React.FC<StateSelectorProps> = ({
  activeState,
  onSelectState,
}) => {
  const formatStateLabel = (s: CompanionVisualState) => {
    const base = s.replace("_", " ");
    if (s === "LISTENING" || s === "AUDIO_SPEAKING" || s === "APPROVAL") {
      return `${base} [PROTOTYPE]`;
    }
    return base;
  };

  return (
    <div className="state-selector-strip" title="Manual Testing State Switcher">
      <span className="strip-title">STATE:</span>
      <div className="strip-buttons">
        {ALL_STATES.map((s) => (
          <button
            key={s}
            className={`state-pip-btn ${activeState === s ? "active" : ""}`}
            onClick={(e) => {
              e.stopPropagation();
              onSelectState(s);
            }}
          >
            {formatStateLabel(s)}
          </button>
        ))}
      </div>
    </div>
  );
};
