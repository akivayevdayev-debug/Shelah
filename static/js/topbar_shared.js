/**
 * Small helpers shared between templates/index.html's topbar and
 * templates/components/legal_scripts.html (used by the legal/about/help/
 * glossary pages). Each page's toggleLanguage() / positionFloatingMenu()
 * still owns everything page-specific -- index.html's versions touch dozens
 * of app-only elements and use a CSS class (not an inline style) to cancel
 * the floating menus' centring transform so their open/close animation can
 * still drive `transform` -- these two functions only cover the parts that
 * were verbatim duplicates (Sonar web:S4144) with no page-specific behavior
 * at all.
 *
 * Loaded as a plain classic <script> (not type="module") so its exports
 * become real globals, callable by name the same way
 * the functions themselves were before this was split out.
 */
(function (root) {
    'use strict';

    // The shared prefix of both toggleLanguage() implementations: normalize
    // the language, persist it, and swap every [data-en]/[data-he] element's
    // visible text. Returns the normalized language so the caller can use it
    // for whatever page-specific work (RTL attributes, lang-btn styling, ...)
    // comes next. `persist: false` shows the language without saving it (a
    // link's ?lang= is that page load's language, not the visitor's choice).
    // The switched-on languages come from static/js/i18n.js (the page's
    // #i18n-catalog). A page without that block keeps the original pair.
    const ORIGINAL_PAIR = Object.freeze({
        normalize: (value) => (value === 'he' ? 'he' : 'en'),
        chain: (lang) => (lang === 'en' ? ['en'] : [lang, 'en']),
        direction: (lang) => (lang === 'he' ? 'rtl' : 'ltr'),
    });

    function languages() {
        const i18n = root.ShelahI18n;
        return i18n && i18n.languages && i18n.languages.length ? i18n : ORIGINAL_PAIR;
    }

    // A switched-on language code for `value`, else the default (English).
    function siteLanguage(value) {
        return languages().normalize(value);
    }

    // <html lang dir> and the .rtl class for `lang`, from the registry's
    // direction (Hebrew and Arabic are right-to-left), not a Hebrew check.
    function applyHtmlLanguage(lang) {
        const html = document.documentElement;
        const rtl = languages().direction(lang) === 'rtl';
        html.setAttribute('lang', lang);
        html.setAttribute('dir', rtl ? 'rtl' : 'ltr');
        html.classList.toggle('rtl', rtl);
    }

    function applyLanguagePreference(lang, options, languageManualKey) {
        const normalized = siteLanguage(lang);
        const autoChange = Boolean(options && options.auto);
        const persist = !(options && options.persist === false);

        if (persist) {
            localStorage.setItem('preferredLanguage', normalized);
            if (!autoChange) {
                localStorage.setItem(languageManualKey, '1');
            }
        }

        swapLanguageText(normalized, document);

        return normalized;
    }

    // Swap every [data-en]/[data-he] element under `scope` to `lang`'s text:
    // its data-<lang>, or, with no such attribute, the first language in
    // lang's fallback chain that has one (in the end English). An attribute
    // that is there but empty (data-he="" on a date with no Hebrew form)
    // means "leave this element as it is". An element with child elements (a
    // link, <strong>, <code>, an icon) keeps them; see swapTextKeepingChildren.
    function swapLanguageText(lang, scope) {
        languages().fillPage?.(scope, lang);
        const order = languages().chain(lang);
        scope.querySelectorAll('[data-en], [data-he]').forEach((el) => {
            const code = order.find((c) => el.dataset[c] !== undefined);
            const text = code && el.dataset[code];
            if (!text) return;
            if (el.childElementCount > 0 || originalChildren.has(el)) {
                swapTextKeepingChildren(el, text, code);
            } else {
                el.textContent = text;
            }
        });
    }

    // The child elements each mixed-content element started with, and whether
    // its data-en text is only the lead-in before them. Kept so a child that
    // has no place in one language's text (an English-only <strong> on a
    // Hebrew swap) comes back on the swap back.
    const originalChildren = new WeakMap();

    function collapseSpace(value) {
        return String(value || '').replace(/\s+/g, ' ').trim();
    }

    function childText(child, lang, fallback) {
        return collapseSpace((child.dataset && child.dataset[lang]) || fallback);
    }

    function rememberChildren(el) {
        let saved = originalChildren.get(el);
        if (!saved) {
            const children = Array.from(el.children).map((child) => ({
                node: child,
                english: collapseSpace(child.textContent),
            }));
            const englishLine = collapseSpace(el.dataset.en);
            // A data-en that names none of its children's text is a lead-in
            // ("see the " before <a>AI Disclosure</a>): only the text before
            // the first child is translated, the rest of the markup stays.
            const leadIn = children.length > 0 && children.every(
                (c) => !c.english || !englishLine.includes(childText(c.node, 'en', c.english)),
            ) && children.some((c) => c.english);
            saved = { children, leadIn };
            originalChildren.set(el, saved);
        }
        return saved;
    }

    // Rebuild a mixed-content element from `text`, putting each original child
    // element back where its own text appears in it (a child's data-<lang>, or
    // its English text). Children that carry no text (icons) go first; children
    // whose text isn't in this language's line are left out of this language.
    function swapTextKeepingChildren(el, text, lang) {
        const { children, leadIn } = rememberChildren(el);
        if (leadIn) {
            const first = children[0].node;
            while (el.firstChild && el.firstChild !== first) el.firstChild.remove();
            el.insertBefore(document.createTextNode(text), first);
            return;
        }
        const nodes = [];
        let rest = text;
        children.forEach(({ node, english }) => {
            const own = childText(node, lang, english);
            if (!own) {
                nodes.push(node);
                return;
            }
            const at = rest.indexOf(own);
            if (at < 0) return;
            if (at > 0) nodes.push(document.createTextNode(rest.slice(0, at)));
            nodes.push(node);
            rest = rest.slice(at + own.length);
        });
        if (rest) nodes.push(document.createTextNode(rest));
        el.replaceChildren(...nodes);
    }

    // index.html's head script marks a Hebrew load data-lang-pending, which
    // keeps [data-he] text unseen until toggleLanguage() swaps it in. A region
    // that calls this from an inline script right after its markup gets its
    // Hebrew text laid out before first paint instead, so the swap doesn't
    // shift the page, and data-lang-ready shows it at once (style.css).
    function swapPendingLanguage(scope) {
        const html = document.documentElement;
        if (!scope || !html.hasAttribute('data-lang-pending')) return;
        const lang = siteLanguage(html.getAttribute('lang'));
        // A language the page did not write in (data-i18n-inline) waits for
        // its catalog: the swap after it arrives shows its text, so the
        // region stays hidden instead of showing English first.
        const inline = html.getAttribute('data-i18n-inline');
        if (inline && !inline.split(' ').includes(lang) && !languages().hasPage?.(lang)) return;
        swapLanguageText(lang, scope);
        scope.querySelectorAll(`[data-${lang}-placeholder]`).forEach((el) => {
            el.placeholder = el.dataset[`${lang}Placeholder`];
        });
        scope.setAttribute('data-lang-ready', '');
    }

    // The shared geometry of both positionFloatingMenu() implementations:
    // where a dropdown should sit given its trigger button and the shared
    // topbar's bottom edge. Returns null when there's nothing to position.
    // Callers apply the position (and anything page-specific, like the
    // transform-cancelling technique) themselves.
    function computeFloatingMenuPosition(menuEl, triggerEl, options) {
        const opts = options || {};
        if (!menuEl || !triggerEl) return null;

        const viewportWidth = Math.max(Math.round(window.innerWidth || 0), 320);
        const viewportHeight = Math.max(Math.round(window.innerHeight || 0), 320);
        const padding = Number.isFinite(opts.padding) ? opts.padding : 8;
        const offset = Number.isFinite(opts.offset) ? opts.offset : 0;
        const minWidth = Number.isFinite(opts.minWidth) ? opts.minWidth : 160;
        const maxWidth = Number.isFinite(opts.maxWidth) ? opts.maxWidth : 352;
        const triggerRect = triggerEl.getBoundingClientRect();
        const panelWidth = Math.min(maxWidth, Math.max(minWidth, viewportWidth - (padding * 2)));

        // align 'edge': the menu lines up with the trigger's own edge on the
        // side the trigger sits (right edges flush for a button in the right
        // half of the bar, left edges for one in the left half, so RTL
        // mirrors itself). Default: centred under the trigger.
        let preferredLeft = Math.round(triggerRect.left + triggerRect.width / 2 - panelWidth / 2);
        if (opts.align === 'edge') {
            const onRightHalf = triggerRect.left + triggerRect.width / 2 >= viewportWidth / 2;
            preferredLeft = Math.round(onRightHalf ? triggerRect.left + triggerRect.width - panelWidth : triggerRect.left);
        }
        const left = Math.max(padding, Math.min(preferredLeft, viewportWidth - panelWidth - padding));

        const topbarEl = document.querySelector('header[role="banner"]');
        const anchorBottom = topbarEl ? topbarEl.getBoundingClientRect().bottom : triggerRect.bottom;
        const top = Math.min(viewportHeight - padding, Math.round(anchorBottom + offset));

        return {
            left,
            top,
            width: panelWidth,
            maxWidth: Math.max(0, viewportWidth - (padding * 2)),
        };
    }

    // A theme the visitor just chose crosses over instead of cutting: the
    // browser keeps a picture of the old page and fades it into the new one
    // (View Transitions API, the root only; tokens.css sets the timing under
    // data-vt-theme). Engines without it, a hidden tab and a route transition
    // already in flight just apply the change. `change` runs exactly once
    // either way, so callers keep their own order of work.
    function withThemeFade(change) {
        const doc = typeof document !== 'undefined' ? document : null;
        if (!doc || typeof doc.startViewTransition !== 'function' || doc.hidden
            || doc.documentElement.hasAttribute('data-vt-active')) {
            change();
            return;
        }
        const html = doc.documentElement;
        const done = () => html.removeAttribute('data-vt-theme');
        html.setAttribute('data-vt-theme', '');
        let transition;
        try {
            transition = doc.startViewTransition(change);
        } catch (_) {
            done();
            change();
            return;
        }
        transition.finished.then(done, done);
    }

    // Where the visitor last pressed, so a theme switch can spread out from
    // the button they used. A press older than this is not the one that
    // asked for the switch (a keyboard toggle, a call from elsewhere).
    const REVEAL_PRESS_MS = 1500;
    let lastPress = null;
    if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('pointerdown', (event) => {
            lastPress = { x: event.clientX, y: event.clientY, at: Date.now() };
        }, { capture: true, passive: true });
    }

    function revealOrigin(doc, win) {
        if (lastPress && Date.now() - lastPress.at < REVEAL_PRESS_MS) return { x: lastPress.x, y: lastPress.y };
        const focused = doc.activeElement;
        if (focused && focused !== doc.body && typeof focused.getBoundingClientRect === 'function') {
            const r = focused.getBoundingClientRect();
            if (r.width || r.height) return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
        }
        // No press and nothing focused: the top corner on the inline end, where the toggle lives.
        const rtl = doc.documentElement.getAttribute('dir') === 'rtl';
        return { x: rtl ? 0 : win.innerWidth, y: 0 };
    }

    // A theme the visitor chose spreads over the page as a growing circle
    // from the button they pressed: the new theme's picture is clipped to a
    // circle that grows until it covers the farthest corner (View Transitions,
    // tokens.css data-vt-theme="reveal" turns the browser's fade off). It runs
    // on lite-device phones too: it moves one flat picture of the page, which
    // costs far less than the glass that class turns off. Reduced motion and
    // engines without WAAPI on the transition's pseudo-elements get
    // withThemeFade's short cross-fade.
    function withThemeReveal(change) {
        const doc = typeof document !== 'undefined' ? document : null;
        const win = typeof window !== 'undefined' ? window : null;
        const html = doc && doc.documentElement;
        const reduce = !!(win && win.matchMedia && win.matchMedia('(prefers-reduced-motion: reduce)').matches);
        if (!doc || !win || reduce || typeof html.animate !== 'function') {
            withThemeFade(change);
            return;
        }
        if (typeof doc.startViewTransition !== 'function' || doc.hidden || html.hasAttribute('data-vt-active')) {
            change();
            return;
        }
        const { x, y } = revealOrigin(doc, win);
        const radius = Math.hypot(Math.max(x, win.innerWidth - x), Math.max(y, win.innerHeight - y));
        const done = () => html.removeAttribute('data-vt-theme');
        html.setAttribute('data-vt-theme', 'reveal');
        let transition;
        try {
            transition = doc.startViewTransition(change);
        } catch (_) {
            done();
            change();
            return;
        }
        lastPress = null;
        transition.ready.then(() => {
            html.animate(
                { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
                { duration: 280, easing: 'cubic-bezier(0.32, 0.72, 0, 1)', pseudoElement: '::view-transition-new(root)' },
            );
        }, () => {});
        transition.finished.then(done, done);
    }

    // How long a switch waits for its language's names (books, prayers,
    // holidays) before relabelling without them; they redraw on arrival.
    const NAMES_WAIT_MS = 600;

    // A language the visitor picks crosses over like a theme change instead
    // of the text and the page direction jumping at once. The page's own
    // toggleLanguage() does the work; picking the language already shown
    // just runs it, with nothing to fade. The language's names come first
    // (usually prefetched when the row was pressed), so the page relabels
    // once, fully translated, instead of once in English names and again
    // when they land -- that second pass, with no crossfade, was the jank.
    // The wait also lets the menu's own close play out on a free thread.
    function chooseLanguage(lang) {
        const toggle = root.toggleLanguage;
        if (typeof toggle !== 'function') return;
        const doc = typeof document !== 'undefined' ? document : null;
        if (!doc || doc.documentElement.getAttribute('lang') === lang) {
            toggle(lang);
            return;
        }
        // Only English and the page's language ship inline; fetch the rest
        // first, and stay on the current language if that fails.
        const i18n = root.ShelahI18n;
        if (i18n?.hasCatalog && i18n.loadCatalog && !i18n.hasCatalog(lang)) {
            i18n.loadCatalog(lang).then((ok) => { if (ok) chooseLanguage(lang); }, () => {});
            return;
        }
        root.ShelahAnalytics?.track?.('language_change', { to: lang });
        const names = root.ShelahI18n?.loadNames?.(lang);
        if (!names || typeof names.then !== 'function') {
            withThemeFade(() => toggle(lang));
            return;
        }
        let ran = false;
        const run = () => {
            if (ran) return;
            ran = true;
            withThemeFade(() => toggle(lang));
        };
        names.then(run, run);
        setTimeout(run, NAMES_WAIT_MS);
    }

    // Glass that stutters. Phones keep the frosted bars unless they report
    // Data Saver or very little memory (index.html's head); this catches the
    // rest by watching the first scrolls. A device that drops below ~25 fps on
    // over 30% of scrolled frames gets html.lite-device (solid bars) now and
    // on its next visits for a week. Frames in the first seconds after load
    // (fonts, Motion arriving) and gaps over 250 ms (a paused tab) don't count.
    const LAG_STORE_KEY = 'shelah.liteDevice';
    const LAG_WEEK_MS = 7 * 24 * 60 * 60 * 1000;
    const LAG_SETTLE_MS = 4000;
    const LAG_SAMPLE_FRAMES = 120;
    const LAG_SLOW_FRAME_MS = 40;
    const LAG_SLOW_SHARE = 0.3;

    function watchScrollLag(win, doc, storage) {
        const html = doc && doc.documentElement;
        if (!html || !win || typeof win.requestAnimationFrame !== 'function') return null;
        if (html.classList.contains('lite-device')) return null;
        const clock = win.performance || Date;
        let frames = 0;
        let slow = 0;
        let last = 0;
        let running = false;
        let stopAt = 0;
        let done = false;

        function finish() {
            done = true;
            win.removeEventListener('scroll', onScroll, true);
            if (slow / frames <= LAG_SLOW_SHARE) return;
            html.classList.add('lite-device');
            try { storage && storage.setItem(LAG_STORE_KEY, String(Date.now() + LAG_WEEK_MS)); } catch { /* private mode */ }
        }

        function frame(time) {
            if (done) return;
            if (last && time >= LAG_SETTLE_MS) {
                const gap = time - last;
                if (gap < 250) {
                    frames += 1;
                    if (gap > LAG_SLOW_FRAME_MS) slow += 1;
                }
            }
            last = time;
            if (frames >= LAG_SAMPLE_FRAMES) { finish(); return; }
            if (clock.now() < stopAt) win.requestAnimationFrame(frame);
            else { running = false; last = 0; }
        }

        function onScroll() {
            stopAt = clock.now() + 500;
            if (running || done) return;
            running = true;
            win.requestAnimationFrame(frame);
        }

        win.addEventListener('scroll', onScroll, { capture: true, passive: true });
        return { onScroll, frame, stats: () => ({ frames, slow, done }) };
    }

    const api = { applyLanguagePreference, applyHtmlLanguage, siteLanguage, swapLanguageText, swapPendingLanguage, computeFloatingMenuPosition, withThemeFade, withThemeReveal, chooseLanguage, watchScrollLag };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        try { watchScrollLag(root, root.document, root.localStorage); } catch { /* no storage */ }
        root.applyLanguagePreference = applyLanguagePreference;
        root.applyHtmlLanguage = applyHtmlLanguage;
        root.siteLanguage = siteLanguage;
        root.swapPendingLanguage = swapPendingLanguage;
        root.computeFloatingMenuPosition = computeFloatingMenuPosition;
        root.withThemeFade = withThemeFade;
        root.withThemeReveal = withThemeReveal;
        root.chooseLanguage = chooseLanguage;
    }
})(typeof window !== 'undefined' ? window : globalThis);
