/**
 * static/js/dom-utils.js -- the one HTML/attribute escaper the ES modules share.
 * Escapes & < > " ' (backtick is left alone: no template here uses it as an
 * attribute quote). null/undefined become "". The classic script shell.js
 * cannot import this and keeps an identical copy; tests_js/dom_utils.test.js
 * fails if the two ever differ.
 */

/** @param {unknown} value */
export function escapeHtml(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
}

export const escapeAttr = escapeHtml;
