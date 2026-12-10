/* My Sets page: the list of the signed-in user's sets, or the editor for one (?id=N).
   All text is keyed with data-i18n*, so a language change re-applies it without a re-render. Names go in as text only. */
import { t } from "/scripts/i18n.js";
import { isLoggedIn } from "/scripts/auth.js";
import { wordKey } from "/scripts/retry-queue.js";
import { firstEntryByKey } from "/scripts/custom-set-utils.js";
import { buildWordIndex, rankWords } from "/scripts/vocab-rank.js";
import { listSets, createSet, renameSet, saveCards, deleteSet, MAX_SET_CARDS, MAX_SET_NAME } from "/scripts/custom-sets-api.js";

const MAX_RESULTS = 30;
const PAGE = `/pages/my-sets.html`;
const root = document.getElementById(`my-sets`);

/* word key -> first entry in allWordEntries order */
let words = new Map();
let wordIndex = [];

function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs)) {
        if (name.startsWith(`on`)) node.addEventListener(name.slice(2), value);
        else if (value !== false && value != null) node.setAttribute(name, value === true ? `` : value);
    }
    node.append(...children.filter(Boolean));
    return node;
}

/* sets (or clears, with no key) an element's keyed text */
function say(node, key, vars) {
    if (vars) node.dataset.i18nVars = JSON.stringify(vars);
    if (key) {
        node.dataset.i18n = key;
        node.textContent = t(key, vars);
    } else {
        delete node.dataset.i18n;
        node.textContent = ``;
    }
    node.hidden = !key;
}

function text(tag, key, attrs, vars) {
    const node = el(tag, attrs);
    say(node, key, vars);
    return node;
}

/* keyed aria-label; shares data-i18n-vars with the element's text */
function label(node, key, vars) {
    if (vars) node.dataset.i18nVars = JSON.stringify(vars);
    node.dataset.i18nAriaLabel = key;
    node.setAttribute(`aria-label`, t(key, vars));
    return node;
}

const button = (key, cls, onclick, attrs = {}, vars) => text(`button`, key, { type: `button`, class: `btn btn-sm ${cls}`, onclick, ...attrs }, vars);
const link = (key, cls, href) => text(`a`, key, { class: `btn btn-sm ${cls}`, href });

const knownKeys = set => set.word_keys.filter(key => words.has(key));

function studyLinks(set) {
    const empty = knownKeys(set).length === 0;
    const make = (key, cls, page) => empty
        ? text(`button`, key, { type: `button`, class: `btn btn-sm ${cls}`, disabled: true })
        : link(key, cls, `/pages/${page}.html?set=custom:${set.id}`);
    return el(`div`, { class: `ms-study` },
        el(`div`, { class: `cluster` }, make(`mySets.flashcards`, `btn-primary`, `flashcards`), make(`mySets.writing`, `btn-quiet`, `writing-practice`)),
        empty && text(`p`, `mySets.studyEmpty`, { class: `help` }));
}

/* ---------- Names ---------- */
function nameProblem(name) {
    if (!name) return `mySets.nameRequired`;
    return [...name].length > MAX_SET_NAME ? `mySets.nameTooLong` : null;
}

/* labelled name input with a submit button; save(name) may throw an API error */
function nameForm({ id, labelKey, submitKey, value = ``, save, cancel }) {
    const input = el(`input`, { class: `input`, id, type: `text`, autocomplete: `off`, 'aria-describedby': `${id}-error` });
    input.value = value;
    input.dataset.i18nPlaceholder = `mySets.namePlaceholder`;
    input.placeholder = t(`mySets.namePlaceholder`);
    const error = el(`p`, { class: `error`, id: `${id}-error`, role: `alert`, hidden: true });
    const submit = text(`button`, submitKey, { type: `submit`, class: `btn btn-sm btn-primary` });
    const form = el(`form`, { class: `ms-name-form`, novalidate: true },
        el(`div`, { class: `field` },
            text(`label`, labelKey, { for: id }),
            el(`div`, { class: `ms-inline` }, input, submit, cancel && button(`mySets.cancel`, `btn-quiet`, cancel)),
            error));
    form.addEventListener(`submit`, async event => {
        event.preventDefault();
        const name = input.value.trim().normalize(`NFC`);
        const problem = nameProblem(name);
        say(error, problem);
        input.setAttribute(`aria-invalid`, String(Boolean(problem)));
        if (problem) return input.focus();
        submit.disabled = true;
        try {
            await save(name);
        } catch (e) {
            say(error, e.status === 409 ? `mySets.limitSets` : e.status === 404 ? `mySets.notFound` : `mySets.saveFailed`);
        }
        submit.disabled = false;
    });
    return form;
}

/* ---------- Delete ---------- */
const dialog = document.getElementById(`delete-dialog`);
const confirmButton = document.getElementById(`delete-confirm`);
let pendingDelete = null;

function askDelete(set, onDeleted) {
    pendingDelete = { set, onDeleted };
    say(document.getElementById(`delete-text`), `mySets.deleteConfirm`, { name: set.name });
    say(document.getElementById(`delete-error`));
    confirmButton.disabled = false;
    dialog.showModal();
}

document.getElementById(`delete-cancel`).addEventListener(`click`, () => dialog.close());
confirmButton.addEventListener(`click`, async () => {
    const { set, onDeleted } = pendingDelete;
    confirmButton.disabled = true;
    try {
        await deleteSet(set.id);
    } catch (e) {
        if (e.status !== 404) { /* 404: already gone, which is what was asked for */
            say(document.getElementById(`delete-error`), `mySets.saveFailed`);
            confirmButton.disabled = false;
            return;
        }
    }
    dialog.close();
    onDeleted();
});

/* ---------- List view ---------- */
function showList(sets) {
    const list = el(`ul`, { class: `ms-sets` });
    const empty = text(`p`, `mySets.empty`, { class: `empty-state` });
    const all = el(`div`, { class: `ms-all` }, link(`mySets.studyAll`, `btn-quiet`, `/pages/flashcards.html?set=type:custom`));
    const form = nameForm({
        id: `new-set-name`, labelKey: `mySets.nameLabel`, submitKey: `mySets.create`,
        save: async name => {
            const created = await createSet(name);
            location.href = `${PAGE}?id=${created.id}`;
        },
    });

    function draw() {
        empty.hidden = sets.length > 0;
        all.hidden = !sets.some(set => knownKeys(set).length);
        list.replaceChildren(...sets.map(set => el(`li`, { class: `card ms-set` },
            el(`h3`, {}, set.name),
            text(`p`, `mySets.cardCount`, { class: `muted` }, { count: knownKeys(set).length }),
            studyLinks(set),
            el(`div`, { class: `cluster ms-manage` },
                label(link(`mySets.edit`, `btn-quiet`, `${PAGE}?id=${set.id}`), `mySets.edit.aria`, { name: set.name }),
                label(button(`mySets.delete`, `ms-btn-plain ms-btn-plain--danger`, () => askDelete(set, () => {
                    sets.splice(sets.indexOf(set), 1);
                    draw();
                    document.getElementById(`new-set-name`).focus();
                })), `mySets.delete.aria`, { name: set.name })))));
    }
    draw();
    root.replaceChildren(
        el(`div`, { class: `card ms-new` }, text(`h2`, `mySets.new`), form),
        all, empty, list);
}

/* ---------- Editor ---------- */
function showEditor(set) {
    const heading = el(`div`, { class: `ms-heading` });
    const study = el(`div`);
    const count = el(`p`, { class: `muted` });
    const limit = text(`p`, `mySets.limitCards`, { class: `ms-notice`, role: `status` });
    const live = el(`p`, { class: `visually-hidden`, 'aria-live': `polite` });
    const cards = el(`ul`, { class: `ms-rows` });
    const noCards = text(`p`, `mySets.noCards`, { class: `muted` });
    const results = el(`ul`, { class: `ms-rows`, 'aria-label': t(`mySets.results`), 'data-i18n-aria-label': `mySets.results` });
    const noResults = el(`p`, { class: `muted`, role: `status`, hidden: true });
    const missing = el(`div`, { class: `ms-notice ms-missing` });
    const failed = el(`div`, { class: `ms-failed`, hidden: true },
        text(`p`, `mySets.saveFailed`, { class: `error`, role: `alert` }),
        button(`mySets.retry`, `btn-quiet`, () => flush()));
    const search = el(`input`, { class: `input`, id: `word-search`, type: `search`, autocomplete: `off`, oninput: drawResults });
    search.dataset.i18nPlaceholder = `mySets.searchPlaceholder`;
    search.placeholder = t(`mySets.searchPlaceholder`);

    /* ----- saving: debounced, one request at a time, always the latest list ----- */
    let timer = 0;
    let dirty = false;
    let saving = null;

    function queueSave() {
        dirty = true;
        clearTimeout(timer);
        timer = setTimeout(flush, 400);
    }

    function flush() {
        clearTimeout(timer);
        if (saving) return saving.then(flush);
        if (!dirty) return Promise.resolve();
        dirty = false;
        saving = saveCards(set.id, [...set.word_keys])
            .then(() => { failed.hidden = true; }, () => { dirty = true; failed.hidden = false; })
            .finally(() => { saving = null; });
        return saving;
    }

    /* leaving with an unsaved change: save first, then follow the link */
    document.addEventListener(`click`, event => {
        const anchor = event.target.closest(`a[href]`);
        if (!anchor || !(dirty || saving) || anchor.getAttribute(`href`).startsWith(`#`)) return;
        if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || anchor.target) return;
        event.preventDefault();
        flush().then(() => { location.href = anchor.href; });
    });
    window.addEventListener(`beforeunload`, event => { if (dirty || saving) event.preventDefault(); });

    /* ----- drawing ----- */
    function drawHeading(focusRename) {
        const rename = button(`mySets.rename`, `btn-quiet`, () => {
            heading.replaceChildren(nameForm({
                id: `rename-set`, labelKey: `mySets.nameLabel`, submitKey: `mySets.save`, value: set.name,
                save: async name => {
                    set.name = (await renameSet(set.id, name)).name;
                    drawHeading(true);
                },
                cancel: () => drawHeading(true),
            }));
            heading.querySelector(`input`).select();
        });
        heading.replaceChildren(
            el(`h2`, {}, set.name),
            el(`div`, { class: `cluster` }, rename,
                button(`mySets.delete`, `ms-btn-plain ms-btn-plain--danger`, () => askDelete(set, () => {
                    clearTimeout(timer);
                    dirty = false;
                    location.href = PAGE;
                }))));
        if (focusRename) rename.focus();
    }

    function drawResults() {
        const query = search.value.trim();
        const found = rankWords(wordIndex, query, new Set(), MAX_RESULTS);
        const entries = [...found.best, ...found.rest, ...found.fuzzy].slice(0, MAX_RESULTS);
        const full = set.word_keys.length >= MAX_SET_CARDS;
        results.replaceChildren(...entries.map(entry => {
            const key = wordKey(entry);
            const added = set.word_keys.includes(key);
            const add = button(added ? `mySets.added` : `mySets.add`, `btn-quiet`, () => {
                if (add.getAttribute(`aria-disabled`) === `true`) return;
                set.word_keys.push(key);
                queueSave();
                say(live, `mySets.addedNote`, { word: entry.hawaiian });
                draw();
                [...results.querySelectorAll(`button`)].find(b => b.dataset.key === key)?.focus();
            }, { 'aria-disabled': added || full ? `true` : null, 'data-key': key });
            if (!added) label(add, `mySets.add.aria`, { word: entry.hawaiian });
            return el(`li`, {}, wordText(entry), add);
        }));
        say(noResults, query && !entries.length ? `mySets.searchNone` : null);
    }

    const wordText = entry => el(`span`, { class: `ms-word` },
        el(`span`, { class: `ms-haw`, lang: `haw` }, entry.hawaiian),
        el(`span`, { class: `muted`, lang: `en` }, entry.english));

    function move(key, step) {
        const shown = knownKeys(set);
        const other = shown[shown.indexOf(key) + step];
        if (other === undefined) return;
        const a = set.word_keys.indexOf(key);
        const b = set.word_keys.indexOf(other);
        [set.word_keys[a], set.word_keys[b]] = [other, key];
        queueSave();
        say(live, `mySets.moved`, { word: words.get(key).hawaiian, position: shown.indexOf(key) + step + 1 });
        draw();
        cards.querySelector(`[data-step="${step}"][data-key="${CSS.escape(key)}"]`)?.focus();
    }

    function remove(key, index) {
        set.word_keys.splice(set.word_keys.indexOf(key), 1);
        queueSave();
        say(live, `mySets.removedNote`, { word: words.get(key).hawaiian });
        draw();
        const left = cards.querySelectorAll(`.ms-remove`);
        (left[Math.min(index, left.length - 1)] || search).focus();
    }

    const chevron = d => {
        const svgNode = (tag, attrs) => {
            const node = document.createElementNS(`http://www.w3.org/2000/svg`, tag);
            for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
            return node;
        };
        const svg = svgNode(`svg`, { viewBox: `0 0 24 24`, 'aria-hidden': `true` });
        svg.append(svgNode(`path`, { d, fill: `none`, stroke: `currentColor`, 'stroke-width': `2.4`, 'stroke-linecap': `round`, 'stroke-linejoin': `round` }));
        return svg;
    };

    function drawCards() {
        const shown = knownKeys(set);
        cards.replaceChildren(...shown.map((key, i) => {
            const entry = words.get(key);
            const arrow = (step, labelKey, path, off) => label(el(`button`, {
                type: `button`, class: `btn btn-sm btn-icon btn-quiet`, 'data-key': key, 'data-step': step,
                'aria-disabled': off ? `true` : null, onclick: () => move(key, step),
            }, chevron(path)), labelKey, { word: entry.hawaiian });
            return el(`li`, {}, wordText(entry), el(`span`, { class: `ms-controls` },
                arrow(-1, `mySets.moveUp.aria`, `M5 15l7-7 7 7`, i === 0),
                arrow(1, `mySets.moveDown.aria`, `M5 9l7 7 7-7`, i === shown.length - 1),
                label(button(`mySets.remove`, `ms-btn-plain ms-remove`, () => remove(key, i)), `mySets.remove.aria`, { word: entry.hawaiian })));
        }));
        noCards.hidden = shown.length > 0;
        say(count, `mySets.cardCount`, { count: shown.length });
        const gone = set.word_keys.length - shown.length;
        missing.hidden = !gone;
        missing.replaceChildren(
            text(`p`, `mySets.missingWords`, {}, { count: gone }),
            button(`mySets.missingRemove`, `btn-quiet`, () => {
                set.word_keys = knownKeys(set);
                queueSave();
                draw();
                search.focus();
            }));
    }

    function draw() {
        limit.hidden = set.word_keys.length < MAX_SET_CARDS;
        study.replaceChildren(studyLinks(set));
        drawCards();
        drawResults();
    }

    drawHeading();
    draw();
    root.replaceChildren(
        text(`a`, `mySets.back`, { class: `ms-back btn btn-quiet btn-sm`, href: PAGE }),
        heading, study, failed, live,
        el(`div`, { class: `ms-columns` },
            el(`section`, { class: `card` },
                el(`div`, { class: `field` }, text(`label`, `mySets.search`, { for: `word-search` }), el(`hawaiian-keyboard`, {}, search)),
                limit, noResults, results),
            el(`section`, { class: `card` }, text(`h3`, `mySets.cards`), count, missing, noCards, cards)));
}

/* ---------- Start ---------- */
async function start() {
    if (!isLoggedIn()) {
        const prompt = el(`p`, { 'data-i18n-html': `mySets.loginPrompt-html` });
        prompt.innerHTML = t(`mySets.loginPrompt-html`); /* trusted string from the i18n table */
        root.replaceChildren(el(`div`, { class: `empty-state` }, prompt));
        return;
    }
    root.replaceChildren(text(`p`, `mySets.loading`, { class: `muted`, role: `status` }));
    let sets;
    try {
        const [loaded, data] = await Promise.all([listSets(), import(`/scripts/compile-words.js`)]);
        sets = loaded;
        words = firstEntryByKey(data.allWordEntries);
        if (!words.size) throw new Error(`no word data`);
    } catch {
        root.replaceChildren(el(`div`, { class: `empty-state` },
            text(`p`, `mySets.loadFailed`, { role: `alert` }),
            button(`mySets.retry`, `btn-quiet`, () => location.reload())));
        return;
    }
    wordIndex = buildWordIndex([...words.values()]);
    const id = new URLSearchParams(location.search).get(`id`);
    if (id === null) return showList(sets);
    const set = sets.find(s => String(s.id) === id);
    if (set) return showEditor(set);
    root.replaceChildren(el(`div`, { class: `empty-state` },
        text(`p`, `mySets.notFound`),
        link(`mySets.back`, `btn-quiet`, PAGE)));
}

/* a page restored from the back/forward cache would show stale sets */
window.addEventListener(`pageshow`, event => { if (event.persisted) location.reload(); });
start();
