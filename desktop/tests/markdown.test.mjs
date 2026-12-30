import assert from "node:assert/strict";
import { test } from "node:test";
import { parseMarkdownBlocks, parseInlineTokens, stripYamlFrontmatter } from "../src/components/common/markdownParser.ts";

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

test("parses GFM tables with alignment and body rows", () => {
  const md = [
    "| Name | Role | Score |",
    "| :--- | :---: | ---: |",
    "| Satura | Companion | 98 |",
    "| Architect | Engineering | 95 |",
  ].join("\n");
  const blocks = parseMarkdownBlocks(md);
  assert.equal(blocks.length, 1);
  assert.equal(blocks[0].type, "table");
  assert.deepEqual(blocks[0].headers, ["Name", "Role", "Score"]);
  assert.deepEqual(blocks[0].aligns, ["left", "center", "right"]);
  assert.deepEqual(blocks[0].rows, [
    ["Satura", "Companion", "98"],
    ["Architect", "Engineering", "95"],
  ]);
});

test("strips YAML frontmatter before parsing note previews", () => {
  const md = "---\ntitle: My Note\ntags: [a, b]\naliases:\n  - Alias\n---\n\n# Heading\nBody **bold**";
  assert.equal(stripYamlFrontmatter(md), "# Heading\nBody **bold**");
  const blocks = parseMarkdownBlocks(md);
  assert.deepEqual(
    blocks.map((b) => b.type),
    ["heading", "paragraph"],
  );
  assert.ok(!JSON.stringify(blocks).includes("tags:"));
});

test("handles CRLF/BOM frontmatter and leaves unterminated blocks alone", () => {
  assert.equal(stripYamlFrontmatter("\uFEFF---\r\ntitle: X\r\n---\r\nBody"), "Body");
  assert.equal(stripYamlFrontmatter("---\ntitle: X\nno closing"), "---\ntitle: X\nno closing");
  assert.equal(stripYamlFrontmatter("Intro\n\n---\n\nMore"), "Intro\n\n---\n\nMore");
  assert.equal(stripYamlFrontmatter("---\ntitle: X\n...\nBody"), "Body");
});

test("renders wikilinks as display text and drops horizontal rules", () => {
  const tokens = parseInlineTokens("See [[Tauri|Tauri v2]], [[Rust#Sandboxing]] and ![[diagram.png]]");
  assert.equal(tokens.map((t) => t.text).join(""), "See Tauri v2, Rust and diagram.png");
  const blocks = parseMarkdownBlocks("Above\n\n---\n\nBelow");
  assert.deepEqual(
    blocks.map((b) => b.text),
    ["Above", "Below"],
  );
});
