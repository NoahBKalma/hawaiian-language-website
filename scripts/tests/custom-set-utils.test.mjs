// Run: node --test "scripts/tests/*.test.mjs"
import test from "node:test";
import assert from "node:assert/strict";
import { firstEntryByKey, resolveSet, dedupeByKey } from "../custom-set-utils.js";

const entries = [
    { hawaiian: `kāne`, english: `man`, pos: `nouns` },
    { hawaiian: `wai`, english: `water`, pos: `nouns` },
    { hawaiian: `kāne`, english: `man`, pos: `adjectives` }
];

test(`a key resolves to its first entry`, () => {
    const map = firstEntryByKey(entries);
    assert.equal(map.size, 2);
    assert.equal(map.get(`kāne|man`).pos, `nouns`);
});

test(`resolveSet keeps the set order and skips unknown keys`, () => {
    const set = resolveSet({ id: 7, name: `Mine`, word_keys: [`wai|water`, `gone|gone`, `kāne|man`] }, firstEntryByKey(entries));
    assert.equal(set.id, `custom:7`);
    assert.equal(set.part_of_speech, `custom`);
    assert.equal(set.category_english, `Mine`);
    assert.deepEqual(set.words.map(w => w.hawaiian), [`wai`, `kāne`]);
});

test(`dedupeByKey drops repeated words`, () => {
    assert.deepEqual(dedupeByKey([...entries, entries[1]]), [entries[0], entries[1]]);
});
