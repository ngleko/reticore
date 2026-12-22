// Désassembleur de trames : arbre des couches et octets (hexa + ASCII), surlignage croisé au survol.
// Partagé par la supervision (page Trafic) et par epidissect (programme local). Reçoit ce que rend dissect.py :
// { buffers: [{name, hex}], layers: [{n, v, b, o, l, enc?, c?}] } ; b : tampon, o / l : position et longueur des octets.
(function (root) {
  'use strict';
  function el(tag, attrs = {}, text) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v);
    if (text != null) e.textContent = text;   // données venues de la radio : jamais innerHTML
    return e;
  }
  // Déplié d'office : les couches et leurs champs ; replié : le détail bit à bit des octets de drapeaux.
  function defaultOpen(n, depth) { return depth === 0 || (depth === 1 && !/^[.01]{4} /.test(n?.c?.[0]?.n || '')); }
  // Champs à plat, dans l'ordre de l'arbre ; clé = chemin d'indices (« /1/0/2 »).
  function flat(nodes, path = '', out = []) {
    nodes.forEach((n, i) => { const k = `${path}/${i}`; out.push([k, n]); if (n.c) flat(n.c, k, out); });
    return out;
  }
  // Le champ le plus précis (le plus court) qui contient l'octet i du tampon b.
  function fieldAt(list, b, i) {
    let best = null;
    for (const [k, n] of list) if (n.l > 0 && n.b === b && i >= n.o && i < n.o + n.l && (!best || n.l <= best[1].l)) best = [k, n];
    return best;
  }

  // Vue liée à deux conteneurs. view.show(data) l'affiche ; l'état (champs dépliés, champ choisi) est gardé tant
  // que la même trame est affichée, remis à zéro par view.reset().
  function create(treeEl, hexEl) {
    const st = { data: null, open: new Set(), sel: null };
    function highlight(key) {
      if (!st.data) return;
      const n = key && flat(st.data.layers).find(([k]) => k === key)?.[1];
      treeEl.querySelectorAll('.dis-row').forEach(r => r.classList.toggle('hl', r.dataset.k === key));
      hexEl.querySelectorAll('[data-i]').forEach(x => {
        const on = n && n.l > 0 && +x.dataset.b === n.b && +x.dataset.i >= n.o && +x.dataset.i < n.o + n.l;
        x.classList.toggle('hl', !!on);
      });
      if (key) treeEl.querySelector(`.dis-row[data-k="${key}"]`)?.scrollIntoView({ block: 'nearest' });
    }
    function render() {
      const d = st.data;
      if (!d) { treeEl.replaceChildren(); hexEl.replaceChildren(); return; }
      const rows = [];
      const walk = (nodes, path, depth) => nodes.forEach((n, i) => {
        const k = `${path}/${i}`, kids = n.c?.length > 0, open = kids && defaultOpen(n, depth) !== st.open.has(k);
        const row = el('div', { class: `dis-row d${Math.min(depth, 4)}${n.enc ? ' enc' : ''}${n.b === 1 ? ' clear' : ''}`, role: 'treeitem',
          'aria-level': depth + 1, 'aria-expanded': kids ? String(open) : null, tabindex: '0', 'data-k': k });
        row.style.paddingLeft = `${8 + depth * 16}px`;
        row.append(el('span', { class: 'dis-caret', 'aria-hidden': 'true' }, kids ? (open ? '▾' : '▸') : ''), el('span', { class: 'dis-name' }, n.n));
        if (n.v) row.append(el('span', { class: 'dis-val' }, `: ${n.v}`));
        if (n.enc) row.append(el('span', { class: 'dis-lock' }, ' · chiffré'));
        const toggle = () => { st.open.has(k) ? st.open.delete(k) : st.open.add(k); render(); };
        const choose = () => { st.sel = k; highlight(k); };
        row.addEventListener('click', e => { if (kids && e.target.classList.contains('dis-caret')) return toggle(); choose(); });
        row.addEventListener('dblclick', () => kids && toggle());
        row.addEventListener('keydown', e => {
          if ((e.key === 'ArrowRight' && kids && !open) || (e.key === 'ArrowLeft' && kids && open)) toggle();
          if (e.key === 'Enter') choose();
        });
        row.addEventListener('mouseenter', () => highlight(k));
        row.addEventListener('mouseleave', () => highlight(st.sel));
        rows.push(row);
        if (kids && open) walk(n.c, k, depth + 1);
      });
      walk(d.layers, '', 0);
      treeEl.replaceChildren(...rows);
      const list = flat(d.layers), byKey = new Map(list), lines = [];
      d.buffers.forEach((buf, b) => {
        const bytes = buf.hex.match(/../g) || [];
        lines.push(el('div', { class: 'dis-buf' }, `${buf.name} · ${bytes.length} octets`));
        for (let o = 0; o < bytes.length; o += 16) {
          const line = el('div', { class: 'dis-line' }), hx = el('span', { class: 'dis-bytes' }), asc = el('span', { class: 'dis-ascii' });
          line.append(el('span', { class: 'dis-off' }, o.toString(16).padStart(4, '0')));
          bytes.slice(o, o + 16).forEach((h, j) => {
            const i = o + j, v = parseInt(h, 16), f = fieldAt(list, b, i);
            const attrs = { 'data-b': b, 'data-i': i, class: f?.[1].enc ? 'enc' : null };
            const x = el('span', attrs, h), a = el('span', attrs, v >= 32 && v < 127 ? String.fromCharCode(v) : '.');
            for (const t of [x, a]) {
              t.addEventListener('mouseenter', () => highlight(f?.[0] || null));
              t.addEventListener('mouseleave', () => highlight(st.sel));
              t.addEventListener('click', () => {
                if (!f) return;
                st.sel = f[0];
                let acc = '';   // déplie les parents du champ cliqué
                f[0].split('/').slice(1, -1).forEach((p, depth) => {
                  acc += `/${p}`;
                  if (defaultOpen(byKey.get(acc), depth) === st.open.has(acc)) st.open.has(acc) ? st.open.delete(acc) : st.open.add(acc);
                });
                render();
              });
            }
            hx.append(x, j === 7 ? ' ' : ''); asc.append(a);
          });
          line.append(hx, asc); lines.push(line);
        }
      });
      hexEl.replaceChildren(...lines);
      highlight(st.sel);
    }
    return {
      show(data) { st.data = data; render(); },
      reset() { st.sel = null; st.open.clear(); },
    };
  }

  // Phrase d'explication sous le titre : pourquoi une couche reste chiffrée, ou pourquoi la vue déchiffrée manque.
  function note(d, view, where = 'sur le Pi') {
    if (!d) return '';
    const epi = d.layers.find(l => l.n === 'EpiLink');
    if (view === '1' && d.clear === 'off') return `Vue déchiffrée indisponible : l'enregistrement du clair n'est pas activé dans EpiLink (record_clear) ${where}.`;
    if (view === '1' && d.clear === 'forbidden') return 'Vue déchiffrée réservée au rôle admin.';
    if (epi?.note) return `EpiLink : ${epi.note}.`;
    return view === '0' ? "Ce qu'une antenne quelconque capte : les champs chiffrés sont signalés, rien n'est déchiffré." : '';
  }

  // Séparateur du double écran : glisser (souris, doigt) ou flèches gauche / droite ; largeur gardée d'une visite à l'autre.
  function splitter(gutter, box, key = 'epimesh.split') {
    const set = pct => { pct = Math.min(75, Math.max(25, pct)); box.style.setProperty('--left', `${pct}%`); gutter.setAttribute('aria-valuenow', Math.round(pct)); return pct; };
    let pct = set(+(root.localStorage?.getItem(key)) || 52);
    const save = () => { try { root.localStorage?.setItem(key, String(Math.round(pct))); } catch (e) { /* stockage refusé */ } };
    gutter.addEventListener('pointerdown', e => {
      e.preventDefault(); gutter.setPointerCapture(e.pointerId); gutter.classList.add('drag');
      const r = box.getBoundingClientRect();
      const move = ev => { pct = set((ev.clientX - r.left) / r.width * 100); };
      const up = () => { gutter.classList.remove('drag'); gutter.removeEventListener('pointermove', move); gutter.removeEventListener('pointerup', up); save(); };
      gutter.addEventListener('pointermove', move); gutter.addEventListener('pointerup', up);
    });
    gutter.addEventListener('keydown', e => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); pct = set(pct + (e.key === 'ArrowLeft' ? -3 : 3)); save(); }
    });
  }

  const api = { defaultOpen, flat, fieldAt, create, note, splitter };
  root.EpiDissector = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
