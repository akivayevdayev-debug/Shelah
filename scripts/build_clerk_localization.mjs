// Writes static/data/clerk-l10n/<lang>.json: the Clerk sign-in / sign-up / profile
// text for each UI language, from the @clerk/localizations package.
//
// The package holds ~40 languages (23 MB), so it is not a dependency: install it
// outside the repo (or with --no-save), point this script at it, and commit only the
// six small JSON files the site serves from its own origin (no CSP change).
//
//   npm install --no-save @clerk/localizations
//   node scripts/build_clerk_localization.mjs [path/to/node_modules/@clerk/localizations]
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// UI language -> Clerk locale bundle. English is Clerk's own default.
export const CLERK_LOCALES = Object.freeze({
    he: 'he-IL',
    es: 'es-ES',
    ru: 'ru-RU',
    fr: 'fr-FR',
    de: 'de-DE',
    ar: 'ar-SA',
});

const source = path.resolve(process.argv[2] || 'node_modules/@clerk/localizations');
const out = path.resolve('static/data/clerk-l10n');
fs.mkdirSync(out, { recursive: true });
for (const [lang, bundle] of Object.entries(CLERK_LOCALES)) {
    const mod = await import(pathToFileURL(path.join(source, 'dist', `${bundle}.mjs`)).href);
    const localization = mod[bundle.replace('-', '')];
    if (!localization || typeof localization !== 'object') throw new Error(`no export for ${bundle}`);
    fs.writeFileSync(path.join(out, `${lang}.json`), JSON.stringify(localization));
    console.log(`${lang}: ${bundle}`);
}
