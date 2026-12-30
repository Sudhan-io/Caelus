import React from "react";
import { MarkdownText } from "../common/MarkdownText";

interface SpeechBubbleProps {
  text: string;
  author?: string;
  onDismiss: () => void;
  draggable?: boolean;
}

export const SpeechBubble: React.FC<SpeechBubbleProps> = ({
  text,
  author = "Caelus Core",
  onDismiss,
  draggable = false,
}) => {
  return (
    <div
      className="speech-bubble-portal"
      data-tauri-drag-region={draggable || undefined}
    >
      <div className="bubble-top-strip">
        <span className="bubble-author-title">{author}</span>
        <button
          className="bubble-close-glyph"
          onClick={(e) => {
            e.stopPropagation();
            onDismiss();
          }}
          title="Dismiss speech bubble"
        >
          ✕
        </button>
      </div>
      <div className="bubble-text-content"><MarkdownText content={text} compact /></div>
    </div>
  );
};
