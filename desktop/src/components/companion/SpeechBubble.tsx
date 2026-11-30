import React from "react";

interface SpeechBubbleProps {
  text: string;
  author?: string;
  onDismiss: () => void;
}

export const SpeechBubble: React.FC<SpeechBubbleProps> = ({
  text,
  author = "CAELUS CORE",
  onDismiss,
}) => {
  return (
    <div className="speech-bubble-portal" data-tauri-drag-region>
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
      <div className="bubble-text-content">{text}</div>
    </div>
  );
};
