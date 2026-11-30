import React from "react";
import { SaturaParticleCanvas } from "./satura/SaturaParticleCanvas";
import { LunaEllipticalCanvas } from "./luna/LunaEllipticalCanvas";
import { OrbitaGimbalCanvas } from "./orbita/OrbitaGimbalCanvas";
import { ThenaPixelCanvas } from "./thena/ThenaPixelCanvas";

export type CharacterFamily = "satura" | "luna" | "orbita" | "thena";

export interface CharacterProps {
  size?: number;
  className?: string;
  state?: string;
  isStreaming?: boolean;
  interactive?: boolean;
  entryKey?: number;
  onClick?: () => void;
  onDoubleClick?: () => void;
  onMouseDown?: (e: React.MouseEvent<HTMLCanvasElement>) => void;
}

export const SaturaCharacter: React.FC<CharacterProps> = ({
  size = 80,
  className = "",
  state = "IDLE",
  isStreaming = false,
  interactive = false,
  entryKey = 0,
  onClick,
  onDoubleClick,
  onMouseDown,
}) => (
  <SaturaParticleCanvas
    size={size}
    state={state}
    isStreaming={isStreaming}
    interactive={interactive}
    entryKey={entryKey}
    className={`celestial-char-satura ${className}`}
    onClick={onClick}
    onDoubleClick={onDoubleClick}
    onMouseDown={onMouseDown}
  />
);

export const LunaCharacter: React.FC<CharacterProps> = ({
  size = 80,
  className = "",
  state = "IDLE",
  isStreaming = false,
  interactive = false,
  entryKey = 0,
  onClick,
  onDoubleClick,
  onMouseDown,
}) => (
  <LunaEllipticalCanvas
    size={size}
    state={state}
    isStreaming={isStreaming}
    interactive={interactive}
    entryKey={entryKey}
    className={`celestial-char-luna ${className}`}
    onClick={onClick}
    onDoubleClick={onDoubleClick}
    onMouseDown={onMouseDown}
  />
);

export const OrbitaCharacter: React.FC<CharacterProps> = ({
  size = 80,
  className = "",
  state = "IDLE",
  isStreaming = false,
  interactive = false,
  entryKey = 0,
  onClick,
  onDoubleClick,
  onMouseDown,
}) => (
  <OrbitaGimbalCanvas
    size={size}
    state={state}
    isStreaming={isStreaming}
    interactive={interactive}
    entryKey={entryKey}
    className={`celestial-char-orbita ${className}`}
    onClick={onClick}
    onDoubleClick={onDoubleClick}
    onMouseDown={onMouseDown}
  />
);

export const ThenaCharacter: React.FC<CharacterProps> = ({
  size = 80,
  className = "",
  state = "IDLE",
  isStreaming = false,
  interactive = false,
  entryKey = 0,
  onClick,
  onDoubleClick,
  onMouseDown,
}) => (
  <ThenaPixelCanvas
    size={size}
    state={state}
    isStreaming={isStreaming}
    interactive={interactive}
    entryKey={entryKey}
    className={`celestial-char-thena ${className}`}
    onClick={onClick}
    onDoubleClick={onDoubleClick}
    onMouseDown={onMouseDown}
  />
);
