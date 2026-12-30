import React, { useMemo } from "react";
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
              fontFamily: "var(--font-mono)",
              fontSize: "var(--text-code)",
              padding: "2px 6px",
              borderRadius: "4px",
              background: "var(--bg-card-hover)",
              border: "1px solid var(--border-subtle)",
              color: "var(--text-primary)",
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
export const MarkdownText: React.FC<MarkdownTextProps> = React.memo(({ content, compact = false }) => {
  const blocks = useMemo(() => parseMarkdownBlocks(content), [content]);
  if (blocks.length === 0) return null;
  const gap = compact ? "6px" : "12px";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap, whiteSpace: "pre-wrap" }}>
      {blocks.map((block, bIdx) => {
        const key = `md_${bIdx}`;
        switch (block.type) {
          case "heading": {
            const size = compact
              ? "var(--text-sm)"
              : block.level === 1
                ? "var(--text-heading)"
                : block.level === 2
                  ? "19px"
                  : "17px";
            return (
              <div
                key={key}
                style={{
                  fontFamily: "var(--font-display)",
                  fontWeight: 600,
                  fontSize: size,
                  lineHeight: 1.35,
                  color: "var(--text-primary)",
                  marginTop: bIdx === 0 || compact ? 0 : "8px",
                }}
              >
                {renderInline(block.text, key)}
              </div>
            );
          }
          case "ul":
            return (
              <ul
                key={key}
                style={{
                  margin: 0,
                  paddingLeft: compact ? "18px" : "22px",
                  lineHeight: compact ? 1.5 : "var(--leading-reply)",
                  display: "flex",
                  flexDirection: "column",
                  gap: compact ? "2px" : "4px",
                }}
              >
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
                style={{
                  margin: 0,
                  paddingLeft: compact ? "18px" : "22px",
                  lineHeight: compact ? 1.5 : "var(--leading-reply)",
                  display: "flex",
                  flexDirection: "column",
                  gap: compact ? "2px" : "4px",
                }}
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
                  padding: "2px 12px",
                  borderLeft: "3px solid var(--border-medium)",
                  color: "var(--text-secondary)",
                }}
              >
                {renderInline(block.text, key)}
              </blockquote>
            );
          case "table":
            return (
              <div
                key={key}
                style={{
                  width: "100%",
                  overflowX: "auto",
                  borderRadius: "var(--radius-sm)",
                  border: "1px solid var(--border-subtle)",
                  background: "var(--bg-card)",
                }}
              >
                <table
                  style={{
                    width: "100%",
                    borderCollapse: "collapse",
                    fontFamily: "var(--font-ui)",
                    fontSize: compact ? "var(--text-xs)" : "var(--text-sm)",
                    lineHeight: 1.5,
                    whiteSpace: "normal",
                  }}
                >
                  <thead>
                    <tr style={{ background: "var(--bg-card-hover)" }}>
                      {block.headers.map((hdr, cIdx) => (
                        <th
                          key={`${key}_th_${cIdx}`}
                          style={{
                            padding: compact ? "6px 10px" : "8px 12px",
                            textAlign: block.aligns[cIdx] || "left",
                            fontWeight: 600,
                            color: "var(--text-primary)",
                            borderBottom: "1px solid var(--border-medium)",
                          }}
                        >
                          {renderInline(hdr, `${key}_th_${cIdx}`)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {block.rows.map((row, rIdx) => (
                      <tr key={`${key}_tr_${rIdx}`}>
                        {row.map((cell, cIdx) => (
                          <td
                            key={`${key}_td_${rIdx}_${cIdx}`}
                            style={{
                              padding: compact ? "6px 10px" : "8px 12px",
                              textAlign: block.aligns[cIdx] || "left",
                              color: "var(--text-primary)",
                              borderBottom:
                                rIdx < block.rows.length - 1
                                  ? "1px solid var(--border-subtle)"
                                  : "none",
                            }}
                          >
                            {renderInline(cell, `${key}_td_${rIdx}_${cIdx}`)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          case "code":
            return (
              <pre
                key={key}
                className="font-mono"
                style={{
                  margin: 0,
                  padding: compact ? "8px 10px" : "12px 14px",
                  borderRadius: "var(--radius-sm)",
                  background: "var(--bg-card)",
                  border: "1px solid var(--border-subtle)",
                  color: "var(--text-primary)",
                  fontFamily: "var(--font-mono)",
                  fontSize: "var(--text-code)",
                  lineHeight: 1.5,
                  overflowX: "auto",
                  whiteSpace: "pre",
                }}
              >
                <code>{block.text}</code>
              </pre>
            );
          default:
            return (
              <div key={key} style={{ lineHeight: compact ? 1.45 : "var(--leading-reply)" }}>
                {renderInline(block.text, key)}
              </div>
            );
        }
      })}
    </div>
  );
});
MarkdownText.displayName = "MarkdownText";
