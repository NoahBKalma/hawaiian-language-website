// Singleton for the site. The logic lives in learning-progress-core.js so it can be unit-tested in Node.
import { createStore, TOTAL } from "/scripts/learning-progress-core.js";

export { TOTAL };
export const store = createStore();
store.load();
