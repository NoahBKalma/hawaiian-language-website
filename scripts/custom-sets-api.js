/* Custom set API calls for My Sets and the Word Bank. No fetch at import time (practice pages use custom-sets.js instead).
   Every call resolves to the response body and throws an Error with `.status` on failure (0 = network error). */
import { API_BASE_URL } from "./config.js";
import { authFetch } from "./auth.js";

export const MAX_CUSTOM_SETS = 50;
export const MAX_SET_CARDS = 200;
export const MAX_SET_NAME = 60;

async function call(path, method = `GET`, body) {
    let response;
    try {
        response = await authFetch(`${API_BASE_URL}/custom-sets${path}`, {
            method,
            ...(body && { headers: { 'Content-Type': `application/json` }, body: JSON.stringify(body) }),
        });
    } catch {
        throw Object.assign(new Error(`network`), { status: 0 });
    }
    if (!response.ok) throw Object.assign(new Error(`custom-sets ${response.status}`), { status: response.status });
    return response.json();
}

/* a set is { id, name, word_keys: [ordered "hawaiian|english"] } */
export async function listSets() { return (await call(``)).sets; }
export function createSet(name, wordKeys = []) { return call(``, `POST`, { name, word_keys: wordKeys }); }
export function renameSet(id, name) { return call(`/${id}`, `PATCH`, { name }); }
export function saveCards(id, wordKeys) { return call(`/${id}/cards`, `PUT`, { word_keys: wordKeys }); }
export function deleteSet(id) { return call(`/${id}`, `DELETE`); }
