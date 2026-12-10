/*

Every practice page must include #category-title or it will break

Load order:
    <script src="/components/practice-sets.js" type="module"></script>
    <script src="/scripts/set-selection.js" type="module"></script>


IMPORT STATEMENT:
import {
    currWordList, origWordList, setCurrWordList, setOnSetChange,
    title, swapLanguage, shuffle,
    wordListContainer, otherSets,
    currSetKey, minFrequency, currSetDisplayNames
} from "/scripts/set-selection.js";

currSetKey: single set -> its id; whole category -> `cat:<pos>/<in_category_english>`;
    whole type -> `type:<pos>`; frequency set -> `freq-N`; null when nothing selected.
    The same forms are accepted by the ?set= URL parameter (?minFreq=N preselects the frequency filter).

Connect setOnSetChange in html files to run on flashcard change

*/

// Puts all words into map by word type
// custom-sets.js goes first so its request runs while the word bundle loads
import { rawCustomSets } from "/scripts/custom-sets.js";
import { adjectives, adverbs, conjunctions, nouns, prepositions, pronouns, short_phrases, verbs, interjections, setsById, allWordEntries } from "../scripts/compile-words.js";
import { FREQ_LEVELS } from "../scripts/word-utils.js";
import { firstEntryByKey, resolveSet, dedupeByKey } from "/scripts/custom-set-utils.js";
import { POS_LABELS, escapeHtml } from "../scripts/vocab-shared.js";
import { getPref, setPref } from "/scripts/prefs.js";
import { t, getLang, onLangChange } from "/scripts/i18n.js";

// Flashcards and writing practice remember their own last set
const PAGE = document.getElementById(`card`) ? `flashcards` : `writing`;

// Display names of each word type, plus the frequency and custom ("My sets") pseudo types
const TYPE_LABELS = {
    ...POS_LABELS,
    frequency: { en: `Frequency`, haw: `Huina` },
    custom: { get en() { return t(`practice.type.custom`); }, get haw() { return t(`practice.type.custom`); } }
};

const allWordsByType = new Map([
    [`adjectives`, adjectives],
    [`adverbs`, adverbs],
    [`conjunctions`, conjunctions],
    [`nouns`, nouns],
    [`prepositions`, prepositions],
    [`pronouns`, pronouns],
    [`short_phrases`, short_phrases],
    [`verbs`, verbs],
    [`interjections`, interjections]
]);

// Frequency sets: synthetic sets registered as a pseudo word type so the rest of the code treats them like any other type
const frequencySets = new Map();
for (let level = 5; level >= 1; level--) {
    const words = allWordEntries.filter(entry => entry.frequency === level);
    if (words.length === 0) continue;
    frequencySets.set(`freq-${level}`, {
        id: `freq-${level}`,
        category_english: `${FREQ_LEVELS[level].en} (${level})`,
        category_hawaiian: `${FREQ_LEVELS[level].haw} (${level})`,
        in_category_english: ``,
        in_category_hawaiian: ``,
        part_of_speech: `frequency`,
        words
    });
}
allWordsByType.set(`frequency`, frequencySets);

// The user's own sets, as one more pseudo type (only when signed in and there are any)
const customSets = new Map();
if (rawCustomSets.length > 0) {
    const entryByKey = firstEntryByKey(allWordEntries);
    for (const raw of rawCustomSets) {
        const setObj = resolveSet(raw, entryByKey);
        customSets.set(setObj.id, setObj);
    }
    allWordsByType.set(`custom`, customSets);
}

const setTitle = document.getElementById(`category-title`);

export const wordListContainer = document.getElementById(`word-list`);
const wordList = document.getElementById(`word-list-entries`);

const wordLangToggleButton = document.getElementById(`lang-toggle-word-list`);

export const otherSets = document.getElementById(`other-sets`);

const frequencyFilter = document.getElementById(`frequency-filter`);
const frequencyCount = document.getElementById(`frequency-count`);

export let currWordList = [];
export let origWordList = [];

// Lets a practice script replace the word list (imported bindings are read-only)
export function setCurrWordList(list) { currWordList = list; }

// Whichever practice script is loaded registers itself here
let onSetChange = () => {};
export function setOnSetChange(fn) { onSetChange = fn; }

/*
------------------------------------------------------------------------------
                    SET SELECTION/WORD LIST FUNCTIONALITY
------------------------------------------------------------------------------
*/

// The word list has its own language toggle. Set names follow the site language (header switch)
let currWordLanguage = `hawaiian`;
const setLanguage = () => getLang() === `haw` ? `hawaiian` : `english`;

export function swapLanguage(langType) {
    return langType === `english` ? `hawaiian` : `english`;
}

// The toggle button says what it controls and the current language
function updateToggleLabels() {
    wordLangToggleButton.dataset.lang = currWordLanguage;
    wordLangToggleButton.setAttribute(`aria-label`, t(currWordLanguage === `hawaiian` ? `practice.wordList.hawaiian` : `practice.wordList.english`));
}

wordLangToggleButton.addEventListener(`click`, () => {
    currWordLanguage = swapLanguage(currWordLanguage);
    updateToggleLabels();
    refreshDisplay();   // only the word list text changes; the deck being practiced stays as it is
});

// Capitalizes first letter in each word
export function title(str) {
    const titleStrArray = str.split(` `);
    let titleStr = ``;

    titleStrArray.forEach(word => {
        titleStr += word.charAt(0).toUpperCase() + word.slice(1) + ` `;
    });

    return titleStr.trim();
}

function updateTitle() {
    setTitle.classList.toggle(`user-name`, currType === `custom` && currSet !== null);   // the user's own capitals are kept
    customNote.hidden = !(customMissing && currType === null);
    customNote.textContent = customNote.hidden ? `` : t(`practice.customUnavailable`);
    if(currSet) { setTitle.innerHTML = escapeHtml(currSet); return; }
    if(currCategory) { setTitle.innerHTML = escapeHtml(currCategory); return; }
    if(currType === `custom`) { setTitle.textContent = t(`practice.type.custom`); return; }
    if(currType) { setTitle.innerHTML = title(currType.replace(/_/g, ` `)); return; }
    setTitle.innerHTML = t(`practice.selectSet`);
}

// "Resume where you left off": the last set opened on this page, shown while no set is picked
const resumeLink = document.createElement(`p`);
resumeLink.className = `resume-link`;
resumeLink.hidden = true;
setTitle.after(resumeLink);

// Shown when ?set= names a custom set that did not load (signed out, load failed, deleted or not theirs)
const customNote = document.createElement(`p`);
customNote.className = `resume-link`;
customNote.hidden = true;
setTitle.after(customNote);
let customMissing = false;

// Display name of a selection key (a set id, `cat:<pos>/<category>` or `type:<pos>`) in the site language, or null when it no longer exists
function nameForKey(key) {
    const eng = getLang() !== `haw`;
    const found = findSet(key);
    if (found !== null) return eng ? found.category_english : found.category_hawaiian;
    if (key.startsWith(`cat:`)) {
        const slash = key.indexOf(`/`);
        const pos = key.slice(4, slash);
        if (slash < 0 || !allWordsByType.has(pos)) return null;
        const catName = key.slice(slash + 1);
        if (![...allWordsByType.get(pos).values()].some(s => s[`in_category_english`] === catName)) return null;
        const names = categoryNames(pos, catName);
        return eng ? names.eng : names.haw;
    }
    if (key.startsWith(`type:`)) {
        const names = typeHasSets(key.slice(5)) ? TYPE_LABELS[key.slice(5)] : null;
        return names ? (eng ? names.en : names.haw) : null;
    }
    return null;
}

function rememberLastSet() {
    if (currSetKey !== null) setPref(`lastSet:${PAGE}`, { key: currSetKey, minFreq: minFrequency });
    const saved = getPref(`lastSet:${PAGE}`);
    const name = currSetKey === null && saved?.key ? nameForKey(saved.key) : null;
    if (name === null) { resumeLink.hidden = true; return; }
    const link = document.createElement(`a`);
    link.href = `${window.location.pathname}?set=${encodeURIComponent(saved.key)}&minFreq=${saved.minFreq || 1}`;
    link.textContent = t(`practice.resume`, { name });
    resumeLink.textContent = ``;
    resumeLink.append(link);
    resumeLink.hidden = false;
}

// Gets the containers for sets
const sameCategoryContainer = document.getElementById('same-category').querySelector('.set-choice-container');
const sameWordTypeContainer = document.getElementById('same-word-type').querySelector('.set-choice-container');
const diffWordTypesContainer = document.getElementById('different-word-types').querySelector('.set-choice-container');

/*
Selection state is language independent:
    selType   - word type (or `frequency`) or null
    selCat    - English name of the selected category or null
    selSetId  - id of the selected set or null
The exported names below are derived from it for display.
*/
let selType = null;
let selCat = null;
let selSetId = null;

let currSet = null;              // display name of the set (or of the category when a whole category is selected)
let currCategory = null;         // display name of the category
let currType = null;             // same as selType

export let currSetKey = null;
export let minFrequency = 1;
let filterSetting = 1;           // what the user picked in the filter chips

function findSet(id) {
    return setsById.get(id) ?? frequencySets.get(id) ?? customSets.get(id) ?? null;
}

function typeHasSets(type) {
    return (allWordsByType.get(type)?.size ?? 0) > 0;
}

function selectSet(setObj) {
    selType = setObj[`part_of_speech`];
    selCat = setObj[`in_category_english`] === `` ? null : setObj[`in_category_english`];
    selSetId = setObj.id;
}

// Checks parameters to see if a set is selected
const parameters = new URLSearchParams(window.location.search);
if (window.location.search.length > 1) {   // URLSearchParams.size is missing on iOS < 17
    const minFreqParam = parseInt(parameters.get(`minFreq`), 10);
    if (minFreqParam >= 1 && minFreqParam <= 5) filterSetting = minFreqParam;   // before the word list is built

    const setKey = parameters.get(`set`);
    const setName = parameters.get(`setName`);   // legacy: hawaiian name of set

    if (setKey !== null) {
        if (findSet(setKey) !== null) {
            selectSet(findSet(setKey));
        } else if (setKey.startsWith(`cat:`)) {
            const slash = setKey.indexOf(`/`);
            const pos = setKey.slice(4, slash);
            const catName = setKey.slice(slash + 1);
            if (slash > 0 && pos !== `frequency` && [...(allWordsByType.get(pos)?.values() ?? [])].some(s => s[`in_category_english`] === catName)) {
                selType = pos;
                selCat = catName;
            }
        } else if (setKey.startsWith(`type:`)) {
            const pos = setKey.slice(5);
            if (typeHasSets(pos)) selType = pos;
        }
        customMissing = selType === null && (setKey.startsWith(`custom:`) || setKey === `type:custom`);
    } else if (setName !== null) {
        let done = false;
        for (const [wordType, wordsInType] of allWordsByType) {
            if (wordType === `frequency` || wordType === `custom`) continue;
            for (const [key, setObj] of wordsInType) {
                if (setObj[`category_hawaiian`] === setName) { // Set (inside or outside a category)
                    selectSet(setObj);
                    done = true;
                    break;
                } else if (setObj[`in_category_hawaiian`] === setName) { // Whole category
                    selType = wordType;
                    selCat = setObj[`in_category_english`];
                    done = true;
                    break;
                }
            }

            if (done) break;
        }
    }
}

// Hawaiian and English names of a category in a type
function categoryNames(type, catEng) {
    for (const setObj of allWordsByType.get(type).values()) {
        if (setObj[`in_category_english`] === catEng) return { haw: setObj[`in_category_hawaiian`], eng: setObj[`in_category_english`] };
    }
    return { haw: catEng, eng: catEng };
}

// {haw, eng} display names of the current selection (for the backend set_name_haw / set_name_eng)
export function currSetDisplayNames() {
    if (selSetId !== null) {
        const setObj = findSet(selSetId);
        return { haw: setObj[`category_hawaiian`], eng: setObj[`category_english`] };
    }
    if (selType !== null && selCat !== null) return categoryNames(selType, selCat);
    if (selType !== null) {
        const names = TYPE_LABELS[selType];
        return { haw: names.haw, eng: names.en };
    }
    return { haw: ``, eng: `` };
}

// Recomputes the exported selection variables from the selection state
function refreshSelection() {
    currType = selType;
    minFrequency = selType === `frequency` || selType === `custom` ? 1 : filterSetting;   // pseudo types are never filtered

    if (selType === null) currSetKey = null;
    else if (selSetId !== null) currSetKey = selSetId;
    else if (selCat !== null) currSetKey = `cat:${selType}/${selCat}`;
    else currSetKey = `type:${selType}`;

    const lang = getLang() === `haw` ? `haw` : `eng`;
    currCategory = selType !== null && selCat !== null ? categoryNames(selType, selCat)[lang] : null;
    if (selSetId !== null) currSet = currSetDisplayNames()[lang];
    else currSet = currCategory;
}

function updateContainerVisibility() {
    if(currCategory === null) document.getElementById('same-category').classList.add(`hidden`);
    else document.getElementById('same-category').classList.remove(`hidden`);

    if(!sameWordTypeContainer.innerHTML.includes(`button`)) document.getElementById('same-word-type').classList.add(`hidden`);
    else document.getElementById('same-word-type').classList.remove(`hidden`);

}

// attrs: {type, setId, category}; only the ones that are defined get written
function addSetButton(currHTML, label, language, attrs) {
    let dataAttrs = ` data-type="${escapeHtml(attrs.type)}"`;
    if (attrs.setId !== undefined) dataAttrs += ` data-set-id="${escapeHtml(attrs.setId)}"`;
    if (attrs.category !== undefined) dataAttrs += ` data-category="${escapeHtml(attrs.category)}"`;
    const index = Math.min((currHTML.match(/<button/g) ?? []).length, 10); // stagger index for the reveal animation
    // A user's set name can be long: it is clamped on the tile (the full name is its accessible name and the page title once picked)
    const text = attrs.type === `custom` ? `<span>${escapeHtml(label)}</span>` : escapeHtml(label);
    currHTML += `<button class="reveal" style="--i:${index}" lang="${language}"${dataAttrs}>${text}</button>`;
    return currHTML;
}

// Calls the functions to set the containers for the different sets
// Also updates visibility of containers based on if there are sets to show or not
function setAllSetContainers() {
    currWordList = [];
    refreshDisplay(true);
}

// Repaints everything that shows set names or word list text. rebuildList: also reload the word list used for practice
// (a new selection); otherwise the deck on screen is left alone (language or word list toggle).
function refreshDisplay(rebuildList = false) {
    refreshSelection();
    const language = setLanguage();
    setDifferentTypeSets(language);
    setSameTypeSets(language);
    setSameCategory(language);
    updateTitle();
    rememberLastSet();

    writeWordList(rebuildList);
    updateFilterUI();

    updateContainerVisibility();
}

// Buttons for switching word types (types with no sets are hidden)
function setDifferentTypeSets(language) {
    let currButtonContainerHTML = ``;
    let shown = 0;
    allWordsByType.forEach((wordsInType, wordType) => {
        if(wordsInType.size === 0) return;
        const stagger = `class="reveal" style="--i:${Math.min(shown++, 10)}"`;
        const label = language === `english` ? TYPE_LABELS[wordType].en : TYPE_LABELS[wordType].haw;
        const lang = language === `english` ? `` : ` lang="haw"`;
        currButtonContainerHTML += `<button ${stagger} id="${wordType}" data-type="${wordType}"${lang}>${label}</button>`;
    });
    diffWordTypesContainer.innerHTML = currButtonContainerHTML;
}

// Buttons for switching sets in a word type
function setSameTypeSets(language) {
    let currButtonContainerHTML = ``;
    const seenCategories = new Set();
    const langExtension = language === `hawaiian` ? `haw` : `en`;

    const addSetsOfType = (wordType) => {
        allWordsByType.get(wordType).forEach((setObj) => { // loops through each set in the word type
            const categoryEnglish = setObj[`in_category_english`];
            if(categoryEnglish !== ``) { // if the set is in a category
                if(!seenCategories.has(`${wordType}/${categoryEnglish}`)) { // one button per category
                    seenCategories.add(`${wordType}/${categoryEnglish}`);
                    currButtonContainerHTML = addSetButton(currButtonContainerHTML, setObj[`in_category_${language}`], langExtension,
                        { type: wordType, category: categoryEnglish });
                }
            } else if(setObj.id !== selSetId) { // Doesnt make button for the current set
                currButtonContainerHTML = addSetButton(currButtonContainerHTML, setObj[`category_${language}`], langExtension,
                    { type: wordType, setId: setObj.id });
            }
        });
    };

    // Stays empty (and hidden) until a word type is picked
    if(currType !== null) addSetsOfType(currType);
    sameWordTypeContainer.innerHTML = currButtonContainerHTML;
}

// Buttons for switching sets in the same category
function setSameCategory(language) {
    if(currType === null || selCat === null) {
        sameCategoryContainer.innerHTML = ``;
        return;
    }
    let currButtonContainerHTML = ``;
    const langExtension = language === `hawaiian` ? `haw` : `en`;

    allWordsByType.get(currType).forEach((setObj) => {
        if(setObj[`in_category_english`] === selCat && setObj.id !== selSetId)
            currButtonContainerHTML = addSetButton(currButtonContainerHTML, setObj[`category_${language}`], langExtension,
                { type: currType, setId: setObj.id });
    });
    sameCategoryContainer.innerHTML = currButtonContainerHTML;
}

// Links buttons (identity comes from data-* attributes, never from the button text)
diffWordTypesContainer.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if(button) {
        selType = button.dataset.type;
        selCat = null;
        selSetId = null;
        setAllSetContainers();
        onSetChange();
    }
});

sameWordTypeContainer.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button) {
        selType = button.dataset.type;
        if(button.dataset.setId !== undefined) { // a set outside of any category
            selSetId = button.dataset.setId;
            selCat = null;
        } else { // a whole category
            selCat = button.dataset.category;
            selSetId = null;
        }

        setAllSetContainers();
        onSetChange();
    }
});

sameCategoryContainer.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button) {
        selSetId = button.dataset.setId;

        setAllSetContainers();
        onSetChange();
    }
});

if (frequencyFilter) {
    frequencyFilter.addEventListener('click', (event) => {
        const chip = event.target.closest('button[data-min]');
        if (!chip) return;
        filterSetting = parseInt(chip.dataset.min, 10);
        setAllSetContainers();
        onSetChange();
    });
}

// Filter chips are only for real word types; frequency sets already are a frequency
function updateFilterUI() {
    if (!frequencyFilter) return;
    frequencyFilter.classList.toggle(`hidden`, currType === null || currType === `frequency` || currType === `custom`);
    frequencyFilter.querySelectorAll(`button[data-min]`).forEach(chip => {
        const active = parseInt(chip.dataset.min, 10) === filterSetting;
        chip.setAttribute(`aria-pressed`, active);
        chip.classList.toggle(`active`, active);
    });
}

// Sets that make up the current selection
function selectedSets() {
    if(selType === null) return [];
    if(selSetId !== null) return [findSet(selSetId)];
    const sets = [...allWordsByType.get(selType).values()];
    if(selCat !== null) return sets.filter(setObj => setObj[`in_category_english`] === selCat);
    return sets;
}

// True when exactly one set is selected (spaced repetition works on one set at a time)
export function isSingleSet() {
    return selSetId !== null;
}

// rebuild: also fill currWordList/origWordList (see refreshDisplay)
function writeWordList(rebuild) {
    if(currType === null) {
        if(frequencyCount) frequencyCount.textContent = ``;
        return;
    }
    let wordListHTML = ``;
    let totalWords = 0;
    let shownWords = 0;

    const selected = selectedSets().flatMap(setObj => setObj[`words`]);
    // A word held by several custom sets shows once in the merged deck
    for(const word of currType === `custom` ? dedupeByKey(selected) : selected) {
        totalWords++;
        if(word.frequency < minFrequency) continue; // frequency filter (applied before origWordList is captured)
        shownWords++;
        if(rebuild) currWordList.push(word);
        wordListHTML += `<li>${currWordLanguage === `hawaiian` ? word.hawaiian : word.english}</li>`;
    }

    if(shownWords === 0 && totalWords > 0)
        wordListHTML = `<li class="empty-message">${t(`practice.freq.empty`)}</li>`;
    if(frequencyCount) frequencyCount.textContent = t(`practice.freq.count`, { shown: shownWords, total: totalWords });

    if(rebuild) origWordList = [...currWordList];
    wordList.innerHTML = wordListHTML;
}

// Fisher-Yates Algorithm for shuffle
export function shuffle(array) {
  for(let i = array.length - 1; i > 0; i--) {

    // Pick a random index from 0 to i
    const j = Math.floor(Math.random() * (i + 1));
    // Swap elements array[i] and array[j]
    [array[i], array[j]] = [array[j], array[i]];
  }
  return array;
}

setAllSetContainers();

updateToggleLabels();
// Set names, the title, the resume link and the word list text follow the site language (the deck itself is untouched)
onLangChange(() => { updateToggleLabels(); refreshDisplay(); });
// The set chooser starts open only when no set is picked yet
otherSets.open = currSetKey === null;
