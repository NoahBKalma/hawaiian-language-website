// Shared learning-trail progress (demo phase): one number, done = targets finished (0-5), used by both the map and the list view.
// It is only a mirror: unit-gate.js copies real unit progress (unit-progress.js, saved per account via /unit-progress) into it,
// so it is never stored anywhere itself. It lives in memory for this visit; signed-in users get it back from their unit progress.
export const TOTAL = 5;

export function createStore() {
    let done = 0, isReady = false;
    const subs = new Set();
    let resolveReady;
    const ready = new Promise(r => { resolveReady = r; });
    const clamp = n => Math.max(0, Math.min(TOTAL, Math.round(Number(n) || 0)));

    function notify(origin) { subs.forEach(fn => { try { fn({ done, origin }); } catch (e) { console.error(e); } }); }

    const api = {
        ready,
        get done() { return done; },
        get isReady() { return isReady; },
        canAdvance() { return isReady && done < TOTAL; },
        set(n, { origin = "local" } = {}) {
            const v = clamp(n);
            if (v === done) return;
            done = v;
            notify(origin);
        },
        advance(origin = "local") { if (api.canAdvance()) api.set(done + 1, { origin }); },
        // always notifies, even at 0: a view may be mid-flight toward the first target and must be pulled back
        reset(origin = "local") { done = 0; notify(origin); },
        subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
        // nothing to fetch: ready as soon as the page asks (kept so callers can await store.ready like the unit store)
        load() { if (!isReady) { isReady = true; resolveReady(); notify("ready"); } }
    };
    return api;
}
