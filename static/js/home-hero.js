/**
 * The home hero's two buttons.
 *
 *  - "Read <parasha>" opens the same ref the parasha name beside it opens.
 *    shell.js fills #homeParashaQuickLink (text + data-onclick-arg) once the
 *    week's parasha resolves and again on a language switch; this watches
 *    that link and mirrors it, so the button is never out of step with the
 *    name. Until then it reads "Read this week's portion" and opens Genesis 1,
 *    exactly like the link's own fallback.
 *  - "Ask a question" presses the Ask button the top bar already has (the
 *    sparkle mark: phone bar or desktop bar, whichever is showing), so it
 *    opens the same conversation panel with the same size and focus handling.
 *
 * Loaded as a plain classic <script defer>; no globals.
 */
(function () {
    'use strict';

    const link = document.getElementById('homeParashaQuickLink');
    const readBtn = document.getElementById('homeHeroReadBtn');
    const askBtn = document.getElementById('homeHeroAskBtn');

    function shownName() {
        if (!link || link.dataset.fallbackName) return '';
        // "Miketz · מקץ" or "Миккец · מקץ": the first part is the name in this language.
        return (link.textContent || '').split('·')[0].trim();
    }

    function syncRead() {
        if (!link || !readBtn) return;
        const name = shownName();
        if (!name) return;
        const lang = document.documentElement.getAttribute('lang') || 'en';
        readBtn.textContent = window.ShelahI18n.translate(lang, 'shell.hero_read_parasha', { name });
        if (link.dataset.onclickArg) readBtn.dataset.onclickArg = link.dataset.onclickArg;
        // The page-wide language switch rewrites any element that carries a
        // data-<lang> copy; once the name is known this label is built here.
        for (const key of Object.keys(readBtn.dataset)) {
            if (/^[a-z]{2}$/.test(key)) delete readBtn.dataset[key];
        }
    }

    function pressTopbarAsk() {
        for (const id of ['mobileTopbarAskBtn', 'topbarAskBtn']) {
            const btn = document.getElementById(id);
            if (btn && btn.getClientRects().length > 0) {
                btn.click();
                return;
            }
        }
    }

    if (link && readBtn) {
        new MutationObserver(syncRead).observe(link, {
            childList: true, characterData: true, subtree: true,
            attributes: true, attributeFilter: ['data-onclick-arg', 'data-fallback-name'],
        });
        syncRead();
    }
    askBtn?.addEventListener('click', pressTopbarAsk);
})();
