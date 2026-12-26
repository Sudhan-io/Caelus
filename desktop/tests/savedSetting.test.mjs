import assert from "node:assert/strict";
import { test } from "node:test";
import { SavedSetting } from "../src/utils/savedSetting.ts";

function setup(initial) {
  const shown = [];
  return { shown, setting: new SavedSetting(initial, (value) => shown.push(value)) };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

test("a saved value stays, and the next failure goes back to it", async () => {
  const { shown, setting } = setup("cpu");
  await setting.save("cuda", async () => true);
  assert.equal(shown.at(-1), "cuda");
  await setting.save("cpu", async () => false);
  assert.deepEqual(shown.slice(-2), ["cpu", "cuda"]);
});

test("a failed save goes back to the loaded value, not the initial one", async () => {
  const { shown, setting } = setup("af_heart");
  setting.load("af_nova");
  await setting.save("af_bella", async () => false);
  assert.deepEqual(shown, ["af_nova", "af_bella", "af_nova"]);
});

test("overlapping failed saves go back to the last saved value", async () => {
  const { shown, setting } = setup(1);
  const first = deferred();
  const second = deferred();
  const saves = [setting.save(1.1, () => first.promise), setting.save(1.2, () => second.promise)];
  first.resolve(false);
  await saves[0];
  assert.equal(shown.at(-1), 1.2, "the newest value stays while its save is running");
  second.resolve(false);
  await saves[1];
  assert.equal(shown.at(-1), 1);
});

test("a failed save keeps an earlier overlapping save that worked", async () => {
  const { shown, setting } = setup(1);
  await Promise.all([setting.save(1.1, async () => true), setting.save(1.2, async () => false)]);
  assert.equal(shown.at(-1), 1.1);
});

test("a late reply for an older save does not replace a newer saved value", async () => {
  const { shown, setting } = setup(1);
  const older = deferred();
  const newer = deferred();
  const saves = [setting.save(1.1, () => older.promise), setting.save(1.2, () => newer.promise)];
  newer.resolve(true);
  await saves[1];
  older.resolve(true);
  await saves[0];
  assert.equal(shown.at(-1), 1.2);
  await setting.save(1.3, async () => false);
  assert.equal(shown.at(-1), 1.2, "a later failure also goes back to the newer value");
});

test("a reload keeps the edit that is being saved, and a failure goes back to the reloaded value", async () => {
  const { shown, setting } = setup("builtin");
  const running = deferred();
  const save = setting.save("piper", () => running.promise);
  setting.load("cosyvoice");
  assert.deepEqual(shown, ["piper"]);
  running.resolve(false);
  await save;
  assert.deepEqual(shown, ["piper", "cosyvoice"]);
});

test("a rejected save goes back to the saved value and does not block later ones", async () => {
  const { shown, setting } = setup("cpu");
  const running = deferred();
  const save = setting.save("cuda", () => running.promise);
  running.reject(new Error("daemon gone"));
  await assert.rejects(save, /daemon gone/);
  assert.equal(shown.at(-1), "cpu");
  setting.load("cuda");
  assert.equal(shown.at(-1), "cuda", "a reload shows again, so no save is still counted");
});

test("function updates use the current value and not an old copy", async () => {
  const { shown, setting } = setup({ satura: "a", luna: "a" });
  const sent = [];
  const persist = async (value) => { sent.push(value); return true; };
  setting.load((prev) => ({ ...prev, luna: "b" }));
  await Promise.all([
    setting.save((prev) => ({ ...prev, satura: "c" }), persist),
    setting.save((prev) => ({ ...prev, luna: "d" }), persist),
  ]);
  assert.deepEqual(sent, [{ satura: "c", luna: "b" }, { satura: "c", luna: "d" }]);
  assert.deepEqual(shown.at(-1), { satura: "c", luna: "d" });
});
