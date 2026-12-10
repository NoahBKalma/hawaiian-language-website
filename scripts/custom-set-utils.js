// Pure helpers for custom sets (no DOM, no fetch). A word is identified by `hawaiian|english`.
import { wordKey } from "./retry-queue.js";

// key -> the first word-bank entry with that key (some words are listed under more than one type)
export function firstEntryByKey(entries) {
    const map = new Map();
    for (const entry of entries) {
        const key = wordKey(entry);
        if (!map.has(key)) map.set(key, entry);
    }
    return map;
}

// An API set ({ id, name, word_keys }) as a practice set object; keys no longer in the word bank are skipped
export function resolveSet(raw, entryByKey) {
    return {
        id: `custom:${raw.id}`,
        category_english: raw.name,
        category_hawaiian: raw.name,
        in_category_english: ``,
        in_category_hawaiian: ``,
        part_of_speech: `custom`,
        words: raw.word_keys.map(key => entryByKey.get(key)).filter(Boolean)
    };
}

// Keeps the first of each word (the merged "My sets" deck)
export function dedupeByKey(words) {
    return [...firstEntryByKey(words).values()];
}
