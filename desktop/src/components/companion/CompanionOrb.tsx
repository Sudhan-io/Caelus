import React from "react";
import {
  CharacterFamily,
  SaturaCharacter,
  LunaCharacter,
  OrbitaCharacter,
  ThenaCharacter,
} from "../characters/CelestialCharacters";

export type CompanionVisualState =
  | "IDLE"
  | "LISTENING"
  | "THINKING"
  | "TEXT_STREAMING"
  | "AUDIO_SPEAKING"
  | "WORKING"
  | "WAITING"
  | "APPROVAL"
  | "SUCCESS"
  | "ERROR";

interface CompanionOrbProps {
  state: CompanionVisualState;
  characterFamily: CharacterFamily;
  onClick: () => void;
  onDoubleClick?: () => void;
}

export const CompanionOrb: React.FC<CompanionOrbProps> = ({
  state,
  characterFamily,
  onClick,
  onDoubleClick,
}) => {
  const renderCharacter = () => {
    const isStreaming = state === "TEXT_STREAMING" || state === "AUDIO_SPEAKING";
    switch (characterFamily) {
      case "satura":
        return <SaturaCharacter size={72} state={state} isStreaming={isStreaming} />;
      case "luna":
        return <LunaCharacter size={72} state={state} isStreaming={isStreaming} />;
      case "orbita":
        return <OrbitaCharacter size={72} state={state} isStreaming={isStreaming} />;
      case "thena":
        return <ThenaCharacter size={72} state={state} isStreaming={isStreaming} />;
      default:
        return <SaturaCharacter size={72} state={state} isStreaming={isStreaming} />;
    }
  };

  const getStatusLabel = () => {
    switch (state) {
      case "IDLE":
        return "IDLE";
      case "LISTENING":
        return "LISTENING [PROTOTYPE]";
      case "THINKING":
        return "THINKING";
      case "TEXT_STREAMING":
        return "TEXT STREAMING";
      case "AUDIO_SPEAKING":
        return "AUDIO [PROTOTYPE]";
      case "WORKING":
        return "WORKING";
      case "WAITING":
        return "WAITING";
      case "APPROVAL":
        return "APPROVAL [PROTOTYPE]";
      case "SUCCESS":
        return "SUCCESS";
      case "ERROR":
        return "ERROR";
    }
  };

  const getStateClass = () => {
    switch (state) {
      case "IDLE":
        return "idle";
      case "LISTENING":
      case "THINKING":
        return "listening";
      case "TEXT_STREAMING":
      case "AUDIO_SPEAKING":
        return "speaking";
      case "WORKING":
      case "WAITING":
        return "working";
      case "APPROVAL":
        return "approval";
      case "SUCCESS":
        return "success";
      case "ERROR":
        return "error";
      default:
        return "idle";
    }
  };

  return (
    <div
      className={`companion-orb ${getStateClass()}`}
      onClick={onClick}
      onDoubleClick={onDoubleClick}
      data-tauri-drag-region
    >
      <div className="avatar-frame">{renderCharacter()}</div>
      <div className="status-label">
        <span className="dot" />
        <span className="text">{getStatusLabel()}</span>
      </div>
    </div>
  );
};
