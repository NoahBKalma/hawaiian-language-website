/* The signed-in user's custom sets, loaded once for the practice pages (imported by set-selection.js).
   A plain fetch, not authFetch: an expired token must never redirect a practice page. Signed out makes no request.
   My Sets and the Word Bank use custom-sets-api.js instead (no top-level await). */
import { API_BASE_URL } from "./config.js";
import { getToken } from "./auth.js";

const TIMEOUT_MS = 2500;

export let rawCustomSets = [];        // [{ id, name, word_keys }]
export let customSetsFailed = false;  // signed in, but the list could not be loaded

const token = getToken();
if (token !== null) {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), TIMEOUT_MS);
    try {
        const response = await fetch(`${API_BASE_URL}/custom-sets`, {
            headers: { 'Authorization': `Bearer ${token}` },
            signal: abort.signal,
        });
        if (!response.ok) throw new Error(`custom-sets ${response.status}`);
        rawCustomSets = (await response.json()).sets ?? [];
    } catch {
        customSetsFailed = true;
    }
    clearTimeout(timer);
}
