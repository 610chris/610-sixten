// STARTING 5IVE 2Kドラフト（media/starting5ive/2k-draft/ 専用・2026-12-13）
// 画面: 参加人数(setup) → ドラフト(draft) → 結果(result)。途中経過は localStorage に保存して再読み込みでも消えない。
// ルール（動画 hCmE5kDbHHM と同じ）: 1人7人・持ち点26・スネーク・点数表 95+=6/90-94=5/85-89=4/80-84=3/70-79=2/60-69=1。
// サイト独自: OVR60未満はプールに入れない／残り点で「1点×残り枠」を埋められない指名は押せない。
(() => {
  'use strict';
  const ROSTER = 7;
  const BUDGET = 26;
  const KEY = 's5-2kdraft-v1';
  const DATA_URL = '../../../assets/s5/2k/ratings.json';

  const TEAM_JA = {
    ATL: 'ホークス', BOS: 'セルティックス', BKN: 'ネッツ', CHA: 'ホーネッツ', CHI: 'ブルズ', CLE: 'キャバリアーズ',
    DAL: 'マーベリックス', DEN: 'ナゲッツ', DET: 'ピストンズ', GSW: 'ウォリアーズ', HOU: 'ロケッツ', IND: 'ペイサーズ',
    LAC: 'クリッパーズ', LAL: 'レイカーズ', MEM: 'グリズリーズ', MIA: 'ヒート', MIL: 'バックス', MIN: 'ティンバーウルブズ',
    NOP: 'ペリカンズ', NYK: 'ニックス', OKC: 'サンダー', ORL: 'マジック', PHI: 'セブンティシクサーズ', PHX: 'サンズ',
    POR: 'トレイルブレイザーズ', SAC: 'キングス', SAS: 'スパーズ', TOR: 'ラプターズ', UTA: 'ジャズ', WAS: 'ウィザーズ',
  };

  const cost = ovr => ovr >= 95 ? 6 : ovr >= 90 ? 5 : ovr >= 85 ? 4 : ovr >= 80 ? 3 : ovr >= 70 ? 2 : ovr >= 60 ? 1 : 0;
  const $ = id => document.getElementById(id);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const defName = i => `プレイヤー${i + 1}`;

  let pool = [];        // {name, team, team_abbr, pos, ovr, cost}
  let dataUpdated = '';
  let st = load() || fresh(4);

  function fresh(n, names) {
    const nm = (names || []).slice(0, n);
    while (nm.length < n) nm.push(defName(nm.length));
    return { screen: 'setup', n, names: nm, order: shuffle([...Array(n).keys()]), picks: [], finishedAt: '' };
  }
  function shuffle(a) {
    const r = new Uint32Array(a.length);
    (window.crypto || window.msCrypto).getRandomValues(r);
    for (let i = a.length - 1; i > 0; i--) { const j = r[i] % (i + 1); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  }
  function load() {
    try {
      const s = JSON.parse(localStorage.getItem(KEY));
      if (!s || ![2, 3, 4, 5, 6, 7, 8].includes(s.n) || !Array.isArray(s.picks) || !Array.isArray(s.order) || s.order.length !== s.n) return null;
      return s;
    } catch (e) { return null; }
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) { /* 保存できない環境でも遊べる */ } }

  const nameOf = i => (st.names[i] || '').trim() || defName(i);
  const totalPicks = () => st.n * ROSTER;
  // スネーク: 偶数巡は抽選順、奇数巡は逆順
  function drafterAt(k) {
    const r = Math.floor(k / st.n), i = k % st.n;
    return st.order[r % 2 === 0 ? i : st.n - 1 - i];
  }
  function teamState(p) {
    const mine = st.picks.filter(x => x.by === p);
    const spent = mine.reduce((a, x) => a + x.cost, 0);
    return { mine, spent, left: BUDGET - spent, slots: ROSTER - mine.length };
  }
  const takenSet = () => new Set(st.picks.map(x => x.name));
  // サイトの安全装置: この指名の後も「1点×残り枠」を払えること
  const affordable = (c, ts) => ts.slots > 0 && ts.left - c >= ts.slots - 1;
  // v4（7〜8人用）: 1点の選手（OVR60-69）は数が限られるため、この指名の後も全員が残り枠を埋められるかを確かめる。
  // 各チームは「1点×x人＋2点以上×(残り枠−x)人」で埋めるので、最低 x = 2×残り枠 − 残り点 人の1点選手が要る。
  // 全員の必要数の合計が残っている1点選手以下（2点選手も足りる）なら最後まで埋められる。今のデータ（1点選手48人）なら2〜6人では必ず満たされ、今までと同じ動き。
  function makeGuard(p) {
    const taken = takenSet();
    let c1 = 0, c2 = 0;
    for (const pl of pool) if (!taken.has(pl.name)) { if (pl.cost === 1) c1++; else if (pl.cost === 2) c2++; }
    const teams = st.order.map(q => ({ q, ...teamState(q) }));
    return c => {
      let need1 = 0, rest = 0;
      for (const t of teams) {
        const me = t.q === p;
        if (me && t.slots <= 0) return false;
        const s = me ? t.slots - 1 : t.slots, L = me ? t.left - c : t.left;
        if (L < s) return false;
        if (s === 0) continue;
        const x = Math.max(0, 2 * s - L);
        need1 += x; rest += s - x;
      }
      const a1 = c1 - (c === 1 ? 1 : 0), a2 = c2 - (c === 2 ? 1 : 0);
      return need1 <= a1 && rest <= a1 - need1 + a2;
    };
  }
  const canPick = (c, p) => makeGuard(p)(c);

  // ---------- 画面切り替え ----------
  function show(screen) {
    st.screen = screen; save();
    ['setup', 'draft', 'result'].forEach(s => { $('s5d-' + s).hidden = s !== screen; });
    if (screen === 'setup') renderSetup();
    if (screen === 'draft') renderDraft();
    if (screen === 'result') renderResult();
  }

  // ---------- ① 参加人数 ----------
  function renderSetup() {
    document.querySelectorAll('.s5d-count button').forEach(b => {
      const on = Number(b.dataset.n) === st.n;
      b.setAttribute('aria-checked', String(on));
      b.classList.toggle('on', on);
    });
    const box = $('s5d-names');
    box.innerHTML = '';
    for (let i = 0; i < st.n; i++) {
      const lab = document.createElement('label');
      lab.className = 's5d-name';
      lab.innerHTML = `<span>${i + 1}</span><input type="text" maxlength="12" autocomplete="off" aria-label="${i + 1}人目の名前">`;
      const inp = lab.querySelector('input');
      inp.value = st.names[i] || defName(i);
      inp.addEventListener('input', () => { st.names[i] = inp.value; save(); renderOrder(); });
      inp.addEventListener('focus', () => { if (inp.value === defName(i)) inp.select(); });
      box.appendChild(lab);
    }
    renderOrder();
    const inProgress = st.picks.length > 0 && st.picks.length < totalPicks();
    $('s5d-resume').hidden = !inProgress;
    $('s5d-start').textContent = inProgress ? '新しくドラフト開始' : 'ドラフト開始';
  }
  function renderOrder() {
    $('s5d-order').innerHTML = st.order.map((p, i) => `<li><b>${i + 1}位</b><span>${esc(nameOf(p))}</span></li>`).join('');
  }
  document.querySelectorAll('.s5d-count button').forEach(b => b.addEventListener('click', () => {
    const n = Number(b.dataset.n);
    if (n === st.n) return;
    if (st.picks.length && !confirm('途中のドラフトは消えます。人数を変えますか？')) return;
    st = fresh(n, st.names);
    save(); renderSetup();
  }));
  $('s5d-reshuffle').addEventListener('click', () => {
    if (st.picks.length && !confirm('途中のドラフトは消えます。抽選し直しますか？')) return;
    st.picks = []; st.order = shuffle([...Array(st.n).keys()]); save(); renderSetup();
  });
  $('s5d-start').addEventListener('click', () => {
    if (!pool.length) return;
    if (st.picks.length && st.picks.length < totalPicks() && !confirm('途中のドラフトは消えます。最初から始めますか？')) return;
    st.names = st.names.map((_, i) => nameOf(i));
    st.picks = []; st.finishedAt = '';
    resetFilters();
    show('draft');
    window.scrollTo(0, 0);
  });
  $('s5d-resume').addEventListener('click', () => { if (pool.length) { show('draft'); window.scrollTo(0, 0); } });

  // ---------- ② ドラフト ----------
  function resetFilters() { $('s5d-q').value = ''; $('s5d-team').value = ''; $('s5d-band').value = ''; $('s5d-avail').checked = false; }

  function renderDraft() {
    const k = st.picks.length;
    if (k >= totalPicks()) { show('result'); return; }
    const p = drafterAt(k), ts = teamState(p);
    $('s5d-pickno').textContent = `全体${k + 1}位 ・ ${Math.floor(k / st.n) + 1}巡目`;
    $('s5d-who').textContent = nameOf(p);
    $('s5d-pts').textContent = ts.left;
    $('s5d-slots').textContent = ts.slots;
    const nk = k + 1 < totalPicks() ? nameOf(drafterAt(k + 1)) : '';
    $('s5d-next').textContent = nk ? `次は ${nk}` : '最後の指名';
    $('s5d-undo').disabled = k === 0;

    $('s5d-teams').className = 's5d-teams n' + st.n;
    $('s5d-teams').innerHTML = st.order.map(q => {
      const t = teamState(q);
      return `<div class="s5d-tm${q === p ? ' on' : ''}"><b>${esc(nameOf(q))}</b><span>${t.mine.length}/7人 ・ 残り${t.left}点</span></div>`;
    }).join('');
    renderList();
    $('s5d-log').innerHTML = st.picks.map((x, i) =>
      `<li><span>${i + 1}位</span>${esc(nameOf(x.by))} → ${esc(x.name)}（${esc(x.team_abbr)}・OVR${x.ovr}・${x.cost}点）</li>`).join('');
  }

  function renderList() {
    const k = st.picks.length;
    if (k >= totalPicks()) return;
    const ts = teamState(drafterAt(k)), guard = makeGuard(drafterAt(k));
    const taken = new Map(st.picks.map(x => [x.name, x.by]));
    const q = $('s5d-q').value.trim().toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '');
    const team = $('s5d-team').value, band = Number($('s5d-band').value), onlyOk = $('s5d-avail').checked;
    const rows = [];
    let shown = 0;
    for (const pl of pool) {
      if (team && pl.team_abbr !== team) continue;
      if (band && pl.cost !== band) continue;
      if (q && !pl.key.includes(q)) continue;
      const by = taken.get(pl.name);
      const ok = by === undefined && guard(pl.cost);
      if (onlyOk && !ok) continue;
      shown++;
      let state = '';
      if (by !== undefined) state = `<span class="s5d-st taken">${esc(nameOf(by))}が指名</span>`;
      else if (!ok) state = affordable(pl.cost, ts) ? '<span class="s5d-st short">1点選手が足りなくなる</span>' : '<span class="s5d-st short">点が足りない</span>';
      rows.push(`<li class="s5d-pl${by !== undefined ? ' is-taken' : ''}${by === undefined && !ok ? ' is-short' : ''}">
        <span class="ovr">${pl.ovr}</span>
        <span class="nm"><b>${esc(pl.name)}</b><small>${esc(pl.team_abbr)} ${esc(TEAM_JA[pl.team_abbr] || '')} ・ ${esc(pl.pos)}</small></span>
        <span class="pt c${pl.cost}">${pl.cost}<small>点</small></span>
        ${state || `<button type="button" class="s5d-pick" data-i="${pl.idx}" aria-label="${esc(pl.name)}を指名（${pl.cost}点）">指名</button>`}
      </li>`);
    }
    $('s5d-list').innerHTML = rows.join('');
    $('s5d-listmsg').textContent = shown === 0 ? '条件に合う選手がいません' : `${shown}人`;
  }
  ['s5d-q', 's5d-team', 's5d-band', 's5d-avail'].forEach(id => $(id).addEventListener(id === 's5d-q' ? 'input' : 'change', renderList));

  let pending = null;
  $('s5d-list').addEventListener('click', e => {
    const b = e.target.closest('.s5d-pick');
    if (!b) return;
    const pl = pool[Number(b.dataset.i)];
    const k = st.picks.length, p = drafterAt(k), ts = teamState(p);
    if (!pl || takenSet().has(pl.name) || !canPick(pl.cost, p)) return;
    pending = pl;
    $('s5d-sheet-who').textContent = `全体${k + 1}位 ・ ${nameOf(p)}`;
    $('s5d-sheet-h').textContent = `${pl.name} を指名する？`;
    $('s5d-sheet-sub').textContent = `${pl.team_abbr} ・ ${pl.pos} ・ OVR${pl.ovr} ・ ${pl.cost}点 → 残り${ts.left - pl.cost}点・残り${ts.slots - 1}枠`;
    $('s5d-sheet').hidden = false;
    $('s5d-ok').focus();
  });
  function closeSheet() { $('s5d-sheet').hidden = true; pending = null; }
  $('s5d-cancel').addEventListener('click', closeSheet);
  $('s5d-sheet').addEventListener('click', e => { if (e.target.id === 's5d-sheet') closeSheet(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('s5d-sheet').hidden) closeSheet(); });
  $('s5d-ok').addEventListener('click', () => {
    const pl = pending;
    closeSheet();
    if (!pl) return;
    const k = st.picks.length, p = drafterAt(k), ts = teamState(p);
    if (takenSet().has(pl.name) || !canPick(pl.cost, p)) return;
    st.picks.push({ by: p, name: pl.name, team: pl.team, team_abbr: pl.team_abbr, pos: pl.pos, ovr: pl.ovr, cost: pl.cost });
    if (st.picks.length >= totalPicks()) { st.finishedAt = new Date().toISOString(); show('result'); window.scrollTo(0, 0); return; }
    save();
    $('s5d-q').value = '';
    renderDraft();
    $('s5d-now').scrollIntoView({ block: 'start' });
  });
  $('s5d-undo').addEventListener('click', () => {
    if (!st.picks.length) return;
    st.picks.pop(); save(); renderDraft();
  });
  $('s5d-quit').addEventListener('click', () => { show('setup'); window.scrollTo(0, 0); });

  // ---------- ③ 結果 ----------
  function renderResult() {
    const d = st.finishedAt ? new Date(st.finishedAt) : new Date();
    $('s5d-result-date').textContent = `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')} ・ ${st.n}人ドラフト ・ 持ち点26・1人7人`;
    // v2: 先頭に順位表（平均OVR順・同点は同順位）＋チームごとのコンパクトな表。1位に「平均OVR 1位」バッジ
    const rows = st.order.map((p, i) => {
      const t = teamState(p);
      const total = t.mine.reduce((a, x) => a + x.ovr, 0);
      return { p, i, t, total, avg: t.mine.length ? total / t.mine.length : 0 };
    });
    const bestAvg = Math.max(...rows.map(r => r.avg));
    const bestTotal = Math.max(...rows.map(r => r.total));
    const ranked = [...rows].sort((a, b) => b.avg - a.avg || a.i - b.i);
    ranked.forEach((r, k) => { r.rank = k > 0 && r.avg === ranked[k - 1].avg ? ranked[k - 1].rank : k + 1; });
    const badge = '<span class="s5d-badge">平均OVR 1位</span>';
    $('s5d-rank').innerHTML = `<thead><tr><th>順位</th><th>名前</th><th class="num">平均OVR</th><th class="num">合計OVR</th><th class="num">使った点</th></tr></thead><tbody>` +
      ranked.map(r => `<tr class="${r.avg === bestAvg ? 'win' : ''}"><td class="rk">${r.rank}位</td><td class="nm">${esc(nameOf(r.p))}${r.avg === bestAvg ? badge : ''}</td>` +
        `<td class="num${r.avg === bestAvg ? ' top' : ''}">${r.avg.toFixed(1)}</td><td class="num${r.total === bestTotal ? ' top' : ''}">${r.total}</td><td class="num">${r.t.spent}<i>/26</i></td></tr>`).join('') + '</tbody>';
    const shortName = nm => { const a = String(nm).split(' '); return a.length > 1 ? a[0].charAt(0) + '. ' + a.slice(1).join(' ') : nm; };
    $('s5d-results').className = 's5d-results n' + st.n;
    $('s5d-results').innerHTML = ranked.map(r => {
      const trs = r.t.mine.map(x => `<tr><td class="o">${x.ovr}</td><td class="n" title="${esc(x.name)}"><span class="fn">${esc(x.name)}</span><span class="sn">${esc(shortName(x.name))}</span><small>${esc(x.team_abbr)}・${esc(x.pos)}</small></td><td class="c">${x.cost}</td></tr>`).join('');
      return `<article class="s5d-card${r.avg === bestAvg ? ' win' : ''}" data-spent="${r.t.spent}">
        <header><span class="no">${r.rank}位</span><h2>${esc(nameOf(r.p))}</h2><span class="avg"><small>平均</small>${r.avg.toFixed(1)}</span></header>
        <table><tbody>${trs}</tbody></table>
      </article>`;
    }).join('');
  }
  $('s5d-again').addEventListener('click', () => { st = fresh(st.n, st.names); save(); show('setup'); window.scrollTo(0, 0); });

  // ---------- データ読み込み ----------
  function fmtUpdated(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return '—';
    const j = new Date(d.getTime() + 9 * 3600e3);
    const p2 = v => String(v).padStart(2, '0');
    return `${j.getUTCFullYear()}年${j.getUTCMonth() + 1}月${j.getUTCDate()}日 ${p2(j.getUTCHours())}:${p2(j.getUTCMinutes())}（日本時間）`;
  }
  $('s5d-start').disabled = true;
  fetch(DATA_URL, { cache: 'no-cache' })
    .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(data => {
      dataUpdated = data.updated || '';
      $('s5d-updated').textContent = fmtUpdated(dataUpdated);
      pool = (data.players || [])
        .filter(p => p && p.name && Number(p.ovr) >= 60)
        .map(p => ({ name: p.name, team: p.team, team_abbr: p.team_abbr, pos: p.pos, ovr: Number(p.ovr), cost: cost(Number(p.ovr)) }))
        .sort((a, b) => b.ovr - a.ovr || a.name.localeCompare(b.name));
      pool.forEach((p, i) => { p.idx = i; p.key = p.name.toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, ''); });
      const teams = [...new Set(pool.map(p => p.team_abbr))].sort();
      $('s5d-team').insertAdjacentHTML('beforeend', teams.map(t => `<option value="${esc(t)}">${esc(t)} ${esc(TEAM_JA[t] || '')}</option>`).join(''));
      $('s5d-start').disabled = false;
      $('s5d-loadmsg').textContent = `選手${pool.length}人（OVR60以上）`;
      if (initialScreen !== 'setup') show(initialScreen);
    })
    .catch(() => { $('s5d-loadmsg').textContent = '選手データを読み込めませんでした。時間をおいて再読み込みしてください。'; });

  // データが来るまでは参加人数を出しておく（保存先の画面はデータ読み込み後に戻す）
  const initialScreen = st.screen;
  ['setup', 'draft', 'result'].forEach(s => { $('s5d-' + s).hidden = s !== 'setup'; });
  renderSetup();
})();
