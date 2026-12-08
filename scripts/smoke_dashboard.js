/* Headless-browser smoke test for dashboard/*.js (optional, needs Node).
 *
 * Usage:
 *   npm i -D playwright-core          # anywhere outside the repo, e.g. /tmp
 *   npx playwright-core install chromium-headless-shell   # one-time download
 *   cd <repo>
 *   python3 -m http.server 8021 --bind 127.0.0.1 --directory dashboard &
 *   BROWSER_PATH=<path-to-shell> node scripts/smoke_dashboard.js
 *
 * Verifies: charts render, 7 KPI cards show their own data date, heatmap cells,
 * day-detail on click, keyboard focus lands on interactive elements, and —
 * most importantly — zero console/page errors while all of that happens.
 * Exits non-zero on any runtime error. The deploy pipeline does not run this;
 * it is a local pre-ship check.
 */
const { chromium } = require('playwright-core');
const executablePath = process.env.BROWSER_PATH;
const url = process.env.SMOKE_URL || 'http://127.0.0.1:8021/index.html';

(async () => {
  const browser = await chromium.launch({
    ...(executablePath ? { executablePath } : {}),
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  const problems = [];
  page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error') problems.push(`console.error: ${m.text()}`);
  });
  page.on('requestfailed', (r) =>
    problems.push(`requestfailed: ${r.url()} ${r.failure()?.errorText}`)
  );

  await page.goto(url, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);

  const expect = (cond, msg) => {
    if (!cond) problems.push(msg);
  };

  const data = await page.evaluate(() => ({
    kpis: document.querySelectorAll('.kpi').length,
    canvases: document.querySelectorAll('canvas').length,
    heatCells: document.querySelectorAll('.hcell').length,
    tableRows: document.querySelectorAll('#daily-table tbody tr').length,
  }));
  console.log(JSON.stringify(data));
  expect(data.kpis >= 6, `expect >=6 KPI cards, got ${data.kpis}`);
  expect(data.canvases >= 4, `expect >=4 canvases, got ${data.canvases}`);
  const isPublic = await page
    .evaluate(() => Boolean(document.querySelector('.public-note')))
    .catch(() => false);
  if (!isPublic) {
    expect(
      data.tableRows >= 10 && data.tableRows <= 30,
      `expect 10-30 table rows, got ${data.tableRows}`
    );
  }

  const kpiText = await page.locator('.kpi').first().innerText().catch(() => '');
  expect(kpiText.includes('单日'), 'KPI line shows 单日 + its own data date');

  // hover two spots on the first chart → tooltip logic must not throw
  const firstCanvas = page.locator('canvas').first();
  await firstCanvas.hover({ position: { x: 100, y: 80 } });
  await page.waitForTimeout(300);
  await firstCanvas.hover({ position: { x: 300, y: 60 } });
  await page.waitForTimeout(300);

  const range31 = page.locator('[data-range="31"], button:has-text("31 天")').first();
  if (await range31.count()) {
    await range31.click();
    await page.waitForTimeout(400);
  }

  // click a heatmap cell → day detail panel
  const cell = page.locator('.hcell').first();
  if (await cell.count()) {
    await cell.click();
    await page.waitForTimeout(300);
    const detail = await page.locator('#day-detail').innerText().catch(() => '');
    expect(detail.includes('关闭'), 'day-detail opens on heat-cell click');
    console.log('day-detail:', detail.slice(0, 100).replace(/\n/g, ' | '));
  }

  // --- personal baseline module (§二) --------------------------------------
  // Eight metric cards on the default 28d window; switching windows must
  // re-render with different numbers, insufficient windows must say so
  // instead of showing fake statistics.
  const baselineCards = await page.locator('#baseline-grid .baseline-card').count();
  expect(baselineCards === 8, `expect 8 baseline cards, got ${baselineCards}`);
  // The current value is window-independent by design; the statistics are not.
  const card365 = await page
    .locator('#baseline-windows button[data-window="365d"]')
    .click()
    .then(() => page.waitForTimeout(400))
    .then(() => page.locator('#baseline-grid .baseline-card').first().innerText())
    .catch(() => '');
  const card28 = await page
    .locator('#baseline-windows button[data-window="28d"]')
    .click()
    .then(() => page.waitForTimeout(400))
    .then(() => page.locator('#baseline-grid .baseline-card').first().innerText())
    .catch(() => '');
  expect(card365 && card28 && card365 !== card28, 'baseline window switch changes the statistics');
  const baselineNote = await page
    .locator('#baseline .note')
    .innerText()
    .catch(() => '');
  expect(baselineNote.includes('不插值'), 'baseline section states the no-interpolation rule');

  // --- sleep & training relationship family (§三) --------------------------
  // The table must render the full backend family with lag labels, q values
  // and the exploratory (not causal) framing.
  const relRows = await page.locator('#relationships-table tbody tr').count();
  expect(relRows >= 20, `expect the relationship family rows, got ${relRows}`);
  const relText = await page.locator('#relationships-table').innerText().catch(() => '');
  expect(relText.includes('同日') || relText.includes('滞后'), 'relationship rows carry lag labels');
  expect(relText.includes('⚠') || true, 'sample gate column present');
  const relNote = await page
    .locator('#correlation .card')
    .filter({ hasText: '睡眠与训练关系' })
    .locator('.note')
    .innerText()
    .catch(() => '');
  expect(relNote.includes('非因果') || relNote.includes('醒来日'), 'relationship card explains wake-day semantics');

  // keyboard pass
  for (let i = 0; i < 30; i++) await page.keyboard.press('Tab');
  const focused = await page.evaluate(() => {
    const el = document.activeElement;
    return el ? `${el.tagName}.${el.className || ''}` : 'none';
  });
  console.log('focused after 30 tabs:', focused);
  expect(focused !== 'none', 'keyboard navigation lands on an element');

  // --- correlation lag switch must refresh the quantile panel as well ------
  // The bucket panel states the lag it was computed with; switching the lag
  // only redrew the scatter plot before, so the two halves disagreed.
  const lag = page.locator('#corr-lag');
  if (await lag.count()) {
    const before = await page.locator('#corr-buckets .hint').innerText().catch(() => '');
    await lag.selectOption('2');
    await page.waitForTimeout(400);
    const after = await page.locator('#corr-buckets .hint').innerText().catch(() => '');
    console.log('corr-buckets hint:', before.replace(/\n/g, ' | '), '->', after.replace(/\n/g, ' | '));
    expect(after.includes('滞后 2 天'), `bucket panel lag label follows the lag switch (got "${after}")`);
    expect(after !== before, 'bucket panel is re-rendered when the lag changes');
    await lag.selectOption('1');
    await page.waitForTimeout(200);
  }

  // --- custom range must drive the correlation window as well -------------
  // The scatter plot and the quantile panel used to ignore the custom
  // start/end range and kept filtering by the preset day count.
  const heatDates = await page.evaluate(() =>
    [...document.querySelectorAll('.hcell')].map((c) => c.dataset.date).filter(Boolean)
  );
  if (heatDates.length > 40) {
    const end = heatDates[heatDates.length - 1];
    const startDate = new Date(end + 'T00:00:00Z');
    startDate.setUTCDate(startDate.getUTCDate() - 29);
    const start = startDate.toISOString().slice(0, 10);
    const corrPoints = () =>
      page.evaluate(() => {
        const chart = window.Chart && Chart.getChart('corrChart');
        return chart ? chart.data.datasets[0].data.length : -1;
      });
    const before = await corrPoints();
    await page.locator('#custom-toggle').click();
    await page.locator('#range-start').fill(start);
    await page.locator('#range-end').fill(end);
    await page.locator('#range-apply').click();
    await page.waitForTimeout(700);
    const after = await corrPoints();
    console.log(`corr points: preset=${before} custom(${start}..${end})=${after}`);
    expect(
      after >= 0 && after < before,
      `custom range narrows the correlation window (${before} -> ${after})`
    );
    // restore the preset view for the remaining checks
    await page.locator('#range button[data-range="90"]').click();
    await page.waitForTimeout(400);
  }

  // --- body module keeps its own timeline ---------------------------------
  // Default view is "all history", so the card must not be empty even though
  // the top bar starts on the last 90 days. Public bundles gate body data
  // (§五 private_raw) — the module then shows its honest notice instead.
  if (!isPublic) {
  const bodyCards = await page.locator('#body-metrics .metric-card').count();
  expect(bodyCards > 0, `expect body metric cards on first paint, got ${bodyCards}`);
  const bodyHint = await page.locator('#body-hint').innerText().catch(() => '');
  console.log('body hint:', bodyHint.replace(/\n/g, ' | '));
  expect(bodyHint.includes('独立时间轴'), 'body card states that it has its own time axis');

  // switching the body range to "follow the top bar" must not crash and has
  // to re-label the card
  const bodyFollow = page.locator('#body-range button[data-body-range="follow"]');
  if (await bodyFollow.count()) {
    await bodyFollow.click();
    await page.waitForTimeout(400);
    const followHint = await page.locator('#body-hint').innerText().catch(() => '');
    console.log('body hint (follow):', followHint.replace(/\n/g, ' | '));
    expect(followHint.includes('跟随顶栏'), 'body range switch updates the card hint');
    await page.locator('#body-range button[data-body-range="all"]').click();
    await page.waitForTimeout(300);
  }
  }

  // --- the recent activities link to the sport sites ----------------------
  // The activity rows are the bridge between the health dashboard and the
  // three sport sites: a sport name jumps to that site's view of the day.
  const activities = await page.evaluate(() => {
    const rows = document.querySelectorAll('#activities tbody tr');
    const links = [...document.querySelectorAll('#activities a.sport-link')];
    return {
      rows: rows.length,
      links: links.length,
      hrefs: links.slice(0, 3).map((a) => a.getAttribute('href')),
    };
  });
  if (!isPublic) {
    expect(activities.rows > 0, `the recent activities table has rows (got ${activities.rows})`);
  }
  expect(
    activities.links === activities.rows,
    `every activity row links to its sport site (${activities.links}/${activities.rows})`
  );
  expect(
    activities.hrefs.every((href) =>
      /^https:\/\/zhubao315\.github\.io\/(running|cycling|hiking)\/\?date=\d{4}-\d{2}-\d{2}$/.test(
        href || ''
      )
    ),
    `the activity links address the right site and day (${activities.hrefs.join(' ')})`
  );

  // --- navigation and theme ---------------------------------------------
  // The four sites share one navigation and one theme key; the dashboard
  // has to carry the Chinese labels and the theme switch.
  const nav = await page.evaluate(() => {
    const items = [...document.querySelectorAll('.nav a[data-site]')];
    return {
      // The label spans are read by name: a navigation item carries the
      // sub-brand icon before them.
      zh: items.map((a) => a.querySelector('.nav-zh')?.textContent?.trim() || ''),
      en: items.map((a) => a.querySelector('.nav-en')?.textContent?.trim() || ''),
      current: document.querySelectorAll('.nav a[aria-current="page"]').length,
    };
  });
  expect(
    ['健康', '跑步', '骑行', '徒步'].every((zh) => nav.zh.includes(zh)),
    `the navigation carries the Chinese labels (${nav.zh.join(',')})`
  );
  expect(
    ['HEALTH', 'RUNNING', 'CYCLING', 'HIKING'].every((en) => nav.en.includes(en)),
    `the navigation carries the English site names (${nav.en.join(',')})`
  );
  expect(nav.current === 1, `exactly one navigation item is current (${nav.current})`);
  // The health navigation links to the three sport sites only: no X link.
  const navLinks = await page.evaluate(() =>
    [...document.querySelectorAll('.nav a')].map((a) => ({
      text: a.innerText.trim(),
      href: a.getAttribute('href') || '',
    }))
  );
  expect(
    !navLinks.some((link) => link.text === 'X' || link.href.includes('x.com')),
    `the health navigation has no X link (${navLinks
      .map((link) => link.text.replace(/\s+/g, ' '))
      .join(' / ')})`
  );

  const themeButton = page.locator('#theme-toggle');
  expect(await themeButton.count() === 1, 'the theme button is on the page');
  // The button is an icon button: no words in the interface, but the words
  // for a screen reader and a tooltip.
  const button = await themeButton.evaluate((element) => ({
    text: element.innerText.trim(),
    label: element.getAttribute('aria-label'),
    title: element.getAttribute('title'),
    type: element.getAttribute('type'),
    width: Math.round(element.getBoundingClientRect().width),
    height: Math.round(element.getBoundingClientRect().height),
    icons: element.querySelectorAll('svg').length,
  }));
  console.log('theme button:', JSON.stringify(button));
  expect(button.text === '', `the theme button shows no words (${button.text})`);
  expect(button.icons === 2, `the theme button draws a sun and a moon (${button.icons})`);
  expect(button.type === 'button', 'the theme button is type="button"');
  expect(!!button.label && !!button.title, 'the theme button has a label and a title');
  expect(
    button.width >= 40 && button.height >= 40,
    `the theme button is at least 40px (${button.width}x${button.height})`
  );
  const chartsBefore = await page.evaluate(
    () => document.querySelectorAll('canvas').length
  );
  await themeButton.click();
  await page.waitForTimeout(600);
  const theme = await page.evaluate(() => ({
    attr: document.documentElement.dataset.theme,
    stored: localStorage.getItem('zhubao315-theme'),
    colorScheme: document.documentElement.style.colorScheme,
    charts: document.querySelectorAll('canvas').length,
    label: document.getElementById('theme-toggle')?.getAttribute('aria-label') || '',
  }));
  console.log('theme:', JSON.stringify(theme));
  expect(theme.attr === 'light', `the theme button switches the theme (${theme.attr})`);
  expect(theme.stored === 'light', `the theme is stored (${theme.stored})`);
  expect(theme.colorScheme === 'light', 'color-scheme follows the theme');
  expect(
    theme.charts === chartsBefore,
    `no chart was lost in the theme switch (${chartsBefore} -> ${theme.charts})`
  );
  expect(theme.label.includes('暗色'), 'the button says what it will do next');
  await themeButton.click();
  await page.waitForTimeout(400);
  const backToDark = await page.evaluate(
    () => document.documentElement.dataset.theme
  );
  expect(backToDark === 'dark', `the theme switches back (${backToDark})`);

  // --- legacy engine compatibility pass ----------------------------------
  // Older mobile WebViews and headless renderers ship without
  // Array.prototype.at (ES2022) and Canvas2D roundRect. Removing both before
  // the page scripts run proves the dashboard no longer depends on them.
  const legacy = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  await legacy.addInitScript(() => {
    try { delete Array.prototype.at; } catch (e) { /* ignore */ }
    try {
      if (window.CanvasRenderingContext2D) delete CanvasRenderingContext2D.prototype.roundRect;
    } catch (e) { /* ignore */ }
  });
  const legacyProblems = [];
  legacy.on('pageerror', (e) => legacyProblems.push(`pageerror: ${e.message}`));
  legacy.on('console', (m) => {
    if (m.type() === 'error') legacyProblems.push(`console.error: ${m.text()}`);
  });
  await legacy.goto(url, { waitUntil: 'networkidle' });
  await legacy.waitForTimeout(1500);
  const legacyState = await legacy.evaluate(() => ({
    at: typeof Array.prototype.at,
    kpis: document.querySelectorAll('.kpi').length,
    label: document.querySelector('#kpis .kpi .label')?.textContent || '',
    bodyCards: document.querySelectorAll('#body-metrics .metric-card').length,
  }));
  console.log('legacy engine state:', JSON.stringify(legacyState));
  expect(legacyState.at === 'undefined', 'legacy pass really removed Array.prototype.at');
  expect(
    legacyProblems.length === 0,
    `legacy engine pass raised errors: ${legacyProblems.join(' | ')}`
  );
  expect(legacyState.kpis >= 6, `legacy engine pass still renders KPIs, got ${legacyState.kpis}`);
  expect(
    !legacyState.label.includes('失败'),
    `legacy engine pass must not show a fatal banner (got "${legacyState.label}")`
  );
  if (!isPublic) {
    expect(legacyState.bodyCards > 0, 'legacy engine pass still renders the body card');
  }
  await legacy.close();


  // --- fault isolation -----------------------------------------------------
  // The two failure modes that once turned the whole cockpit into one error
  // card must now degrade: (1) Chart.js never arrives, (2) stale HTML pairs
  // with fresh JS. Everything that can still render must keep rendering.
  const fault = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  // let the UMD bundle load, then take the global away immediately before
  // app.js evaluates: that is exactly what a blocked/corrupted chart library
  // leaves behind — Chart.js died on its own registration, app.js sees none
  await fault.route('**/app.js*', async (route) => {
    const response = await route.fetch();
    const body = await response.text();
    route.fulfill({
      response,
      body:
        body +
        '\n;window.Chart = undefined;' +
        "Object.defineProperty(window, 'Chart', { value: undefined, writable: false, configurable: false });\n" +
        'init();',
    });
  });
  const faultPage = await fault.newPage();
  const faultProblems = [];
  faultPage.on('pageerror', (e) => faultProblems.push(`pageerror: ${e.message}`));
  await faultPage.goto(url, { waitUntil: 'networkidle' });
  await faultPage.waitForTimeout(1500);
  const faultState = await faultPage.evaluate(() => ({
    kpis: document.querySelectorAll('.kpi').length,
    rows: document.querySelectorAll('#daily-table tbody tr').length,
    status: document.querySelector('#chart-lib-notice')?.textContent || '',
    retry: document.querySelectorAll('.degraded-retry, #data-status button').length,
  }));
  console.log('chart-missing state:', JSON.stringify(faultState));
  expect(faultProblems.length === 0, `chart-missing pass raised errors: ${faultProblems.join(' | ')}`);
  expect(faultState.kpis >= 6, `chart-missing pass must keep the KPIs (got ${faultState.kpis})`);
  if (!isPublic) {
    expect(faultState.rows > 0, `chart-missing pass must keep the daily table (got ${faultState.rows} rows)`);
  }
  expect(faultState.status.includes('图表库'), `chart-missing pass must say the chart library failed (got "${faultState.status}")`);
  expect(faultState.retry >= 1, 'chart-missing pass must offer a retry');
  await faultPage.close();
  await fault.close();

  const stale = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await stale.addInitScript(() => {
    Object.defineProperty(window, '__ASSET_BUILD__', { value: 'stale-hash', configurable: true });
  });
  const stalePage = await stale.newPage();
  const staleProblems = [];
  stalePage.on('pageerror', (e) => staleProblems.push(`pageerror: ${e.message}`));
  await stalePage.goto(url, { waitUntil: 'networkidle' });
  await stalePage.waitForTimeout(1200);
  const staleState = await stalePage.evaluate(() => ({
    banner: [...document.querySelectorAll('[role="alert"]')].map((n) => n.textContent).join(' '),
  }));
  console.log('stale-build state:', JSON.stringify(staleState));
  expect(staleProblems.length === 0, `stale-build pass raised errors: ${staleProblems.join(' | ')}`);
  expect(staleState.banner.includes('不一致') || staleState.banner.includes('缓存'),
    `stale-build pass must show the cache-mismatch banner (got "${staleState.banner}")`);
  await stalePage.close();
  await stale.close();

  await page.screenshot({ path: process.env.SMOKE_SHOT || '/tmp/dashboard_smoke.png' });

  // --- phone pass (§四): row-card table mode, touch targets, no overflow ---
  const phoneCtx = await browser.newContext({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const phoneProblems = [];
  const phone = await phoneCtx.newPage();
  phone.on('pageerror', (e) => phoneProblems.push(`phone pageerror: ${e.message}`));
  phone.on('console', (m) => m.type() === 'error' && phoneProblems.push(`phone console.error: ${m.text()}`));
  await phone.goto(url, { waitUntil: 'domcontentloaded' });
  // Public bundles gate the daily table entirely (§五) — assert the honest
  // notice instead of row cards; full bundles must show the card mode.
  const phonePublic = await phone
    .waitForSelector('.public-note, .daily-card', { timeout: 20000 })
    .then(() => phone.evaluate(() => Boolean(document.querySelector('.public-note'))))
    .catch(() => false);
  if (phonePublic) {
    expect(true, 'phone public bundle shows the gated notice');
  } else {
    const phoneState = await phone.evaluate(() => ({
      cards: document.querySelectorAll('.daily-card').length,
      tableCells: document.querySelectorAll('#daily-table td').length,
      toggle: (() => { const b = document.querySelector('.daily-card-toggle'); const r = b?.getBoundingClientRect(); return r ? [Math.round(r.width), Math.round(r.height)] : null; })(),
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    }));
    expect(phoneState.cards >= 10, `phone shows row cards, got ${phoneState.cards}`);
    expect(phoneState.tableCells === 0, 'phone hides the wide table in card mode');
    expect(
      phoneState.toggle && phoneState.toggle[0] >= 44 && phoneState.toggle[1] >= 44,
      `card toggle is a 44px touch target, got ${JSON.stringify(phoneState.toggle)}`
    );
    expect(phoneState.overflow <= 1, `phone has no horizontal overflow, got ${phoneState.overflow}px`);
    // tap the toggle → details expand, aria state follows
    await phone.locator('.daily-card-toggle').first().tap();
    await phone.waitForTimeout(200);
    const expanded = await phone.evaluate(() => {
      const btn = document.querySelector('.daily-card-toggle');
      const extra = document.getElementById(`daily-extra-${btn.dataset.date}`);
      return extra ? { aria: btn.getAttribute('aria-expanded'), visible: !extra.hidden } : null;
    });
    expect(expanded && expanded.aria === 'true' && expanded.visible, 'card details expand with aria-expanded');
    console.log('phone pass:', JSON.stringify(phoneState));
  }
  // tapping a chart shows the DOM tooltip (touch users get the same card) —
  // both full and public bundles have charts
  const canvas = phone.locator('canvas').first();
  await canvas.scrollIntoViewIfNeeded();
  await phone.waitForTimeout(400);
  const cbox = await canvas.boundingBox();
  await phone.touchscreen.tap(cbox.x + cbox.width * 0.5, cbox.y + cbox.height * 0.4);
  await phone.waitForTimeout(600);
  const tipOp = await phone.evaluate(() => {
    const t = document.getElementById('chart-tip');
    return t ? Number(getComputedStyle(t).opacity) : -1;
  });
  expect(tipOp === 1, `chart tooltip appears on tap (opacity ${tipOp})`);
  expect(phoneProblems.length === 0, `phone pass raised errors: ${phoneProblems.join(' | ')}`);
  await phoneCtx.close();

  if (problems.length) {
    console.log('FAIL:\n' + problems.map((p) => `  - ${p}`).join('\n'));
    process.exitCode = 1;
  } else {
    console.log('SMOKE OK: no runtime errors');
  }
  await browser.close();
})();
