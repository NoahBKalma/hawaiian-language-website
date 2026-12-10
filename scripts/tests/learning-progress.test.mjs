// Run: node --test "scripts/tests/*.test.mjs"
import test from "node:test";
import assert from "node:assert/strict";
import { createStore, TOTAL } from "../learning-progress-core.js";

async function mk() {
    const store = createStore();
    store.load(); await store.ready;
    return store;
}

test("shared in memory: map and list see the same value", async () => {
    const store = await mk();
    const seen = []; store.subscribe(e => seen.push(e));
    store.advance("map"); store.advance("list");
    assert.equal(store.done, 2); assert.deepEqual(seen.map(e => e.origin), ["map", "list"]);
});

test("advance is blocked until load() marks it ready", async () => {
    const store = createStore();
    assert.equal(store.isReady, false); store.advance(); assert.equal(store.done, 0);
    const seen = []; store.subscribe(e => seen.push(e.origin));
    store.load(); await store.ready;
    assert.equal(store.isReady, true); assert.deepEqual(seen, ["ready"]);
    store.load(); assert.deepEqual(seen, ["ready"]);   // a second load is a no-op
});

test("clamps to 0..5 and stops advancing at the end", async () => {
    const store = await mk();
    for (let i = 0; i < 9; i++) store.advance();
    assert.equal(store.done, TOTAL); assert.equal(store.canAdvance(), false);
    store.set(-4); assert.equal(store.done, 0); store.set(99); assert.equal(store.done, TOTAL);
});

test("set with an equal value does not notify (the unit gate mirrors on every change)", async () => {
    const store = await mk();
    store.set(2, { origin: "sync", now: true });
    const seen = []; store.subscribe(e => seen.push(e));
    store.set(2, { origin: "sync", now: true });
    assert.deepEqual(seen, []);
});

test("reset returns to 0 and notifies", async () => {
    const store = await mk();
    store.set(3); const seen = []; store.subscribe(e => seen.push(e)); store.reset("hero");
    assert.equal(store.done, 0); assert.deepEqual(seen, [{ done: 0, origin: "hero" }]);
});

test("reset notifies even when already at 0 (a view may be mid-flight)", async () => {
    const store = await mk();
    const seen = []; store.subscribe(e => seen.push(e)); store.reset("hero");
    assert.deepEqual(seen, [{ done: 0, origin: "hero" }]);
});
