// Word Bank "Add to set": the per-word button and the one dialog it opens (a checkbox per custom set + "new set").
// Sets are only fetched when the dialog is opened. Saves run one at a time, so quick ticking can't lose a change.
import { isLoggedIn } from "/scripts/auth.js";
import { listSets, createSet, saveCards, MAX_CUSTOM_SETS, MAX_SET_CARDS, MAX_SET_NAME } from "/scripts/custom-sets-api.js";
import { wordKey } from "/scripts/retry-queue.js";
import { escapeHtml } from "/scripts/vocab-shared.js";
import { t, applyI18n } from "/scripts/i18n.js";

export function addToSetButton(word) {
    return `
                    <button type="button" class="btn btn-sm btn-quiet add-to-set" data-hawaiian="${escapeHtml(word.hawaiian)}" data-english="${escapeHtml(word.english)}" aria-haspopup="dialog" aria-label="${escapeHtml(t(`wordBank.addToSet.aria`, { word: word.hawaiian }))}"><span class="add-to-set-plus" aria-hidden="true">+</span><span class="add-to-set-text">${escapeHtml(t(`wordBank.addToSet`))}</span></button>`;
}

// Every save is chained here; the chain itself never rejects
let queue = Promise.resolve();
// A save that failed after its dialog was closed is reported the next time one opens
let unseenFailure = false;

function save(box, task) {
    queue = queue.then(task).catch(error => {
        if (box.open) showError(box, error.status === 409 ? `wordBank.addToSet.limitSets` : `wordBank.addToSet.failed`);
        else unseenFailure = true;
    });
    return queue;
}

function make(tag, props = {}, key) {
    const node = Object.assign(document.createElement(tag), props);
    if (key) node.dataset.i18n = key;
    return node;
}

function showError(box, key) {
    const error = box.querySelector(`.add-to-set-error`);
    if (key) error.dataset.i18n = key;
    error.hidden = !key;
    error.textContent = key ? t(key) : ``;
}

function setRow(box, set, key) {
    const check = make(`input`, { type: `checkbox` });
    const full = make(`span`, { className: `help` }, `wordBank.addToSet.full`);
    const sync = () => {
        check.checked = set.word_keys.includes(key);
        check.disabled = !check.checked && set.word_keys.length >= MAX_SET_CARDS;
        full.hidden = !check.disabled;
    };
    let pending = 0;
    check.addEventListener(`change`, () => {
        const wanted = check.checked;
        showError(box, null);
        pending++;
        // The new list is built when its turn comes, from what the server last confirmed
        save(box, async () => {
            const others = set.word_keys.filter(k => k !== key);
            set.word_keys = (await saveCards(set.id, wanted ? [...others, key] : others)).word_keys;
        }).then(() => {
            // Show the confirmed state once this box has nothing left to save (this also unticks a failed change)
            if (--pending === 0) sync();
        });
    });
    sync();
    const label = make(`label`, { className: `check` });
    label.append(check, make(`span`, { className: `add-to-set-name`, textContent: set.name }), full);
    const item = make(`li`);
    item.append(label);
    return item;
}

async function fillSets(box, key) {
    const body = box.querySelector(`.add-to-set-body`);
    const status = make(`p`, { className: `muted` }, `wordBank.addToSet.loading`);
    body.append(status);
    applyI18n(status);

    let sets;
    try {
        await queue;
        sets = await listSets();
    } catch {
        status.remove();
        showError(box, `wordBank.addToSet.loadFailed`);
        return;
    }

    const list = make(`ul`, { className: `add-to-set-list` });
    list.append(...sets.map(set => setRow(box, set, key)));
    const empty = make(`p`, { className: `muted`, hidden: sets.length > 0 }, `wordBank.addToSet.empty`);

    const input = make(`input`, { className: `input`, id: `add-to-set-name`, type: `text`, maxLength: MAX_SET_NAME, autocomplete: `off`, required: true });
    const label = make(`label`, { htmlFor: input.id }, `wordBank.addToSet.newSet`);
    const create = make(`button`, { type: `submit`, className: `btn btn-sm btn-quiet` }, `wordBank.addToSet.create`);
    const row = make(`div`, { className: `add-to-set-new` });
    row.append(input, create);
    const form = make(`form`, { className: `field` });
    form.append(label, row);
    form.addEventListener(`submit`, event => {
        event.preventDefault();
        const name = input.value.trim();
        if (name === ``) { input.focus(); return; }
        if (sets.length >= MAX_CUSTOM_SETS) { showError(box, `wordBank.addToSet.limitSets`); return; }
        if (create.disabled) return;
        create.disabled = true;
        showError(box, null);
        save(box, async () => {
            const set = await createSet(name, [key]);
            sets.push(set);
            list.append(setRow(box, set, key));
            empty.hidden = true;
            input.value = ``;
        }).then(() => { create.disabled = false; });
    });

    status.remove();
    body.append(list, empty, form);
    applyI18n(body);
}

function openDialog(opener) {
    const { hawaiian, english } = opener.dataset;
    const box = make(`dialog`, { className: `add-to-set-dialog` });
    box.setAttribute(`aria-labelledby`, `add-to-set-title`);

    const title = make(`h2`, { id: `add-to-set-title` }, `wordBank.addToSet.title`);
    title.dataset.i18nVars = JSON.stringify({ word: hawaiian });
    const done = make(`button`, { type: `button`, className: `btn btn-sm btn-quiet` }, `wordBank.addToSet.done`);
    done.addEventListener(`click`, () => box.close());
    const head = make(`div`, { className: `add-to-set-head` });
    head.append(title, done);

    const error = make(`p`, { className: `error add-to-set-error`, hidden: true });
    error.setAttribute(`role`, `alert`);
    const body = make(`div`, { className: `add-to-set-body` });
    box.append(head, body, error);
    box.addEventListener(`close`, () => {
        box.remove();
        opener.focus();
    });

    document.body.append(box);
    applyI18n(box);
    box.showModal();

    if (!isLoggedIn()) {
        const prompt = make(`p`);
        prompt.dataset.i18nHtml = `wordBank.addToSet.loginPrompt-html`;
        body.append(prompt);
        applyI18n(prompt);
        return;
    }
    if (unseenFailure) {
        unseenFailure = false;
        showError(box, `wordBank.addToSet.failed`);
    }
    fillSets(box, wordKey({ hawaiian, english }));
}

// One listener for every button, including rows drawn later
export function initAddToSet() {
    document.addEventListener(`click`, event => {
        const button = event.target.closest(`.add-to-set`);
        if (button) openDialog(button);
    });
}
