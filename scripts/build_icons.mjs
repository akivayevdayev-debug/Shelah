// Builds Sh'elah's mark and every raster made from it:
//   static/favicon.svg                 the mark (64x64 tile)
//   static/favicon-192.png, -512.png   the tile on transparent (manifest "any")
//   static/apple-touch-icon.png        180x180, full bleed (iOS rounds it)
//   static/icon-maskable-192/512.png   full bleed, ש inside the 80% safe zone
//   static/splash/launch-WxH-{light,dark}.png   iOS launch screens
// The mark: a navy tile shading from #2a5b96 to midnight #081d3c, a thin
// brass rim (the site's bronze accent) and a cream ש. The ש is Frank Ruhl
// Libre (wght 600, OFL) as outlines in scripts/og/shin-path.txt (1000 upm,
// y up, bounds x 33.4..602.9, y 0..597), so no font has to be installed.
// Usage: node scripts/build_icons.mjs
import { readFileSync, writeFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { chromePath } from "./build_critical_css.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SHIN = readFileSync(path.join(root, "scripts/og/shin-path.txt"), "utf8").trim();
const TOP = "#2a5b96";
const BOTTOM = "#081d3c";
const BRASS = "#d4b26a";
const CREAM = "#f6efdc";
const PAPER = "#f3ede0";
const NIGHT = "#0c0c0b";

export function mark(size, { bleed = false, glyphHeight = size * (bleed ? 0.42 : 0.5) } = {}) {
    const r = bleed ? 0 : size * 0.1875;
    const s = glyphHeight / 597;
    const tx = size / 2 - ((33.4 + 602.9) / 2) * s;
    const ty = size / 2 + glyphHeight / 2 - size * 0.01;
    const inset = size * 0.012;
    const rim = bleed ? "" : `<rect x="${inset}" y="${inset}" width="${size - 2 * inset}" height="${size - 2 * inset}" rx="${r - inset}" fill="none" stroke="${BRASS}" stroke-opacity="0.55" stroke-width="${Math.max(1, size * 0.018)}"/>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" role="img" aria-label="Sh'elah">
  <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${TOP}"/><stop offset="1" stop-color="${BOTTOM}"/></linearGradient></defs>
  <rect width="${size}" height="${size}" rx="${r}" fill="url(#g)"/>${rim}
  <path transform="translate(${tx.toFixed(3)} ${ty.toFixed(3)}) scale(${s.toFixed(5)} ${(-s).toFixed(5)})" fill="${CREAM}" d="${SHIN}"/>
</svg>`;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    writeFileSync(path.join(root, "static/favicon.svg"), mark(64) + "\n");
    const browser = await puppeteer.launch({ executablePath: chromePath(), headless: true });
    try {
        const page = await browser.newPage();
        const render = async (file, w, h, body, transparent = false) => {
            await page.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
            await page.setContent(`<!doctype html><html><body style="margin:0;width:${w}px;height:${h}px;overflow:hidden;background:transparent">${body}</body></html>`);
            await page.screenshot({ path: path.join(root, file), omitBackground: transparent, clip: { x: 0, y: 0, width: w, height: h } });
            console.log("wrote", file);
        };
        for (const n of [192, 512]) {
            await render(`static/favicon-${n}.png`, n, n, mark(n), true);
            await render(`static/icon-maskable-${n}.png`, n, n, mark(n, { bleed: true }));
        }
        await render("static/apple-touch-icon.png", 180, 180, mark(180, { bleed: true, glyphHeight: 90 }));
        for (const name of readdirSync(path.join(root, "static/splash"))) {
            const m = name.match(/^launch-(\d+)x(\d+)-(light|dark)\.png$/);
            if (!m) continue;
            const [w, h] = [Number(m[1]), Number(m[2])];
            const t = Math.round(Math.min(w, h) * 0.25);
            await render(`static/splash/${name}`, w, h,
                `<div style="width:100%;height:100%;display:grid;place-items:center;background:${m[3] === "dark" ? NIGHT : PAPER}">${mark(t)}</div>`);
        }
    } finally {
        await browser.close();
    }
}
