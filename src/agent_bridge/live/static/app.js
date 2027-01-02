'use strict';
// Chỉ đọc. Mọi dữ liệu vào trang bằng textContent (hàm el), không bao giờ thành mã đánh dấu.

const T = {
  vi: {
    needsYou: 'Cần bạn', runs: 'Lượt chạy', workspace: 'Workspace', state: 'Trạng thái', search: 'Tìm',
    showArchived: 'Gồm cả mục đã lưu trữ', more: 'Xem thêm', all: 'Tất cả', back: 'Quay lại danh sách',
    steps: 'Các bước', events: 'Diễn biến', older: 'Xem cũ hơn', pick: 'Chọn một lượt chạy để xem các bước và diễn biến.',
    none: 'Không có lượt chạy nào khớp bộ lọc.', noEvents: 'Chưa có sự kiện nào.', noSteps: 'Chưa bước nào bắt đầu.',
    failed_load: 'Không đọc được dữ liệu. Đang thử lại.', archived: 'Đã lưu trữ', queuePos: 'Hàng đợi số {n}',
    clipped: 'Trang chỉ giữ {n} sự kiện mới nhất của run; phần cũ hơn đã cắt khỏi đây.',
    olderJson: 'Mở các sự kiện cũ hơn (JSON)', olderJsonNext: 'Muốn lùi tiếp, đặt before= bằng run_seq nhỏ nhất trong kết quả.',
    readOnly: 'Trang này chỉ đọc. Trả lời hay duyệt qua Agent Bridge.', count: '{n} lượt chạy', started: 'Bắt đầu',
    finished: 'Kết thúc', submitted: 'Gửi', updated: 'Cập nhật',
    conn: { connecting: 'Đang kết nối', live: 'Đang nhận trực tiếp', reconnecting: 'Mất kết nối, đang nối lại',
            stale: 'Im lặng quá lâu, đang nối lại', offline: 'Không kết nối được' },
    sourceQuiet: 'nguồn im lặng từ {t}', asOf: 'dữ liệu lúc {t}',
    resync: { epoch: 'Sổ sự kiện đã được tạo mới. Đã tải lại toàn bộ.', expired: 'Bỏ lỡ quá nhiều sự kiện. Đã tải lại; một phần lịch sử không còn.',
              ahead: 'Con trỏ mới hơn sổ sự kiện. Đã tải lại toàn bộ.', invalid: 'Con trỏ không hợp lệ. Đã tải lại toàn bộ.',
              gap: 'Phát hiện thiếu sự kiện trong luồng. Đã tải lại toàn bộ.' },
    states: { queued: 'Đang chờ', pending: 'Chưa chạy', running: 'Đang chạy', completed: 'Xong', failed: 'Lỗi',
              cancelled: 'Đã huỷ', skipped: 'Bỏ qua', completed_unvalidated: 'Xong, chưa kiểm', unknown: 'Không rõ' },
    roles: { executor: 'Người làm', reviewer: 'Người soát', advisor: 'Cố vấn', checker: 'Lệnh kiểm', unknown: 'Không rõ vai' },
    outcomes: { approved: 'Đã duyệt', needs_input: 'Dừng để hỏi', policy_conflict: 'Vướng quy tắc', max_rounds: 'Hết số vòng',
                step_timeout: 'Bước quá hạn', no_verdict: 'Không có phán quyết', check_failed: 'Lệnh kiểm hỏng',
                unverified: 'Chưa xác minh', stalled: 'Bị kẹt', head_moved: 'HEAD đã đổi', advice_parked: 'Chờ tư vấn' },
    needs: { question: 'Câu hỏi', approval: 'Chờ duyệt', policy_conflict: 'Vướng quy tắc', not_closed: 'Run chưa được đóng', cleared: 'Đã gỡ' },
    kinds: { all: 'Tất cả', message: 'Lời nhắn', tool: 'Công cụ', progress: 'Tiến độ', result: 'Kết quả', status: 'Trạng thái và lỗi' },
    ev: { run: 'Lượt chạy', step: 'Bước', attempt: 'lần {n}', tool: 'Công cụ', begin: 'bắt đầu', done: 'xong', fail: 'lỗi',
          check: 'Lệnh kiểm: mã thoát {n}', verdict: 'Phán quyết', outcome: 'Kết cục', error: 'Lỗi' },
  },
  en: {
    needsYou: 'Needs you', runs: 'Runs', workspace: 'Workspace', state: 'State', search: 'Search',
    showArchived: 'Include archived', more: 'Show more', all: 'All', back: 'Back to the list',
    steps: 'Steps', events: 'Activity', older: 'Show older', pick: 'Pick a run to see its steps and activity.',
    none: 'No runs match these filters.', noEvents: 'No events yet.', noSteps: 'No step has started.',
    failed_load: 'Could not read the data. Retrying.', archived: 'Archived', queuePos: 'Queue position {n}',
    clipped: 'This page keeps only the newest {n} events of the run; older ones are cut off here.',
    olderJson: 'Open older events (JSON)', olderJsonNext: 'To go further back, set before= to the smallest run_seq in the result.',
    readOnly: 'This page is read only. Answer or approve through Agent Bridge.', count: '{n} runs', started: 'Started',
    finished: 'Finished', submitted: 'Submitted', updated: 'Updated',
    conn: { connecting: 'Connecting', live: 'Receiving live', reconnecting: 'Disconnected, reconnecting',
            stale: 'Quiet for too long, reconnecting', offline: 'Cannot connect' },
    sourceQuiet: 'source quiet since {t}', asOf: 'data as of {t}',
    resync: { epoch: 'The event log was recreated. Everything was reloaded.', expired: 'Too many events were missed. Reloaded; part of the history is gone.',
              ahead: 'The cursor was ahead of the log. Everything was reloaded.', invalid: 'The cursor was not valid. Everything was reloaded.',
              gap: 'Some events were missing from the stream. Everything was reloaded.' },
    states: { queued: 'Queued', pending: 'Not started', running: 'Running', completed: 'Finished', failed: 'Failed',
              cancelled: 'Cancelled', skipped: 'Skipped', completed_unvalidated: 'Finished, unvalidated', unknown: 'Unknown' },
    roles: { executor: 'Executor', reviewer: 'Reviewer', advisor: 'Advisor', checker: 'Check', unknown: 'Unknown role' },
    outcomes: { approved: 'Approved', needs_input: 'Stopped to ask', policy_conflict: 'Policy conflict', max_rounds: 'Out of rounds',
                step_timeout: 'Step timed out', no_verdict: 'No verdict', check_failed: 'Check failed',
                unverified: 'Unverified', stalled: 'Stalled', head_moved: 'HEAD moved', advice_parked: 'Waiting for advice' },
    needs: { question: 'Question', approval: 'Waiting for approval', policy_conflict: 'Policy conflict', not_closed: 'Run not closed', cleared: 'Cleared' },
    kinds: { all: 'All', message: 'Messages', tool: 'Tools', progress: 'Progress', result: 'Results', status: 'Status and errors' },
    ev: { run: 'Run', step: 'Step', attempt: 'attempt {n}', tool: 'Tool', begin: 'started', done: 'done', fail: 'failed',
          check: 'Check command: exit {n}', verdict: 'Verdict', outcome: 'Outcome', error: 'Error' },
  },
};

const PAGE = 50, MAX_ROWS = 300, SOURCE_QUIET_MS = 60000;
const S = { snap: null, selected: '', run: null, events: new Map(), older: false, filter: 'all', limit: PAGE, view: 0,
            es: null, cursor: '', heard: 0, beat: 5, conn: 'connecting', observed: '', notice: '', fresh: new Set() };
let lang = localStorage.getItem('lang');
if (!Object.hasOwn(T, lang)) lang = navigator.language.startsWith('en') ? 'en' : 'vi';

const $ = (id) => document.getElementById(id);
const t = (key, n) => String(T[lang][key]).replace('{n}', n).replace('{t}', n);
const word = (group, key) => T[lang][group][key] || key;

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'onclick') node.addEventListener('click', v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function when(iso) {
  const d = new Date(iso);
  const today = d.toDateString() === new Date().toDateString();
  return new Intl.DateTimeFormat(lang, { hour: '2-digit', minute: '2-digit', second: '2-digit',
    ...(today ? {} : { day: '2-digit', month: '2-digit' }) }).format(d);
}
const stamp = (iso) => el('time', { datetime: iso }, when(iso));
const status = (state) => el('span', { class: 'status', 'data-s': state }, word('states', state));

async function get(path) {
  const r = await fetch(path, { headers: { Accept: 'application/json' }, cache: 'no-store' });
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

// ---------------------------------------------------------------- tải và nối

let loads = 0;
async function load() {
  const mine = ++loads;
  const q = new URLSearchParams({ limit: S.limit, workspace: $('f-workspace').value, state: $('f-state').value,
    q: $('f-q').value, archived: $('f-archived').checked ? 'all' : 'no' });
  const snap = await get('/api/v1/snapshot?' + q);
  if (mine !== loads) return;                   // đã có yêu cầu mới hơn (đang gõ bộ lọc)
  S.snap = snap; S.beat = snap.heartbeat; S.observed = snap.observed_at;
  if (!S.cursor) S.cursor = snap.cursor;
  renderList(); renderConn();
}

// Chỉ đọc lịch sử khi đã có con trỏ: sự kiện tới con trỏ chắc chắn nằm trong lịch sử, sau con trỏ thì luồng phát.
// `view` đổi mỗi lần dòng thời gian bị xoá (đổi run, tải lại): câu trả lời hỏi trước đó thì bỏ.
let runAsked = 0, runShown = 0;                    // cùng một view: câu hỏi trước về sau thì không đè câu đã hiện
async function loadRun() {
  const id = S.selected, view = S.view;
  if (!id || !S.cursor) return;
  const mine = ++runAsked;
  const base = '/api/v1/runs/' + encodeURIComponent(id);
  let run, page;
  try {
    [run, page] = await Promise.all([get(base), get(base + '/events?limit=' + PAGE)]);
  } catch (e) {
    if (e.message !== '404') throw e;             // liên kết cũ: bỏ chọn, đừng thử lại mãi
    if (view === S.view && mine > runShown) location.hash = '';
    return;
  }
  if (view !== S.view || mine < runShown) return;
  runShown = mine;
  if (!S.run) S.older = page.older;
  S.run = run;
  keep(page.events);
  renderDetail();
}

async function start() {
  try {
    do await load(); while (!S.cursor);          // bị một lần tải theo bộ lọc vượt mặt thì chưa có con trỏ
    await loadRun();
    if (S.notice === t('failed_load')) { S.notice = ''; renderNotice(); }
    connect();
  } catch (e) {
    setConn('offline'); S.notice = t('failed_load'); renderNotice();
    setTimeout(start, 3000);
  }
}

function connect() {
  if (S.es) return;
  S.heard = Date.now();
  const es = S.es = new EventSource('/api/v1/stream?cursor=' + encodeURIComponent(S.cursor));
  es.addEventListener('heartbeat', (m) => { alive(); S.observed = JSON.parse(m.data).observed_at; renderConn(); });
  es.addEventListener('bridge', receive);
  es.addEventListener('resync', (m) => resync(JSON.parse(m.data).reason));
  es.onerror = () => {
    if (es.readyState !== EventSource.CLOSED) return setConn('reconnecting');
    es.close(); S.es = null; setConn('offline');
    setTimeout(connect, 3000);
  };
}

function alive() { S.heard = Date.now(); if (S.conn !== 'live') setConn('live'); }

// Luồng gửi mọi sự kiện với seq liền nhau: cũ hơn là lặp, nhảy cóc là mất.
function receive(m) {
  alive();
  const seq = Number(m.lastEventId.split('.')[1]), have = Number(S.cursor.split('.')[1]);
  if (seq <= have) return;
  if (seq !== have + 1) return resync('gap');
  S.cursor = m.lastEventId;
  onEvent(JSON.parse(m.data));
}

function resync(reason) {
  if (S.es) S.es.close();
  S.es = null; S.cursor = ''; S.view++; S.events.clear(); S.run = null;
  S.notice = word('resync', reason); renderNotice();
  const shown = S.notice;
  setTimeout(() => { if (S.notice === shown) { S.notice = ''; renderNotice(); } }, 15000);
  start();
}

let pending = 0;
function refreshSoon() {
  clearTimeout(pending);
  pending = setTimeout(() => Promise.all([load(), loadRun()]).catch(() => { pending = setTimeout(refreshSoon, 3000); }), 300);
}

// Trần dòng thời gian: bỏ sự kiện CŨ NHẤT theo seq, không theo thứ tự nạp ("Xem cũ hơn" nạp cũ sau mới), nên phần còn
// giữ luôn là đoạn mới nhất liền nhau.
function keep(events) {
  for (const e of events) S.events.set(e.id, e);
  const extra = S.events.size - MAX_ROWS;
  if (extra <= 0) return;
  for (const e of [...S.events.values()].sort((a, b) => a.seq - b.seq).slice(0, extra)) S.events.delete(e.id);
  S.older = true;
}
const oldest = () => Math.min(...[...S.events.values()].map((e) => e.run_seq));

function onEvent(e) {
  if (e.run_id === S.selected && !S.events.has(e.id)) {
    S.fresh.add(e.id); keep([e]);
    renderEvents();
  }
  if (e.type === 'status' || e.type === 'result' || e.type === 'needs_you') refreshSoon();
}

// ---------------------------------------------------------------- vẽ

function setConn(state) { S.conn = state; renderConn(); }

function renderConn() {
  let text = word('conn', S.conn);
  if (S.observed) {
    const quiet = Date.now() - new Date(S.observed) > SOURCE_QUIET_MS;
    text += ', ' + t(quiet ? 'sourceQuiet' : 'asOf', when(S.observed));
  }
  if ($('conn').textContent !== text) $('conn').textContent = text;
  $('conn').dataset.state = S.conn;
  if (S.snap) { $('mode').textContent = S.snap.mode.toUpperCase(); }
}

function renderNotice() { $('notice').hidden = !S.notice; $('notice').textContent = S.notice; }

function fillSelect(select, values, label) {
  const keep = select.value;
  select.replaceChildren(el('option', { value: '' }, t('all')), ...values.map((v) => el('option', { value: v }, label(v))));
  select.value = keep;
}

function renderList() {
  const snap = S.snap;
  if (!snap) return;
  fillSelect($('f-workspace'), snap.workspaces.map((w) => w.id), (id) => {
    const w = snap.workspaces.find((x) => x.id === id);
    return w.needs_you || w.running ? `${id} (${w.needs_you + w.running})` : id;
  });
  fillSelect($('f-state'), ['queued', 'running', 'completed', 'failed', 'cancelled', 'unknown'], (s) => word('states', s));
  $('needs').hidden = !snap.needs_you.length;
  $('needs-list').replaceChildren(...snap.needs_you.map((n) => el('li', {}, el('button', { type: 'button', onclick: () => select(n.run_id) },
    el('strong', {}, `${word('needs', n.reason)}: ${n.title || n.run_id}`), el('span', {}, n.text || '')))));
  $('count').textContent = t('count', snap.total);
  $('more').hidden = snap.total <= snap.runs.length;
  const focused = document.activeElement && document.activeElement.dataset.run;
  $('runs').replaceChildren(...(snap.runs.length ? snap.runs.map((r) => el('li', {}, el('button',
    { type: 'button', 'data-run': r.run_id, 'aria-current': r.run_id === S.selected ? 'true' : false, onclick: () => select(r.run_id) },
    el('span', { class: 'title' }, r.title || r.run_id),
    el('span', { class: 'meta' }, status(r.state), el('span', {}, r.workspace),
      r.queue_position !== undefined && el('span', {}, t('queuePos', r.queue_position)),
      r.needs_you && el('span', {}, word('needs', r.needs_you.reason)),
      r.archived && el('span', {}, t('archived')),
      r.updated_at && stamp(r.updated_at))))) : [el('li', { class: 'empty' }, t('none'))]));
  if (focused) { const again = $('runs').querySelector(`[data-run="${CSS.escape(focused)}"]`); if (again) again.focus(); }
}

function stepCard(s) {
  return el('li', { 'data-s': s.state }, el('h3', {}, s.id), status(s.state),
    el('span', {}, word('roles', s.role)),
    el('span', { class: 'meta' }, [s.model, s.effort].filter(Boolean).join(', ')),
    s.verdict && el('span', { class: 'meta' }, s.verdict),
    s.attempt > 1 && el('span', { class: 'meta' }, word('ev', 'attempt').replace('{n}', s.attempt)));
}

function renderDetail() {
  const r = S.run, box = $('detail');
  document.body.dataset.view = S.selected ? 'detail' : 'list';
  if (!r) { box.replaceChildren(el('p', { class: 'empty' }, t('pick'))); return; }
  const times = [['submitted', r.submitted_at], ['started', r.started_at], ['finished', r.finished_at]]
    .filter(([, v]) => v).map(([k, v]) => el('span', {}, t(k) + ' ', stamp(v)));
  box.replaceChildren(
    el('button', { id: 'back', type: 'button', onclick: () => select('') }, t('back')),
    el('div', {}, el('h2', {}, r.title || r.run_id),
      el('p', { class: 'meta' }, status(r.state), r.outcome && el('span', {}, word('outcomes', r.outcome)), el('span', {}, r.workspace),
        r.archived && el('span', {}, t('archived'))),
      el('p', { class: 'meta' }, ...times), el('p', { class: 'id muted' }, r.run_id)),
    r.needs_you ? el('div', { class: 'ask' }, el('h3', {}, `${t('needsYou')}: ${word('needs', r.needs_you.reason)}`),
      el('p', {}, r.needs_you.text || ''), el('p', {}, t('readOnly'))) : '',
    el('div', {}, el('h3', {}, t('steps')),
      r.steps.length ? el('ol', { class: 'steps' }, ...r.steps.map(stepCard)) : el('p', { class: 'empty' }, t('noSteps'))),
    el('div', {}, el('h3', {}, t('events')), el('div', { class: 'chips' }, ...Object.keys(T[lang].kinds).map((k) =>
      el('button', { type: 'button', 'aria-pressed': String(S.filter === k), 'data-kind': k, onclick: () => { S.filter = k; renderDetail(); $('detail').querySelector(`[data-kind="${k}"]`).focus(); } },
        word('kinds', k)))),
      el('ol', { class: 'events', id: 'events' }), el('div', { id: 'tail' })));
  renderEvents();
}

function describe(e) {
  const d = e.data, ev = T[lang].ev, where = d.step ? d.step + ': ' : '';
  const line = (text, cls) => el('div', { class: 'what ' + (cls || '') }, text);
  switch (e.type) {
    case 'status': return line(`${d.scope === 'run' ? ev.run : ev.step + ' ' + d.step}: ${word('states', d.state)}`
      + (d.attempt > 1 ? `, ${ev.attempt.replace('{n}', d.attempt)}` : ''));
    case 'progress': return el('div', { class: 'what' }, `${where}${d.label || word('kinds', 'progress')} ${d.done}/${d.total}`,
      el('progress', { max: d.total || 1, value: d.done }));
    case 'message': return line(`${word('roles', d.role)}${d.step ? ' (' + d.step + ')' : ''}: ${d.text}`);
    case 'tool': return line(`${where}${ev.tool} ${d.name}: ${d.phase === 'started' ? ev.begin : d.ok === false ? ev.fail : ev.done}`,
      d.ok === false ? 'bad' : '');
    case 'result':
      if (d.kind === 'check') return line(ev.check.replace('{n}', d.exit_code) + (d.seconds !== undefined ? ` (${Math.round(d.seconds)} s)` : ''),
        d.exit_code ? 'bad' : '');
      if (d.kind === 'verdict') return line(`${where}${ev.verdict}: ${d.verdict || ''}`);
      return line(`${ev.outcome}: ${word('outcomes', d.outcome)}`);
    case 'error': return line(`${where}${ev.error} ${d.code}${d.text ? '. ' + d.text : ''}`, 'bad');
    case 'needs_you': return line(`${t('needsYou')}: ${word('needs', d.reason)}${d.text ? '. ' + d.text : ''}`);
    default: return line(e.type);
  }
}

function renderEvents() {
  const list = $('events');
  if (!list) return;
  const group = (k) => (['status', 'error', 'needs_you'].includes(k) ? 'status' : k);
  const rows = [...S.events.values()].filter((e) => S.filter === 'all' || group(e.type) === S.filter)
    .sort((a, b) => b.seq - a.seq).slice(0, MAX_ROWS);
  list.replaceChildren(...(rows.length ? rows.map((e) => el('li', { class: S.fresh.has(e.id) ? 'new' : false }, stamp(e.ts), describe(e)))
    : [el('li', { class: 'empty' }, t('noEvents'))]));
  S.fresh.clear();
  renderTail();
  requestAnimationFrame(() => requestAnimationFrame(() => list.querySelectorAll('.new').forEach((n) => n.classList.remove('new'))));
}

// Cuối danh sách: còn cũ hơn thì nút nạp thêm; đầy trần thì nói rõ đã cắt và chỉ chỗ đọc phần cũ. Chỉ dựng lại khi đổi
// kiểu, để sự kiện mới không cướp tiêu điểm khỏi nút.
function renderTail() {
  const box = $('tail'), mode = !S.older ? '' : S.events.size < MAX_ROWS ? 'more' : 'clipped';
  if ((box.dataset.mode || '') !== mode) {
    box.dataset.mode = mode;
    box.replaceChildren(...(mode === 'more'
      ? [el('button', { type: 'button', onclick: () => older().catch(refreshSoon) }, t('older'))]
      : mode === 'clipped' ? [el('p', {}, t('clipped', MAX_ROWS)), el('a', { target: '_blank', rel: 'noopener' }, t('olderJson')),
        el('p', {}, t('olderJsonNext'))] : []));
  }
  if (mode === 'clipped') box.querySelector('a').href = `/api/v1/runs/${encodeURIComponent(S.selected)}/events?limit=100&before=${oldest()}`;
}

async function older() {
  const id = S.selected, view = S.view;
  const page = await get(`/api/v1/runs/${encodeURIComponent(id)}/events?limit=${PAGE}&before=${oldest()}`);
  if (view !== S.view) return;
  S.older = page.older;
  keep(page.events);
  renderDetail();
}

function select(id) {
  location.hash = id ? 'run=' + encodeURIComponent(id) : '';
}

function hashRun() {
  try { return decodeURIComponent((location.hash.match(/^#run=(.+)$/) || [])[1] || ''); }
  catch { return ''; }                            // liên kết hỏng (dấu %): coi như chưa chọn gì
}

function route() {
  const id = hashRun(), from = S.selected;
  S.selected = id; S.view++; S.run = null; S.events.clear(); S.older = false;
  renderDetail(); renderList();
  if (!id) { const row = from && $('runs').querySelector(`[data-run="${CSS.escape(from)}"]`); if (row) row.focus(); return; }
  loadRun().then(() => {
    $('detail').focus({ preventScroll: true });       // desktop: giữ đầu trang và "Cần bạn" trên màn hình
    if (matchMedia('(max-width: 50rem)').matches) window.scrollTo(0, 0);
  }).catch(refreshSoon);
}

function relabel() {
  document.documentElement.lang = lang;
  document.querySelectorAll('[data-t]').forEach((n) => { n.textContent = t(n.dataset.t); });
  $('lang').textContent = lang === 'vi' ? 'English' : 'Tiếng Việt';
  $('lang').setAttribute('lang', lang === 'vi' ? 'en' : 'vi');
  renderList(); renderDetail(); renderConn();
}

// ---------------------------------------------------------------- khởi động

$('lang').addEventListener('click', () => { lang = lang === 'vi' ? 'en' : 'vi'; localStorage.setItem('lang', lang); relabel(); });
let typing = 0;
const filtered = () => { S.limit = PAGE; clearTimeout(typing); typing = setTimeout(() => load().catch(refreshSoon), 200); };
for (const id of ['f-workspace', 'f-state', 'f-archived']) $(id).addEventListener('change', filtered);
$('f-q').addEventListener('input', filtered);
$('more').addEventListener('click', () => { S.limit = Math.min(S.limit + PAGE, 100); load().catch(refreshSoon); });
window.addEventListener('hashchange', route);
setInterval(() => {
  if (S.es && Date.now() - S.heard > S.beat * 3000) { S.es.close(); S.es = null; setConn('stale'); connect(); }
  renderConn();
}, 1000);
S.selected = hashRun();
relabel();
start();
