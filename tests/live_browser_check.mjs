// Kiểm giao diện agent_bridge.live bằng Chrome không đầu, chỉ trên loopback, dữ liệu DEMO. Cần node >= 22 và
// google-chrome (hoặc CHROME=...), không cần gói nào.   node tests/live_browser_check.mjs   [AB_SHOTS=thư-mục]
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const REPO = fileURLToPath(new URL('..', import.meta.url));
const S = mkdtempSync(join(tmpdir(), 'ab-live-ui-'));
const SHOTS = process.env.AB_SHOTS || S;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail = '') => { results.push(Boolean(ok)); console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? '  [' + detail + ']' : ''}`); };
const kids = [];
const cleanup = () => { for (const k of kids) k.kill('SIGKILL'); rmSync(S, { recursive: true, force: true, maxRetries: 5 }); };
setTimeout(() => { console.log('FAIL watchdog: 55 s'); cleanup(); process.exit(1); }, 55000).unref();

const ENV = { ...process.env, PYTHONPATH: join(REPO, 'src'), PYTHONDONTWRITEBYTECODE: '1' };
// Server thật có một đường ghi phụ chỉ cho bộ kiểm: mỗi dòng ở stdin thành một lời nhắn giả. Không đi qua HTTP.
const CONTROLLED = `
import sys, threading
from agent_bridge.live import demo, server, store
hub = demo.build(store.Log(sys.argv[1]))
srv = server.make_server(hub, authorize=server.loopback_demo)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print("http://127.0.0.1:%d/" % srv.server_address[1], flush=True)
for line in sys.stdin:
    hub.publish({"run_id": "demo-live-dashboard", "type": "message", "ts": server.now_iso(),
                 "data": {"role": "executor", "text": line.strip()}})
    print("ok", flush=True)
`;
const start = async (args) => {
  const p = spawn('python3', ['-B', ...args], { env: ENV, stdio: ['pipe', 'pipe', 'inherit'] });
  kids.push(p);
  const lines = createInterface({ input: p.stdout })[Symbol.asyncIterator]();
  p.url = (await lines.next()).value.match(/http:\/\/127\.0\.0\.1:\d+\//)[0];
  p.say = async (text) => { p.stdin.write(text + '\n'); await lines.next(); };
  return p;
};
const demoServer = (state, port = '0') => start(['-m', 'agent_bridge.live', '--demo', '--port', port, '--state', join(S, state), '--tick', '1']);
const stop = (p) => new Promise((r) => { p.once('exit', r); p.kill('SIGINT'); });

try {
  let srv = await demoServer('ui-state');
  const URL0 = srv.url, PORT = new URL(URL0).port;
  kids.push(spawn(process.env.CHROME || 'google-chrome', ['--headless=new', '--no-sandbox', '--no-first-run', '--disable-gpu',
    '--hide-scrollbars', '--remote-debugging-port=0', `--user-data-dir=${join(S, 'chrome')}`, '--lang=vi', 'about:blank'], { stdio: 'ignore' }));
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    await sleep(200);
    try {
      const debug = readFileSync(join(S, 'chrome', 'DevToolsActivePort'), 'utf8').split('\n')[0];
      target = (await (await fetch(`http://127.0.0.1:${debug}/json/list`)).json()).find((t) => t.type === 'page');
    } catch {}
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r, { once: true }));
  let id = 0; const waiting = new Map(); const problems = []; const paused = [];
  ws.addEventListener('message', (m) => {
    const d = JSON.parse(m.data);
    if (d.id) { waiting.get(d.id)?.(d); waiting.delete(d.id); return; }
    if (d.method === 'Fetch.requestPaused') paused.push(d.params);
    if (d.method === 'Runtime.exceptionThrown') problems.push(d.params.exceptionDetails.text + ' ' + (d.params.exceptionDetails.exception?.description || ''));
    if (d.method === 'Log.entryAdded' && d.params.entry.level === 'error') problems.push(d.params.entry.text);
  });
  const cdp = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  const js = async (expression) => (await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
  const size = (width, height, mobile = false) => cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
  const shot = async (name) => { const r = await cdp('Page.captureScreenshot', { format: 'png' }); writeFileSync(join(SHOTS, `${name}.png`), Buffer.from(r.result.data, 'base64')); };
  const until = async (expression, ms = 8000) => { const end = Date.now() + ms; while (Date.now() < end) { if (await js(expression)) return true; await sleep(100); } return false; };
  await cdp('Page.enable'); await cdp('Runtime.enable'); await cdp('Log.enable');
  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: "if (location.protocol === 'http:' && !localStorage.getItem('lang')) localStorage.setItem('lang', 'vi')" });

  await size(1280, 900);
  await cdp('Page.navigate', { url: URL0 });
  check('connects live', await until(`document.querySelector('#conn')?.dataset.state === 'live'`));
  check('DEMO badge shown', await js(`document.querySelector('#mode').textContent === 'DEMO' && document.querySelector('#mode').offsetParent !== null`));
  check('needs-you shown', await js(`!document.querySelector('#needs').hidden && document.querySelectorAll('#needs-list li').length === 1`));
  await js(`document.querySelector('[data-run="demo-live-dashboard"]').click()`);
  check('detail with steps', await until(`document.querySelectorAll('.steps li').length === 5`));
  await sleep(300);
  check('header stays on screen after picking a run', await js(`window.scrollY === 0`), await js(`window.scrollY`));
  await until(`document.querySelectorAll('#events li time').length > 5`);
  const before = await js(`document.querySelectorAll('#events li time').length`);
  check('events append live', await until(`document.querySelectorAll('#events li time').length >= ${before + 2}`), `from ${before}`);
  await shot('desktop-vi');
  await js(`document.querySelector('[data-kind="tool"]').click()`);
  check('tool filter', await js(`[...document.querySelectorAll('#events li .what')].every((n) => n.textContent.includes('Công cụ'))`));
  await js(`document.querySelector('[data-kind="all"]').click(); document.querySelector('#lang').click()`);
  check('English', await js(`document.querySelector('#list-title').textContent === 'Runs' && document.documentElement.lang === 'en'`));
  const pick = (sel, value, ev = 'change') => js(`(() => { const n = document.querySelector('${sel}'); if (n.type === 'checkbox') n.checked = ${value === true}; else n.value = ${JSON.stringify(value)}; n.dispatchEvent(new Event('${ev}')); })()`);
  await pick('#f-state', 'queued');
  check('state filter', await until(`document.querySelectorAll('#runs [data-run]').length === 2`));
  await pick('#f-state', ''); await pick('#f-archived', true);
  check('archived included', await until(`document.querySelectorAll('#runs [data-run]').length === 8`));
  await pick('#f-q', 'DSO', 'input');
  check('search', await until(`document.querySelectorAll('#runs [data-run]').length === 1`));
  await pick('#f-q', '', 'input'); await pick('#f-archived', false);
  await until(`document.querySelectorAll('#runs [data-run]').length === 6`);
  await shot('desktop-en');

  await stop(srv);
  check('shows disconnect', await until(`['reconnecting','offline','stale'].includes(document.querySelector('#conn').dataset.state)`));
  await sleep(500);
  srv = await demoServer('ui-state', PORT);
  check('reconnects after restart', await until(`document.querySelector('#conn').dataset.state === 'live'`, 10000));
  await sleep(2500);
  // Dừng ticker không được: so số dòng trên trang với lịch sử của server tại cùng một thời điểm giữa hai nhịp
  let same = false, seen = '';
  for (let i = 0; i < 20 && !same; i++) {
    seen = await js(`(async () => { const p = await (await fetch('/api/v1/runs/demo-live-dashboard/events?limit=100')).json(); return p.events.length + '/' + document.querySelectorAll('#events li time').length; })()`);
    same = seen.split('/')[0] === seen.split('/')[1]; await sleep(150);
  }
  check('no lost or repeated rows after resume', same, 'server/page ' + seen);

  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
  await sleep(900);
  await shot('desktop-dark');
  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });

  const fake = (offset) => js(`(() => { const [e, n] = S.cursor.split('.'); receive({ lastEventId: e + '.' + (Number(n) + ${offset}), data: JSON.stringify({ id: 'x${offset}', seq: Number(n) + ${offset}, run_id: 'nobody', type: 'message', data: {} }) }); return S.cursor; })()`);
  const held = await js(`S.cursor`);
  check('a repeated event is ignored', (await fake(0)) === held);
  await fake(5);
  check('a hole in the stream forces a reload', await until(`!document.querySelector('#notice').hidden && /missing/.test(document.querySelector('#notice').textContent) && document.querySelector('#conn').dataset.state === 'live'`));
  await cdp('Page.navigate', { url: URL0 + '?g=1#run=does-not-exist' });
  check('a dead run link still loads', await until(`document.querySelector('#conn')?.dataset.state === 'live' && location.hash === ''`, 6000));
  await cdp('Page.navigate', { url: URL0 + '?g=2#run=demo-live-dashboard' });
  await until(`document.querySelectorAll('.steps li').length === 5`);

  await stop(srv); srv = await demoServer('ui-state2', PORT);
  check('recreated log is announced', await until(`!document.querySelector('#notice').hidden && /recreated/.test(document.querySelector('#notice').textContent)`, 12000));

  await js(`document.querySelector('#lang').click(); location.hash = ''`);
  await size(390, 844, true);
  await cdp('Page.navigate', { url: URL0 + '?m=1' });
  await until(`document.querySelectorAll('#runs [data-run]').length > 0`);
  check('mobile list only', await js(`getComputedStyle(document.querySelector('#detail')).display === 'none'`));
  check('mobile no sideways scroll (list)', await js(`document.documentElement.scrollWidth <= 390`), await js(`document.documentElement.scrollWidth`));
  await shot('mobile-list');
  await js(`document.querySelector('[data-run="demo-live-dashboard"]').click()`);
  check('mobile detail', await until(`document.querySelectorAll('.steps li').length === 5 && getComputedStyle(document.querySelector('#list')).display === 'none'`));
  check('mobile no sideways scroll (detail)', await js(`document.documentElement.scrollWidth <= 390`), await js(`document.documentElement.scrollWidth`));
  check('touch targets >= 44px', await js(`[...document.querySelectorAll('button')].filter((b) => b.offsetParent).every((b) => b.getBoundingClientRect().height >= 44)`));
  await shot('mobile-detail');
  await js(`document.querySelector('#back').click()`);
  check('back to list', await until(`getComputedStyle(document.querySelector('#list')).display !== 'none'`));

  // ---- Thứ tự trả lời bị ép bằng cách giữ request ở Chrome, sự kiện chen vào đúng kẽ. Không trông vào may rủi.
  await stop(srv); await size(1280, 900);
  const ctl = await start(['-c', CONTROLLED, join(S, 'race.jsonl')]);
  const SNAP = /\/api\/v1\/snapshot/, HIST = /\/events\?/;
  const take = async (re, ms = 3000) => {
    const end = Date.now() + ms;
    for (;;) {
      const i = paused.findIndex((p) => re.test(p.request.url));
      if (i >= 0) return paused.splice(i, 1)[0];
      if (Date.now() > end) return null;
      await sleep(20);
    }
  };
  const go = (p, extra = {}) => cdp(p.responseStatusCode ? 'Fetch.continueResponse' : 'Fetch.continueRequest', { requestId: p.requestId, ...extra });
  const answered = async (p, re) => { await go(p, { interceptResponse: true }); return take(re); };   // server đã đọc xong
  const hold = () => cdp('Fetch.enable', { patterns: [{ urlPattern: '*/api/v1/snapshot*' }, { urlPattern: '*/api/v1/runs/*/events*' }] });
  const release = async () => { for (let p; (p = await take(/./, 400));) await go(p); await cdp('Fetch.disable'); };
  const LIVE = `document.querySelector('#conn')?.dataset.state === 'live'`;
  const rowsWith = (text) => js(`[...document.querySelectorAll('#events li .what')].filter((n) => n.textContent.includes('${text}')).length`);
  // số thứ tự trong run của những gì trang đang giữ: phải liền nhau và tới đúng sự kiện mới nhất của server
  const timeline = () => js(`(async () => { const p = await (await fetch('/api/v1/runs/demo-live-dashboard/events?limit=1')).json();
    const have = [...S.events.values()].map((e) => e.run_seq).sort((a, b) => a - b);
    const holes = have.filter((v, i) => i && v !== have[i - 1] + 1).length;
    return { ok: holes === 0 && have.at(-1) === p.events[0].run_seq, text: 'rows ' + have.length + ', holes ' + holes + ', page/server ' + have.at(-1) + '/' + p.events[0].run_seq }; })()`);
  const once = async (name, text) => {
    await until(LIVE); await sleep(400);
    const n = await rowsWith(text), t = await timeline();
    check(name, n === 1 && t.ok, `shown ${n}x, ${t.text}`);
  };
  // lịch sử được đọc TRƯỚC sự kiện, snapshot được đọc SAU: chỉ xảy ra khi trang hỏi cả hai cùng lúc
  const historyBeforeEvent = async (trigger, text) => {
    await hold(); await trigger();
    const snap = await take(SNAP);
    const early = await take(HIST, 500);
    const early2 = early && await answered(early, HIST);
    await ctl.say(text);
    await go(snap);
    if (early2) await go(early2);
    await release();
  };
  const deepLink = (q) => () => cdp('Page.navigate', { url: ctl.url + `?${q}#run=demo-live-dashboard` });

  await historyBeforeEvent(deepLink('r=1'), 'race-deeplink');
  await once('deep link: an event between history and snapshot is not lost', 'race-deeplink');

  await historyBeforeEvent(() => fake(5), 'race-resync');
  await once('resync: an event between history and snapshot is not lost', 'race-resync');

  await hold(); await deepLink('r=2')();
  const snap2 = await answered(await take(SNAP), SNAP);
  await ctl.say('race-after-snapshot');
  await go(snap2);
  await release();
  await once('an event after the snapshot but before history shows once', 'race-after-snapshot');

  await hold(); await deepLink('r=3')();
  const first = await take(SNAP);
  await js(`document.querySelector('#f-state').dispatchEvent(new Event('change'))`);
  const second = await take(SNAP);
  await go(first);
  const tooSoon = await take(HIST, 500);
  if (tooSoon) await go(tooSoon);
  await sleep(300); await ctl.say('race-filter'); await sleep(300);
  await go(second);
  await release();
  await once('a filter change during startup loses nothing', 'race-filter');
  check('a filter change during startup raises no false reload', await js(`document.querySelector('#notice').hidden`), await js(`document.querySelector('#notice').textContent`));

  await hold(); await js(`void loadRun()`);
  const stale = await answered(await take(HIST), HIST);               // trang cũ: đã đọc, chưa trả
  for (let i = 0; i < 60; i++) await ctl.say('burst-' + i);          // nhiều hơn một trang lịch sử
  await sleep(300); await fake(5);
  await go(await take(SNAP)); await go(await take(HIST));
  await until(`S.events.size === 50`);
  await go(stale); await sleep(400); await release();
  const t5 = await timeline();
  check('a history answer from before a resync is dropped', t5.ok, t5.text);

  await cdp('Page.navigate', { url: ctl.url + '?b=1#run=%' });
  check('a broken percent link still loads', await until(`${LIVE} && document.querySelectorAll('#runs [data-run]').length > 0`, 4000));
  await js(`localStorage.setItem('lang', 'fr')`);
  await cdp('Page.navigate', { url: ctl.url + '?b=2' });
  check('an unknown saved language still loads', await until(`${LIVE} && document.querySelectorAll('#runs [data-run]').length > 0`, 4000));

  const expected = problems.filter((p) => /ERR_CONNECTION_REFUSED|ERR_INCOMPLETE_CHUNKED|ERR_EMPTY_RESPONSE|Failed to load resource/.test(p));
  check('no script or CSP errors', problems.length === expected.length, problems.filter((p) => !expected.includes(p)).join(' | ').slice(0, 300));
} catch (e) { check('harness', false, e.stack); }
finally { cleanup(); }
console.log(`${results.filter(Boolean).length}/${results.length} passed`);
process.exit(results.every(Boolean) ? 0 : 1);
