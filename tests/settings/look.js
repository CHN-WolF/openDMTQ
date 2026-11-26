// The Settings card as the flows leave it at one moment (tests/settings/run.sh runs this when flows.py asks for a look):
// the Server page at a laptop's width, a phone's and 200 % (a 1280 px window zoomed in: 640 CSS px at twice the pixels), in
// both languages, the card closed and with each panel its buttons open; measured by the pages' own measurers (tests/ui
// layout.js and spacing.js), and held to the card's own rules:
//   - the names' column as wide as the widest name of either language with the cell's room, each name on one line, the
//     same width in both languages (the values start on one line in every group);
//   - one main (lime) button on the page: the open panel's own action while a panel is open, the page's own otherwise;
//   - the move's port field as wide as a port beside its address, and the whole address's example the chosen kind's.
// The site's stylesheet and faces come from this tree (server/portal) as the site serves them: the admin service runs
// here without the site, and the card is measured in the faces it is drawn with.
//   node look.js NAME [widest]   reads ADMIN, PASSWORD, OUT (pictures), UI (tests/ui), PORTAL (server/portal); widest: the
//                                page shows the card's widest names of both languages, so its column is held to them
// Prints PASS and FAIL lines (flows.py counts them as its own); exit status 1 when one failed.
const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');

const NAME = process.argv[2] || 'look';
// Whether the page shows the widest names of both languages (flows.py asks so where the rows have them all).
const WIDEST = process.argv.includes('widest');
const A = `${process.env.ADMIN}/opendmtq/admin`;
const OUT = process.env.OUT || '/out';
const UI = process.env.UI || '/ui';
const PORTAL = process.env.PORTAL || '/portal';
// The pages' measurers, as the pages' suite runs them.
const measurers = `${fs.readFileSync(path.join(UI, 'layout.js'), 'utf8')}\n${fs.readFileSync(path.join(UI, 'spacing.js'), 'utf8')}`;
// A laptop, a phone, and a laptop's window at 200 %.
const VIEWS = [
  { tag: '1280', width: 1280, height: 900, scale: 1, table: true },
  { tag: '360', width: 360, height: 740, scale: 2, mobile: true, table: false },
  { tag: '200pct', width: 640, height: 450, scale: 2, table: true },
];
// The cell's room on each side of a name (style.css: td's padding, --cell).
const CELL_ROOM = 20;
// What a name's column may have beyond the widest name and the cell's room: the rounding of an em width.
const SLACK = 4;

let failed = 0;
const check = (name, ok, detail = '') => {
  // One line each, as flows.py reads them.
  console.log(`${ok ? 'PASS' : 'FAIL'} ${NAME}: ${name}${ok ? '' : ` (${String(detail).slice(0, 300)})`}`);
  if (!ok) failed++;
};
const pause = ms => new Promise(done => setTimeout(done, ms));

(async () => {
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  try {
    const page = await browser.newPage();
    // The site's own stylesheet and faces from this tree, where the page asks the admin service for them.
    await page.setRequestInterception(true);
    page.on('request', r => {
      const at = new URL(r.url()).pathname;
      if (at === '/opendmtq/style.css') {
        return r.respond({ status: 200, contentType: 'text/css', body: fs.readFileSync(path.join(PORTAL, 'style.css')) });
      }
      const face = at.match(/^\/opendmtq\/fonts\/(dmtq-[a-z0-9-]+\.woff2)$/);
      if (face && fs.existsSync(path.join(PORTAL, 'fonts', face[1]))) {
        return r.respond({ status: 200, contentType: 'font/woff2', body: fs.readFileSync(path.join(PORTAL, 'fonts', face[1])) });
      }
      return r.continue();
    });
    // Signed in as the owner, as the flows are.
    await page.goto(`${A}/login`, { waitUntil: 'domcontentloaded' });
    await page.type('input[name=name]', 'admin');
    await page.type('input[name=password]', process.env.PASSWORD);
    await Promise.all([page.waitForNavigation({ waitUntil: 'domcontentloaded' }), page.click('form button[type=submit], form .btn-primary')]);
    // Each language's names' column at a table's widths: its width, and the widest name's own width in it.
    const columns = {};
    for (const lang of ['en', 'ko']) {
      for (const v of VIEWS) {
        await page.setViewport({ width: v.width, height: v.height, deviceScaleFactor: v.scale, isMobile: !!v.mobile, hasTouch: !!v.mobile });
        await page.setCookie({ name: 'opendmtq_lang', value: lang, url: A });
        // Twice: the faces are font-display: optional, so a first visit may draw with the fallback until they are kept.
        await page.goto(`${A}/server`, { waitUntil: 'networkidle0' });
        await page.goto(`${A}/server`, { waitUntil: 'networkidle0' });
        await page.evaluate(() => document.fonts.ready);
        const label = `${lang} ${v.tag}`;
        if (v.table) {
          // Every name on one line in its cell, and how wide the widest is on its own (a span in the cell takes its face).
          const names = await page.evaluate(() => {
            const cells = [...document.querySelectorAll('#settings .set-rows td:first-child')];
            const own = cell => {
              const s = document.createElement('span');
              s.style.whiteSpace = 'nowrap';
              s.textContent = cell.textContent.trim();
              cell.appendChild(s);
              const w = s.getBoundingClientRect().width;
              s.remove();
              return w;
            };
            const lineHeight = cell => parseFloat(getComputedStyle(cell).lineHeight) || parseFloat(getComputedStyle(cell).fontSize) * 1.6;
            // A name on two lines has a text box taller than one line's.
            const wrapped = cells.filter(c => {
              const r = document.createRange();
              r.selectNodeContents(c);
              return r.getBoundingClientRect().height > lineHeight(c) * 1.5;
            }).map(c => c.textContent.trim());
            const widest = cells.map(c => [c.textContent.trim(), own(c)]).sort((a, b) => b[1] - a[1])[0] || ['', 0];
            const widths = [...new Set(cells.map(c => Math.round(c.getBoundingClientRect().width * 10) / 10))];
            return { wrapped, widest, widths, count: cells.length };
          });
          check(`${label}: every name of the card's rows on one line`, names.count > 0 && names.wrapped.length === 0, JSON.stringify(names));
          check(`${label}: one names' column in all four groups`, names.widths.length === 1, JSON.stringify(names.widths));
          if (v.tag === '1280') columns[lang] = { width: names.widths[0], widest: names.widest };
        }
        // The pages' measurers: nothing of the card's, closed and with each panel open.
        const openers = await page.$$eval('.set-open[aria-controls]', bs => bs.map(b => b.getAttribute('aria-controls')));
        for (const open of [null, ...openers]) {
          if (open) {
            await page.goto(`${A}/server`, { waitUntil: 'networkidle0' });
            await page.click(`.set-open[aria-controls="${open}"]`);
            await pause(150);
          }
          await page.addScriptTag({ content: measurers });
          const found = await page.evaluate(() => [...window.layoutAudit(), ...window.spacingAudit()]);
          const mine = found.filter(f => /set-|settings|pem|#set|#db-|#cache|#mon-|#https-/.test(`${f.at} ${f.detail}`));
          check(`${label}${open ? ` ${open}` : ''}: the measurers find nothing in the card`, mine.length === 0,
            mine.slice(0, 4).map(f => `${f.kind} ${f.at} ${f.detail}`).join(' ; '));
          // One main button on the page, and whose: the open panel's own action, else the page's own (the repair's).
          const mains = await page.evaluate(() => [...document.querySelectorAll('.btn-primary')].filter(b => {
            const s = getComputedStyle(b), r = b.getBoundingClientRect();
            return !b.disabled && s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
          }).map(b => (b.closest('.set-panel') || {}).id || b.closest('.card')?.id || ''));
          check(`${label}${open ? ` ${open}` : ''}: one main button, ${open ? "the open panel's own action" : "the page's own"}`,
            mains.length === 1 && mains[0] === (open || 'repair'), JSON.stringify(mains));
          // The picture of the card as it is (the bar, which stays at the window's top, out of it).
          if (v.tag !== '200pct') {
            await page.addStyleTag({ content: '.bar { position: static !important; }' });
            const card = await page.$('#settings');
            await card.screenshot({ path: path.join(OUT, `${NAME}-${lang}-${v.tag}${open ? `-${open}` : ''}.png`) }).catch(() => {});
          }
          if (open === 'set-db-move' && v.tag === '1280') {
            // The port's field as wide as a port, beside its address; the whole address's example the chosen kind's.
            const form = await page.evaluate(() => {
              const port = document.getElementById('db-m-port').getBoundingClientRect();
              const host = document.getElementById('db-m-host').getBoundingClientRect();
              return { port: Math.round(port.width), beside: port.left > host.right && Math.abs(port.top - host.top) < 2,
                       example: document.getElementById('db-m-url').placeholder };
            });
            await page.select('#db-m-kind', 'pgsql');
            const pg = await page.$eval('#db-m-url', i => [i.placeholder, document.getElementById('db-m-port').placeholder]);
            await page.select('#db-m-kind', 'mysql');
            check(`${label}: the move's port field as wide as a port, beside its address`, form.port <= 240 && form.beside, JSON.stringify(form));
            check(`${label}: the whole address's example the chosen kind's`, form.example.startsWith('mariadb://')
              && pg[0].startsWith('postgres://') && pg[1] === '5432', JSON.stringify([form.example, pg]));
          }
        }
      }
    }
    // The names' column: the same in both languages, as wide as the widest name of either with the cell's room.
    const widest = Math.max(columns.en.widest[1], columns.ko.widest[1]);
    check("the names' column the same width in both languages", columns.en.width === columns.ko.width, JSON.stringify(columns));
    // Room for the widest name shown, always; and no more than it where the widest of all are shown.
    check("the names' column as wide as the widest name of either language with the cell's room",
      columns.en.width - CELL_ROOM >= widest && (!WIDEST || columns.en.width - CELL_ROOM <= widest + SLACK), JSON.stringify(columns));
  } finally {
    await browser.close();
  }
  process.exit(failed ? 1 : 0);
})().catch(e => { console.log(`FAIL ${NAME}: the look itself (${String(e).slice(0, 200)})`); process.exit(2); });
