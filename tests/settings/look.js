// The Settings card as the flows leave it at one moment (tests/settings/run.sh runs this when flows.py asks for a look):
// the Server page at a laptop's width, a phone's and 200 % (a 1280 px window zoomed in: 640 CSS px at twice the pixels),
// in both languages; the overview, the details and every step of the changes the moment allows, walked with real values
// against the real servers (each step's check runs by itself against them), not sent. Measured by the pages' own
// measurers (tests/ui layout.js and spacing.js) and held to the card's own rules:
//   - the details' names' column as wide as the widest name of either language with the cell's room, each name on one
//     line, the same width in both languages;
//   - a sheet stands on top of the page (elementFromPoint at its middle) and its buttons answer real presses; one main
//     button on the screen: the open sheet's own, else the page's own (the repair's);
//   - the move's port field as wide as a port beside its address, and the whole address's example the chosen kind's;
//   - a SHA-256 fingerprint breaks only after a colon (or the space after its name), never inside a byte.
// The site's stylesheet and faces come from this tree (server/portal) as the site serves them: the admin service runs
// here without the site, and the card is measured in the faces it is drawn with.
//   node look.js NAME [widest] [database|cache|setup]   reads ADMIN, PASSWORD, OUT (pictures), UI (tests/ui), PORTAL
//                                                      (server/portal), MARIADB and DB_PASSWORD (the move's target)
// widest: the page shows the card's widest names of both languages, so its column is held to them. database: walk the
// database's move and change; cache: walk the cache's change; setup: the first setup's address step instead of the card,
// its other database's sheet walked to MariaDB. Prints PASS and FAIL lines (flows.py counts them as its own); exit status
// 1 when one failed.
const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');

const NAME = process.argv[2] || 'look';
const WIDEST = process.argv.includes('widest');
const WALK = ['database', 'cache', 'setup'].find(w => process.argv.includes(w)) || '';
const A = `${process.env.ADMIN}/opendmtq/admin`;
const OUT = process.env.OUT || '/out';
const UI = process.env.UI || '/ui';
const PORTAL = process.env.PORTAL || '/portal';
const measurers = `${fs.readFileSync(path.join(UI, 'layout.js'), 'utf8')}\n${fs.readFileSync(path.join(UI, 'spacing.js'), 'utf8')}`;
const VIEWS = [
  { tag: '1280', width: 1280, height: 900, scale: 1, table: true },
  { tag: '360', width: 360, height: 780, scale: 2, mobile: true, table: false },
  { tag: '200pct', width: 640, height: 450, scale: 2, table: true },
];
// The cell's room on each side of a name (style.css: td's padding, --cell), and what an em width may add to it.
const CELL_ROOM = 20;
const SLACK = 4;

let failed = 0;
const check = (name, ok, detail = '') => {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${NAME}: ${name}${ok ? '' : ` (${String(detail).slice(0, 300)})`}`);
  if (!ok) failed++;
};
const pause = ms => new Promise(done => setTimeout(done, ms));

(async () => {
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  try {
    const page = await browser.newPage();
    page.on('pageerror', e => check('the page runs without an error of its own', false, e));
    // The site's own stylesheet and faces from this tree, where the page asks the admin service for them.
    await page.setRequestInterception(true);
    page.on('request', r => {
      const at = new URL(r.url()).pathname;
      if (at === '/opendmtq/style.css') return r.respond({ status: 200, contentType: 'text/css', body: fs.readFileSync(path.join(PORTAL, 'style.css')) });
      const face = at.match(/^\/opendmtq\/fonts\/(dmtq-[a-z0-9-]+\.woff2)$/);
      if (face && fs.existsSync(path.join(PORTAL, 'fonts', face[1]))) {
        return r.respond({ status: 200, contentType: 'font/woff2', body: fs.readFileSync(path.join(PORTAL, 'fonts', face[1])) });
      }
      return r.continue();
    });
    await page.goto(`${A}/login`, { waitUntil: 'domcontentloaded' });
    await page.type('input[name=name]', 'admin');
    await page.type('input[name=password]', process.env.PASSWORD);
    await Promise.all([page.waitForNavigation({ waitUntil: 'domcontentloaded' }), page.click('form button[type=submit], form .btn-primary')]);
    const measure = async (label, scope) => {
      await page.addScriptTag({ content: measurers });
      const found = await page.evaluate(() => [...window.layoutAudit(), ...window.spacingAudit()]);
      const rule = scope === 'sheet' ? /sheet|step|seg|pick|drop|pem|check|happens|copy|cert|field|btn|moving|linkish|recap|more-settings/
        : scope === 'setup' ? /setup|meta|card/ : /set-|settings|tile|cert/;
      const mine = found.filter(f => rule.test(`${f.at} ${f.detail}`));
      check(`${label}: the measurers find nothing`, mine.length === 0, mine.slice(0, 4).map(f => `${f.kind} ${f.at} ${f.detail}`).join(' ; '));
    };
    // Every SHA-256 fingerprint the page shows ("SHA-256 " and 32 bytes by colons, its innermost element): where its text
    // goes on to the next line, the character before is a colon or the space after its name, never a byte's first digit
    // (before: "…:75:9" over "B:17:…"). How many were seen, how many wrapped, and where one broke inside a byte.
    const fingerprints = () => page.evaluate(() => {
      const rule = /^SHA-256 ([0-9A-F]{2}:){31}[0-9A-F]{2}$/;
      const all = [...document.querySelectorAll('body *')].filter(el => rule.test(el.textContent.trim()) && el.getClientRects().length
        && ![...el.children].some(c => rule.test(c.textContent.trim())));
      const out = { seen: all.length, wrapped: 0, bad: [] };
      for (const el of all) {
        // Each character's line, from its own box.
        const chars = [];
        const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          for (let i = 0; i < node.data.length; i++) {
            const r = document.createRange();
            r.setStart(node, i);
            r.setEnd(node, i + 1);
            const box = r.getClientRects()[0];
            if (box && box.width > 0) chars.push({ c: node.data[i], top: box.top, height: box.height });
          }
        }
        let lines = 1;
        for (let i = 1; i < chars.length; i++) {
          if (chars[i].top <= chars[i - 1].top + chars[i - 1].height / 2) continue;
          lines++;
          if (chars[i - 1].c !== ':' && chars[i - 1].c !== ' ' && chars[i].c !== ' ') {
            out.bad.push(chars.slice(Math.max(0, i - 5), i).map(x => x.c).join('') + '|' + chars.slice(i, i + 3).map(x => x.c).join(''));
          }
        }
        if (lines > 1) out.wrapped++;
      }
      return out;
    });
    const prints = { seen: 0, wrapped: 0, bad: [] };
    const fingerprinted = async label => {
      const f = await fingerprints();
      prints.seen += f.seen;
      prints.wrapped += f.wrapped;
      prints.bad.push(...f.bad.map(b => `${label}: ${b}`));
    };
    // One main button on the screen: the open sheet's own (the page behind it is darkened and does not take a press),
    // else the page's own.
    const mains = async (label, where) => {
      const found = await page.evaluate(() => {
        const sheet = document.querySelector('dialog.sheet[open]');
        return [...document.querySelectorAll('.btn-primary')].filter(b => {
          const s = getComputedStyle(b), r = b.getBoundingClientRect();
          return !b.disabled && s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0 && (!sheet || sheet.contains(b));
        }).map(b => (b.closest('dialog.sheet') || b.closest('.card') || {}).id || '');
      });
      check(`${label}: one main button, ${where || 'the page'}'s`, found.length === 1 && found[0] === where, JSON.stringify(found));
    };
    const onTop = async label => {
      const hit = await page.evaluate(() => {
        const sheet = document.querySelector('dialog.sheet[open]');
        if (!sheet) return 'no sheet open';
        const r = sheet.getBoundingClientRect();
        const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return sheet.contains(at) ? 'sheet' : (at ? at.outerHTML.slice(0, 80) : 'nothing');
      });
      check(`${label}: the sheet is on top`, hit === 'sheet', hit);
    };
    const shot = async (file, sel) => {
      await page.addStyleTag({ content: '.bar { position: static !important; }' });
      const el = sel && await page.$(sel);
      if (el) await el.screenshot({ path: path.join(OUT, `${file}.png`) }).catch(() => {});
      else await page.screenshot({ path: path.join(OUT, `${file}.png`) }).catch(() => {});
    };
    const step = async (label, file, sheet) => {
      await pause(260);
      await onTop(label);
      await measure(label, 'sheet');
      await mains(label, sheet);
      await shot(file);
    };
    const next = async () => { await page.click('dialog.sheet[open] [data-next]'); await pause(220); };
    const checked = async () => {
      await page.waitForFunction(() => {
        const w = document.querySelector('dialog.sheet[open] .step.on .check-wrap');
        return w && w.dataset.ok !== '' && w.dataset.state !== 'running';
      }, { timeout: 60000 }).catch(() => {});
      await pause(200);
    };
    const open = async id => {
      await page.$eval(`[data-sheet="${id}"]`, a => a.scrollIntoView({ block: 'center' }));
      await page.click(`[data-sheet="${id}"]`);
      await pause(320);
    };
    const close = async label => {
      await page.click('dialog.sheet[open] [data-close]');
      await pause(200);
      check(`${label}: Close closes the sheet`, !(await page.$('dialog.sheet[open]')));
    };
    const fresh = async () => {
      // Twice: the faces are font-display: optional, so a first visit may draw with the fallback until they are kept.
      await page.goto(`${A}/server`, { waitUntil: 'networkidle0' });
      await page.goto(`${A}/server`, { waitUntil: 'networkidle0' });
      await page.evaluate(() => document.fonts.ready);
    };
    const columns = {};
    for (const lang of ['en', 'ko']) {
      for (const v of VIEWS) {
        await page.setViewport({ width: v.width, height: v.height, deviceScaleFactor: v.scale, isMobile: !!v.mobile, hasTouch: !!v.mobile });
        await page.setCookie({ name: 'opendmtq_lang', value: lang, url: A });
        const tag = `${lang} ${v.tag}`;
        const file = `${NAME}-${lang}-${v.tag}`;
        if (WALK === 'setup') {
          // The first setup's address step, twice for the faces as the card's page is; its line's quiet words open the
          // Settings card's move in a sheet, walked to MariaDB with each step's check running by itself against it.
          await page.goto(`${A}/setup?step=address`, { waitUntil: 'networkidle0' });
          await page.goto(`${A}/setup?step=address`, { waitUntil: 'networkidle0' });
          await page.evaluate(() => document.fonts.ready);
          await measure(`${tag} setup address`, 'setup');
          await mains(`${tag} setup address`, '');
          await shot(`${file}-setup-0-address`);
          await open('setup-db-sheet');
          await step(`${tag} setup kind`, `${file}-setup-1-kind`, 'setup-db-sheet');
          await page.click('dialog.sheet[open] .pick-card input[value=mysql] + .tile-ico');
          await next();
          await page.type('dialog.sheet[open] input[name=host]', process.env.MARIADB || '');
          await page.type('dialog.sheet[open] input[name=password]', process.env.DB_PASSWORD || '');
          await step(`${tag} setup where`, `${file}-setup-2-where`, 'setup-db-sheet');
          await page.click('dialog.sheet[open] .step.on [data-add=certs]');
          await step(`${tag} setup certs`, `${file}-setup-3-certs`, 'setup-db-sheet');
          await next();
          await checked();
          await step(`${tag} setup check`, `${file}-setup-4-check`, 'setup-db-sheet');
          const passed = await page.$eval('dialog.sheet[open] .step.on .check-wrap', w => w.dataset.ok);
          check(`${tag}: the first setup's check passes against MariaDB`, passed === '1', passed);
          if (passed === '1') {
            await next();
            await step(`${tag} setup go`, `${file}-setup-5-go`, 'setup-db-sheet');
            // Its last page's one button says what it does, the setup's own words.
            const go = await page.$eval('dialog.sheet[open] [data-next]', b => b.textContent.trim());
            check(`${tag}: the first setup's last step says Use this database`, go === (lang === 'ko' ? '이 데이터베이스 쓰기' : 'Use this database'), go);
          }
          await close(`${tag} setup`);
          continue;
        }
        await fresh();
        await measure(`${tag} overview`, 'card');
        await mains(`${tag} overview`, 'repair');
        await shot(`${file}-overview`, '#settings');
        // The details, one at a time, under their tile's row.
        for (const more of await page.$$eval('.tile-more', bs => bs.map(b => b.getAttribute('aria-controls')))) {
          await page.click(`.tile-more[aria-controls="${more}"]`);
          await pause(150);
          await measure(`${tag} ${more}`, 'card');
          await fingerprinted(`${tag} ${more}`);
          if (more === 'set-db-more-wrap' || more === 'set-cache-more-wrap') await shot(`${file}-${more.replace('-wrap', '')}`, '#settings');
        }
        if (v.table) {
          // Every name of the details' rows on one line, one column in all, and how wide the widest is on its own.
          for (const b of await page.$$('.tile-more')) {
            if ((await b.evaluate(x => x.getAttribute('aria-expanded'))) !== 'true') await b.click();
          }
          await page.evaluate(() => { for (const w of document.querySelectorAll('.set-more')) w.hidden = false; });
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
            const wrapped = cells.filter(c => {
              const r = document.createRange();
              r.selectNodeContents(c);
              return r.getBoundingClientRect().height > lineHeight(c) * 1.5;
            }).map(c => c.textContent.trim());
            const widest = cells.map(c => [c.textContent.trim(), own(c)]).sort((a, b) => b[1] - a[1])[0] || ['', 0];
            const widths = [...new Set(cells.map(c => Math.round(c.getBoundingClientRect().width * 10) / 10))];
            return { wrapped, widest, widths, count: cells.length };
          });
          check(`${tag}: every name of the details' rows on one line`, names.count > 0 && names.wrapped.length === 0, JSON.stringify(names));
          check(`${tag}: one names' column in all the details`, names.widths.length === 1, JSON.stringify(names.widths));
          if (v.tag === '1280') columns[lang] = { width: names.widths[0], widest: names.widest };
        }
        if (WALK === 'database') {
          await fresh();
          await open('sheet-db');
          // The change chosen first: the move, then the same database reached another way.
          await step(`${tag} db what`, `${file}-db-1-what`, 'sheet-db');
          await next();
          await step(`${tag} db kind`, `${file}-db-2-kind`, 'sheet-db');
          await page.click('dialog.sheet[open] .pick-card input[value=mysql] + .tile-ico');
          await next();
          // The address and its port side by side, the port's field as wide as a port, the kind's example address.
          const form = await page.evaluate(() => {
            const port = document.getElementById('db-m-port').getBoundingClientRect();
            const host = document.getElementById('db-m-host').getBoundingClientRect();
            return { port: Math.round(port.width), beside: port.left > host.right && Math.abs(port.top - host.top) < 2,
                     example: document.getElementById('db-m-url').placeholder, value: document.getElementById('db-m-port').value };
          });
          if (v.tag === '1280') {
            check(`${tag}: the move's port field as wide as a port, beside its address`, form.port <= 240 && form.beside, JSON.stringify(form));
            check(`${tag}: the whole address's example the chosen kind's`, form.example.startsWith('mariadb://') && form.value === '3306', JSON.stringify(form));
          }
          await page.type('dialog.sheet[open] input[name=host]', process.env.MARIADB || '');
          await page.type('dialog.sheet[open] input[name=password]', process.env.DB_PASSWORD || '');
          await step(`${tag} db where`, `${file}-db-3-where`, 'sheet-db');
          await page.click('dialog.sheet[open] .step.on [data-add=certs]');
          await step(`${tag} db certs`, `${file}-db-4-certs`, 'sheet-db');
          await next();
          await checked();
          await step(`${tag} db check`, `${file}-db-5-check`, 'sheet-db');
          const passed = await page.$eval('dialog.sheet[open] .step.on .check-wrap', w => w.dataset.ok);
          check(`${tag}: the move's check passes against MariaDB`, passed === '1', passed);
          if (passed === '1') {
            await next();
            await step(`${tag} db go`, `${file}-db-6-go`, 'sheet-db');
          }
          await close(`${tag} db move`);
          await fresh();
          await open('sheet-db');
          await page.click('dialog.sheet[open] .pick-card input[value=change] + .tile-ico');
          await next();
          await step(`${tag} db sign-in`, `${file}-db-7-sign-in`, 'sheet-db');
          await next();
          await step(`${tag} db limits`, `${file}-db-8-limits`, 'sheet-db');
          await next();
          await checked();
          await step(`${tag} db change check`, `${file}-db-9-change-check`, 'sheet-db');
          const same = await page.$eval('dialog.sheet[open] .step.on .check-wrap', w => w.dataset.ok);
          check(`${tag}: the change's check passes against PostgreSQL with its client certificate`, same === '1', same);
          if (same === '1') {
            await next();
            await step(`${tag} db apply`, `${file}-db-10-apply`, 'sheet-db');
          }
          await close(`${tag} db change`);
        }
        if (WALK === 'cache') {
          await fresh();
          await open('sheet-cache');
          await step(`${tag} cache use`, `${file}-cache-1-use`, 'sheet-cache');
          await next();
          await step(`${tag} cache where`, `${file}-cache-2-where`, 'sheet-cache');
          await next();
          await step(`${tag} cache encryption`, `${file}-cache-3-tls`, 'sheet-cache');
          await next();
          await checked();
          await step(`${tag} cache check`, `${file}-cache-4-check`, 'sheet-cache');
          const passed = await page.$eval('dialog.sheet[open] .step.on .check-wrap', w => w.dataset.ok);
          check(`${tag}: the cache's check passes against Valkey over TLS`, passed === '1', passed);
          if (passed === '1') {
            await next();
            await step(`${tag} cache go`, `${file}-cache-5-go`, 'sheet-cache');
          }
          await close(`${tag} cache`);
          // Its other way: no cache, said on its own last page.
          await fresh();
          await open('sheet-cache');
          await page.click('dialog.sheet[open] .pick-card input[value=off] + .tile-ico');
          await next();
          await step(`${tag} cache off`, `${file}-cache-6-off`, 'sheet-cache');
          await close(`${tag} cache off`);
        }
      }
    }
    // The card's own rules, where the card was looked at (the setup's walk looks at the setup's step instead).
    if (WALK !== 'setup') {
      // Every fingerprint in the details (the database's: its authority's and its client certificate's) breaks only after
      // a colon; on PostgreSQL with every certificate's row there are some, and on a phone they wrap.
      check("every fingerprint breaks only after a colon, never inside a byte",
        prints.bad.length === 0 && (WALK !== 'database' || (prints.seen > 0 && prints.wrapped > 0)), JSON.stringify({ ...prints, bad: prints.bad.slice(0, 4) }));
      // The names' column: the same in both languages, as wide as the widest name of either with the cell's room.
      const widest = Math.max(columns.en.widest[1], columns.ko.widest[1]);
      check("the names' column the same width in both languages", columns.en.width === columns.ko.width, JSON.stringify(columns));
      // Room for the widest name shown, always; and no more than it where the widest of all are shown.
      check("the names' column as wide as the widest name of either language with the cell's room",
        columns.en.width - CELL_ROOM >= widest && (!WIDEST || columns.en.width - CELL_ROOM <= widest + SLACK), JSON.stringify(columns));
    }
  } finally {
    await browser.close();
  }
  process.exit(failed ? 1 : 0);
})().catch(e => { console.log(`FAIL ${NAME}: the look itself (${String(e).slice(0, 200)})`); process.exit(2); });
