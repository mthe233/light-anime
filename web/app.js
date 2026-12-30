/* light-anime 前端：无框架、无动效、无外部资源 */
'use strict';

const $ = (id) => document.getElementById(id);
const state = {
  view: 'search',
  subject: null,
  ep: null,
  source: null,
  sourceLabel: null,
  resumeAt: 0,
  epOffset: 0,
  epTotal: 0,
  lastSave: 0,
};

async function api(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json();
}

function show(view) {
  state.view = view;
  for (const name of ['search', 'player', 'history']) {
    $(`view-${name}`).classList.toggle('hidden', name !== view);
    $(`tab-${name}`).classList.toggle('active', name === view);
  }
  if (view === 'history') loadHistory();
}

function status(text) { $('status').textContent = text; }

function resolveSource(src) {
  return /^https?:\/\//i.test(src) ? src : `/media/${encodeURIComponent(src)}`;
}

/* ---------- 搜索 ---------- */

let debounceTimer = null;
let lastQuery = '';

async function doSearch(q) {
  if (q === lastQuery) return;
  lastQuery = q;
  if (!q.trim()) {
    $('results').innerHTML = '';
    $('search-info').textContent = '';
    return;
  }
  const t0 = performance.now();
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
    const local = Math.round(performance.now() - t0);
    $('search-info').textContent = `${data.count} 条结果 · 服务端 ${data.elapsed_ms}ms · 往返 ${local}ms`;
    $('results').innerHTML = data.items.map(cardHtml).join('');
    $('results').querySelectorAll('.card').forEach((el) => {
      el.addEventListener('click', () => openSubject(el.dataset.id));
    });
  } catch (e) {
    $('search-info').textContent = `搜索失败：${e.message}`;
  }
}

function cardHtml(it) {
  const title = it.name_cn || it.name;
  const sub = [it.year, `${it.eps} 集`, `评分 ${it.score}`, it.name_cn ? it.name : '']
    .filter(Boolean).join(' · ');
  return `<div class="card" data-id="${it.id}">
    <h3>${esc(title)}</h3>
    <div class="sub">${esc(sub)}</div>
    <div class="tags">${(it.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join('')}</div>
  </div>`;
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

$('q').addEventListener('input', (e) => {
  clearTimeout(debounceTimer);
  const q = e.target.value;
  debounceTimer = setTimeout(() => doSearch(q), 120);
});

/* ---------- 详情与选集 ---------- */

async function openSubject(id) {
  const data = await api(`/api/subjects/${id}?limit=50`);
  state.subject = data.item;
  state.ep = null;
  state.epOffset = 0;
  state.epTotal = data.total;
  $('results').classList.add('hidden');
  $('q').parentElement.classList.add('hidden');
  $('detail').classList.remove('hidden');
  $('detail-title').textContent = data.item.name_cn || data.item.name;
  $('detail-meta').textContent =
    [data.item.year, `${data.total} 集`, `评分 ${data.item.score}`, data.item.name]
      .filter(Boolean).join(' · ');
  $('detail-tags').innerHTML =
    (data.item.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
  renderEpisodes(data.episodes);
  $('ep-more').classList.toggle('hidden', data.episodes.length >= data.total);
  loadSources();
}

function closeDetail() {
  $('detail').classList.add('hidden');
  $('results').classList.remove('hidden');
  $('q').parentElement.classList.remove('hidden');
  state.subject = null;
  state.ep = null;
}

function renderEpisodes(list, append) {
  const html = list.map((e) =>
    `<button class="ep${state.ep === e.ep ? ' current' : ''}" data-ep="${e.ep}">${esc(e.name)}</button>`
  ).join('');
  const box = $('episodes');
  box.innerHTML = append ? box.innerHTML + html : html;
  box.querySelectorAll('.ep').forEach((el) => {
    el.addEventListener('click', () => chooseEp(Number(el.dataset.ep)));
  });
}

$('ep-more').addEventListener('click', async () => {
  state.epOffset += 50;
  const data = await api(`/api/subjects/${state.subject.id}?offset=${state.epOffset}&limit=50`);
  renderEpisodes(data.episodes, true);
  $('ep-more').classList.toggle('hidden', state.epOffset + 50 >= state.epTotal);
});

$('detail-close').addEventListener('click', closeDetail);

async function loadSources() {
  const data = await api('/api/media');
  const box = $('sources');
  if (!data.items.length) {
    box.innerHTML = '<p class="muted small">media/ 目录暂无视频文件，可在下方粘贴直链。</p>';
    return;
  }
  box.innerHTML = data.items
    .map((f) => `<button class="source" data-src="${esc(f)}">${esc(f)}</button>`).join('');
  box.querySelectorAll('.source').forEach((el) => {
    el.addEventListener('click', () => chooseSource(el.dataset.src, el.dataset.src));
  });
}

function chooseSource(src, label) {
  state.source = src;
  state.sourceLabel = label || src;
  $('sources').querySelectorAll('.source').forEach((el) =>
    el.classList.toggle('current', el.dataset.src === src));
  maybePlay();
}

function chooseEp(ep) {
  state.ep = ep;
  $('episodes').querySelectorAll('.ep').forEach((el) =>
    el.classList.toggle('current', Number(el.dataset.ep) === ep));
  maybePlay();
}

$('use-custom').addEventListener('click', () => {
  const url = $('custom-url').value.trim();
  if (!/^https?:\/\//i.test(url)) { status('直链需以 http:// 或 https:// 开头'); return; }
  if (!state.ep) { status('请先选择集数'); return; }
  chooseSource(url, url);
});

function maybePlay() {
  if (!state.subject || !state.ep || !state.source) {
    status(state.ep ? '请选择播放源' : '请选择集数');
    return;
  }
  state.resumeAt = 0;
  startPlay();
}

/* ---------- 播放与历史 ---------- */

function startPlay() {
  const v = $('video');
  show('player');
  $('player-title').textContent =
    `${state.subject.name_cn || state.subject.name} · 第 ${state.ep} 集`;
  $('player-info').textContent = `播放源：${state.sourceLabel}`;
  v.src = resolveSource(state.source);
  v.load();
  v.onloadedmetadata = () => {
    if (state.resumeAt > 0 && state.resumeAt < v.duration - 2) {
      v.currentTime = state.resumeAt;
    }
    state.resumeAt = 0;
    v.play().catch(() => {});
  };
  v.play().catch(() => {});
  status('');
}

function saveHistory(force) {
  if (!state.subject || !state.ep || !state.source) return;
  const now = Date.now();
  if (!force && now - state.lastSave < 5000) return;
  state.lastSave = now;
  const v = $('video');
  const body = JSON.stringify({
    subject_id: state.subject.id,
    title: state.subject.name_cn || state.subject.name,
    ep: state.ep,
    source: state.source,
    source_label: state.sourceLabel,
    position: v.currentTime || 0,
    duration: v.duration || 0,
  });
  api('/api/history', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body })
    .catch(() => status('历史保存失败'));
}

$('video').addEventListener('timeupdate', () => saveHistory(false));
$('video').addEventListener('pause', () => saveHistory(true));
$('video').addEventListener('ended', () => saveHistory(true));
window.addEventListener('beforeunload', () => {
  if (!state.subject || !state.ep || !state.source) return;
  const v = $('video');
  navigator.sendBeacon('/api/history', new Blob([JSON.stringify({
    subject_id: state.subject.id,
    title: state.subject.name_cn || state.subject.name,
    ep: state.ep,
    source: state.source,
    source_label: state.sourceLabel,
    position: v.currentTime || 0,
    duration: v.duration || 0,
  })], { type: 'application/json' }));
});

$('player-back').addEventListener('click', () => { saveHistory(true); show('search'); });

async function loadHistory() {
  const data = await api('/api/history');
  const box = $('history-list');
  if (!data.items.length) {
    box.innerHTML = '<p class="muted">暂无观看记录。</p>';
    return;
  }
  box.innerHTML = data.items.map((r) => {
    const pct = r.duration > 0 ? Math.min(100, Math.round(r.position / r.duration * 100)) : 0;
    const when = new Date(r.updated_at * 1000).toLocaleString();
    return `<div class="hist" data-key="${esc(r.key)}">
      <span class="title">${esc(r.title)} · 第 ${r.ep} 集</span>
      <span class="prog">${pct}% · ${esc(when)}</span>
      <button class="resume">续播</button>
      <button class="del">删除</button>
    </div>`;
  }).join('');
  box.querySelectorAll('.resume').forEach((el) => {
    el.addEventListener('click', () => resume(el.closest('.hist').dataset.key, data.items));
  });
  box.querySelectorAll('.del').forEach((el) => {
    el.addEventListener('click', async () => {
      await api(`/api/history/${encodeURIComponent(el.closest('.hist').dataset.key)}`,
        { method: 'DELETE' });
      loadHistory();
    });
  });
}

async function resume(key, items) {
  const r = items.find((x) => x.key === key);
  if (!r) return;
  const detail = await api(`/api/subjects/${r.subject_id}?limit=1`);
  state.subject = detail.item;
  state.ep = r.ep;
  state.source = r.source;
  state.sourceLabel = r.source_label;
  state.resumeAt = r.position || 0;
  startPlay();
}

$('history-refresh').addEventListener('click', loadHistory);
document.querySelectorAll('.tab').forEach((el) =>
  el.addEventListener('click', () => show(el.dataset.view)));

api('/api/health').then((h) => {
  status(`启动 ${h.startup_ms}ms · ${h.subjects} 条目 · ${h.history} 条历史`);
}).catch(() => status('服务未就绪'));
