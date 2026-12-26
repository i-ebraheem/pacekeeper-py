/* global document, localStorage, matchMedia, location, devicePixelRatio, requestAnimationFrame, scrollTo, addEventListener, confirm */
'use strict';
const D = JSON.parse(document.getElementById('data').textContent);
const $ = (s, el = document) => el.querySelector(s);
const main = $('#main');
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const md = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(D.id + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(D.id + k, JSON.stringify(v)); } catch { /* private mode */ } },
};
let done = new Set(store.get('done', []));
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const pages = [...D.chapters.map((c) => ({ id: 'c/' + c.id, title: c.title, group: 'Warm-up' })),
  ...D.courses.flatMap((c) => c.files.map((f) => ({ id: 'f/' + f, title: f, group: c.title })))];

// ------------------------------------------------------------ code colours
const WORDS = {
  js: 'as async await break case catch class const constructor continue declare default delete do else export extends finally for from function get if implements import in instanceof interface is keyof let new null of private readonly return satisfies set static super switch this throw true false try type typeof undefined unknown var void while yield never',
  py: 'and as assert async await break case class continue def del elif else except False finally for from global if import in is lambda match None nonlocal not or pass raise return self True try while with yield',
  other: 'true false null',
};
function colour(path, code) {
  const ext = path.split('.').pop();
  const kind = /^(ts|js|mjs|cjs)$/.test(ext) ? 'js' : ext === 'py' ? 'py' : 'other';
  const words = new Set(WORDS[kind].split(' '));
  const comment = kind === 'js' ? String.raw`\/\*[\s\S]*?\*\/|\/\/[^\n]*` : ext === 'json' ? String.raw`(?!)` : String.raw`#[^\n]*`;
  const string = (kind === 'py' ? String.raw`"""[\s\S]*?"""|` : kind === 'js' ? '`(?:\\\\[\\s\\S]|[^`\\\\])*`|' : '') + String.raw`"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'`;
  const re = new RegExp(`(${comment})|(${string})|(\\b\\d[\\w.]*)|([A-Za-z_$][\\w$]*)(?=(\\s*\\()?)`, 'g');
  let html = '', at = 0;
  const put = (cls, s) => s.split('\n').map((l) => (cls ? `<span class="${cls}">${esc(l)}</span>` : esc(l))).join('\n');
  for (const m of code.matchAll(re)) {
    html += esc(code.slice(at, m.index));
    const cls = m[1] ? 'm' : m[2] ? 's' : m[3] ? 'n' : words.has(m[4]) ? 'k' : m[5] ? 'f' : '';
    html += put(cls, m[0]);
    at = m.index + m[0].length;
  }
  return (html + esc(code.slice(at))).split('\n');
}

// -------------------------------------------------------------- contents
function drawNav() {
  const here = decodeURIComponent(location.hash.slice(2)).split('@')[0];
  let html = '', group = '';
  for (const p of pages) {
    if (p.group !== group) {
      group = p.group;
      const all = pages.filter((x) => x.group === group);
      html += `<h4><span>${esc(group)}</span><span>${all.filter((x) => done.has(x.id)).length}/${all.length}</span></h4>`;
    }
    html += `<a href="#/${esc(p.id)}" class="${p.id === here ? 'on' : ''} ${done.has(p.id) ? 'done' : ''}"${p.id === here ? ' aria-current="page"' : ''}>${esc(p.title)}</a>`;
  }
  $('#nav').innerHTML = html;
}
function finish(id) { done.add(id); store.set('done', [...done]); }
function nextBar(id) {
  const next = pages[pages.findIndex((p) => p.id === id) + 1];
  const bar = document.createElement('div');
  bar.className = 'next';
  bar.innerHTML = `<button class="pri">${next ? 'Done. Next: ' + esc(next.title) : 'Done. Back to the start line'}</button>${id.startsWith('f/') ? '<span>Tip: <kbd>j</kbd> and <kbd>k</kbd> step through the blocks.</span>' : ''}`;
  $('button', bar).onclick = () => { finish(id); location.hash = '#/' + (next ? next.id : ''); };
  return bar;
}

// ----------------------------------------------------------------- pages
function home() {
  main.innerHTML = $('#chapter-home').innerHTML;
  const box = $('.courses', main);
  box.innerHTML = [{ id: 'warm', title: 'Warm-up', blurb: 'The problem, a live simulator, the map and the life of one call. No code needed.', ids: D.chapters.map((c) => 'c/' + c.id) },
    ...D.courses.map((c) => ({ ...c, ids: c.files.map((f) => 'f/' + f) }))].map((c) => {
    const n = c.ids.filter((i) => done.has(i)).length;
    const go = c.ids.find((i) => !done.has(i)) ?? c.ids[0];
    return `<a href="#/${esc(go)}"><b>${esc(c.title)}</b><span>${md(c.blurb)}</span><div class="meter"><i style="width:${(100 * n) / c.ids.length}%"></i></div><small>${n} of ${c.ids.length} done</small></a>`;
  }).join('');
  if (calm) main.querySelectorAll('animateMotion').forEach((a) => a.remove());
}
function chapter(id) {
  main.innerHTML = `<div class="page">${$('#chapter-' + id).innerHTML}</div>`;
  if ($('#sim', main)) sim($('#sim', main));
  if ($('.walk', main)) walk($('.walk', main));
  $('.page', main).append(nextBar('c/' + id));
}
function walk(el) {
  const steps = [...el.querySelectorAll('template')];
  el.innerHTML = '<ol></ol><div class="panel stage" aria-live="polite" style="margin:0"></div>';
  const show = (i) => {
    $('.stage', el).innerHTML = steps[i].innerHTML;
    el.querySelectorAll('li button').forEach((b, j) => (j === i ? b.setAttribute('aria-current', 'step') : b.removeAttribute('aria-current')));
  };
  steps.forEach((s, i) => {
    const li = document.createElement('li');
    li.innerHTML = `<button>${i + 1}. ${esc(s.dataset.title)}</button>`;
    li.firstChild.onclick = () => show(i);
    $('ol', el).append(li);
  });
  show(0);
}
function file(path, line) {
  const f = D.files[path];
  const lines = (f.html ??= colour(path, f.code));
  const link = (p) => `<a href="#/f/${esc(p)}">${esc(p.split('/').pop())}</a>`;
  let html = `<div class="page wide file"><header><div class="path">${esc(path)} · ${lines.length} lines</div><h2>${md(f.title)}</h2><p class="lead">${md(f.summary)}</p>`;
  if (f.uses.length) html += `<p class="links">Uses ${f.uses.map(link).join(' ')}</p>`;
  if (f.usedBy.length) html += `<p class="links">Used by ${f.usedBy.map(link).join(' ')}</p>`;
  html += '</header>';
  for (const b of f.blocks) {
    let code = '';
    for (let n = b.from; n <= b.to; n++) {
      code += `<div><i>${n}</i><span class="t">${lines[n - 1] || ' '}</span></div>`;
      for (const r of b.remarks) if (r.line === n) code += `<div class="rem">${md(r.text)}</div>`;
    }
    const tag = (k, t) => (b[k] ? `<p class="tag ${k}"><b>${t}</b>${md(b[k])}</p>` : '');
    html += `<section class="block" data-from="${b.from}" data-to="${b.to}"><div class="note"><h3>${md(b.title)}</h3>${b.text.map((p) => `<p>${md(p)}</p>`).join('')}${tag('why', 'Why it is like this')}${tag('watch', 'Watch out')}${tag('learn', 'New idea')}<a class="ln" href="#/f/${esc(path)}@${b.from}">lines ${b.from} to ${b.to}</a></div><div class="code" tabindex="0" role="region" aria-label="Code, lines ${b.from} to ${b.to}">${code}</div></section>`;
  }
  main.innerHTML = html + '</div>';
  const page = $('.page', main);
  if (f.quiz.length) page.insertAdjacentHTML('beforeend', '<h2 style="margin-top:44px">Check yourself</h2>');
  for (const q of f.quiz) page.append(quiz(q));
  page.append(nextBar('f/' + path));
  if (line) {
    const hit = [...main.querySelectorAll('.block')].find((b) => +b.dataset.from <= line && line <= +b.dataset.to);
    if (hit) { hit.classList.add('hit'); hit.scrollIntoView(); }
  }
}
function quiz(q) {
  const el = document.createElement('div');
  el.className = 'quiz';
  // A fixed shuffle, so the right answer is not always first.
  const order = q.options.map((o, i) => ({ ...o, key: (o.text.length * 7 + i * 13 + q.q.length) % 11 })).sort((a, b) => a.key - b.key);
  el.innerHTML = `<p><b>${md(q.q)}</b></p>${order.map((o) => `<button>${md(o.text)}</button>`).join('')}<p role="status"></p>`;
  el.querySelectorAll('button').forEach((b, i) => {
    b.onclick = () => {
      b.className = order[i].right ? 'ok' : 'no';
      $('[role=status]', el).innerHTML = order[i].right ? `Right. ${md(q.because)}` : 'Not that one. Look at the code again.';
    };
  });
  return el;
}

// ------------------------------------------------------------- simulator
// A small model of one lane. It follows the same rules as the real code.
function sim(root) {
  root.innerHTML = `<canvas role="img" aria-label="Runners waiting at a gate, running down lanes, and a timeline of start times"></canvas>
  <p class="say" role="status"></p>
  <div class="ctl"><button class="pri" data-do="burst">Send 10 calls</button><button data-do="one">Send 1 call</button><button data-do="vip">Send 1 urgent call</button><button data-do="slow">Server says 429, wait 3 s</button><button data-do="clear">Clear the queue</button><button data-do="play">Pause time</button></div>
  <div class="ctl">${[['limit', 'Limit', 1, 6, 3, 1], ['interval', 'Window (seconds)', 1, 4, 2, 0.5], ['cap', 'Max running at once', 1, 7, 7, 1], ['work', 'Each call takes (seconds)', 0.5, 5, 1.5, 0.5]].map(([k, l, a, b, v, s]) => `<label>${l}: <output id="o-${k}"></output><input type="range" id="i-${k}" min="${a}" max="${b}" step="${s}" value="${v}"></label>`).join('')}</div>`;
  const cv = $('canvas', root), g = cv.getContext('2d');
  const S = { t: 0, queue: [], run: [], out: [], starts: [], pause: 0, id: 0, on: true };
  const val = (k) => +$('#i-' + k, root).value;
  const cap = () => (val('cap') === 7 ? Infinity : val('cap'));
  const labels = () => ['limit', 'interval', 'cap', 'work'].forEach((k) => { $('#o-' + k, root).textContent = k === 'cap' && val(k) === 7 ? 'no limit' : val(k); });
  root.addEventListener('input', labels); labels();
  const add = (n, vip) => { for (let i = 0; i < n && S.queue.length < 60; i++) S.queue.push({ id: ++S.id, vip, x: 0 }); S.queue.sort((a, b) => (b.vip ? 1 : 0) - (a.vip ? 1 : 0) || a.id - b.id); };
  const acts = { burst: () => add(10), one: () => add(1), vip: () => add(1, true), slow: () => { S.pause = Math.max(S.pause, S.t + 3); }, clear: () => { S.queue = []; },
    play: (b) => { S.on = !S.on; b.textContent = S.on ? 'Pause time' : 'Run time'; } };
  root.addEventListener('click', (e) => { const b = e.target.closest('[data-do]'); if (b) { acts[b.dataset.do](b); draw(); } });
  const inWindow = () => S.starts.filter((s) => S.t < s + val('interval'));
  function pump() {
    while (S.queue.length && S.pause <= S.t && S.run.length < cap() && inWindow().length < val('limit')) {
      const c = S.queue.shift();
      c.at = S.t; c.end = S.t + val('work');
      c.lane = 0; while (S.run.some((r) => r.lane === c.lane)) c.lane++;
      S.run.push(c); S.starts.push(S.t);
    }
  }
  function step(dt) {
    S.t += dt;
    const over = S.run.filter((c) => c.end <= S.t);
    S.run = S.run.filter((c) => c.end > S.t);
    S.out.push(...over);
    S.starts = S.starts.filter((s) => s > S.t - 12);
    pump();
  }
  function why() {
    if (!S.queue.length) return S.run.length ? 'Nothing is waiting. The last calls are running.' : 'The lane is idle. Send some calls.';
    if (S.pause > S.t) return `Waiting: the key is paused for ${(S.pause - S.t).toFixed(1)} s more.`;
    if (S.run.length >= cap()) return 'Waiting: the maximum number of calls is already running. The next one starts when one finishes.';
    const w = inWindow();
    return `Waiting: ${w.length} of ${val('limit')} starts used. The oldest leaves the window in ${Math.max(0, w[0] + val('interval') - S.t).toFixed(1)} s.`;
  }
  function draw() {
    const W = cv.clientWidth, H = 390, r = devicePixelRatio || 1;
    if (!W) return;
    if (cv.width !== Math.round(W * r)) { cv.width = Math.round(W * r); cv.height = H * r; }
    g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, W, H);
    const gate = Math.max(120, W * 0.28), end = W - 34, top = 34, lanes = 7, lh = 27;
    g.font = '600 14px Barlow'; g.fillStyle = '#fff7ec';
    g.fillText(`Queue: ${S.queue.length}`, 14, 21); g.fillText(`Running: ${S.run.length}`, gate + 10, 21);
    const d = `Done: ${S.out.length}`; g.fillText(d, W - 14 - g.measureText(d).width, 21);
    g.strokeStyle = '#fff7ec55'; g.lineWidth = 2;
    for (let i = 0; i <= lanes; i++) { g.beginPath(); g.moveTo(gate, top + i * lh); g.lineTo(end, top + i * lh); g.stroke(); }
    g.fillStyle = why().startsWith('Waiting') ? '#ff8d80' : '#63cf9c'; g.fillRect(gate - 4, top, 7, lanes * lh);
    const dot = (x, y, c) => { g.beginPath(); g.arc(x, y, 9.5, 0, 7); g.fillStyle = c.vip ? '#8ecbe0' : '#ffd23f'; g.fill(); g.fillStyle = '#26180f'; g.font = '700 11px Barlow'; g.textAlign = 'center'; g.fillText(c.id, x, y + 4); g.textAlign = 'left'; };
    const per = Math.max(1, Math.floor((gate - 34) / 23));
    S.queue.slice(0, per * 8).forEach((c, i) => dot(gate - 22 - (i % per) * 23, top + 13 + Math.floor(i / per) * 23, c));
    for (const c of S.run) dot(gate + 14 + (end - gate - 26) * ((S.t - c.at) / (c.end - c.at)), top + 13 + (c.lane % lanes) * lh, c);
    const y = 300, span = 10, now = W - 60, px = (now - 20) / span, X = (t) => now - (S.t - t) * px;
    g.fillStyle = '#ffffff2e'; g.fillRect(X(S.t - val('interval')), y - 42, val('interval') * px, 62);
    g.fillStyle = '#fff7ec'; g.font = '600 14px Barlow';
    const label = `window: ${inWindow().length} of ${val('limit')} starts`; g.fillText(label, Math.min(X(S.t - val('interval')) + 4, W - 10 - g.measureText(label).width), y - 50);
    g.fillRect(14, y + 20, now - 14, 2);
    for (let s = Math.ceil(S.t - span); s <= S.t; s++) if (s >= 0) { g.fillRect(X(s), y + 20, 2, 7); g.fillText(s + 's', X(s) - 6, y + 44); }
    for (const s of S.starts) { const x = X(s), n = S.starts.filter((o) => o === s).length, k = S.starts.indexOf(s); if (x > 10) { for (let i = 0; i < n; i++) { g.beginPath(); g.arc(x, y + 11 - i * 10, 4.5, 0, 7); g.fillStyle = '#ffd23f'; g.fill(); } } void k; }
    g.fillStyle = '#fff7ec'; g.fillText('now', now - 12, y + 62); g.fillText('Each dot on the timeline is one start', 14, y + 78);
    const msg = why(); const say = $('.say', root); if (say.textContent !== msg) say.textContent = msg;
  }
  let last = performance.now(), acc = 0;
  (function frame(t) {
    if (!cv.isConnected) return;
    const dt = Math.min(0.1, Math.max(0, (t - last) / 1000)); last = t;
    if (S.on) { acc += dt; while (acc >= 0.01) { step(0.01); acc -= 0.01; } }
    draw();
    requestAnimationFrame(frame);
  })(last);
  add(10);
}

// ---------------------------------------------------------------- search
$('#q').addEventListener('input', (e) => {
  const q = e.target.value.trim().toLowerCase(), box = $('#found');
  box.hidden = q.length < 2; $('#nav').hidden = q.length >= 2;
  if (q.length < 2) return;
  const hits = [];
  for (const [p, f] of Object.entries(D.files)) {
    if (p.toLowerCase().includes(q)) hits.push([p, 1, f.title, 0]);
    for (const b of f.blocks) {
      if ((b.title + ' ' + b.text.join(' ')).toLowerCase().includes(q)) hits.push([p, b.from, b.title, 1]);
      else { const i = f.code.split('\n').slice(b.from - 1, b.to).findIndex((l) => l.toLowerCase().includes(q)); if (i >= 0) hits.push([p, b.from + i, b.title, 2]); }
    }
  }
  hits.sort((a, b) => a[3] - b[3]);
  box.innerHTML = hits.slice(0, 40).map(([p, l, t]) => `<a href="#/f/${esc(p)}@${l}">${md(t)}<small>${esc(p)}:${l}</small></a>`).join('') || '<p>Nothing found. Try a shorter word.</p>';
});

// --------------------------------------------------------------- routing
function route() {
  const [id, line] = decodeURIComponent(location.hash.slice(2)).split('@');
  const [kind, ...rest] = id.split('/'), name = rest.join('/');
  $('#side').classList.remove('open'); $('#menu').setAttribute('aria-expanded', 'false');
  scrollTo(0, 0);
  if (kind === 'f' && D.files[name]) file(name, +line);
  else if (kind === 'c' && document.getElementById('chapter-' + name)) chapter(name);
  else home();
  drawNav();
  document.title = (pages.find((p) => p.id === id)?.title ?? 'Start') + ' · ' + D.name;
}
addEventListener('hashchange', () => { route(); main.focus({ preventScroll: true }); });
addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || /INPUT|TEXTAREA/.test(e.target.tagName)) return;
  if (e.key === '/') { e.preventDefault(); $('#side').classList.add('open'); $('#q').focus(); }
  const blocks = [...main.querySelectorAll('.block')];
  if (!blocks.length || !'jk'.includes(e.key)) return;
  const at = blocks.findIndex((b) => b.getBoundingClientRect().bottom > 40);
  const cur = at < 0 ? blocks.length - 1 : at;
  const go = e.key === 'j' ? cur + (blocks[cur].getBoundingClientRect().top > 40 ? 0 : 1) : cur - (blocks[cur].getBoundingClientRect().top < -5 ? 0 : 1);
  blocks[Math.max(0, Math.min(blocks.length - 1, go))].scrollIntoView({ behavior: calm ? 'auto' : 'smooth' });
});
$('#menu').onclick = () => $('#menu').setAttribute('aria-expanded', $('#side').classList.toggle('open'));
$('#theme').onclick = () => store.set('dark', document.documentElement.classList.toggle('dark'));
$('#reset').onclick = () => { if (confirm('Forget which pages you finished?')) { done = new Set(); store.set('done', []); route(); } };
document.documentElement.classList.toggle('dark', store.get('dark', matchMedia('(prefers-color-scheme: dark)').matches));
route();
