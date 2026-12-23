import React from "react";
import { parseInlineTokens, parseMarkdownBlocks } from "./markdownParser";

interface MarkdownTextProps {
  content: string;
  compact?: boolean;
}

const renderInline = (text: string, keyPrefix: string): React.ReactNode[] =>
  parseInlineTokens(text).map((tok, idx) => {
    const key = `${keyPrefix}_${idx}`;
    switch (tok.type) {
      case "code":
        return (
          <code
            key={key}
            className="font-mono"
            style={{
              fontSize: "0.9em",
              padding: "1px 5px",
              borderRadius: "4px",
              background: "rgba(148, 163, 184, 0.16)",
              border: "1px solid rgba(148, 163, 184, 0.22)",
            }}
          >
            {tok.text}
          </code>
        );
      case "bold":
        return <strong key={key} style={{ fontWeight: 600 }}>{tok.text}</strong>;
      case "italic":
        return <em key={key}>{tok.text}</em>;
      case "strike":
        return <del key={key}>{tok.text}</del>;
      case "link":
        return (
          <a
            key={key}
            href={tok.href}
            target="_blank"
            rel="noopener noreferrer"
            style={{ color: "#60a5fa", textDecoration: "underline" }}
          >
            {tok.text}
          </a>
        );
      default:
        return <React.Fragment key={key}>{tok.text}</React.Fragment>;
    }
  });

/** Safe Markdown renderer using React elements only (zero dangerouslySetInnerHTML / raw HTML). */
export const MarkdownText: React.FC<MarkdownTextProps> = ({ content, compact = false }) => {
  const blocks = parseMarkdownBlocks(content);
  if (blocks.length === 0) return null;
  const gap = compact ? "4px" : "8px";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap, whiteSpace: "pre-wrap" }}>
      {blocks.map((block, bIdx) => {
        const key = `md_${bIdx}`;
        switch (block.type) {
          case "heading": {
            const size =
              block.level === 1 ? "1.2em" : block.level === 2 ? "1.1em" : "1.02em";
            return (
              <div
                key={key}
                style={{
                  fontWeight: 650,
                  fontSize: compact ? "1.02em" : size,
                  lineHeight: 1.35,
                  marginTop: bIdx === 0 || compact ? 0 : "4px",
                }}
              >
                {renderInline(block.text, key)}
              </div>
            );
          }
          case "ul":
            return (
              <ul key={key} style={{ margin: 0, paddingLeft: compact ? "16px" : "20px", lineHeight: 1.55 }}>
                {block.items.map((item, iIdx) => (
                  <li key={`${key}_li_${iIdx}`}>{renderInline(item, `${key}_li_${iIdx}`)}</li>
                ))}
              </ul>
            );
          case "ol":
            return (
              <ol
                key={key}
                start={block.start}
                style={{ margin: 0, paddingLeft: compact ? "18px" : "22px", lineHeight: 1.55 }}
              >
                {block.items.map((item, iIdx) => (
                  <li key={`${key}_li_${iIdx}`}>{renderInline(item, `${key}_li_${iIdx}`)}</li>
                ))}
              </ol>
            );
          case "blockquote":
            return (
              <blockquote
                key={key}
                style={{
                  margin: 0,
                  paddingLeft: "10px",
                  borderLeft: "2px solid rgba(148, 163, 184, 0.45)",
                  opacity: 0.9,
                }}
              >
                {renderInline(block.text, key)}
              </blockquote>
            );
          case "code":
            return (
              <pre
                key={key}
                className="font-mono"
                style={{
                  margin: 0,
                  padding: compact ? "6px 8px" : "10px 12px",
                  borderRadius: "6px",
                  background: "rgba(15, 23, 42, 0.65)",
                  border: "1px solid rgba(148, 163, 184, 0.22)",
                  fontSize: compact ? "0.85em" : "0.88em",
                  lineHeight: 1.45,
                  overflowX: "auto",
                  whiteSpace: "pre",
                }}
              >
                <code>{block.text}</code>
              </pre>
            );
          default:
            return (
              <div key={key} style={{ lineHeight: compact ? 1.4 : 1.6 }}>
                {renderInline(block.text, key)}
              </div>
            );
        }
      })}
    </div>
  );
};
