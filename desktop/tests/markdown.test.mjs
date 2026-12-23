import assert from "node:assert/strict";
import { test } from "node:test";
import { parseMarkdownBlocks, parseInlineTokens } from "../src/components/common/markdownParser.ts";

test("parses headings, lists, and fenced code blocks", () => {
  const md = [
    "# Title",
    "A **bold** line 😊",
    "- One",
    "- Two",
    "1. First",
    "```py",
    "print('hi')",
    "```",
  ].join("\n");

  const blocks = parseMarkdownBlocks(md);
  assert.equal(blocks[0].type, "heading");
  assert.equal(blocks[0].level, 1);
  assert.equal(blocks[0].text, "Title");
  assert.equal(blocks[1].type, "paragraph");
  assert.ok(blocks[1].text.includes("😊"));
  assert.equal(blocks[2].type, "ul");
  assert.deepEqual(blocks[2].items, ["One", "Two"]);
  assert.equal(blocks[3].type, "ol");
  assert.deepEqual(blocks[3].items, ["First"]);
  assert.equal(blocks[4].type, "code");
  assert.equal(blocks[4].lang, "py");
  assert.equal(blocks[4].text, "print('hi')");
});

test("parses inline bold, italic, code, and safe links", () => {
  const tokens = parseInlineTokens("Use **bold**, *italic*, `x = 1`, [docs](https://example.com)");
  assert.ok(tokens.some((t) => t.type === "bold" && t.text === "bold"));
  assert.ok(tokens.some((t) => t.type === "italic" && t.text === "italic"));
  assert.ok(tokens.some((t) => t.type === "code" && t.text === "x = 1"));
  assert.ok(tokens.some((t) => t.type === "link" && t.text === "docs" && t.href === "https://example.com"));
});

test("treats raw HTML and javascript: links as plain text", () => {
  const html = "<script>alert(1)</script> <img src=x onerror=alert(2)> [bad](javascript:alert(3))";
  const tokens = parseInlineTokens(html);
  assert.ok(tokens.every((t) => t.type !== "link"), "javascript: URL must not become a link");
  const joined = tokens.map((t) => t.text).join("");
  assert.ok(joined.includes("<script>alert(1)</script>"));
  assert.ok(joined.includes("<img src=x onerror=alert(2)>"));
});

test("preserves ordered list start numbering across separated blocks", () => {
  const md = "1. First\n\n2. Second\n\n3. Third";
  const olBlocks = parseMarkdownBlocks(md).filter((b) => b.type === "ol");
  assert.equal(olBlocks.length, 3);
  assert.deepEqual(
    olBlocks.map((b) => b.start),
    [1, 2, 3],
  );
});
