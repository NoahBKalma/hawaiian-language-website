import { applyI18n } from "/scripts/i18n.js";

// Shows each arrow only when the row can scroll that way; rows are refilled by set-selection.js, so watch content too
function wireSetRow(row) {
    const strip = row.querySelector(".set-choice-container");
    const [prev, next] = row.querySelectorAll(".set-scroll");
    const update = () => {
        const max = strip.scrollWidth - strip.clientWidth;
        prev.hidden = strip.scrollLeft <= 2;
        next.hidden = strip.scrollLeft >= max - 2;
        row.classList.toggle("at-start", prev.hidden);
        row.classList.toggle("at-end", next.hidden);
    };
    for (const btn of [prev, next]) {
        btn.addEventListener("click", () => {
            const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
            strip.scrollBy({ left: Number(btn.dataset.dir) * strip.clientWidth * 0.8, behavior: reduce ? "auto" : "smooth" });
        });
    }
    strip.addEventListener("scroll", update, { passive: true });
    new ResizeObserver(update).observe(strip);
    new MutationObserver(() => { strip.scrollLeft = 0; update(); }).observe(strip, { childList: true });
    update();
}

class PracticeSets extends HTMLElement {
    async connectedCallback() {
        // Two-option language switch (Hawaiian | English); the page script sets data-lang and the aria-label
        const langTrack = `<span class="ps-track" aria-hidden="true"><span class="ps-thumb"></span>
                <span class="ps-opt" data-opt="hawaiian" data-i18n="practice.switch.hawaiian">Hawaiian</span>
                <span class="ps-opt" data-opt="english" data-i18n="practice.switch.english">English</span></span>`;
        // Each set row scrolls sideways; arrow buttons let mouse and keyboard users scroll it too
        const setRow = `<div class="set-row">
                    <button type="button" class="set-scroll prev" data-dir="-1" hidden aria-label="Scroll sets left" data-i18n-aria-label="practice.sets.scrollLeft"></button>
                    <div class="set-choice-container" data-i18n-skip></div>
                    <button type="button" class="set-scroll next" data-dir="1" hidden aria-label="Scroll sets right" data-i18n-aria-label="practice.sets.scrollRight"></button>
                </div>`;
        // Flashcards only: the card face language toggle sits right above the set chooser (flashcards.js owns it)
        const cardFrontToggle = document.getElementById("card") ? `<button id="card-front-toggle" class="practice-switch" type="button" aria-label="Card front: Hawaiian">
                <span class="ps-label" data-i18n="practice.switch.cardFront">Card front</span>${langTrack}</button>` : ``;
        this.innerHTML = `
            <article id="word-list">
                <h2 data-i18n="practice.wordList.title">Word List</h2>
                <div id="frequency-filter" class="hidden" role="group" aria-label="Minimum word frequency" data-i18n-aria-label="practice.freq.aria">
                    <span class="frequency-filter-label" data-i18n="practice.freq.label">Frequency</span>
                    <button type="button" data-min="5" aria-pressed="false">5</button>
                    <button type="button" data-min="4" aria-pressed="false">4+</button>
                    <button type="button" data-min="3" aria-pressed="false">3+</button>
                    <button type="button" data-min="2" aria-pressed="false">2+</button>
                    <button type="button" data-min="1" aria-pressed="true" class="active" data-i18n="practice.freq.all">All</button>
                    <span id="frequency-count" aria-live="polite"></span>
                </div>
                <button id="lang-toggle-word-list" class="practice-switch" type="button" aria-label="Word list: Hawaiian">${langTrack}</button>
                <ol id="word-list-entries" lang="haw" data-i18n-skip></ol>
            </article>
            ${cardFrontToggle}
            <details id="other-sets" open>
                <summary id="set-chooser-summary"><h2 data-i18n="practice.changeSet">Change set</h2></summary>
                <div id="same-category">
                    <h2 data-i18n="practice.sameCategory">Same Category</h2>
                    ${setRow}
                </div>
                <div id="same-word-type">
                    <h2 data-i18n="practice.sameType">Same Word Type</h2>
                    ${setRow}
                </div>
                <div id="different-word-types">
                    <h2 data-i18n="practice.diffTypes">Different Word Types</h2>
                    ${setRow}
                </div>
            </details>
        `
        applyI18n(this)
        this.querySelectorAll(".set-row").forEach(wireSetRow);
    }
}

customElements.define("practice-layout", PracticeSets)
