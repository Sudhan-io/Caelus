import assert from "node:assert/strict";
import { test } from "node:test";
import { scoreFileMatch } from "../src/utils/fileIndex.ts";

test("scoreFileMatch ranks exact, prefix, substring, and path matches", () => {
  assert.equal(scoreFileMatch("src/utils/fileIndex.ts", "fileIndex.ts"), 1000);
  assert.ok(scoreFileMatch("src/utils/fileIndex.ts", "file") > scoreFileMatch("src/utils/profile.ts", "file"));
  assert.ok(scoreFileMatch("src/utils/profile.ts", "file") > 0);
  assert.ok(scoreFileMatch("src/fileIndex/utils.ts", "fileIndex") > 0);
});

test("scoreFileMatch handles empty queries and case-insensitivity", () => {
  assert.equal(scoreFileMatch("src/utils/fileIndex.ts", ""), 1);
  assert.equal(scoreFileMatch("src/utils/fileIndex.ts", "   "), 1);
  assert.equal(scoreFileMatch("src/utils/FileIndex.ts", "fileindex.ts"), 1000);
  assert.equal(scoreFileMatch("src/utils/fileIndex.ts", "FILEINDEX"), scoreFileMatch("src/utils/fileIndex.ts", "fileindex"));
});

test("scoreFileMatch returns zero when there is no match", () => {
  assert.equal(scoreFileMatch("src/utils/fileIndex.ts", "zzzz"), 0);
});
