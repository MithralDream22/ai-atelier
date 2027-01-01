'use strict';
/* AI Atelier — front end. No build step, no dependencies. */

// ------------------------------------------------------------------ utils
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = n => Number(n || 0).toLocaleString();
const sleep = ms => new Promise(r => setTimeout(r, ms));
// Inside the Android app the page runs in a WebView that offers a small native bridge
const ANDROID = !!window.AndroidAtelier;
if (ANDROID) {
  document.documentElement.classList.add('android');
  // no browser tabs in the app: full-size images open in another app, web links in the browser
  window.open = u => {
    const m = /^\/file\/(\d+)/.exec(u || '');
    if (m) androidFile(+m[1], 'openWith');
    else if (/^https?:/i.test(u || '')) window.AndroidAtelier.openUrl(u);
    return null;
  };
}
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

const api = {
  async get(url) {
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) throw Object.assign(new Error(d.error || r.statusText), { status: r.status, data: d });
    return d;
  },
  async post(url, body) {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(d.error || r.statusText), { status: r.status, data: d });
    return d;
  },
};

function toast(msg, err = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (err ? ' err' : '');
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), err ? 5000 : 2200);
}

async function copyText(text, label = 'Copied') {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta);
    ta.select(); document.execCommand('copy'); ta.remove();
  }
  toast(label);
}

// ------------------------------------------------------------------ prefs
const DEFAULT_PREFS = {
  tile: 190, sort: 'new', recursive: true, hideRejected: false, panel: true, auto: false,
  expanded: {}, lastPath: '', showArchived: false, noteMode: 'live', filter: { q: '', status: '', project: '', dir: '', fav: false, model: '' }, folded: {},
};
let prefs;
try { prefs = Object.assign({}, DEFAULT_PREFS, JSON.parse(localStorage.getItem('atelier.prefs') || '{}')); }
catch { prefs = { ...DEFAULT_PREFS }; }
prefs.filter = Object.assign({}, DEFAULT_PREFS.filter, prefs.filter || {});
prefs.filter.project = '';            // always start with no project selected
if (prefs.noteModeV !== 2) { prefs.noteMode = 'live'; prefs.noteModeV = 2; }
const savePrefs = debounce(() => { try { localStorage.setItem('atelier.prefs', JSON.stringify(prefs)); } catch { } }, 200);

// ------------------------------------------------------------------ state
const S = {
  ids: [], v: [], s: [], projects: new Map(), index: new Map(),
  selected: new Set(), focus: -1, anchor: -1,
  lib: { folders: [], projects: [], counts: { total: 0, fav: 0, status: {} }, dirs: [] },
  state: null, statuses: [], statusBy: {}, gen: -1, lastReload: 0,
  viewer: false, details: new Map(), stale: false, mainProject: null, view: 'images', autoSeq: undefined, projStats: null, seed: Math.floor(Math.random() * 1e9), loadedOnce: false,
};
const PROJECT_BY_ID = () => new Map(S.lib.projects.map(p => [p.id, p]));
const CHAR_COLORS = ['#f472b6', '#60a5fa', '#34d399', '#fbbf24', '#a78bfa', '#fb923c'];
const SHORT = { 1: 'Candidate', 2: 'Pre-upscale', 3: 'Upscaled', 4: 'Rejected' };
const TINY = { 1: 'C', 2: 'P', 3: 'U', 4: 'R' };

const statusOf = id => { const i = S.index.get(id); return i == null ? 0 : S.s[i] >> 1; };
const favOf = id => { const i = S.index.get(id); return i == null ? 0 : S.s[i] & 1; };
const projOf = id => S.projects.get(id) || [];

// ------------------------------------------------------------------ grid
const grid = $('#grid'), inner = $('#gridInner');
const PAD_TOP = 10;
let G = { cols: 1, cw: 100, ch: 130, gap: 8, rowH: 138 };
const tiles = new Map();

function layout() {
  const W = Math.max(50, grid.clientWidth - 24);
  const gap = prefs.tile < 140 ? 5 : 8;
  const cols = Math.max(1, Math.floor((W + gap) / (prefs.tile + gap)));
  const cw = (W - gap * (cols - 1)) / cols;
  const ch = Math.round(cw * 1.3);
  G = { cols, cw, ch, gap, rowH: ch + gap };
  const rows = Math.ceil(S.ids.length / cols);
  inner.style.height = Math.max(0, rows * G.rowH - gap) + 'px';
  for (const [i, el] of tiles) placeTile(el, i);
  render();
}

function placeTile(el, i) {
  const r = Math.floor(i / G.cols), c = i % G.cols;
  el.style.transform = `translate(${c * (G.cw + G.gap)}px,${r * G.rowH}px)`;
  el.style.width = G.cw + 'px';
  el.style.height = G.ch + 'px';
}

function clearTiles() {
  for (const el of tiles.values()) { el.firstChild.removeAttribute('src'); el.remove(); }
  tiles.clear();
}

function render() {
  const top = grid.scrollTop - PAD_TOP, hgt = grid.clientHeight;
  const r0 = Math.max(0, Math.floor(top / G.rowH) - 2);
  const r1 = Math.ceil((top + hgt) / G.rowH) + 2;
  const i0 = r0 * G.cols, i1 = Math.min(S.ids.length, r1 * G.cols);
  for (const [i, el] of tiles) {
    if (i < i0 || i >= i1) { el.firstChild.removeAttribute('src'); el.remove(); tiles.delete(i); }
  }
  const frag = document.createDocumentFragment();
  for (let i = i0; i < i1; i++) {
    if (!tiles.has(i)) { const el = makeTile(i); tiles.set(i, el); frag.appendChild(el); }
  }
  inner.appendChild(frag);
}

function makeTile(i) {
  const el = document.createElement('div');
  el.className = 'tile';
  el.dataset.i = i;
  const img = document.createElement('img');
  img.decoding = 'async';
  img.draggable = true;
  img.alt = '';
  img.onload = () => img.classList.add('ok');
  img.src = `/thumb/${S.ids[i]}?v=${S.v[i]}`;
  el.appendChild(img);
  placeTile(el, i);
  paintTile(el, i);
  return el;
}

function paintTile(el, i) {
  const id = S.ids[i], sv = S.s[i], fav = sv & 1, st = sv >> 1;
  el.classList.toggle('sel', S.selected.has(id));
  el.classList.toggle('focus', i === S.focus && !(S.selected.size === 1 && S.selected.has(id)));
  el.classList.toggle('rej', st === 4);
  while (el.childNodes.length > 1) el.lastChild.remove();
  let html = '';
  if (st) {
    const s = S.statusBy[st];
    html += `<span class="b-status" style="background:${s ? s.color : '#888'}">${prefs.tile < 150 ? TINY[st] : SHORT[st]}</span>`;
  }
  if (fav) html += '<span class="b-fav">♥</span>';
  const pj = S.projects.get(id);
  if (pj && pj.length) {
    const pm = PROJECT_BY_ID();
    html += '<span class="b-proj">' + pj.slice(0, 6).map(p => `<i style="background:${esc(pm.get(p)?.color || '#888')}"></i>`).join('') + '</span>';
  }
  html += '<span class="b-check">✓</span>';
  el.insertAdjacentHTML('beforeend', html);
  const name = S.details.get(id)?.name;
  if (name) el.title = name;
}

function repaint() { for (const [i, el] of tiles) paintTile(el, i); }

function ensureVisible(i) {
  if (i < 0) return;
  const y = PAD_TOP + Math.floor(i / G.cols) * G.rowH;
  if (y < grid.scrollTop + 4) grid.scrollTop = y - 8;
  else if (y + G.ch > grid.scrollTop + grid.clientHeight - 4) grid.scrollTop = y + G.ch - grid.clientHeight + 10;
}

let rafPending = false;
grid.addEventListener('scroll', () => {
  if (rafPending) return;
  rafPending = true;
  requestAnimationFrame(() => { rafPending = false; render(); });
}, { passive: true });
new ResizeObserver(() => {
  const anchor = firstVisibleIndex();
  layout();
  if (anchor >= 0) grid.scrollTop = PAD_TOP + Math.floor(anchor / G.cols) * G.rowH;
}).observe(grid);

function firstVisibleIndex() {
  if (!S.ids.length) return -1;
  return Math.min(S.ids.length - 1, Math.max(0, Math.floor((grid.scrollTop - PAD_TOP) / G.rowH)) * G.cols);
}

// selection / mouse
inner.addEventListener('mousedown', e => {
  const t = e.target.closest('.tile');
  if (t) getDetail(S.ids[+t.dataset.i]).catch(() => { });
});
let touchSelect = false;      // Android: after a long-press, taps add to / remove from the selection
inner.addEventListener('contextmenu', e => {
  if (!ANDROID) return;
  const t = e.target.closest('.tile');
  if (!t) return;
  e.preventDefault();
  const i = +t.dataset.i, id = S.ids[i];
  if (!touchSelect) { S.selected.clear(); touchSelect = true; }
  if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id);
  if (!S.selected.size) touchSelect = false;
  S.focus = i; S.anchor = i;
  selectionChanged();
});
inner.addEventListener('click', e => {
  const t = e.target.closest('.tile');
  if (!t) return;
  const i = +t.dataset.i, id = S.ids[i];
  if (ANDROID && !e.ctrlKey && !e.shiftKey) {
    if (touchSelect) {
      if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id);
      if (!S.selected.size) touchSelect = false;
      S.focus = i; S.anchor = i;
      selectionChanged();
    } else {
      S.selected = new Set([id]); S.focus = i; S.anchor = i;
      selectionChanged(); openViewer(i);
    }
    return;
  }
  if (e.shiftKey && S.anchor >= 0) {
    const [a, b] = S.anchor < i ? [S.anchor, i] : [i, S.anchor];
    if (!(e.ctrlKey || e.metaKey)) S.selected.clear();
    for (let k = a; k <= b; k++) S.selected.add(S.ids[k]);
  } else if (e.ctrlKey || e.metaKey) {
    if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id);
    S.anchor = i;
  } else {
    S.selected = new Set([id]);
    S.anchor = i;
  }
  S.focus = i;
  selectionChanged();
});
inner.addEventListener('dblclick', e => {
  const t = e.target.closest('.tile');
  if (t) openViewer(+t.dataset.i);
});
grid.addEventListener('click', e => {
  if (e.target === grid || e.target === inner) { S.selected.clear(); touchSelect = false; selectionChanged(); }
});
inner.addEventListener('dragstart', e => {
  const t = e.target.closest('.tile');
  if (!t) return;
  const id = S.ids[+t.dataset.i];
  const name = S.details.get(id)?.name || `image_${id}.png`;
  const ext = name.split('.').pop().toLowerCase();
  const mime = { jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp' }[ext] || 'image/png';
  const url = `${location.origin}/file/${id}/${encodeURIComponent(name)}`;
  e.dataTransfer.setData('DownloadURL', `${mime}:${name}:${url}`);
  e.dataTransfer.setData('text/uri-list', url);
});

function selectionChanged() {
  repaint();
  updateStatusbar();
  renderPanel();
  if (S.viewer) renderViewerBar();
}

function moveFocus(i, extend = false) {
  if (!S.ids.length) return;
  i = Math.max(0, Math.min(S.ids.length - 1, i));
  if (extend) {
    if (S.anchor < 0) S.anchor = S.focus >= 0 ? S.focus : i;
    const [a, b] = S.anchor < i ? [S.anchor, i] : [i, S.anchor];
    S.selected = new Set(S.ids.slice(a, b + 1));
  } else {
    S.selected = new Set([S.ids[i]]);
    S.anchor = i;
  }
  S.focus = i;
  if (S.viewer) showViewer(i); else ensureVisible(i);
  selectionChanged();
}

function targets() {
  if (S.viewer) return S.focus >= 0 ? [S.ids[S.focus]] : [];
  if (S.selected.size) return [...S.selected];
  return S.focus >= 0 ? [S.ids[S.focus]] : [];
}

// ------------------------------------------------------------------ data loading
let loadSeq = 0;
function filterParams() {
  const f = prefs.filter;
  const p = new URLSearchParams({
    q: f.q || '', status: f.status || '', project: f.project || '', dir: f.dir || '', model: f.model || '',
    recursive: prefs.recursive ? '1' : '0', fav: f.fav ? '1' : '0',
    hide_rejected: prefs.hideRejected ? '1' : '0', sort: prefs.sort, seed: String(S.seed),
  });
  return p;
}

async function loadImages({ keep = false } = {}) {
  const seq = ++loadSeq;
  let anchorId = null, anchorOff = 0;
  if (keep && S.ids.length) {
    const fi = firstVisibleIndex();
    anchorId = S.ids[fi];
    anchorOff = grid.scrollTop - (PAD_TOP + Math.floor(fi / G.cols) * G.rowH);
  }
  const focusId = S.focus >= 0 ? S.ids[S.focus] : null;
  let d;
  try { d = await api.get('/api/images?' + filterParams()); }
  catch (e) { toast('Could not load images: ' + e.message, true); return; }
  if (seq !== loadSeq) return;
  S.ids = d.ids; S.v = d.v; S.s = d.s;
  S.projects = new Map(Object.entries(d.projects).map(([k, v]) => [+k, v]));
  S.index = new Map();
  for (let i = 0; i < S.ids.length; i++) S.index.set(S.ids[i], i);
  S.selected = new Set([...S.selected].filter(id => S.index.has(id)));
  S.focus = focusId != null && S.index.has(focusId) ? S.index.get(focusId) : -1;
  S.anchor = S.focus;
  S.queryMs = d.ms;
  S.stale = false;
  S.loadedOnce = true;
  clearTiles();
  layout();
  if (keep && anchorId != null && S.index.has(anchorId)) {
    grid.scrollTop = PAD_TOP + Math.floor(S.index.get(anchorId) / G.cols) * G.rowH + anchorOff;
  } else if (!keep) {
    grid.scrollTop = 0;
  }
  render();
  if (S.viewer) {
    if (S.focus < 0) closeViewer(); else showViewer(S.focus);
  }
  updateEmpty();
  updateStatusbar();
  renderPanel();
  renderActiveFilters();
  renderProjectHeader();
}

async function loadLibrary() {
  try { S.lib = await api.get('/api/library'); } catch { return; }
  renderMainPill();
  renderSidebar();
  renderActiveFilters();
  updateEmpty();
}
const refreshLibrary = debounce(loadLibrary, 350);

async function getDetail(id) {
  if (S.details.has(id)) return S.details.get(id);
  const d = await api.get('/api/image/' + id);
  S.details.set(id, d);
  if (S.details.size > 400) S.details.delete(S.details.keys().next().value);
  return d;
}

function updateEmpty() {
  const el = $('#empty');
  if (!S.loadedOnce) return el.classList.add('hidden');
  if (!S.lib.folders.length) {
    el.innerHTML = `<h2>Your library is empty</h2><div>Add the folders where your generated images are saved.<br>
      Sub-folders are included automatically, and new images are picked up while AI Atelier runs.</div>
      <button class="btn primary" onclick="addFolderDialog()">Add a folder</button>`;
    el.classList.remove('hidden');
  } else if (!S.ids.length) {
    const scanning = S.state?.scan?.running;
    const pid = currentProjectId(), f = prefs.filter;
    const onlyProject = pid && !f.q && !f.status && !f.fav && !f.dir;
    el.innerHTML = onlyProject ? `<h2>No images in this project yet</h2><div>Select images anywhere and press <kbd>P</kbd> to add them,<br>
        or make this the main project so new images are added automatically.</div>`
      : scanning ? '<h2>Indexing…</h2><div>Images will appear as they are read.</div>'
      : `<h2>No images match</h2><div>Try removing a filter or changing the search.</div>
         <button class="btn" onclick="clearAllFilters()">Clear all filters</button>`;
    el.classList.remove('hidden');
  } else el.classList.add('hidden');
}

// ------------------------------------------------------------------ tagging
async function tag(ids, payload, label) {
  if (!ids.length) return;
  // optimistic local update
  for (const id of ids) {
    const i = S.index.get(id);
    if (i != null) {
      let sv = S.s[i];
      if (payload.fav !== undefined) sv = (sv & ~1) | (payload.fav ? 1 : 0);
      if (payload.status !== undefined) sv = (sv & 1) | (payload.status << 1);
      S.s[i] = sv;
    }
    if (payload.add || payload.remove) {
      let pj = new Set(projOf(id));
      (payload.add || []).forEach(p => pj.add(p));
      (payload.remove || []).forEach(p => pj.delete(p));
      if (pj.size) S.projects.set(id, [...pj]); else S.projects.delete(id);
    }
    const d = S.details.get(id);
    if (d) {
      if (payload.fav !== undefined) d.fav = payload.fav ? 1 : 0;
      if (payload.status !== undefined) d.status = payload.status;
      d.projects = projOf(id);
    }
  }
  repaint();
  renderPanel();
  if (S.viewer) renderViewerBar();
  try {
    await api.post('/api/tag', { ids, ...payload });
  } catch (e) {
    toast('Saving failed: ' + e.message, true);
    loadImages({ keep: true });
    return;
  }
  if (label && ids.length > 1) toast(label);
  const f = prefs.filter;
  if (f.status || f.fav || f.project || (prefs.hideRejected && payload.status === 4)) { S.stale = true; updateStatusbar(); }
  refreshLibrary();
}

function toggleFav(ids = targets()) {
  if (!ids.length) return;
  const all = ids.every(id => favOf(id));
  tag(ids, { fav: !all }, `${all ? 'Unfavorited' : 'Favorited'} ${fmt(ids.length)} images`);
  autoAdvance();
}

function setStatus(code, ids = targets(), toggle = true) {
  if (!ids.length) return;
  const all = ids.every(id => statusOf(id) === code);
  const next = toggle && all && code ? 0 : code;
  tag(ids, { status: next }, `${fmt(ids.length)} images → ${S.statusBy[next]?.label || 'Unsorted'}`);
  autoAdvance();
}

function autoAdvance() {
  if (S.viewer && prefs.auto && S.focus < S.ids.length - 1) setTimeout(() => moveFocus(S.focus + 1), 120);
}

async function createProject(name) {
  const d = await api.post('/api/projects/create', { name });
  await loadLibrary();
  return d.id;
}

// ------------------------------------------------------------------ project picker
function openProjectPicker(anchor) {
  const ids = targets();
  if (!ids.length) return toast('Select images first');
  const pop = $('#popover');
  let hl = 0, rows = [];
  pop.innerHTML = `<input placeholder="Find or create a project…" spellcheck="false">
    <div class="pp-list"></div>
    <div class="pp-foot">${ids.length > 1 ? fmt(ids.length) + ' images · ' : ''}Enter toggles · Esc closes</div>`;
  const input = $('input', pop), list = $('.pp-list', pop);

  function build() {
    const text = input.value.trim(), lc = text.toLowerCase();
    const ps = S.lib.projects.filter(p => !p.archived && p.name.toLowerCase().includes(lc));
    rows = ps.map(p => {
      let n = 0;
      for (const id of ids) if (projOf(id).includes(p.id)) n++;
      return { p, state: n === 0 ? 'none' : n === ids.length ? 'all' : 'some' };
    });
    if (text && !S.lib.projects.some(p => p.name.toLowerCase() === lc)) rows.push({ create: text });
    hl = Math.min(hl, Math.max(0, rows.length - 1));
    list.innerHTML = rows.map((r, k) => r.create
      ? `<div class="pp-row ${k === hl ? 'hl' : ''}" data-k="${k}"><span class="box">+</span><span class="lbl">Create “${esc(r.create)}”</span></div>`
      : `<div class="pp-row ${k === hl ? 'hl' : ''}" data-k="${k}"><span class="box ${r.state}">${r.state === 'all' ? '✓' : r.state === 'some' ? '–' : ''}</span>
           <span class="dot" style="background:${esc(r.p.color)}"></span><span class="lbl">${esc(r.p.name)}</span></div>`).join('')
      || '<div class="empty-note">No projects yet — type a name to create one.</div>';
  }
  async function activate(k) {
    const r = rows[k];
    if (!r) return;
    if (r.create) {
      const pid = await createProject(r.create);
      input.value = '';
      await tag(ids, { add: [pid] }, `Added ${fmt(ids.length)} images to “${r.create}”`);
    } else if (r.state === 'all') {
      await tag(ids, { remove: [r.p.id] }, `Removed ${fmt(ids.length)} images from “${r.p.name}”`);
    } else {
      await tag(ids, { add: [r.p.id] }, `Added ${fmt(ids.length)} images to “${r.p.name}”`);
    }
    build();
    input.focus();
  }
  input.addEventListener('input', () => { hl = 0; build(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { hl = Math.min(rows.length - 1, hl + 1); build(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { hl = Math.max(0, hl - 1); build(); e.preventDefault(); }
    else if (e.key === 'Enter') { activate(hl); e.preventDefault(); }
    else if (e.key === 'Escape') { closePopover(); e.preventDefault(); }
    e.stopPropagation();
  });
  list.addEventListener('mousedown', e => {
    const row = e.target.closest('.pp-row');
    if (row) { e.preventDefault(); hl = +row.dataset.k; activate(hl); }
  });
  build();
  pop.classList.remove('hidden');
  const rect = (anchor && anchor.getBoundingClientRect) ? anchor.getBoundingClientRect()
    : $('#main').getBoundingClientRect();
  let x = anchor ? rect.left : rect.left + rect.width / 2 - 150;
  let y = anchor ? rect.bottom + 6 : rect.top + 60;
  x = Math.max(8, Math.min(window.innerWidth - 310, x));
  y = Math.max(8, Math.min(window.innerHeight - 420, y));
  pop.style.left = x + 'px';
  pop.style.top = y + 'px';
  setTimeout(() => input.focus(), 0);
}
function closePopover() { $('#popover').classList.add('hidden'); grid.focus({ preventScroll: true }); }
document.addEventListener('mousedown', e => {
  const pop = $('#popover');
  if (!pop.classList.contains('hidden') && !pop.contains(e.target)) pop.classList.add('hidden');
});

// ------------------------------------------------------------------ right-click menu on images
const ctx = $('#ctxMenu');
function closeCtx() { ctx.classList.add('hidden'); ctx.innerHTML = ''; }
function openCtxMenu(x, y, ids) {
  const one = ids.length === 1, id = ids[0];
  const allFav = ids.every(i => favOf(i));
  const st = ids.every(i => statusOf(i) === statusOf(id)) ? statusOf(id) : -1;
  const item = (act, ic, label, k = '', cls = '') =>
    `<button class="ci ${cls}" data-ctx="${act}"><span class="ic">${ic}</span><span>${label}</span>${k ? `<span class="k">${k}</span>` : ''}</button>`;
  const name = one ? (S.details.get(id)?.name || '') : `${fmt(ids.length)} images`;
  let h = name ? `<div class="head">${esc(name)}</div>` : '';
  if (one) h += item('view', '⤢', 'View', 'Enter');
  h += item('fav', allFav ? '♥' : '♡', allFav ? 'Remove from favorites' : 'Add to favorites', 'F', allFav ? 'on' : '');
  h += '<div class="sep"></div>';
  for (const s of S.statuses) {
    h += `<button class="ci ${st === s.code ? 'on' : ''}" data-ctx="status" data-code="${s.code}"><span class="ic"><span class="dot" style="background:${s.color}"></span></span>
      <span>${esc(s.code ? s.label : 'Unsorted')}</span><span class="k">${st === s.code ? '✓' : s.key_hint}</span></button>`;
  }
  h += '<div class="sep"></div>';
  h += item('project', '＋', 'Add to project…', 'P');
  h += item('dreamweaver', '➜', 'Send to Dreamweaver');
  h += '<div class="sep"></div>';
  if (one) {
    h += item('gimp', '✎', ANDROID ? 'Open in…' : 'Open in GIMP', ANDROID ? '' : 'G');
    if (!ANDROID) h += item('reveal', '📁', 'Show in folder');
    h += item('copy-image', '⧉', 'Copy image', ANDROID ? '' : 'Ctrl+C');
    h += item('copy-prompt', '❝', 'Copy prompt and settings');
    if (!ANDROID) h += item('copy-path', '⌁', 'Copy path');
    h += '<div class="sep"></div>';
  }
  h += item('export', '⇢', 'Copy to folder…');
  h += item('export-move', '⇥', 'Move to folder…');
  h += item('trash', '🗑', one ? 'Move to trash' : `Move ${fmt(ids.length)} to trash`, 'Del', 'danger');
  ctx.innerHTML = h;
  ctx.dataset.ids = ids.join(',');
  ctx.classList.remove('hidden');
  const r = ctx.getBoundingClientRect();
  ctx.style.left = Math.max(6, Math.min(innerWidth - r.width - 6, x)) + 'px';
  ctx.style.top = Math.max(6, Math.min(innerHeight - r.height - 6, y)) + 'px';
  ctx._at = { x, y };
}
ctx.addEventListener('click', async e => {
  const b = e.target.closest('[data-ctx]');
  if (!b) return;
  const ids = ctx.dataset.ids.split(',').map(Number), id = ids[0], at = ctx._at;
  closeCtx();
  switch (b.dataset.ctx) {
    case 'view': if (S.index.has(id)) openViewer(S.index.get(id)); break;
    case 'fav': toggleFav(ids); break;
    case 'status': setStatus(+b.dataset.code, ids, false); break;
    case 'project': openProjectPicker({ getBoundingClientRect: () => ({ left: at.x, bottom: at.y, top: at.y, width: 0 }) }); break;
    case 'dreamweaver': sendToDreamweaver(ids); break;
    case 'gimp': openInGimp(id); break;
    case 'reveal': api.post('/api/reveal', { id }).catch(err => toast(err.message, true)); break;
    case 'copy-image': copyImage(id); break;
    case 'copy-prompt': {
      const d = await getDetail(id);
      if (!d.record) return toast('This image has no prompt in its metadata', true);
      copyText(recordText(d), 'Prompt copied');
      break;
    }
    case 'copy-path': { const d = await getDetail(id); copyText(d.path, 'Path copied'); break; }
    case 'export': exportDialog(ids, false); break;
    case 'export-move': exportDialog(ids, true); break;
    case 'trash': trashIds(ids); break;
  }
});
inner.addEventListener('contextmenu', e => {
  if (ANDROID) return;                          // a long-press selects on Android
  const t = e.target.closest('.tile');
  if (!t) return;
  e.preventDefault();
  const i = +t.dataset.i, id = S.ids[i];
  // like file managers: right-clicking outside the selection selects just that image
  if (!S.selected.has(id)) { S.selected = new Set([id]); S.anchor = i; }
  S.focus = i;
  selectionChanged();
  getDetail(id).catch(() => { }).finally(() => openCtxMenu(e.clientX, e.clientY, [...S.selected]));
});
document.addEventListener('mousedown', e => { if (!ctx.classList.contains('hidden') && !ctx.contains(e.target)) closeCtx(); }, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !ctx.classList.contains('hidden')) { closeCtx(); e.stopPropagation(); } }, true);
grid.addEventListener('scroll', closeCtx);
window.addEventListener('blur', closeCtx);

// ------------------------------------------------------------------ viewer
const vImg = $('#vImg'), vStage = $('#vStage');
let vToken = 0;
function openViewer(i) {
  if (i < 0 || i >= S.ids.length) return;
  S.viewer = true;
  $('#viewer').classList.remove('hidden');
  S.selected = new Set([S.ids[i]]);
  S.focus = S.anchor = i;
  showViewer(i);
  selectionChanged();
}
function closeViewer() {
  S.viewer = false;
  $('#viewer').classList.add('hidden');
  vStage.classList.remove('zoom');
  vImg.removeAttribute('src');
  ensureVisible(S.focus);
  repaint();
  grid.focus({ preventScroll: true });
}
function fileUrl(i) { return `/file/${S.ids[i]}?v=${S.v[i]}`; }
function showViewer(i) {
  const id = S.ids[i], tok = ++vToken;
  vImg.src = `/thumb/${id}?v=${S.v[i]}`;
  const full = new Image();
  full.onload = () => { if (tok === vToken) vImg.src = full.src; };
  full.src = fileUrl(i);
  for (const k of [i + 1, i - 1, i + 2]) if (k >= 0 && k < S.ids.length) { const p = new Image(); p.src = fileUrl(k); }
  $('#vPos').textContent = `${fmt(i + 1)} / ${fmt(S.ids.length)}`;
  $('#vName').textContent = '';
  getDetail(id).then(d => { if (tok === vToken) $('#vName').textContent = d.name; }).catch(() => { });
  renderViewerBar();
}
function renderViewerBar() {
  if (!S.viewer || S.focus < 0) return;
  const id = S.ids[S.focus];
  $('#vBottom').innerHTML = statusButtonsHTML([id]) +
    `<button class="sbtn" data-act="pick-project">＋ Project <span class="k">P</span></button>` +
    projectChipsHTML([id], true) +
    `<span class="spacer" style="flex:1"></span><button class="sbtn" data-act="gimp" title="Open in GIMP">GIMP <span class="k">G</span></button>` +
    `<button class="sbtn" data-act="copy-image" title="Copy the image to the clipboard">Copy <span class="k">Ctrl+C</span></button>` +
    (ANDROID ? '' : `<button class="sbtn" data-act="dreamweaver" title="Send to NAI Dreamweaver Studio as an imported image">→ Dreamweaver</button>`);
}

async function androidFile(id, how) {
  try { const d = await getDetail(id); window.AndroidAtelier[how](d.path, d.name); }
  catch (e) { toast(e.message, true); }
}
async function openInGimp(id) {
  if (ANDROID) return androidFile(id, 'openWith');
  try {
    const r = await api.post('/api/gimp', { id });
    toast(r.used === 'gimp' ? 'Opening in GIMP…' : 'GIMP was not found, so the file opened in your default app. Start AI Atelier with --gimp "<command>" to set it.', r.used !== 'gimp');
  } catch (e) { toast(e.message, true); }
}
async function sendToDreamweaver(ids) {
  if (!ids || !ids.length) return;
  try {
    const r = await api.post('/api/send', { app: 'dreamweaver', ids });
    const what = r.n === 1 ? 'Image' : `${fmt(r.n)} images`;
    toast(r.connected ? `${what} sent to Dreamweaver` : `${what} will arrive in Dreamweaver as soon as it is open (it needs to be running on this computer)`);
  } catch (e) { toast(e.message, true); }
}
async function copyImage(id) {
  if (ANDROID) { await androidFile(id, 'copyImage'); return toast('Image copied'); }
  // Browsers only put PNG on the clipboard, so other formats are converted first.
  try {
    const blob = await (await fetch(`/file/${id}`)).blob();
    let png = blob;
    if (blob.type !== 'image/png') {
      const bmp = await createImageBitmap(blob);
      const cv = document.createElement('canvas');
      cv.width = bmp.width; cv.height = bmp.height;
      cv.getContext('2d').drawImage(bmp, 0, 0);
      png = await new Promise(r => cv.toBlob(r, 'image/png'));
    }
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]);
    toast('Image copied');
  } catch (e) { toast('Copying the image failed: ' + e.message, true); }
}
$('#vClose').onclick = closeViewer;
$('#vPrev').onclick = () => moveFocus(S.focus - 1);
$('#vNext').onclick = () => moveFocus(S.focus + 1);
$('#vZoom').onclick = () => vStage.classList.toggle('zoom');
vImg.addEventListener('click', () => vStage.classList.toggle('zoom'));
$('#autoAdvance').addEventListener('change', e => { prefs.auto = e.target.checked; savePrefs(); });
$('#viewer').addEventListener('click', panelClick);
$('#vStage').addEventListener('wheel', e => {
  if (vStage.classList.contains('zoom')) return;
  e.preventDefault();
  if (Math.abs(e.deltaY) < 4) return;
  wheelNav(e.deltaY > 0 ? 1 : -1);
}, { passive: false });
let wheelLock = 0;
function wheelNav(dir) { const now = Date.now(); if (now - wheelLock < 140) return; wheelLock = now; moveFocus(S.focus + dir); }

// ------------------------------------------------------------------ shared HTML pieces
function statusButtonsHTML(ids) {
  const n = ids.length;
  let favN = 0;
  const counts = {};
  for (const id of ids) { favN += favOf(id); const s = statusOf(id); counts[s] = (counts[s] || 0) + 1; }
  let html = `<button class="sbtn favbtn ${favN === n ? 'on' : favN ? 'part' : ''}" data-act="fav"><span class="h">♥</span> Favorite <span class="k">F</span></button>`;
  for (const s of S.statuses) {
    if (!s.code) continue;
    const c = counts[s.code] || 0;
    const on = c === n, part = c && !on;
    html += `<button class="sbtn ${on ? 'on' : ''} ${part ? 'part' : ''}" data-act="status" data-code="${s.code}"
      style="${on ? `background:${s.color};border-color:${s.color}` : `color:${part ? s.color : ''}`}">
      <span class="dot" style="background:${on ? '#0e0f11' : s.color}"></span>${esc(s.label)}${part ? ` <span class="k">${fmt(c)}</span>` : ''} <span class="k">${s.key_hint}</span></button>`;
  }
  const none = counts[0] || 0;
  if (none !== n) html += `<button class="sbtn" data-act="status" data-code="0" title="Clear status (0)">Clear status <span class="k">0</span></button>`;
  return `<div class="statusbar-btns">${html}</div>`;
}

function projectChipsHTML(ids, compact = false) {
  const pm = PROJECT_BY_ID();
  const counts = new Map();
  for (const id of ids) for (const p of projOf(id)) counts.set(p, (counts.get(p) || 0) + 1);
  if (!counts.size) return compact ? '' : '<div class="empty-note" style="padding:2px 0">Not in any project.</div>';
  const chips = [...counts.entries()].sort((a, b) => (pm.get(a[0])?.name || '').localeCompare(pm.get(b[0])?.name || ''))
    .map(([pid, c]) => {
      const p = pm.get(pid);
      if (!p) return '';
      const partial = ids.length > 1 && c < ids.length;
      return `<span class="pchip ${p.archived ? 'archived' : ''}" title="${p.archived ? 'Archived project' : ''}"><span class="dot" style="background:${esc(p.color)}"></span>${esc(p.name)}
        ${ids.length > 1 ? `<span class="n">${fmt(c)}/${fmt(ids.length)}</span>` : ''}
        ${partial ? `<button data-act="proj-add" data-pid="${pid}" title="Add the rest">＋</button>` : ''}
        <button data-act="proj-remove" data-pid="${pid}" title="Remove from project">×</button></span>`;
    }).join('');
  return `<div class="pchips">${chips}</div>`;
}

const TEXTS = new Map();
let textSeq = 0;
function stash(text) { const k = 't' + (++textSeq); TEXTS.set(k, text); if (TEXTS.size > 300) TEXTS.delete(TEXTS.keys().next().value); return k; }

function promptHTML(text, neg = false) {
  if (!text) return `<div class="prompt empty">empty</div>`;
  const parts = text.split(/(,)/);
  return `<div class="prompt ${neg ? 'neg' : ''}">` + parts.map(p => p === ',' ? ',' : `<span class="t" data-act="tag">${esc(p)}</span>`).join('') + '</div>';
}

function cleanTag(t) {
  return t.replace(/-?\d+(\.\d+)?::/g, '').replace(/::/g, '').replace(/[{}\[\]]/g, '').replace(/\s+/g, ' ').trim();
}

function gridCell(x, y) {
  if (x == null || y == null) return '';
  return 'ABCDE'[Math.min(4, Math.max(0, Math.floor(x * 5)))] + (Math.min(4, Math.max(0, Math.floor(y * 5))) + 1);
}

function recordText(d) {
  const r = d.record;
  if (!r) return '';
  const lines = [`Prompt: ${r.prompt}`];
  r.chars.forEach((c, k) => {
    lines.push(`Character ${k + 1}${r.use_coords ? ` (${gridCell(c.x, c.y)})` : ''}: ${c.prompt}`);
    if (c.negative) lines.push(`  Character ${k + 1} negative: ${c.negative}`);
  });
  lines.push(`Negative prompt: ${r.negative}`);
  const st = [['Seed', r.seed], ['Steps', r.steps], ['Guidance', r.scale], ['Sampler', r.sampler], ['Schedule', r.scheduler], ['Model', r.model], ['Size', `${d.width}x${d.height}`]]
    .filter(x => x[1] != null && x[1] !== '').map(x => `${x[0]}: ${x[1]}`);
  lines.push(st.join(', '));
  return lines.join('\n');
}

// ------------------------------------------------------------------ panel
const panel = $('#panel');
let panelToken = 0;
const renderPanel = () => { if (!document.body.classList.contains('no-panel')) _renderPanel(); };
const loadPanelDetail = debounce(async (id, tok) => {
  let d;
  try { d = await getDetail(id); } catch { return; }
  if (tok !== panelToken) return;
  const slot = $('#detailSlot');
  if (slot) slot.innerHTML = detailHTML(d);
  const ti = S.index.get(id);
  if (ti != null && tiles.has(ti)) tiles.get(ti).title = d.name;
}, 40);

function _renderPanel() {
  const tok = ++panelToken;
  const n = S.selected.size;
  const focusId = S.focus >= 0 && !S.viewer && n > 1 ? null : (S.focus >= 0 ? S.ids[S.focus] : (n === 1 ? [...S.selected][0] : null));
  let html = '';
  if (n > 1 && !S.viewer) html += bulkHTML([...S.selected]);
  if (focusId != null) {
    const d = S.details.get(focusId);
    html += `<div id="detailSlot">${d ? detailHTML(d) : '<div class="p-sec muted">Loading…</div>'}</div>`;
    if (!d) loadPanelDetail(focusId, tok);
  } else if (n <= 1) {
    html += helpHTML();
  }
  const key = `${focusId}|${n}`;
  const keepScroll = panel.dataset.key === key ? panel.scrollTop : 0;
  panel.innerHTML = html;
  panel.dataset.key = key;
  panel.scrollTop = keepScroll;
}

function bulkHTML(ids) {
  return `<div class="p-sec">
      <div class="p-title">Selection<span class="spacer"></span><button class="mini" data-act="select-none" title="Clear selection (Esc)">×</button></div>
      <div class="bulk-count">${fmt(ids.length)} images</div>
      <div class="muted" style="font-size:12px;margin-top:2px">Actions and shortcuts apply to every selected image.</div>
    </div>
    <div class="p-sec"><div class="p-title">Sort</div>${statusButtonsHTML(ids)}</div>
    <div class="p-sec"><div class="p-title">Projects<span class="spacer"></span>
      <button class="btn small" data-act="pick-project">＋ Add to project <kbd>P</kbd></button></div>${projectChipsHTML(ids)}</div>
    <div class="p-sec"><div class="p-title">Files</div><div class="p-actions">
      <button class="btn small" data-act="export">Copy to folder…</button>
      <button class="btn small" data-act="export-move">Move to folder…</button>
      <button class="btn small danger" data-act="trash">Move to trash…</button></div></div>`;
}

function helpHTML() {
  const k = (keys, txt) => `<span>${keys.map(x => `<kbd>${x}</kbd>`).join(' ')}</span><span>${txt}</span>`;
  return `<div class="p-sec"><div class="p-title">Nothing selected</div>
    <div class="muted" style="line-height:1.6">Click an image to see its prompts and settings. Shift-click selects a range, Ctrl-click adds to the selection.</div></div>
    <div class="p-sec"><div class="p-title">Keyboard</div><div class="help-list">
      ${k(['←', '↑', '→', '↓'], 'Move (Shift extends selection)')}
      ${k(['Enter'], 'Open / close the large viewer')}
      ${k(['F'], 'Favorite')}
      ${S.statuses.filter(s => s.code).map(s => k([s.key_hint], s.label)).join('')}
      ${k(['0'], 'Clear status')}
      ${k(['P'], 'Add to / remove from projects')}
      ${k(['G'], 'Open in GIMP')}
      ${k(['Ctrl', 'C'], 'Copy image to clipboard')}
      ${k(['Ctrl', 'A'], 'Select all in view')}
      ${k(['Esc'], 'Close viewer / clear selection')}
      ${k(['/'], 'Search')}
      ${k(['R'], 'Refresh view')}
      ${k(['I'], 'Show / hide this panel')}
      ${k(['A'], 'Auto-advance in viewer')}
      ${k(['Del'], 'Move to trash')}
    </div></div>`;
}

function detailHTML(d) {
  const r = d.record;
  const dirLabel = d.dir;
  const date = new Date(d.mtime * 1000).toLocaleString();
  const mb = d.size >= 1048576 ? (d.size / 1048576).toFixed(d.size > 1048576 * 10 ? 0 : 1) + ' MB' : Math.max(1, Math.round(d.size / 1024)) + ' KB';
  let html = `<div class="p-sec">
    <div class="p-preview" data-act="viewer"><img src="/thumb/${d.id}?v=${Math.floor(d.mtime)}" alt=""></div>
    <div class="p-name">${esc(d.name)}</div>
    <div class="p-path" data-act="filter-dir" data-dir="${esc(d.dir)}" title="Show this folder">${esc(dirLabel)}</div>
    <div class="p-facts">${d.width}×${d.height} · ${mb} · ${esc(date)}</div>
    <div class="p-actions">
      <button class="btn small" data-act="viewer">View <kbd>Enter</kbd></button>
      <button class="btn small" data-act="reveal">Show in folder</button>
      <button class="btn small" data-act="gimp" title="Open in GIMP">GIMP <kbd>G</kbd></button>
      <button class="btn small" data-act="copy-image" title="Copy the image to the clipboard, ready to paste">Copy image <kbd>Ctrl+C</kbd></button>
      ${ANDROID ? '' : `<button class="btn small" data-act="dreamweaver" title="Send to NAI Dreamweaver Studio as an imported image (all selected images, if several are selected)">Send to Dreamweaver</button>`}
      <button class="btn small" data-act="open">${ANDROID ? 'Open in…' : 'Open'}</button>
      <button class="btn small android-only" data-act="share">Share</button>
      <button class="btn small" data-act="copy" data-k="${stash(d.path)}" data-label="Path copied">Copy path</button>
    </div></div>`;
  if (!(S.selected.size > 1 && !S.viewer)) {
    html += `<div class="p-sec"><div class="p-title">Sort</div>${statusButtonsHTML([d.id])}</div>
      <div class="p-sec"><div class="p-title">Projects<span class="spacer"></span>
        <button class="btn small" data-act="pick-project">＋ Add <kbd>P</kbd></button></div>${projectChipsHTML([d.id])}</div>`;
  }
  if (!r) {
    html += `<div class="p-sec"><div class="p-title">Metadata</div><div class="muted">No generation metadata found in this file${d.error ? ` (${esc(d.error)})` : ''}.</div>${rawHTML(d)}</div>`;
    return html;
  }
  const srcName = { novelai: 'NovelAI', a1111: 'A1111 / Forge', comfyui: 'ComfyUI', invokeai: 'InvokeAI' }[r.source] || r.source;
  html += `<div class="p-sec"><div class="p-title">Prompt<span class="spacer"></span>
      <span class="src-badge" title="${r.stealth ? 'Read from data hidden in the alpha channel' : ''}">${esc(srcName)}${r.stealth ? ' · alpha' : ''}</span>
      <button class="mini" data-act="copy" data-k="${stash(recordText(d))}" data-label="All metadata copied" title="Copy everything">⧉ all</button>
      <button class="mini" data-act="copy" data-k="${stash(r.prompt)}" data-label="Prompt copied" title="Copy base prompt">⧉</button></div>
      ${promptHTML(r.prompt)}`;
  if (r.chars && r.chars.length) {
    const map = r.use_coords ? `<div class="posmap" title="Character positions">${r.chars.map((c, k) => c.x == null ? '' :
      `<i style="left:${c.x * 100}%;top:${c.y * 100}%;background:${CHAR_COLORS[k % 6]}">${k + 1}</i>`).join('')}</div>` : '';
    html += `<div class="chars-wrap" style="margin-top:14px"><div class="p-title" style="margin:0;flex:1">Characters · ${r.chars.length}${r.use_coords ? '' : ' · AI-chosen positions'}</div>${map}</div>`;
    r.chars.forEach((c, k) => {
      html += `<div class="char"><div class="char-head"><span class="char-num" style="background:${CHAR_COLORS[k % 6]}">${k + 1}</span>
        <span>Character ${k + 1}</span>${r.use_coords && c.x != null ? `<span class="char-pos">${gridCell(c.x, c.y)} · ${(+c.x).toFixed(2)}, ${(+c.y).toFixed(2)}</span>` : ''}
        <span class="spacer" style="flex:1"></span><button class="mini" data-act="copy" data-k="${stash(c.prompt)}" data-label="Character prompt copied" title="Copy">⧉</button>
        <button class="mini" data-act="set-q" data-q="${esc('char:' + cleanTag(c.prompt.split(',').slice(0, 2).join(',')).replace(/,/g, ' '))}" title="Find images with this character" style="font-size:12px">⌕</button></div>
        ${promptHTML(c.prompt)}
        ${c.negative ? `<div class="neg-label">Undesired content</div>${promptHTML(c.negative, true)}` : ''}</div>`;
    });
  }
  html += `<div class="p-title" style="margin-top:14px">Undesired content<span class="spacer"></span>
      <button class="mini" data-act="copy" data-k="${stash(r.negative)}" data-label="Negative prompt copied" title="Copy">⧉</button></div>
      ${promptHTML(r.negative, true)}</div>`;
  const rows = [];
  const row = (label, val, q, copy) => { if (val == null || val === '') return; rows.push(`<dt>${esc(label)}</dt><dd ${q ? `class="click" data-act="set-q" data-q="${esc(q)}" title="Filter by this"` : ''}>${esc(val)}${copy ? ` <button class="mini" data-act="copy" data-k="${stash(String(val))}" data-label="${esc(label)} copied">⧉</button>` : ''}</dd>`); };
  row('Model', r.model, r.model ? `model:${r.model}` : null);
  row('Seed', r.seed, r.seed != null ? `seed:${r.seed}` : null, true);
  row('Steps', r.steps);
  row('Guidance', r.scale);
  row('Sampler', r.sampler, r.sampler ? `sampler:${r.sampler}` : null);
  row('Noise schedule', r.scheduler);
  row('Size', `${d.width} × ${d.height}`);
  if (r.request_type && r.request_type !== 'PromptGenerateRequest') row('Request', r.request_type);
  for (const [k, v] of r.settings || []) row(k, v);
  html += `<div class="p-sec"><div class="p-title">Settings</div><dl class="kv">${rows.join('')}</dl>${rawHTML(d)}</div>`;
  return html;
}

function rawHTML(d) {
  const raw = { ...d.raw };
  for (const k of Object.keys(raw)) {
    if (typeof raw[k] === 'string' && raw[k].trim().startsWith('{')) { try { raw[k] = JSON.parse(raw[k]); } catch { } }
  }
  if (!Object.keys(raw).length) return '';
  return `<details class="raw" style="margin-top:12px"><summary>Raw metadata</summary><pre>${esc(JSON.stringify(raw, null, 2))}</pre></details>`;
}

async function panelClick(e) {
  const t = e.target.closest('[data-act]');
  if (!t) return;
  const act = t.dataset.act;
  const focusId = S.focus >= 0 ? S.ids[S.focus] : null;
  const bulk = S.selected.size > 1 && !S.viewer && t.closest('#panel') && !t.closest('#detailSlot');
  const ids = bulk ? [...S.selected] : (t.closest('#detailSlot') && focusId != null ? [focusId] : targets());
  switch (act) {
    case 'fav': toggleFav(ids); break;
    case 'status': setStatus(+t.dataset.code, ids, !bulk); break;
    case 'proj-remove': tag(ids, { remove: [+t.dataset.pid] }, `Removed ${fmt(ids.length)} from project`); break;
    case 'proj-add': tag(ids, { add: [+t.dataset.pid] }, `Added ${fmt(ids.length)} to project`); break;
    case 'pick-project': openProjectPicker(t); break;
    case 'select-none': S.selected.clear(); selectionChanged(); break;
    case 'viewer': if (S.focus >= 0) openViewer(S.focus); break;
    case 'reveal': if (focusId != null) api.post('/api/reveal', { id: focusId }).catch(err => toast(err.message, true)); break;
    case 'share': if (focusId != null) androidFile(focusId, 'share'); break;
    case 'open': if (focusId != null && ANDROID) { androidFile(focusId, 'openWith'); break; }
      if (focusId != null) api.post('/api/open', { id: focusId }).catch(err => toast(err.message, true)); break;
    case 'gimp': if (focusId != null) openInGimp(focusId); break;
    case 'copy-image': if (focusId != null) copyImage(focusId); break;
    case 'dreamweaver': sendToDreamweaver(S.selected.size > 1 ? [...S.selected] : focusId != null ? [focusId] : ids); break;
    case 'copy': copyText(TEXTS.get(t.dataset.k) ?? '', t.dataset.label || 'Copied'); break;
    case 'tag': {
      const tagText = cleanTag(t.textContent);
      if (!tagText) break;
      addToSearch((e.altKey || e.shiftKey ? '-' : '') + tagText);
      break;
    }
    case 'set-q': setSearch(t.dataset.q); break;
    case 'filter-dir': setFilter('dir', t.dataset.dir); break;
    case 'export': exportDialog(ids, false); break;
    case 'export-move': exportDialog(ids, true); break;
    case 'trash': trashIds(ids); break;
  }
}
panel.addEventListener('click', panelClick);

// ------------------------------------------------------------------ search & filters
const qInput = $('#q');
qInput.value = prefs.filter.q || '';
const onSearch = debounce(() => { prefs.filter.q = qInput.value; savePrefs(); loadImages(); }, 220);
qInput.addEventListener('input', onSearch);
$('#clearQ').onclick = () => setSearch('');
$('#helpQ').onclick = showSearchHelp;

function setSearch(q) {
  qInput.value = q;
  prefs.filter.q = q;
  savePrefs();
  if (S.viewer) closeViewer();
  loadImages();
}
function addToSearch(term) {
  const cur = qInput.value.trim();
  const needsQuote = term.includes(',');
  const t = needsQuote ? `"${term}"` : term;
  setSearch(cur ? `${cur.replace(/,\s*$/, '')}, ${t}` : t);
  toast(`Search: ${t}`);
}
function setFilter(key, val) {
  prefs.filter[key] = prefs.filter[key] === val && key !== 'fav' ? '' : val;
  if (key === 'project') { flushNote(); S.view = 'images'; $('#notes').classList.add('hidden'); document.body.classList.remove('notes-mode'); }
  savePrefs();
  if (S.viewer) closeViewer();
  renderSidebar();
  renderActiveFilters();
  loadImages();
}
function clearAllFilters() {
  prefs.filter = { ...DEFAULT_PREFS.filter };
  qInput.value = '';
  flushNote(); S.view = 'images'; $('#notes').classList.add('hidden'); document.body.classList.remove('notes-mode');
  savePrefs();
  renderSidebar();
  renderActiveFilters();
  loadImages();
}
window.clearAllFilters = clearAllFilters;

function renderActiveFilters() {
  const f = prefs.filter, chips = [];
  const pm = PROJECT_BY_ID();
  if (f.fav) chips.push(['fav', '♥ Favorites']);
  if (f.status) chips.push(['status', f.status === 'unsorted' ? 'Unsorted' : S.statusBy[+f.status]?.label || f.status]);
  if (f.project === 'none') chips.push(['project', 'No project']);
  if (f.dir) chips.push(['dir', '📁 ' + f.dir.split(/[\\/]/).filter(Boolean).pop()]);
  if (f.model) chips.push(['model', '⚙ ' + (f.model === 'none' ? 'No model' : modelLabel(f.model))]);
  $('#activeFilters').innerHTML = chips.map(([k, l]) => `<span class="chip" title="${esc(k === 'dir' ? f.dir : l)}"><span>${esc(l)}</span><button data-k="${k}">×</button></span>`).join('');
}
$('#activeFilters').addEventListener('click', e => {
  const b = e.target.closest('button[data-k]');
  if (!b) return;
  if (b.dataset.k === 'project') { flushNote(); S.view = 'images'; $('#notes').classList.add('hidden'); document.body.classList.remove('notes-mode'); }
  prefs.filter[b.dataset.k] = b.dataset.k === 'fav' ? false : '';
  savePrefs(); renderSidebar(); renderActiveFilters(); loadImages();
});

function showSearchHelp() {
  openModal(`<div class="m-head">Search syntax</div><div class="m-body syntax">
    Separate terms with <b>commas</b>. Every term must match. Matching ignores case, and <code>_</code> counts as a space.<br><br>
    <code>blue hair, smile</code> — both appear in the base prompt or any character prompt<br>
    <code>-nsfw</code> — exclude images containing a term<br>
    <code>char:maid outfit</code> — only in character prompts &nbsp; <code>base:hallway</code> — only in the base prompt<br>
    <code>neg:lowres</code> — in the undesired content (base + characters)<br>
    <code>all:watercolor</code> — anywhere, including the file path &nbsp; <code>file:2024-05</code> — in the path<br>
    <code>model:v4.5</code> &nbsp; <code>sampler:euler</code> &nbsp; <code>source:novelai</code><br>
    <code>seed:3388330900</code> &nbsp; <code>steps:&gt;20</code> &nbsp; <code>scale:&lt;=5</code> &nbsp; <code>width:832</code> &nbsp; <code>height:&gt;=2000</code> &nbsp; <code>nchars:3</code> (number of characters)<br>
    <code>"a, b"</code> — quotes keep a comma inside one term<br><br>
    Tip: click any tag in the info panel to add it to the search; Alt- or Shift-click excludes it.
    Weights like <code>1.5::tag::</code> and <code>{tag}</code> are found by searching for just <code>tag</code>.
    </div><div class="m-foot"><button class="btn primary" onclick="closeModal()">Got it</button></div>`);
}

// ------------------------------------------------------------------ sidebar
function renderSidebar() {
  const c = S.lib.counts || { status: {} };
  const f = prefs.filter;
  $('#favToggle').classList.toggle('active', !!f.fav);
  $('#favCount').textContent = fmt(c.fav);
  // statuses
  let html = `<button class="side-item ${!f.status ? 'active' : ''}" data-status=""><span class="dot" style="background:linear-gradient(135deg,#8b7cf6,#e879f9)"></span><span class="lbl">All images</span><span class="count">${fmt(c.total)}</span></button>`;
  for (const s of S.statuses) {
    const val = s.code === 0 ? 'unsorted' : String(s.code);
    html += `<button class="side-item ${f.status === val ? 'active' : ''}" data-status="${val}"><span class="dot" style="background:${s.color}"></span>
      <span class="lbl">${esc(s.label)}</span><span class="count">${fmt(c.status[s.code] || 0)}</span><span class="key">${s.key_hint}</span></button>`;
  }
  $('#statusList').innerHTML = html;
  // projects
  html = `<button class="side-item ${!f.project ? 'active' : ''}" data-project=""><span class="dot" style="background:#4b4f57"></span><span class="lbl">Any project</span></button>
    <button class="side-item ${f.project === 'none' ? 'active' : ''}" data-project="none"><span class="dot" style="background:transparent;border:1.5px solid #4b4f57"></span><span class="lbl">No project</span><span class="count">${fmt(c.noproject)}</span></button>`;
  const active = S.lib.projects.filter(p => !p.archived), archived = S.lib.projects.filter(p => p.archived);
  for (const p of active) html += projItemHTML(p);
  if (!active.length) html += `<div class="empty-note">Group images by project — select images and press <kbd>P</kbd>.</div>`;
  $('#projectList').innerHTML = html;
  $('#archivedList').innerHTML = archived.length
    ? `<button class="side-sub" data-arch-toggle>${prefs.showArchived ? '▾' : '▸'} Archived · ${archived.length}</button>` +
      (prefs.showArchived ? archived.map(projItemHTML).join('') : '')
    : '';
  // models
  const models = S.lib.models || [];
  $('#modelList').innerHTML = models.map(([m, n]) => {
    const val = m || 'none';
    return `<button class="side-item ${f.model === val ? 'active' : ''}" data-model="${esc(val)}" title="${esc(m || 'Images without a model in their metadata')}">
      <span class="dot" style="background:${m ? modelColor(m) : 'transparent'};${m ? '' : 'border:1.5px solid #4b4f57'}"></span>
      <span class="lbl">${esc(m ? modelLabel(m) : 'No model')}</span><span class="count">${fmt(n)}</span></button>`;
  }).join('') || '<div class="empty-note">No images yet.</div>';
  for (const b of document.querySelectorAll('[data-fold]')) {
    const shut = !!(prefs.folded || {})[b.dataset.fold];
    b.querySelector('.caret').textContent = shut ? '▸' : '▾';
    $(`[data-foldbox="${b.dataset.fold}"]`).classList.toggle('hidden', shut);
  }
  const rej = (S.lib.counts.status || {})['4'] || 0;
  $('#deleteRejected').classList.toggle('hidden', !rej);
  renderTree();
  $('#hideRejected').checked = prefs.hideRejected;
  $('#recursive').checked = prefs.recursive;
}

$('#favToggle').onclick = () => setFilter('fav', !prefs.filter.fav);
$('#modelList').addEventListener('click', e => {
  const b = e.target.closest('[data-model]');
  if (b) setFilter('model', b.dataset.model);
});
document.querySelectorAll('[data-fold]').forEach(b => b.addEventListener('click', () => {
  prefs.folded = prefs.folded || {};
  prefs.folded[b.dataset.fold] = !prefs.folded[b.dataset.fold];
  savePrefs(); renderSidebar();
}));
// "NovelAI Diffusion V4.5 Curated" -> "NAI V4.5 Curated": shorter, still unique
function modelLabel(m) { return String(m).replace(/^NovelAI Diffusion\s*/i, 'NAI ').replace(/^Stable Diffusion\s*/i, 'SD '); }
function modelColor(m) {
  let h = 0;
  for (const ch of String(m)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${h % 360} 55% 60%)`;
}
$('#deleteRejected').onclick = deleteRejectedDialog;
async function deleteRejectedDialog() {
  let s;
  try { s = await api.post('/api/trash/rejected', { dry_run: true }); } catch (e) { return toast(e.message, true); }
  const mb = (s.bytes / 1048576).toLocaleString(undefined, { maximumFractionDigits: 1 });
  const kept = [s.kept_fav && `${fmt(s.kept_fav)} favorite${s.kept_fav === 1 ? '' : 's'}`,
    s.kept_project && `${fmt(s.kept_project)} in a project`].filter(Boolean).join(' and ');
  openModal(`<div class="m-head">Delete rejected images</div><div class="m-body">
      ${s.delete ? `<p><b>${fmt(s.delete)}</b> of your ${fmt(s.rejected)} rejected images (${mb} MB) will be moved to the
        ${ANDROID ? '“AI Atelier Trash” folder' : 'trash / recycle bin'}.</p>`
        : `<p>None of your ${fmt(s.rejected)} rejected images can be deleted: they're all kept.</p>`}
      ${s.kept ? `<p class="muted">Kept: ${fmt(s.kept)} rejected image${s.kept === 1 ? '' : 's'} (${kept}). Favorites and images in a project are never deleted this way.</p>` : ''}
    </div><div class="m-foot"><button class="btn" onclick="closeModal()">Cancel</button>
      ${s.delete ? `<button class="btn danger" id="delRejGo">Delete ${fmt(s.delete)} image${s.delete === 1 ? '' : 's'}</button>` : ''}</div>`);
  const go = $('#delRejGo');
  if (go) go.onclick = async () => {
    go.disabled = true; go.textContent = 'Deleting…';
    try {
      const d = await api.post('/api/trash/rejected', {});
      closeModal(); toast(`Moved ${fmt(d.n)} rejected images to the trash`);
      S.selected.clear(); await loadImages({ keep: true }); refreshLibrary();
    } catch (e) { toast(e.message, true); go.disabled = false; }
  };
}
$('#statusList').addEventListener('click', e => {
  const b = e.target.closest('[data-status]');
  if (b) setFilter('status', b.dataset.status);
});
function projItemHTML(p) {
  const f = prefs.filter, isMain = S.mainProject === p.id;
  return `<div class="side-item proj-item ${f.project === String(p.id) ? 'active' : ''} ${isMain ? 'is-main' : ''} ${p.archived ? 'archived' : ''}" data-project="${p.id}" role="button">
      <span class="dot" data-color="${p.id}" style="background:${esc(p.color)}" title="Change colour"></span>
      <span class="lbl" title="${esc(p.name)}">${esc(p.name)}</span><span class="count">${fmt(p.count)}</span>
      ${p.archived ? '' : `<button class="star ${isMain ? 'on' : ''}" data-star="${p.id}" title="${isMain ? 'Main project — new images are added here. Click to stop.' : 'Make main project: new images are added to it automatically'}">${isMain ? '★' : '☆'}</button>`}
      <button class="mini more" data-pmenu="${p.id}" title="Rename / archive / delete">⋯</button></div>`;
}
async function projectListClick(e) {
  if (e.target.closest('[data-arch-toggle]')) { prefs.showArchived = !prefs.showArchived; savePrefs(); renderSidebar(); return; }
  const star = e.target.closest('[data-star]');
  if (star) { e.stopPropagation(); const pid = +star.dataset.star; setMainProject(S.mainProject === pid ? null : pid); return; }
  const colorDot = e.target.closest('[data-color]');
  if (colorDot) {
    e.stopPropagation();
    const pid = +colorDot.dataset.color;
    const inp = document.createElement('input');
    inp.type = 'color';
    inp.value = S.lib.projects.find(p => p.id === pid)?.color || '#8b7cf6';
    inp.style.position = 'fixed'; inp.style.opacity = '0'; inp.style.left = e.clientX + 'px'; inp.style.top = e.clientY + 'px';
    document.body.appendChild(inp);
    inp.addEventListener('change', async () => {
      await api.post('/api/projects/update', { id: pid, color: inp.value });
      inp.remove(); await loadLibrary(); repaint(); renderPanel();
    });
    inp.addEventListener('blur', () => setTimeout(() => inp.remove(), 300));
    inp.click();
    return;
  }
  const menu = e.target.closest('[data-pmenu]');
  if (menu) { e.stopPropagation(); projectMenu(+menu.dataset.pmenu); return; }
  const b = e.target.closest('[data-project]');
  if (b) setFilter('project', b.dataset.project);
}
$('#projectList').addEventListener('click', projectListClick);
$('#archivedList').addEventListener('click', projectListClick);
$('#newProject').onclick = async () => {
  const name = prompt('New project name');
  if (!name || !name.trim()) return;
  try { await createProject(name.trim()); toast(`Project “${name.trim()}” created`); } catch (e) { toast(e.message, true); }
};
async function projectMenu(pid) {
  const p = S.lib.projects.find(x => x.id === pid);
  if (!p) return;
  openModal(`<div class="m-head">Project “${esc(p.name)}”</div>
    <div class="m-body"><div class="m-path"><input id="pName" value="${esc(p.name)}"></div>
    <div class="fs-info">${fmt(p.count)} images · ${fmt(p.notes)} notes.<br>
      <b>Archiving</b> hides the project from the project lists and pickers. Its images, tags and notes stay as they are.<br>
      <b>Deleting</b> removes the grouping and its notes. No image files are touched.</div></div>
    <div class="m-foot"><button class="btn danger" id="pDel">Delete project</button>
      <button class="btn" id="pArch">${p.archived ? 'Unarchive' : 'Archive'}</button><span class="spacer"></span>
      <button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="pSave">Rename</button></div>`);
  const save = async () => {
    const name = $('#pName').value.trim();
    if (name && name !== p.name) await api.post('/api/projects/update', { id: pid, name }).catch(e => toast(e.message, true));
    closeModal(); await loadLibrary(); renderActiveFilters(); renderPanel();
  };
  $('#pSave').onclick = save;
  $('#pArch').onclick = async () => {
    await setArchived(pid, !p.archived);
    closeModal();
  };
  $('#pName').addEventListener('keydown', e => { if (e.key === 'Enter') save(); });
  $('#pDel').onclick = async () => {
    if (!confirm(`Delete project “${p.name}”${p.notes ? ` and its ${p.notes} note${p.notes > 1 ? 's' : ''}` : ''}? Images stay where they are.`)) return;
    await api.post('/api/projects/delete', { id: pid });
    for (const [id, pj] of S.projects) { const n = pj.filter(x => x !== pid); if (n.length) S.projects.set(id, n); else S.projects.delete(id); }
    if (S.mainProject === pid) { S.mainProject = null; renderMainPill(); }
    if (prefs.filter.project === String(pid)) { prefs.filter.project = ''; savePrefs(); loadImages({ keep: true }); }
    closeModal(); await loadLibrary(); repaint(); renderPanel(); renderProjectHeader(false);
  };
  setTimeout(() => $('#pName').select(), 0);
}

$('#hideRejected').addEventListener('change', e => { prefs.hideRejected = e.target.checked; savePrefs(); loadImages(); });
$('#recursive').addEventListener('change', e => { prefs.recursive = e.target.checked; savePrefs(); if (prefs.filter.dir) loadImages(); });
$('#rescanAll').onclick = async () => { await api.post('/api/scan', {}); toast('Rescanning folders…'); poll(); };
$('#addFolder').onclick = () => addFolderDialog();

function buildTree() {
  const sep = S.state?.sep || '/';
  const roots = S.lib.folders.map(f => ({ path: f.path, name: f.path.split(/[\\/]/).filter(Boolean).pop() || f.path, id: f.id, children: new Map(), count: 0, root: true }));
  for (const [dir, n] of S.lib.dirs) {
    const root = roots.find(r => dir === r.path || dir.startsWith(r.path.endsWith(sep) ? r.path : r.path + sep));
    if (!root) continue;
    root.count += n;
    if (dir === root.path) continue;
    const rel = dir.slice(root.path.length).replace(/^[\\/]+/, '');
    let node = root, acc = root.path;
    for (const part of rel.split(sep)) {
      acc = acc.endsWith(sep) ? acc + part : acc + sep + part;
      let ch = node.children.get(part);
      if (!ch) { ch = { path: acc, name: part, children: new Map(), count: 0 }; node.children.set(part, ch); }
      ch.count += n;
      node = ch;
    }
  }
  return roots;
}

function renderTree() {
  const roots = buildTree();
  const f = prefs.filter;
  const out = [];
  const walk = (node, depth) => {
    const kids = [...node.children.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    const open = prefs.expanded[node.path] ?? (node.root && kids.length < 40);
    out.push(`<div class="tree-row ${node.root ? 'root' : ''} ${f.dir === node.path ? 'active' : ''}" data-dir="${esc(node.path)}" style="padding-left:${6 + depth * 14}px" title="${esc(node.path)}">
      <span class="tw" data-tw="${esc(node.path)}">${kids.length ? (open ? '▾' : '▸') : ''}</span>
      <span class="lbl">${esc(node.name)}</span><span class="count">${fmt(node.count)}</span>
      ${node.root ? `<button class="mini more" data-rescan="${node.id}" title="Rescan">⟳</button><button class="mini more" data-remove="${node.id}" title="Remove from library">×</button>` : ''}</div>`);
    if (open) kids.forEach(k => walk(k, depth + 1));
  };
  roots.forEach(r => walk(r, 0));
  $('#folderTree').innerHTML = out.join('') || `<div class="empty-note">No folders yet.</div>`;
}

$('#folderTree').addEventListener('click', async e => {
  const tw = e.target.closest('[data-tw]');
  if (tw && tw.textContent) {
    const p = tw.dataset.tw;
    const cur = prefs.expanded[p] ?? (tw.textContent === '▾');
    prefs.expanded[p] = !cur;
    savePrefs(); renderTree(); return;
  }
  const rs = e.target.closest('[data-rescan]');
  if (rs) { await api.post('/api/scan', { folder_id: +rs.dataset.rescan }); toast('Rescanning…'); poll(); return; }
  const rm = e.target.closest('[data-remove]');
  if (rm) {
    const fo = S.lib.folders.find(x => x.id === +rm.dataset.remove);
    if (!confirm(`Remove “${fo?.path}” from the library?\n\nFiles are not deleted. Favorites, statuses and projects are remembered in case you add the folder again.`)) return;
    await api.post('/api/folders/remove', { id: +rm.dataset.remove });
    if (prefs.filter.dir && fo && prefs.filter.dir.startsWith(fo.path)) prefs.filter.dir = '';
    await loadLibrary(); loadImages(); return;
  }
  const row = e.target.closest('[data-dir]');
  if (row) setFilter('dir', row.dataset.dir);
});

// ------------------------------------------------------------------ folder browser / modal
function openModal(html) { $('#modalBox').innerHTML = html; $('#modal').classList.remove('hidden'); }
function closeModal() { $('#modal').classList.add('hidden'); $('#modalBox').innerHTML = ''; $('#modalBox').className = 'modal-box'; grid.focus({ preventScroll: true }); }
window.closeModal = closeModal;
$('#modal').addEventListener('mousedown', e => { if (e.target.id === 'modal') closeModal(); });

function folderBrowser({ title, buttons, note = '' }) {
  openModal(`<div class="m-head">${esc(title)}</div><div class="m-body">
      <div class="m-path"><button class="btn" id="fsUp" title="Parent folder">↑</button><input id="fsPath" spellcheck="false" placeholder="Type or paste a folder path and press Enter"></div>
      <div class="fs-list" id="fsList"></div><div class="fs-info" id="fsInfo"></div>${note}</div>
    <div class="m-foot"><span class="spacer"></span><button class="btn" onclick="closeModal()">Cancel</button>
      ${buttons.map((b, k) => `<button class="btn ${k === buttons.length - 1 ? 'primary' : ''}" data-b="${k}">${esc(b.label)}</button>`).join('')}</div>`);
  let cur = null;
  async function go(path) {
    try {
      const d = await api.get('/api/fs?path=' + encodeURIComponent(path || ''));
      cur = d;
      $('#fsPath').value = d.path;
      $('#fsList').innerHTML = d.dirs.map(x => `<div class="fs-row" data-p="${esc(x.path)}">📁 ${esc(x.name)}</div>`).join('') || '<div class="empty-note" style="padding:12px">No sub-folders.</div>';
      $('#fsInfo').textContent = d.path ? `${fmt(d.images)} image files directly in this folder` : 'Choose a drive';
      $('#fsUp').disabled = d.parent == null;
    } catch (e) { toast(e.message, true); }
  }
  $('#fsList').addEventListener('click', e => { const r = e.target.closest('[data-p]'); if (r) go(r.dataset.p); });
  $('#fsPath').addEventListener('keydown', e => { if (e.key === 'Enter') go($('#fsPath').value); e.stopPropagation(); });
  $('#fsUp').onclick = () => cur && cur.parent != null && go(cur.parent);
  $('#modalBox').querySelectorAll('[data-b]').forEach(btn => btn.onclick = async () => {
    const path = $('#fsPath').value.trim();
    if (!path) return toast('Choose a folder first', true);
    prefs.lastPath = path; savePrefs();
    try { await buttons[+btn.dataset.b].action(path); } catch (e) { toast(e.message, true); }
  });
  go(prefs.lastPath || '');
}

function addFolderDialog() {
  folderBrowser({
    title: 'Add a folder to the library',
    note: '<div class="fs-info">All sub-folders are included. Nothing is copied or modified.</div>',
    buttons: [{
      label: 'Add this folder', action: async path => {
        await api.post('/api/folders/add', { path });
        closeModal(); toast('Folder added — indexing…');
        await loadLibrary(); poll();
      }
    }],
  });
}
window.addFolderDialog = addFolderDialog;

function exportDialog(ids, move) {
  if (!ids.length) return;
  folderBrowser({
    title: `${move ? 'Move' : 'Copy'} ${fmt(ids.length)} image${ids.length > 1 ? 's' : ''} to…`,
    note: move ? '<div class="fs-info">Favorites, statuses and projects follow the files if the destination is inside your library.</div>' : '',
    buttons: [{
      label: move ? 'Move here' : 'Copy here', action: async path => {
        const d = await api.post('/api/export', { ids, dest: path, move });
        closeModal(); toast(`${move ? 'Moved' : 'Copied'} ${fmt(d.n)} files`);
      }
    }],
  });
}

async function trashIds(ids) {
  if (!ids.length) return;
  if (!confirm(`Move ${fmt(ids.length)} file${ids.length > 1 ? 's' : ''} to the trash / recycle bin?`)) return;
  try {
    const d = await api.post('/api/trash', { ids });
    toast(`Moved ${fmt(d.n)} files to the trash`);
    const next = S.focus;
    S.selected.clear();
    await loadImages({ keep: true });
    if (S.ids.length) { S.focus = Math.min(next, S.ids.length - 1); S.selected = new Set([S.ids[S.focus]]); selectionChanged(); }
    refreshLibrary();
  } catch (e) { toast(e.message, true); }
}

async function importDialog(path) {
  let info;
  try { info = await api.get('/api/import/breadboard' + (path ? '?path=' + encodeURIComponent(path) : '')); }
  catch (e) { return toast(e.message, true); }
  const ok = info.exists && info.tagged > 0;
  openModal(`<div class="m-head">Import from Breadboard</div><div class="m-body">
    <div class="muted" style="line-height:1.6;margin-bottom:10px">Breadboard keeps favorites and tags in its own data folder.
      AI Atelier matches them to images by file content, so add the folders you used in Breadboard first.
      <b>favorite</b> becomes a AI Atelier favorite; every other tag becomes a project with the same name. Nothing in Breadboard is changed.</div>
    <div class="m-path"><input id="bbPath" value="${esc(info.path)}" spellcheck="false"><button class="btn" id="bbCheck">Check</button></div>
    <div class="fs-info">${info.exists ? (info.tagged ? `Found ${fmt(info.tagged)} tagged images in Breadboard's data.` : 'This folder has no tags.') : 'Breadboard data not found at this location.'}
      ${ok ? `<br>Every library image (${fmt(S.lib.counts.total)}) is read once to compute its fingerprint — this can take a few minutes on large libraries.` : ''}</div>
    </div><div class="m-foot"><span class="spacer"></span><button class="btn" onclick="closeModal()">Cancel</button>
    <button class="btn primary" id="bbGo" ${ok ? '' : 'disabled'}>Import</button></div>`);
  $('#bbCheck').onclick = () => importDialog($('#bbPath').value.trim());
  $('#bbGo').onclick = async () => {
    try { await api.post('/api/import/breadboard', { path: $('#bbPath').value.trim() }); closeModal(); toast('Import started'); poll(); }
    catch (e) { toast(e.message, true); }
  };
}
$('#importBB').onclick = () => importDialog();

// ------------------------------------------------------------------ main project
function mainProj() { return S.mainProject ? PROJECT_BY_ID().get(S.mainProject) || null : null; }

function renderMainPill() {
  const p = mainProj(), pill = $('#mainPill');
  document.body.classList.toggle('has-main', !!p);
  document.body.style.setProperty('--main-color', p ? p.color : '#fbbf24');
  if (p) {
    pill.className = 'main-pill on';
    pill.innerHTML = `<span class="ring"></span>New images → <b>${esc(p.name)}</b><span class="x" data-unset title="Stop adding new images to this project">✕</span>`;
    pill.title = `Main project: every new image that appears in your folders is added to “${p.name}”. Click to change.`;
  } else {
    pill.className = 'main-pill';
    pill.innerHTML = '<span class="ring"></span>No main project';
    pill.title = 'Choose a main project — new images will then be added to it automatically';
  }
}

async function setMainProject(pid) {
  try {
    const d = await api.post('/api/main-project', { id: pid });
    S.mainProject = d.main_project;
  } catch (e) { return toast(e.message, true); }
  renderMainPill(); renderSidebar(); renderProjectHeader(false);
  const p = mainProj();
  toast(p ? `New images will be added to “${p.name}”` : 'Main project off — new images are not added to a project');
}

$('#mainPill').addEventListener('click', e => {
  if (e.target.closest('[data-unset]')) { e.stopPropagation(); setMainProject(null); return; }
  openMainPicker($('#mainPill'));
});

function openMainPicker(anchor) {
  const pop = $('#popover');
  let hl = 0, rows = [];
  pop.innerHTML = `<div class="pp-foot" style="padding:2px 4px 8px;line-height:1.5">While a main project is set, every <b>new</b> image that appears in your folders is added to it automatically.</div>
    <input placeholder="Find or create a project…" spellcheck="false"><div class="pp-list"></div>`;
  const input = $('input', pop), list = $('.pp-list', pop);
  function build() {
    const text = input.value.trim(), lc = text.toLowerCase();
    rows = text ? [] : [{ none: true }];
    for (const p of S.lib.projects) if (!p.archived && p.name.toLowerCase().includes(lc)) rows.push({ p });
    if (text && !S.lib.projects.some(p => p.name.toLowerCase() === lc)) rows.push({ create: text });
    hl = Math.min(hl, rows.length - 1);
    list.innerHTML = rows.map((r, k) => {
      const cls = `pp-row ${k === hl ? 'hl' : ''}`;
      if (r.none) return `<div class="${cls}" data-k="${k}"><span class="box ${S.mainProject ? '' : 'all'}">${S.mainProject ? '' : '✓'}</span><span class="lbl">No main project</span></div>`;
      if (r.create) return `<div class="${cls}" data-k="${k}"><span class="box">+</span><span class="lbl">Create “${esc(r.create)}” and make it main</span></div>`;
      const on = S.mainProject === r.p.id;
      return `<div class="${cls}" data-k="${k}"><span class="box ${on ? 'all' : ''}">${on ? '✓' : ''}</span><span class="dot" style="background:${esc(r.p.color)}"></span><span class="lbl">${esc(r.p.name)}</span></div>`;
    }).join('');
  }
  async function activate(k) {
    const r = rows[k];
    if (!r) return;
    closePopover();
    if (r.none) return setMainProject(null);
    const pid = r.create ? await createProject(r.create) : r.p.id;
    setMainProject(pid);
  }
  input.addEventListener('input', () => { hl = 0; build(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { hl = Math.min(rows.length - 1, hl + 1); build(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { hl = Math.max(0, hl - 1); build(); e.preventDefault(); }
    else if (e.key === 'Enter') { activate(hl); e.preventDefault(); }
    else if (e.key === 'Escape') { closePopover(); e.preventDefault(); }
    e.stopPropagation();
  });
  list.addEventListener('mousedown', e => { const row = e.target.closest('.pp-row'); if (row) { e.preventDefault(); activate(+row.dataset.k); } });
  build();
  pop.classList.remove('hidden');
  const rect = anchor.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(window.innerWidth - 310, rect.left)) + 'px';
  pop.style.top = (rect.bottom + 6) + 'px';
  setTimeout(() => input.focus(), 0);
}

async function setArchived(pid, archived) {
  try { await api.post('/api/projects/update', { id: pid, archived }); } catch (e) { return toast(e.message, true); }
  if (archived && S.mainProject === pid) { S.mainProject = null; renderMainPill(); }
  const p = PROJECT_BY_ID().get(pid);
  toast(`“${p ? p.name : 'Project'}” ${archived ? 'archived — its images stay visible' : 'restored'}`);
  await loadLibrary();
  renderProjectHeader(false);
  renderPanel();
}

// ------------------------------------------------------------------ project header
let phToken = 0;
function currentProjectId() { return /^\d+$/.test(prefs.filter.project || '') ? +prefs.filter.project : null; }

async function renderProjectHeader(fetchStats = true) {
  const el = $('#projHeader'), pid = currentProjectId();
  const p = pid ? PROJECT_BY_ID().get(pid) : null;
  if (!p) {
    el.classList.add('hidden');
    if (S.view !== 'images') setView('images');
    return;
  }
  if (fetchStats || !S.projStats || S.projStats.pid !== pid) {
    const tok = ++phToken;
    try {
      const st = await api.get(`/api/projects/${pid}/stats`);
      if (tok !== phToken) return;
      S.projStats = { pid, ...st };
    } catch { }
  }
  const st = S.projStats && S.projStats.pid === pid ? S.projStats : null;
  const isMain = S.mainProject === pid;
  const stats = st ? [`<span>${fmt(st.total)} image${st.total === 1 ? '' : 's'}</span>`, st.fav ? `<span style="color:var(--fav)">♥ <span style="color:var(--muted)">${fmt(st.fav)}</span></span>` : '']
    .concat(S.statuses.filter(s => s.code && st.status[s.code]).map(s => `<span title="${esc(s.label)}"><i class="dot" style="background:${s.color}"></i>${fmt(st.status[s.code])} ${esc(SHORT[s.code].toLowerCase())}</span>`)).join('') : '';
  el.innerHTML = `<div class="ph-row"><span class="ph-dot" style="background:${esc(p.color)}"></span>
      <span class="ph-name" title="${esc(p.name)}">${esc(p.name)}</span>
      ${p.archived ? '<span class="archived-banner">Archived</span>' : ''}
      <span class="ph-stats">${stats}</span><span class="spacer"></span>
      ${p.archived ? '<button class="btn small" data-ph="unarchive">Unarchive</button>'
        : `<button class="btn small ${isMain ? 'main-on' : ''}" data-ph="main" title="${isMain ? 'New images are added to this project automatically. Click to stop.' : 'Add every new image to this project automatically'}">${isMain ? '★ Main project' : '☆ Make main project'}</button>`}
      <button class="btn small ghost" data-ph="menu" title="Rename, archive or delete">⋯</button>
      <button class="btn small ghost" data-ph="close" title="Leave this project (show all images)">✕</button></div>
    <div class="ph-tabs"><button class="ph-tab ${S.view === 'images' ? 'on' : ''}" data-ph="images">Images<span class="n">${st ? fmt(st.total) : ''}</span></button>
      <button class="ph-tab ${S.view === 'notes' ? 'on' : ''}" data-ph="notes">Notes<span class="n">${p.notes || ''}</span></button></div>`;
  el.classList.remove('hidden');
}

$('#projHeader').addEventListener('click', e => {
  const b = e.target.closest('[data-ph]');
  if (!b) return;
  const pid = currentProjectId();
  switch (b.dataset.ph) {
    case 'main': setMainProject(S.mainProject === pid ? null : pid); break;
    case 'unarchive': setArchived(pid, false); break;
    case 'menu': projectMenu(pid); break;
    case 'close': setFilter('project', ''); break;
    case 'images': setView('images'); break;
    case 'notes': setView('notes'); break;
  }
});

function setView(v) {
  if (v === S.view) { if (v === 'notes') openNotes(currentProjectId()); return; }
  if (S.view === 'notes') flushNote();
  S.view = v;
  document.body.classList.toggle('notes-mode', v === 'notes');
  if (v === 'notes' && S.viewer) closeViewer();
  $('#notes').classList.toggle('hidden', v !== 'notes');
  $('#projHeader').querySelectorAll('.ph-tab').forEach(t => t.classList.toggle('on', t.dataset.ph === v));
  if (v === 'notes') openNotes(currentProjectId());
  else grid.focus({ preventScroll: true });
}

// ------------------------------------------------------------------ markdown
function mdUrlOk(u) { return /^(https?:|image:|\/)/i.test(u); }
function mdImg(alt, url) {
  const m = url.match(/^image:(\d+)$/);
  if (m) return `<img class="n-img" src="/thumb/${m[1]}" data-img="${m[1]}" alt="${alt}" title="${alt || 'Open full size'}">`;
  if (mdUrlOk(url)) return `<img class="n-img" src="${url}" alt="${alt}">`;
  // an image that lives in another app (comix:…) or can't be shown: its alt text
  return `<span class="n-imgchip" title="${esc(otherImageTitle(url))}">🖼 ${alt || 'image'}</span>`;
}
function otherImageTitle(url) {
  return /^comix:/i.test(url) ? 'Image from Comix Assembly — open the note there to see it' : 'Image that AI Atelier can’t show: ' + url;
}
function mdInline(src) {
  const codes = [];
  let s = src.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
  s = esc(s);
  s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, url) => mdImg(alt, url));
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, t, url) => mdUrlOk(url) ? `<a href="${url}" target="_blank" rel="noopener">${t}</a>` : t);
  s = s.replace(/(^|\s)(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/~~([^~]+)~~/g, '<del>$1</del>')
    .replace(/==([^=]+)==/g, '<mark>$1</mark>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[+i])}</code>`);
}
function md(src, tasks = true) {
  const lines = String(src || '').replace(/\r/g, '').split('\n');
  const out = [];
  let para = [], list = null, i = 0, m;
  const flushPara = () => { if (para.length) { out.push('<p>' + para.map(mdInline).join('<br>') + '</p>'); para = []; } };
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  while (i < lines.length) {
    const line = lines[i];
    if ((m = line.match(/^\s*```\s*([\w-]*)/))) {
      flushPara(); closeList();
      const lang = m[1], buf = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      out.push(`<pre>${lang ? `<span class="lang">${esc(lang)}</span>` : ''}<button class="mini cp" data-copy title="Copy">⧉</button><code>${esc(buf.join('\n'))}</code></pre>`);
      continue;
    }
    if (!line.trim()) { flushPara(); closeList(); i++; continue; }
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { flushPara(); closeList(); out.push(`<h${m[1].length}>${mdInline(m[2])}</h${m[1].length}>`); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flushPara(); closeList(); out.push('<hr>'); i++; continue; }
    if ((m = line.match(/^>\s?(.*)$/))) {
      flushPara(); closeList();
      const buf = [m[1]];
      i++;
      while (i < lines.length && (m = lines[i].match(/^>\s?(.*)$/))) { buf.push(m[1]); i++; }
      out.push('<blockquote>' + md(buf.join('\n'), false) + '</blockquote>');
      continue;
    }
    if ((m = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/))) {
      flushPara();
      const type = /\d/.test(m[2]) ? 'ol' : 'ul';
      if (list !== type) { closeList(); out.push(`<${type}>`); list = type; }
      const indent = Math.floor(m[1].replace(/\t/g, '  ').length / 2);
      const style = indent ? ` style="margin-left:${indent * 1.4}em"` : '';
      const t = m[3].match(/^\[([ xX])\]\s*(.*)$/);
      if (t && type === 'ul') {
        const done = t[1] !== ' ';
        out.push(`<li class="task ${done ? 'done' : ''}"${style}><input type="checkbox" ${tasks ? `data-line="${i}"` : 'disabled'} ${done ? 'checked' : ''}><span>${mdInline(t[2])}</span></li>`);
      } else out.push(`<li${style}>${mdInline(m[3])}</li>`);
      i++;
      continue;
    }
    closeList();
    para.push(line);
    i++;
  }
  flushPara(); closeList();
  return out.join('');
}

// ------------------------------------------------------------------ notes
const N = { pid: null, list: [], cur: null, dirty: false, saving: null, q: '', ed: null, conflict: null };
const NOTE_MODES = { live: 'Live preview', source: 'Source', split: 'Split', read: 'Reading' };
const notesEl = $('#notes');

async function openNotes(pid) {
  if (!pid) return;
  if (N.pid !== pid) { await flushNote(); N.pid = pid; N.cur = null; N.q = ''; }
  notesEl.innerHTML = `<div class="n-list"><div class="n-list-top">
      <button class="btn primary" data-n="new">＋ New note</button>
      <input data-n="q" placeholder="Search this project's notes…" spellcheck="false" value="${esc(N.q)}"></div>
      <div class="n-items"></div></div><div class="n-ed"></div>`;
  await loadNoteList();
  if (N.cur && N.list.some(n => n.id === N.cur.id)) renderEditor();
  else if (N.list.length) await selectNote(N.list[0].id);
  else renderEditor();
}

async function loadNoteList() {
  if (!N.pid) return;
  try { N.list = await api.get(`/api/projects/${N.pid}/notes` + (N.q ? '?q=' + encodeURIComponent(N.q) : '')); }
  catch (e) { toast(e.message, true); N.list = []; }
  renderNoteList();
}

function renderNoteList() {
  const box = $('.n-items', notesEl);
  if (!box) return;
  box.innerHTML = N.list.map(n => `<div class="n-item ${N.cur && N.cur.id === n.id ? 'on' : ''}" data-note="${n.id}">
      <div class="t">${n.pinned ? '<span title="Pinned">📌</span>' : ''}<span>${esc(n.title || 'Untitled note')}</span></div>
      <div class="s">${esc((n.snippet || '').replace(/[#>*`\[\]!-]/g, ' ').replace(/\s+/g, ' ').trim()) || '<i>Empty</i>'}</div>
      <div class="d">${new Date(n.updated * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</div></div>`).join('')
    || `<div class="empty-note" style="padding:12px">${N.q ? 'No notes match.' : 'No notes yet.'}</div>`;
}

async function selectNote(id) {
  await flushNote();
  try { N.cur = await api.get('/api/notes/' + id); } catch (e) { return toast(e.message, true); }
  N.dirty = false; N.conflict = null;
  renderNoteList();
  renderEditor();
}

const TOOLS = [['h1', 'H1', 'Heading'], ['h2', 'H2', 'Sub-heading'], ['bold', '<b>B</b>', 'Bold (Ctrl+B)'], ['italic', '<i>I</i>', 'Italic (Ctrl+I)'],
  ['strike', '<s>S</s>', 'Strikethrough'], ['mark', '<mark style="background:#5b4d00;color:#fff">H</mark>', 'Highlight'], '|',
  ['ul', '•', 'Bullet list'], ['ol', '1.', 'Numbered list'], ['task', '☐', 'Checklist'], ['quote', '❝', 'Quote'],
  ['code', '&lt;/&gt;', 'Code / prompt block'], ['link', '🔗', 'Link (Ctrl+K)'], ['hr', '―', 'Divider']];

function renderEditor() {
  const ed = $('.n-ed', notesEl);
  if (!ed) return;
  if (N.ed) { N.ed.destroy(); N.ed = null; }
  const p = PROJECT_BY_ID().get(N.pid);
  if (!N.cur) {
    ed.innerHTML = `<div class="n-empty"><h2>Notes for “${esc(p ? p.name : '')}”</h2>
      <div>Collect ideas, prompt drafts, character concepts and to-dos for this project.<br>
      Notes use Markdown with a live preview and save automatically. They can include checklists and images from your library.</div>
      <button class="btn primary" data-n="new">＋ Write the first note</button></div>`;
    return;
  }
  const mode = NOTE_MODES[prefs.noteMode] ? prefs.noteMode : 'live';
  ed.innerHTML = `<div class="n-head"><input class="n-title" placeholder="Untitled note" value="${esc(N.cur.title)}" spellcheck="false">
      <span class="n-saved"></span>
      <span class="n-modes">${Object.entries(NOTE_MODES).map(([m, l]) => `<button class="tb ${mode === m ? 'on' : ''}" data-mode="${m}" title="${l}">${l}</button>`).join('')}</span>
      <span class="sep" style="width:1px;height:18px;background:var(--line);margin:0 4px"></span>
      <button class="tb ${N.cur.pinned ? 'on' : ''}" data-n="pin" title="Pin to the top of the list">📌</button>
      <button class="tb" data-n="delete" title="Delete note">🗑</button></div>
    <div class="n-tools">${TOOLS.map(t => t === '|' ? '<span class="sep"></span>' : `<button class="tb" data-md="${t[0]}" title="${t[2]}">${t[1]}</button>`).join('')}
      <span class="sep"></span>
      <button class="tb" data-n="pick-images" title="Choose images from your library to insert (Ctrl+Shift+P)">🖼 Image…</button>
      <button class="tb" data-n="ins-images" title="Insert the images currently selected in the Images tab">＋ Selected images</button>
      <button class="tb" data-n="ins-prompt" title="Insert the prompt and settings of the selected image">＋ Prompt</button></div>
    <div class="n-conflict"></div>
    <div class="n-body ${mode}"><div class="n-cm"></div><div class="n-preview md"></div></div>
    <div class="n-foot"><span class="wc"></span><span>Created ${new Date(N.cur.created * 1000).toLocaleDateString()}</span>
      <span class="spacer" style="flex:1"></span><span>Ctrl+B bold · Ctrl+I italic · Ctrl+K link · Ctrl+Z undo</span></div>`;
  N.ed = NoteEditor.create($('.n-cm', ed), {
    doc: N.cur.body,
    mode: mode === 'live' ? 'live' : 'source',
    placeholder: 'Start writing…  # heading, **bold**, - [ ] task, ```prompt block',
    resolveImage: url => {
      const m = /^image:(\d+)$/.exec(url);
      if (m) return { src: `/thumb/${m[1]}`, id: m[1] };
      if (/^https?:/i.test(url)) return { src: url };
      return /^[a-z][\w+.-]*:/i.test(url) ? { text: 'image', title: otherImageTitle(url) } : null;
    },
    onOpenImage: id => window.open('/file/' + id, '_blank'),
    onChange: doc => { N.cur.body = doc; markDirty(); schedulePreview(); },
    onSave: () => saveNote(),
  });
  updatePreview();
  updateWordCount();
  showConflict();
  setSaved(N.conflict ? 'Not saved' : N.dirty ? 'Unsaved' : 'Saved');
  $('.n-title', ed).addEventListener('input', e => {
    N.cur.title = e.target.value; markDirty();
    const item = notesEl.querySelector(`.n-item[data-note="${N.cur.id}"] .t span:last-child`);
    if (item) item.textContent = N.cur.title || 'Untitled note';
  });
  $('.n-title', ed).addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); N.ed.focus(); } });
}

function setSaved(t) { const el = $('.n-saved', notesEl); if (el) el.textContent = t; }
function updateWordCount() {
  const el = $('.wc', notesEl);
  if (el && N.cur) { const w = (N.cur.body.match(/\S+/g) || []).length; el.textContent = `${fmt(w)} word${w === 1 ? '' : 's'}`; }
}
function updatePreview() {
  const pv = $('.n-preview', notesEl);
  if (!pv || !N.cur || !['split', 'read'].includes(prefs.noteMode)) return;
  pv.innerHTML = md(N.cur.body) || '<p class="muted">Nothing here yet.</p>';
}
const schedulePreview = debounce(() => { updatePreview(); updateWordCount(); }, 120);
const scheduleSave = debounce(() => saveNote(), 700);
function markDirty() { N.dirty = true; setSaved('Unsaved…'); if (!N.conflict) scheduleSave(); }

async function saveNote(keepalive = false, force = false) {
  if (!N.cur || (!N.dirty && !force) || (N.conflict && !force)) return;
  // base_updated lets the server refuse the save if Posting Organizer changed the note meanwhile
  const body = { id: N.cur.id, title: N.cur.title, body: N.cur.body, base_updated: N.cur.updated, force };
  N.dirty = false;
  if (keepalive) {
    try { fetch('/api/notes/update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: true }); } catch { }
    return;
  }
  setSaved('Saving…');
  try {
    const r = await api.post('/api/notes/update', body);
    if (N.cur && N.cur.id === body.id && r.updated) N.cur.updated = r.updated;
    if (N.conflict) { N.conflict = null; showConflict(); }
    setSaved('Saved ' + new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    const item = N.list.find(n => n.id === body.id);
    if (item) { item.title = body.title; item.snippet = body.body.slice(0, 160); item.updated = Date.now() / 1000; renderNoteList(); }
  } catch (e) {
    N.dirty = true;
    if (e.status === 409) { N.conflict = e.data.note; showConflict(); setSaved('Not saved'); return; }
    setSaved('Not saved!');
    toast('Saving the note failed: ' + e.message, true);
  }
}
async function flushNote(keepalive = false) { if (N.dirty && !N.conflict) await saveNote(keepalive); }

function showConflict() {
  const slot = $('.n-conflict', notesEl);
  if (!slot) return;
  slot.innerHTML = N.conflict ? `<div class="conflict">⚠ This note was changed in another app (Posting Organizer or Comix Assembly) while you were editing it here.
      <span class="spacer" style="flex:1"></span><button class="btn small" data-conflict="theirs">Load their version</button>
      <button class="btn small" data-conflict="mine">Keep mine (overwrite)</button></div>` : '';
}

// Posting Organizer can edit the same notes: pick up its changes while this app is open
async function notesChangedElsewhere() {
  if (S.view !== 'notes' || !N.pid) return;
  await loadNoteList();
  if (!N.cur) return;
  let fresh;
  try { fresh = await api.get('/api/notes/' + N.cur.id); }
  catch { N.cur = null; N.dirty = false; renderEditor(); toast('This note was deleted in another app', true); return; }
  if (Math.abs(fresh.updated - N.cur.updated) < 1e-6) return;
  if (!N.dirty) { N.cur = fresh; renderNoteList(); renderEditor(); toast('Note updated from another app'); }
  else { N.conflict = fresh; showConflict(); setSaved('Not saved'); }
}

function mdAction(kind) {
  const e = N.ed;
  if (!e) return;
  switch (kind) {
    case 'bold': e.wrap('**'); break;
    case 'italic': e.wrap('*'); break;
    case 'strike': e.wrap('~~'); break;
    case 'mark': e.wrap('=='); break;
    case 'code': {
      const sel = e.view.state.sliceDoc(e.view.state.selection.main.from, e.view.state.selection.main.to);
      if (sel && !sel.includes('\n')) e.wrap('`');
      else e.insertBlock('```prompt\n' + sel + '\n```\n');
      break;
    }
    case 'link': e.link(); break;
    case 'hr': e.insertBlock('\n---\n'); break;
    case 'h1': e.prefixLines('# '); break;
    case 'h2': e.prefixLines('## '); break;
    case 'ul': e.prefixLines('- '); break;
    case 'ol': e.prefixLines('1.'); break;
    case 'task': e.prefixLines('- [ ] '); break;
    case 'quote': e.prefixLines('> '); break;
  }
}

notesEl.addEventListener('click', async e => {
  const cf = e.target.closest('[data-conflict]');
  if (cf) {
    if (cf.dataset.conflict === 'mine') await saveNote(false, true);
    else { N.cur = N.conflict; N.conflict = null; N.dirty = false; renderNoteList(); renderEditor(); }
    return;
  }
  const item = e.target.closest('[data-note]');
  if (item) { selectNote(+item.dataset.note); return; }
  const tool = e.target.closest('[data-md]');
  if (tool) { mdAction(tool.dataset.md); return; }
  const mode = e.target.closest('[data-mode]');
  if (mode) {
    prefs.noteMode = mode.dataset.mode; savePrefs();
    const body = $('.n-body', notesEl);
    body.className = 'n-body ' + prefs.noteMode;
    notesEl.querySelectorAll('[data-mode]').forEach(b => b.classList.toggle('on', b === mode));
    if (N.ed) { N.ed.setMode(prefs.noteMode === 'live' ? 'live' : 'source'); if (prefs.noteMode !== 'read') N.ed.focus(); }
    updatePreview();
    return;
  }
  const cb = e.target.closest('input[type=checkbox][data-line]');
  if (cb) {
    const lines = N.cur.body.split('\n'), k = +cb.dataset.line;
    const next = lines[k].replace(/\[([ xX])\]/, (_, c) => c === ' ' ? '[x]' : '[ ]');
    if (N.ed) N.ed.setLine(k, next);
    return;
  }
  const img = e.target.closest('img[data-img]');
  if (img) { window.open('/file/' + img.dataset.img, '_blank'); return; }
  const cp = e.target.closest('[data-copy]');
  if (cp) { copyText(cp.parentElement.querySelector('code').textContent, 'Copied'); return; }
  const btn = e.target.closest('[data-n]');
  if (!btn) return;
  switch (btn.dataset.n) {
    case 'new': {
      await flushNote();
      try {
        const d = await api.post('/api/notes/create', { project_id: N.pid, title: '' });
        N.q = ''; const q = $('[data-n="q"]', notesEl); if (q) q.value = '';
        await loadNoteList(); await selectNote(d.id); loadLibrary().then(() => renderProjectHeader(false));
        const t = $('.n-title', notesEl); if (t) t.focus();
      } catch (err) { toast(err.message, true); }
      break;
    }
    case 'delete':
      if (!N.cur || !confirm(`Delete the note “${N.cur.title || 'Untitled note'}”? This can't be undone.`)) return;
      await api.post('/api/notes/delete', { id: N.cur.id });
      N.cur = null; N.dirty = false;
      await loadNoteList();
      if (N.list.length) await selectNote(N.list[0].id); else renderEditor();
      loadLibrary().then(() => renderProjectHeader(false));
      break;
    case 'pin':
      await flushNote();
      N.cur.pinned = !N.cur.pinned;
      await api.post('/api/notes/update', { id: N.cur.id, pinned: N.cur.pinned });
      btn.classList.toggle('on', N.cur.pinned);
      await loadNoteList();
      break;
    case 'pick-images': pickNoteImages(); break;
    case 'ins-images': {
      const ids = S.selected.size ? [...S.selected] : (S.focus >= 0 ? [S.ids[S.focus]] : []);
      if (!ids.length) return toast('Select images in the Images tab first', true);
      if (ids.length > 60) return toast('That is a lot of images — select 60 or fewer', true);
      N.ed && N.ed.insert(ids.map(id => `![](image:${id})`).join(' ') + '\n');
      break;
    }
    case 'ins-prompt': {
      const id = S.focus >= 0 ? S.ids[S.focus] : (S.selected.size ? [...S.selected][0] : null);
      if (id == null) return toast('Select an image in the Images tab first', true);
      const d = await getDetail(id);
      if (!d.record) return toast('That image has no prompt metadata', true);
      N.ed && N.ed.insertBlock(`![${d.name}](image:${id})\n\`\`\`prompt\n${recordText(d)}\n\`\`\`\n`);
      break;
    }
  }
});
notesEl.addEventListener('input', debounce(e => {
  if (e.target.dataset && e.target.dataset.n === 'q') { N.q = e.target.value.trim(); loadNoteList(); }
}, 250));

// ------------------------------------------------------------------ image picker for notes
// Like Comix Assembly's panel picker: filter by project / status / favorites / search, click an image
// to insert it, Ctrl- or Shift-click to choose several.
const PK = { project: null, status: '', fav: false, q: '', size: 150, ids: [], shown: 0, sel: [], seq: 0 };
async function pickNoteImages() {
  if (!N.ed || !N.cur) return;
  if (PK.project === null || (PK.pid !== N.pid)) { PK.project = String(N.pid); PK.pid = N.pid; }
  PK.sel = [];
  const projects = S.lib.projects.filter(p => !p.archived || String(p.id) === PK.project);
  openModal(`<div class="m-head">Insert images into “${esc(N.cur.title || 'Untitled note')}”</div>
    <div class="pk-bar">
      <select id="pkProject"><option value="">All images</option><option value="none">Not in a project</option>
        ${projects.map(p => `<option value="${p.id}">${esc(p.name)} (${fmt(p.count)})</option>`).join('')}</select>
      <select id="pkStatus"><option value="">Any status</option>
        ${S.statuses.map(st => `<option value="${st.code ? st.code : 'unsorted'}">${esc(st.code ? st.label : 'No status')}</option>`).join('')}</select>
      <button class="tb ${PK.fav ? 'on' : ''}" id="pkFav" title="Favorites only">★</button>
      <input id="pkQ" placeholder="Search prompts, names…" spellcheck="false" value="${esc(PK.q)}">
      <input id="pkSize" type="range" min="90" max="280" step="10" value="${PK.size}" title="Thumbnail size">
    </div>
    <div class="m-body pk-grid" id="pkGrid"></div>
    <div class="m-foot"><span class="muted" id="pkInfo" style="margin-right:auto"></span>
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn primary" id="pkInsert" disabled>Insert</button></div>`);
  $('#modalBox').classList.add('pk-box');
  $('#pkProject').value = PK.project; $('#pkStatus').value = PK.status;
  const grid = $('#pkGrid');
  grid.style.setProperty('--pk', PK.size + 'px');
  const reload = () => pickerLoad();
  $('#pkProject').addEventListener('change', e => { PK.project = e.target.value; reload(); });
  $('#pkStatus').addEventListener('change', e => { PK.status = e.target.value; reload(); });
  $('#pkFav').addEventListener('click', e => { PK.fav = !PK.fav; e.currentTarget.classList.toggle('on', PK.fav); reload(); });
  $('#pkQ').addEventListener('input', debounce(e => { PK.q = e.target.value.trim(); reload(); }, 250));
  $('#pkQ').addEventListener('keydown', e => e.stopPropagation());
  $('#pkSize').addEventListener('input', e => { PK.size = +e.target.value; grid.style.setProperty('--pk', PK.size + 'px'); });
  $('#pkInsert').addEventListener('click', () => pickerInsert(PK.sel));
  grid.addEventListener('scroll', () => { if (grid.scrollTop + grid.clientHeight > grid.scrollHeight - 400) pickerMore(); });
  grid.addEventListener('click', e => {
    const t = e.target.closest('[data-pk]');
    if (!t) return;
    const id = +t.dataset.pk;
    if (e.ctrlKey || e.metaKey || e.shiftKey || PK.sel.length) {
      if (e.shiftKey && PK.sel.length) {          // range from the last chosen image
        const a = PK.ids.indexOf(PK.sel[PK.sel.length - 1]), b = PK.ids.indexOf(id);
        for (let i = Math.min(a, b); i <= Math.max(a, b); i++) if (!PK.sel.includes(PK.ids[i])) PK.sel.push(PK.ids[i]);
      } else {
        const k = PK.sel.indexOf(id);
        if (k >= 0) PK.sel.splice(k, 1); else PK.sel.push(id);
      }
      pickerMarks();
    } else pickerInsert([id]);
  });
  pickerLoad();
  setTimeout(() => $('#pkQ') && $('#pkQ').focus(), 30);
}
async function pickerLoad() {
  const seq = ++PK.seq;
  const p = new URLSearchParams({ q: PK.q, status: PK.status, project: PK.project, fav: PK.fav ? '1' : '0', sort: 'new', recursive: '1' });
  let d;
  try { d = await api.get('/api/images?' + p); } catch (e) { return toast(e.message, true); }
  if (seq !== PK.seq || !$('#pkGrid')) return;
  PK.ids = d.ids; PK.shown = 0;
  $('#pkGrid').innerHTML = PK.ids.length ? '' : '<div class="empty-note" style="padding:20px">No images match.</div>';
  $('#pkGrid').scrollTop = 0;
  pickerMore(); pickerMarks();
}
function pickerMore() {
  const grid = $('#pkGrid');
  if (!grid || PK.shown >= PK.ids.length) return;
  const next = PK.ids.slice(PK.shown, PK.shown + 120);
  PK.shown += next.length;
  grid.insertAdjacentHTML('beforeend', next.map(id =>
    `<div class="pk-t" data-pk="${id}"><img loading="lazy" src="/thumb/${id}" alt=""><b></b></div>`).join(''));
  pickerMarks();
}
function pickerMarks() {
  document.querySelectorAll('#pkGrid [data-pk]').forEach(t => {
    const k = PK.sel.indexOf(+t.dataset.pk);
    t.classList.toggle('on', k >= 0);
    t.querySelector('b').textContent = k >= 0 ? k + 1 : '';
  });
  const btn = $('#pkInsert');
  if (btn) { btn.disabled = !PK.sel.length; btn.textContent = PK.sel.length > 1 ? `Insert ${PK.sel.length} images` : 'Insert'; }
  const info = $('#pkInfo');
  if (info) info.textContent = `${fmt(PK.ids.length)} image${PK.ids.length === 1 ? '' : 's'} · click to insert, Ctrl+click to choose several`;
}
function pickerInsert(ids) {
  if (!ids.length || !N.ed) return;
  closeModal();
  N.ed.insert(ids.map(id => `![](image:${id})`).join(' ') + ' ');
}

// ------------------------------------------------------------------ Android: back button, drawers
// The app calls this for the system back gesture; false = nothing left to close, leave the app.
window.androidBack = () => {
  if (!$('#modal').classList.contains('hidden')) { closeModal(); return true; }
  if (!$('#popover').classList.contains('hidden')) { closePopover(); return true; }
  if (document.body.classList.contains('side-open')) { document.body.classList.remove('side-open'); return true; }
  if (S.viewer) { closeViewer(); return true; }
  if (S.selected.size > 1 || touchSelect) { S.selected.clear(); touchSelect = false; selectionChanged(); return true; }
  if (document.body.classList.contains('panel-open')) { document.body.classList.remove('panel-open'); return true; }
  if (S.view === 'notes') { setView('images'); return true; }
  if (prefs.filter.project || prefs.filter.q || prefs.filter.status || prefs.filter.dir || prefs.filter.fav || prefs.filter.model) {
    prefs.filter = { ...DEFAULT_PREFS.filter }; savePrefs();
    $('#q').value = ''; S.view = 'images'; $('#notes').classList.add('hidden'); document.body.classList.remove('notes-mode');
    loadLibrary(); loadImages(); return true;
  }
  return false;
};
window.androidResume = () => { if (typeof poll === 'function') poll(); };
$('#menuBtn').onclick = () => document.body.classList.toggle('side-open');
$('#sidebar').addEventListener('click', e => {
  // on narrow screens the sidebar is a drawer: close it once a filter was picked
  if (e.target.closest('.side-item, [data-st], [data-pid], [data-dir], #favToggle')) document.body.classList.remove('side-open');
});
document.addEventListener('click', e => {
  if (document.body.classList.contains('side-open') && !e.target.closest('#sidebar, #menuBtn')) document.body.classList.remove('side-open');
}, true);

// ------------------------------------------------------------------ top bar controls
const sortSel = $('#sort');
sortSel.value = prefs.sort;
sortSel.addEventListener('change', () => {
  prefs.sort = sortSel.value;
  if (prefs.sort === 'random') S.seed = Math.floor(Math.random() * 1e9);
  savePrefs(); loadImages();
});
const tileSize = $('#tileSize');
tileSize.value = prefs.tile;
tileSize.addEventListener('input', () => {
  const anchor = S.focus >= 0 ? S.focus : firstVisibleIndex();
  prefs.tile = +tileSize.value; savePrefs();
  layout();
  if (anchor >= 0) { grid.scrollTop = PAD_TOP + Math.floor(anchor / G.cols) * G.rowH - (S.focus >= 0 ? grid.clientHeight / 3 : 0); }
  repaint();
});
function setPanel(on) {
  prefs.panel = on; savePrefs();
  document.body.classList.toggle('no-panel', !on);
  if (on) renderPanel();
}
$('#togglePanel').onclick = () => setPanel(!prefs.panel);

// ------------------------------------------------------------------ status bar & polling
function updateStatusbar() {
  $('#sbCount').textContent = `${fmt(S.ids.length)} image${S.ids.length === 1 ? '' : 's'}` + (S.queryMs != null ? ` · ${S.queryMs} ms` : '');
  $('#sbSel').textContent = S.selected.size > 1 ? `${fmt(S.selected.size)} selected` : '';
  $('#sbHint').textContent = S.stale ? 'Some images may no longer match the filter — press R to refresh' : '';
  const st = S.state;
  if (!st) return;
  const sc = st.scan;
  $('#sbScan').textContent = sc.running ? `Indexing: ${sc.phase}${sc.total ? ` ${fmt(sc.done)} / ${fmt(sc.total)}` : ''} ${sc.message && !sc.total ? '· ' + sc.message : ''}` : (sc.phase === 'error' ? 'Scan error: ' + sc.message : '');
  $('#sbScan').title = sc.message || '';
  const im = st.import;
  if (im && im.running) $('#sbScan').textContent = `Importing from Breadboard ${fmt(im.done)} / ${fmt(im.total)}`;
  if (im) {
    if (S.importSeen === undefined) S.importSeen = im.finished;
    else if (im.finished && im.finished !== S.importSeen) {
      S.importSeen = im.finished;
      toast(im.message, im.message.startsWith('Import failed'));
    }
  }
  const th = st.thumbs;
  $('#sbThumbs').textContent = th.running && th.total ? `Thumbnails ${Math.floor(100 * th.done / th.total)}%` : '';
}

let polling = false;
async function poll() {
  if (polling) return;
  polling = true;
  try {
    const st = await api.get('/api/state');
    const first = !S.state;
    S.state = st;
    if (first) {
      S.statuses = st.statuses;
      S.statusBy = Object.fromEntries(st.statuses.map(s => [s.code, s]));
    }
    const sig = JSON.stringify(st.notes_sig);
    if (!first && S.notesSig !== undefined && sig !== S.notesSig) notesChangedElsewhere();
    S.notesSig = sig;
    if (st.main_project !== S.mainProject) {
      S.mainProject = st.main_project;
      renderMainPill(); renderSidebar(); renderProjectHeader(false);
    }
    const au = st.auto;
    if (S.autoSeq === undefined) S.autoSeq = au.seq;
    else if (au.seq !== S.autoSeq) {
      S.autoSeq = au.seq;
      const p = PROJECT_BY_ID().get(au.project);
      toast(`${fmt(au.n)} new image${au.n === 1 ? '' : 's'} added to “${p ? p.name : 'project'}”`);
      refreshLibrary();
    }
    if (st.generation !== S.gen) {
      const now = Date.now();
      if (first || !st.scan.running || now - S.lastReload > 4000) {
        S.gen = st.generation;
        S.lastReload = now;
        await loadLibrary();
        await loadImages({ keep: !first });
      }
    }
    updateStatusbar();
    S.failedPolls = 0;
  } catch {
    $('#sbScan').textContent = 'AI Atelier is not responding — is it still running?';
    // desktop app: after a few failed polls (e.g. after sleep) the app starts the server again
    S.failedPolls = (S.failedPolls || 0) + 1;
    if (window.atelierDesktop && S.failedPolls === 3) window.atelierDesktop.serverLost();
  } finally { polling = false; }
}

// ------------------------------------------------------------------ keyboard
document.addEventListener('keydown', e => {
  if (!$('#modal').classList.contains('hidden')) { if (e.key === 'Escape') closeModal(); return; }
  if (!$('#popover').classList.contains('hidden')) { if (e.key === 'Escape') closePopover(); return; }
  const t = e.target;
  const typing = (t.tagName === 'INPUT' && !['checkbox', 'range', 'color'].includes(t.type)) || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT';
  if (S.view === 'notes' && (e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'p') { e.preventDefault(); pickNoteImages(); return; }
  if (S.view === 'notes' && t.id !== 'q') return;
  if (typing) {
    if (e.key === 'Escape' || (e.key === 'Enter' && t.id === 'q') || (e.key === 'ArrowDown' && t.id === 'q')) {
      t.blur(); grid.focus({ preventScroll: true });
      if (e.key === 'ArrowDown' && S.focus < 0 && S.ids.length) moveFocus(0);
      e.preventDefault();
    }
    return;
  }
  const ctrl = e.ctrlKey || e.metaKey;
  const k = e.key;
  const rowsPerPage = Math.max(1, Math.floor(grid.clientHeight / G.rowH));
  const base = S.focus < 0 ? -1 : S.focus;
  const nav = (to) => { e.preventDefault(); moveFocus(base < 0 ? 0 : to, e.shiftKey && !S.viewer); };
  if (k === 'ArrowRight') return nav(base + 1);
  if (k === 'ArrowLeft') return nav(base - 1);
  if (k === 'ArrowDown') return nav(S.viewer ? base + 1 : base + G.cols);
  if (k === 'ArrowUp') return nav(S.viewer ? base - 1 : base - G.cols);
  if (k === 'PageDown') return nav(base + G.cols * rowsPerPage);
  if (k === 'PageUp') return nav(base - G.cols * rowsPerPage);
  if (k === 'Home') return nav(0);
  if (k === 'End') return nav(S.ids.length - 1);
  if (ctrl && k.toLowerCase() === 'a') {
    e.preventDefault();
    if (S.viewer) return;
    S.selected = new Set(S.ids);
    if (S.focus < 0 && S.ids.length) S.focus = 0;
    selectionChanged();
    return;
  }
  if (ctrl && k.toLowerCase() === 'f') { e.preventDefault(); qInput.focus(); qInput.select(); return; }
  if (ctrl && k.toLowerCase() === 'c' && !e.shiftKey && !String(window.getSelection() || '')) {
    const id = S.focus >= 0 ? S.ids[S.focus] : (S.selected.size ? [...S.selected][0] : null);
    if (id != null) { e.preventDefault(); copyImage(id); }
    return;
  }
  if (ctrl || e.altKey) return;
  switch (k) {
    case 'Enter': case ' ':
      e.preventDefault();
      if (S.viewer) closeViewer(); else if (S.focus >= 0) openViewer(S.focus); else if (S.ids.length) openViewer(0);
      return;
    case 'Escape':
      if (S.viewer) closeViewer();
      else { S.selected.clear(); selectionChanged(); }
      return;
    case 'f': case 'F': toggleFav(); return;
    case 'g': case 'G': { const id = S.focus >= 0 ? S.ids[S.focus] : (S.selected.size ? [...S.selected][0] : null); if (id != null) openInGimp(id); return; }
    case '0': case '`': setStatus(0); return;
    case 'p': case 'P': e.preventDefault(); openProjectPicker(); return;
    case 'i': case 'I': setPanel(!prefs.panel); return;
    case 'r': case 'R': loadImages({ keep: true }); loadLibrary(); api.post('/api/scan', {}).catch(() => { }); return;
    case 'a': case 'A':
      prefs.auto = !prefs.auto; savePrefs(); $('#autoAdvance').checked = prefs.auto;
      toast(`Auto-advance ${prefs.auto ? 'on' : 'off'}`); return;
    case 'z': case 'Z': if (S.viewer) vStage.classList.toggle('zoom'); return;
    case '/': e.preventDefault(); qInput.focus(); qInput.select(); return;
    case 'Delete': trashIds(targets()); return;
  }
  if (/^[1-9]$/.test(k) && S.statusBy[+k]) setStatus(+k);
});

// ------------------------------------------------------------------ boot
$('#autoAdvance').checked = prefs.auto;
if (ANDROID && innerWidth < 1000) prefs.panel = false;
if (ANDROID && !prefs.tileSet) { prefs.tile = Math.max(110, Math.min(190, Math.floor((innerWidth - 24) / 3))); prefs.tileSet = 1; savePrefs(); }   // on a phone the info panel covers the grid: start closed
document.body.classList.toggle('no-panel', !prefs.panel);
renderPanel();
renderMainPill();
poll();
const pollTimer = setInterval(poll, 1500);
window.addEventListener('pagehide', () => { try { navigator.sendBeacon('/api/bye', 'bye'); } catch { } });
window.addEventListener('beforeunload', () => flushNote(true));
$('#quitApp').onclick = async () => {
  if (!confirm('Quit AI Atelier? The background server stops; your library and notes are saved.')) return;
  await flushNote();
  if (window.atelierDesktop) { window.atelierDesktop.quit(); return; }
  try { await api.post('/api/quit', {}); } catch { }
  clearInterval(pollTimer);
  document.body.insertAdjacentHTML('beforeend', '<div id="stopped"><h2>AI Atelier has stopped</h2><div>You can close this window.</div></div>');
};
