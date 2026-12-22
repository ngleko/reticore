// epidissect : tableau des trames en direct (à gauche) et désassembleur (à droite). Données : l'API locale d'epidissect.py.
'use strict';
const $ = id => document.getElementById(id);
const S = { last: 0, frames: [], live: true, sel: null, view: '0', types: new Set(['msg', 'advert', 'ack', 'epilink', 'other']), q: '', fresh: new Set(), seq: 0 };
const SHOW = 1000;   // lignes affichées au plus (les plus récentes qui passent le filtre)
const LABEL = { GRP_TXT: 'Message de canal', TXT_MSG: 'Message direct', ACK: 'Accusé', ADVERT: 'Advert', PATH: 'Retour de chemin', REQ: 'Requête',
  RESPONSE: 'Réponse', TRACE: 'Trace', ANON_REQ: 'Requête anonyme', GRP_DATA: 'Données de canal', MULTIPART: 'Multipart', CONTROL: 'Contrôle', RAW_CUSTOM: 'Trame EpiLink' };
const ROUTE = { flood: 'Flood', direct: 'Direct', transport_flood: 'Flood (zone)', transport_direct: 'Direct (zone)' };
const view = EpiDissector.create($('dis-tree'), $('dis-hex'));

function el(tag, attrs = {}, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
function family(p) { return ['TXT_MSG', 'GRP_TXT', 'GRP_DATA'].includes(p.type) ? 'msg' : p.type === 'ADVERT' ? 'advert' : ['ACK', 'PATH'].includes(p.type) ? 'ack' : p.type === 'RAW_CUSTOM' ? 'epilink' : 'other'; }
function pathText(p) { return p.route.endsWith('direct') ? 'routage direct' : p.path.map((h, i) => p.path_names?.[i] || h).join(' → ') || 'reçu en direct'; }
function passes(p) {
  if (!S.types.has(family(p))) return false;
  const words = S.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = [p.type, LABEL[p.type], p.route, ROUTE[p.route], p.src, p.dst, p.src_name, p.dst_name, ...p.path, ...(p.path_names || []), p.name, p.raw].filter(Boolean).join(' ').toLowerCase();
  return words.every(w => hay.includes(w));
}

function renderTable(force) {
  const wrap = document.querySelector('.ed-table');
  if (!force && wrap.matches(':hover')) return;   // pas de saut sous la souris : la liste attend
  const rows = [];
  for (let i = S.frames.length - 1; i >= 0 && rows.length < SHOW; i--) if (passes(S.frames[i])) rows.push(S.frames[i]);
  const head = el('tr');
  ['N°', 'Heure', 'Type', 'Routage', 'Sauts', 'Chemin (source → nous)', 'Octets', 'SNR', 'RSSI'].forEach((h, i) => head.append(el('th', { class: i === 0 || i >= 6 ? 'num' : null }, h)));
  const body = rows.map(p => {
    const tr = el('tr', { class: `clickable${S.sel?.id === p.id ? ' on' : ''}${S.fresh.has(p.id) ? ' fresh' : ''}`, tabindex: '0' });
    tr.addEventListener('click', () => pick(p));
    tr.addEventListener('keydown', e => { if (e.key === 'Enter') pick(p); });
    tr.append(el('td', { class: 'num muted' }, p.id), el('td', {}, new Date(p.t).toLocaleTimeString('fr-FR')), el('td', {}, LABEL[p.type] || p.type),
      el('td', {}, ROUTE[p.route] || p.route), el('td', { class: 'num' }, p.route.endsWith('direct') ? '—' : p.hops),
      el('td', { class: 'live-path' }, pathText(p)), el('td', { class: 'num' }, p.len), el('td', { class: 'num' }, `${p.snr} dB`), el('td', { class: 'num' }, `${p.rssi} dBm`));
    return tr;
  });
  const thead = el('thead'), tbody = el('tbody'); thead.append(head);
  if (!body.length) { const tr = el('tr'); tr.append(el('td', { colspan: 9, class: 'muted' }, S.frames.length ? 'Aucune trame ne correspond aux filtres.' : 'En attente de trames…')); body.push(tr); }
  tbody.append(...body);
  $('frames').replaceChildren(thead, tbody);
  S.fresh = new Set();
  const shown = S.frames.filter(passes).length;
  $('count').textContent = `${shown} / ${S.frames.length} trame${S.frames.length > 1 ? 's' : ''}${shown > SHOW ? ` · ${SHOW} plus récentes affichées` : ''}`;
}

async function pick(p) {
  const same = S.sel?.id === p.id;
  S.sel = p; if (!same) view.reset();
  const seq = ++S.seq;
  $('dis-title').textContent = `N° ${p.id} · ${LABEL[p.type] || p.type} · ${new Date(p.t).toLocaleTimeString('fr-FR')} · ${p.len} octets`;
  try {
    const r = await fetch(`/api/dissect?${new URLSearchParams({ raw: p.raw, snr: p.snr, rssi: p.rssi, clair: S.view })}`, { cache: 'no-store' });
    const d = await r.json();
    if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
    if (seq !== S.seq) return;
    $('dis-note').textContent = EpiDissector.note(d, S.view, 'sur ce nœud (option --clear)');
    view.show(d);
  } catch (e) { $('dis-note').textContent = `Désassemblage impossible : ${e.message}`; view.show(null); }
  renderTable(true);
}

async function poll() {
  if (document.hidden) return;
  try {
    const r = await fetch(`/api/frames?since=${S.last}`, { cache: 'no-store' });
    const d = await r.json();
    const st = d.status || {};
    $('st-text').textContent = `${st.source || '—'} · ${st.connected ? `connecté${st.node ? ` (${st.node})` : ''}` : st.error || (st.source?.startsWith('fichier') ? 'relecture' : 'connexion…')}`;
    $('st-text').parentElement.classList.toggle('on', !!st.connected);
    if (d.frames.length && S.live) {
      S.frames = S.frames.concat(d.frames).slice(-20000);
      d.frames.forEach(p => S.fresh.add(p.id));
      S.last = d.last;
      renderTable();
    } else if (!S.live) { /* en pause : rien n'avance, les trames attendent côté serveur */ }
  } catch (e) { $('st-text').textContent = `epidissect injoignable (${e.message})`; $('st-text').parentElement.classList.remove('on'); }
}

$('live').addEventListener('click', e => { S.live = !S.live; e.currentTarget.setAttribute('aria-pressed', S.live); if (S.live) poll(); });
$('types').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  const on = b.getAttribute('aria-pressed') !== 'true'; b.setAttribute('aria-pressed', on); S.types[on ? 'add' : 'delete'](b.dataset.v); renderTable(true);
});
$('q').addEventListener('input', e => { S.q = e.target.value; renderTable(true); });
$('dis-view').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  S.view = b.dataset.v; $('dis-view').querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', x === b));
  if (S.sel) pick(S.sel);
});
EpiDissector.splitter($('gutter'), $('split'), 'epidissect.split');
renderTable(true); poll(); setInterval(poll, 1000);
