'use strict';
const modes = [
  ['Clube do Ritmo', 'Acerte a linha verde e mantenha a sequência.'],
  ['Memória Musical', 'Ouça a frase. Depois, repita a sequência sem ver as notas.'],
  ['Caça às Notas', 'Encontre oito notas sorteadas antes que passem pela linha.'],
  ['Maestro', 'Leia a pauta e siga o cursor. Cada nota tem uma vez.'],
  ['Dueto', 'Toquem juntos. Uma pessoa faz o baixo e a outra, a melodia.'],
  ['Ouvido de Ouro', 'Escute uma nota de cada vez e descubra qual foi.'],
  ['Grande Show', 'Toque a música inteira, sem perder o pulso.'],
];
const levels = [
  ['Descoberta', 'Siga a tecla iluminada. Solte antes de tocar a mesma nota outra vez.'],
  ['Ritmo', 'Toque quando a barra encostar na linha verde. Barras longas pedem sustentação.'],
  ['Sem nomes', 'Reconheça a posição de cada nota. As letras ficam no teclado.'],
  ['Leitura guiada', 'Compare a barra com a nota escrita na pauta.'],
  ['Partitura', 'Leia a pauta e siga o cursor. As barras saíram de cena.'],
  ['Memória', 'Ouça a frase e toque sem ver as notas. A base continua.'],
  ['Apresentação', 'Só a contagem inicial. Mantenha o tempo com as mãos.'],
];
const sound = new Sound();
const storageKey = 'petorlandia.ritmo.1';
function student(nick) {
  return {
    nick,
    stars: 0,
    history: [],
    practice: {},
    instrument: 'Piano',
    scene: 'Noite',
    badges: [],
    daily: {},
  };
}
let db = { current: 0, people: [student('Visitante')] };
try {
  const saved = JSON.parse(localStorage.getItem(storageKey));
  if (saved?.people?.[saved.current]) db = saved;
} catch {
  $('saveNote').textContent = 'Progresso só nesta sessão';
}
function save() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(db));
  } catch {
    $('saveNote').textContent = 'Progresso só nesta sessão';
  }
}
const person = () => db.people[db.current];
const option = (id, label) => '<option value="' + esc(id) + '">' + esc(label) + '</option>';
const pick = (key, title, description = '', active = false) =>
  '<button data-pick="' +
  esc(key) +
  '" class="pick ' +
  (active ? 'active' : '') +
  '">' +
  esc(title) +
  '<small>' +
  esc(description) +
  '</small></button>';
// Mantém a chave local AAAA-MM-DD das missões, inclusive perto da meia-noite.
function dailyKey(date = new Date()) {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}
const startOfWeek = () => {
  const d = new Date();
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return dailyKey(d);
};
function refreshUser() {
  const u = person();
  $('nickname').textContent = u.nick;
  $('stars').textContent = u.stars + ' ★';
  document.body.classList.toggle('won', u.stars >= 15);
  document.body.classList.toggle('solo', u.stars >= 6);
  document.querySelector('.stage').dataset.scene = u.scene;
  sound.instrument = u.instrument;
}
function modal(title, html, action) {
  $('heading').textContent = title;
  $('content').innerHTML = html;
  $('content').onclick = (e) => {
    const item = e.target.closest('[data-pick]');
    if (item) action?.(item.dataset.pick);
  };
  if (!$('modal').open) $('modal').showModal();
  $('modal').scrollTop = 0;
}
function closeModal() {
  $('modal').close();
}
let toastTimer;
function tell(s) {
  if ($('modal').open) {
    let info = $('dialogStatus');
    if (!info) {
      info = document.createElement('p');
      info.id = 'dialogStatus';
      info.className = 'hint';
      $('content').prepend(info);
    }
    info.textContent = s;
    $('modal').scrollTop = 0;
    return;
  }
  $('toast').textContent = s;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($('toast').hidden = true), 4800);
}
const msg = (s) => {
  if ($('message').textContent !== s) $('message').textContent = s;
};
const canEdit = () => phase === 'idle';
const studioInitial = document.body.dataset.page === 'estudio';
let studio = studioInitial,
  song = studio ? ODE : PRACTICE,
  game = 0,
  level = 1;
let phase = 'idle',
  resumePhase = '',
  cycle = 0,
  raf,
  timer,
  zero = 0,
  position = 0;
let lo = 0,
  hi = 2,
  spb = 60 / 72,
  beats = 8,
  round,
  events = [],
  original = [],
  backing = [],
  plan = [],
  planIndex = 0;
let bonus = null,
  repeat = false,
  metronome = true,
  band = true,
  latency = 0,
  flashUntil = 0,
  flashText = '';
let lastMicTest = 0;
let source = 'Teclas',
  port = null,
  midiAccess = null,
  micReady = false,
  latest = null,
  seenBar = -1;
let practiceReturn = null,
  review = null,
  duoSwap = false;
const held = new Map(),
  pendingPedal = new Map();
const keys = new Map(),
  bindings = new Map(),
  geometry = new Map();
const ctx = $('lanes').getContext('2d');
const pulses = [...document.querySelectorAll('.pulse i')];
const track = () => $('track').value;
const currentTime = () => sound.now() - zero;
const bpm = () => +$('bpm').value;
const randomKey = () => [60, 62, 64, 65, 67][Math.floor(Math.random() * 5)];
const levelNames = levels.map(([text], i) => option(i, i + 1 + ' · ' + text)).join('');
$('level').innerHTML = levelNames;
function parts() {
  let options = option('melody', 'Melodia simplificada') + option('all', 'Todas as notas');
  song.parts.forEach((p, i) => {
    options += option(i, p);
    const voices = new Set(song.notes.filter((n) => n.hand === i).map((n) => n.voice));
    if (voices.size > 1) for (const v of voices) options += option(i + ':' + v, p + ' · voz ' + v);
  });
  $('track').innerHTML = options;
  $('track').value = song === DUO || song === CHORDS ? 'all' : 'melody';
}
function chooseSong(next, whole = studio) {
  song = next;
  parts();
  lo = 0;
  hi = whole ? song.bars : Math.min(2, song.bars);
  practiceReturn = review = null;
  $('bpm').value = song.bpm;
  if (game === 4 && song !== DUO) game = 0;
  if (game === 3 || game === 1) $('track').value = 'melody';
  if ([2, 5].includes(game)) game = 0;
  if (game === 6) hi = song.bars;
  prepare();
}
function setGame(i) {
  game = i;
  practiceReturn = review = null;
  repeat = false;
  duoSwap = false;
  level = [1, 5, 1, 4, 1, 5, 4][i];
  if (i === 4) {
    song = DUO;
    parts();
    $('bpm').value = 68;
  }
  if ([2, 5].includes(i)) {
    song = SCALE;
    parts();
    $('bpm').value = i === 5 ? 55 : 76;
  }
  lo = 0;
  hi = i === 6 ? song.bars : Math.min(i === 4 ? 4 : 2, song.bars);
  if (i === 1 || i === 3) $('track').value = 'melody';
  prepare();
}
function selected() {
  const begin = song.starts[lo],
    end = song.starts[hi];
  const cut = (notes) =>
    notes
      .filter((n) => n.b >= begin && n.b < end)
      .map((n) => ({ ...n, b: n.b - begin, d: Math.min(n.d, end - n.b) }));
  original = cut(song.notes);
  const chosen = MUSIC.select(song, track());
  events = cut(chosen);
  const active = new Set(chosen);
  backing = cut(song.notes.filter((n) => !active.has(n) && (n.hand !== 0 || track() !== 'melody')));
  beats = end - begin;
  if (game === 2 || game === 5) {
    const gap = game === 5 ? 2 : 1;
    if (!bonus)
      bonus = Array.from({ length: 8 }, (_, i) => ({
        m: randomKey(),
        b: i * gap,
        d: 1,
        bar: Math.floor((i * gap) / 4),
        hand: 0,
      }));
    original = events = bonus;
    backing = [];
    beats = 8 * gap;
  }
  spb = 60 / bpm();
  round = new MUSIC.Round(events, bpm(), level);
}
function updateScore() {
  $('hits').textContent = round.hits + '/' + round.notes.length;
  $('combo').textContent = round.combo;
}
function lock() {
  const live = phase !== 'idle';
  for (const id of [
    'song',
    'track',
    'bpm',
    'from',
    'to',
    'games',
    'practice',
    'studio',
    'level',
    'profile',
    'settings',
    'daily',
    'teacher',
    'load',
    'loop',
    'listen',
    'originalScore',
    'returnFull',
  ])
    $(id).disabled = live;
  $('track').disabled ||= game === 4;
  $('level').disabled ||= [1, 2, 3, 5].includes(game);
  $('song').title = song.title + ' · Trocar música';
  $('from').disabled ||= game === 6;
  $('to').disabled ||= game === 6;
  $('start').innerHTML =
    live && phase !== 'paused'
      ? icon('pause') + ' Pausar'
      : icon('play') + (live ? ' Retomar' : ' Tocar');
  $('stop').hidden = !live;
  $('loop').setAttribute('aria-pressed', String(repeat));
  $('loop').title = repeat ? 'Desativar repetição' : 'Repetir trecho';
  $('start').disabled = !live && !events.length;
  $('listen').disabled = live || !original.length;
}
function prepare() {
  cycle++;
  clearTimeout(timer);
  cancelAnimationFrame(raf);
  phase = 'idle';
  sound.silence();
  held.clear();
  pendingPedal.clear();
  position = 0;
  flashUntil = 0;
  seenBar = -1;
  micReady = false;
  const special = game === 2 || game === 5;
  if (!special) bonus = null;
  $('returnFull').hidden = !practiceReturn;
  $('originalScore').hidden = !song.xml;
  $('level').value = level;
  $('number').textContent = level + 1 + ' / 7';
  $('studio').classList.toggle('selected', studio);
  $('practice').classList.toggle('selected', !studio);
  $('studioTools').hidden = !studio || special;
  $('tracks').hidden = special || (!studio && song.parts.length === 1 && song !== CHORDS);
  $('label').textContent = studio ? 'Estúdio' : 'Repertório';
  $('gameName').textContent = modes[game][0];
  $('objective').textContent = modes[game][1];
  $('title').textContent = special ? 'Desafio surpresa' : song.title;
  $('tempo').textContent = bpm() + ' BPM';
  $('from').max = $('to').max = song.bars;
  $('from').value = lo + 1;
  $('to').value = hi;
  $('measures').hidden = special;
  selected();
  buildKeys();
  updateScore();
  lock();
  if (source === 'Microfone' && performance.now() - lastMicTest < 5000 && lastMicTest > 0)
    micReady = true;
  $('tipTitle').textContent = review
    ? 'Revisão sem ajuda'
    : practiceReturn
      ? 'Trecho em foco'
      : game
        ? modes[game][0]
        : 'Missão · ' + levels[level][0];
  $('tip').textContent = game ? modes[game][1] : levels[level][1];
  if (!studio && !game && lo === 0 && level < 2 && source === 'Teclas') {
    const seq = events
      .slice(0, 4)
      .map((n) => [...bindings.entries()].find((pair) => pair[1] === n.m)?.[0])
      .filter(Boolean);
    if (seq.length === 4)
      $('tip').textContent = 'Comece com ' + seq.join(' · ') + '. ' + levels[level][1];
  }
  if (game === 4)
    $('tip').textContent =
      'Baixo em ' +
      (duoSwap ? 'J K L' : 'A S D') +
      ' e melodia em ' +
      (duoSwap ? 'A S D F G' : "J K L ; '") +
      '. Abra Ajustes para trocar.';
  if (practiceReturn) $('tip').textContent = 'Domine esta passagem para voltar à frase inteira.';
  if (review)
    $('tip').textContent = 'Primeira tentativa sem ouvir antes. Veja se consegue lembrar da frase.';
  if (!events.length) msg('Trecho sem notas nesta parte. Escolha outros compassos.');
  else
    msg(
      game === 5
        ? 'Escute cada som e responda no pulso seguinte.'
        : game === 1
          ? 'Aperte Tocar. Primeiro ouça, depois repita.'
          : level >= 4
            ? levels[level][1]
            : 'Toque quando a nota encostar na linha verde.',
    );
  render(-0.42);
  drawPaper();
}
function setSection(f, t) {
  lo = MUSIC.clamp((parseInt(f) || 1) - 1, 0, song.bars - 1);
  hi = MUSIC.clamp(parseInt(t) || song.bars, lo + 1, song.bars);
  practiceReturn = review = null;
  prepare();
}
function drawPaper() {
  if ($('studioTools').hidden) return;
  const byBar = new Map();
  for (const n of MUSIC.select(song, track())) {
    if (!byBar.has(n.bar)) byBar.set(n.bar, []);
    byBar.get(n.bar).push({ ...n, b: n.b - song.starts[n.bar] });
  }
  $('paper').innerHTML = Array.from(
    { length: Math.min(song.bars, 500) },
    (_, i) =>
      '<button title="Treinar compasso ' +
      (i + 1) +
      '" data-bar="' +
      i +
      '">' +
      sheet(byBar.get(i) || [], song.starts[i + 1] - song.starts[i], false, i + 1) +
      '</button>',
  ).join('');
  if ($('paper').children[lo]) $('paper').children[lo].classList.add('current');
}
function buildKeys() {
  keys.clear();
  bindings.clear();
  geometry.clear();
  $('keys').replaceChildren();
  const pitches = events.map((n) => n.m);
  let low = 60,
    high = 64;
  if (pitches.length) {
    low = Math.min(...pitches);
    high = Math.max(...pitches);
  }
  if (game === 2 || game === 5 || song === SCALE) {
    low = 60;
    high = 67;
  } else if (song === ODE && hi <= 8) {
    low = 67;
    high = 74;
  } else if (song === PRACTICE && hi <= 10) {
    low = 59;
    high = Math.max(67, high);
  }
  if (MUSIC.black(low)) low--;
  if (MUSIC.black(high)) high++;
  while (high - low < 7 && high < 127) high++;
  if (MUSIC.black(high)) high++;
  const range = Array.from({ length: high - low + 1 }, (_, i) => low + i);
  const whites = range.filter((m) => !MUSIC.black(m));
  const active = new Set(pitches);
  const whiteLetters = "ASDFGHJKL;'/ZXCVBNM,.",
    blackLetters = 'WETYUIOP[]1234567890-=';
  let w = 0,
    k = 0;
  $('keys').classList.toggle('dense', whites.length > 8);
  for (const m of range) {
    const isBlack = MUSIC.black(m);
    let letter = isBlack ? (active.has(m) ? blackLetters[k++] : '') : whiteLetters[w];
    if (game === 4) {
      const bass = duoSwap ? 'JKL' : 'ASD',
        melody = duoSwap ? 'ASDFG' : "JKL;'";
      letter = m < 60 ? bass[[48, 50, 55].indexOf(m)] : melody[[60, 62, 64, 65, 67].indexOf(m)];
    }
    const width = (isBlack ? 0.54 : 1) / whites.length,
      mid = (w + (isBlack ? 0 : 0.5)) / whites.length;
    if (!isBlack) w++;
    const key = document.createElement('button');
    key.className = (isBlack ? 'black ' : '') + (active.has(m) || !isBlack ? '' : 'inactive');
    key.style.left = 100 * (mid - width / 2) + '%';
    key.style.width = 'calc(' + 100 * width + '% - 1px)';
    key.dataset.pitch = m;
    key.setAttribute('aria-label', MUSIC.name(m) + (letter ? ' tecla ' + letter : ''));
    if (letter) bindings.set(letter, m);
    const label = level === 2 ? '' : MUSIC.name(m, whites.length > 7 && !isBlack);
    key.innerHTML = '<span>' + label + '</span>' + (letter ? '<kbd>' + esc(letter) + '</kbd>' : '');
    key.onpointerdown = (e) => {
      e.preventDefault();
      key.setPointerCapture(e.pointerId);
      input(m, 'p' + e.pointerId);
    };
    key.onpointerup = key.onpointercancel = key.onlostpointercapture = (e) => release('p' + e.pointerId);
    key.onclick = (e) => {
      if (e.detail === 0) {
        input(m, 'assist');
        release('assist');
      }
    };
    $('keys').append(key);
    keys.set(m, key);
    geometry.set(m, { mid, width, isBlack });
  }
  $('range').textContent =
    MUSIC.name(low) +
    ' – ' +
    MUSIC.name(high) +
    ' · ' +
    events.length +
    ' notas · ' +
    (game === 4 ? '2 pessoas' : Math.round(beats * spb) + ' s');
  if (whites.length > whiteLetters.length) $('range').textContent += ' · prefira MIDI';
}
function markScore(b, listen) {
  let bar = lo;
  const count = game === 2 || game === 5 ? beats / 4 : hi;
  const offset = (i) => (game === 2 || game === 5 ? i * 4 : song.starts[i] - song.starts[lo]);
  while (bar + 1 < count && offset(bar + 1) <= b) bar++;
  const start = offset(bar),
    span = offset(bar + 1) - start;
  const show = listen || [0, 1, 3, 4].includes(level);
  if (seenBar !== bar) {
    seenBar = bar;
    const source = listen ? original : events;
    $('staff').innerHTML = show
      ? sheet(
          source
            .filter((n) => n.b >= start && n.b < start + span)
            .map((n) => ({ ...n, b: n.b - start })),
          span,
          level <= 1,
          bar + 1,
          true,
        )
      : '<span>' +
        (level === 2
          ? 'Observe as posições'
          : game === 5
            ? 'Qual foi a nota?'
            : 'Compasso ' + (bar + 1) + ' · ' + levels[level][0]) +
        '</span>';
    if (studio) {
      $('paper').querySelector('.current')?.classList.remove('current');
      $('paper').children[bar]?.classList.add('current');
    }
  }
  $('cursor')?.setAttribute('x', 67 + 427 * MUSIC.clamp((b - start) / span, 0, 1));
}
let firstVisible = 0;
let sparks = [];
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
function burst(m) {
  const geo = geometry.get(m);
  if (!geo || reduceMotion.matches) return;
  sparks.push({ x: geo.mid, start: performance.now() });
}
function render(b) {
  const c = $('lanes'),
    w = c.clientWidth,
    h = c.clientHeight,
    dpr = Math.min(2, devicePixelRatio || 1);
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const scale = h / 4.15;
  const listen =
    phase === 'listen' ||
    phase === 'demo' ||
    (phase === 'paused' && ['listen', 'demo'].includes(resumePhase));
  const guided = listen || level < 4;
  const silent = level === 6 && !listen && b >= 0;
  const live = phase !== 'idle';
  const down = new Set([...held.values()].map((v) => v.m));
  if (listen) for (const n of original) if (b >= n.b && b < n.b + n.d * 0.85) down.add(n.m);
  const next = round.notes[round.next];
  for (const [m, { mid, width, isBlack }] of geometry) {
    const k = keys.get(m);
    k.classList.toggle('pressed', down.has(m));
    k.classList.toggle('focus', !listen && level === 0 && next?.m === m && next.b - b <= 1);
    if (!isBlack) {
      ctx.fillStyle = Math.floor(mid / width) % 2 ? '#b69cff0c' : '#bfa9ff1a';
      ctx.fillRect(w * (mid - width / 2), 0, w * width - 1, h);
    }
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  if (!silent)
    for (let i = Math.ceil(b); i <= Math.min(beats, b + 5); i++) {
      const y = h - (i - b) * scale;
      ctx.fillStyle = i % 4 === 0 ? '#ded3ff6b' : '#d8caff30';
      ctx.fillRect(0, y, w, 1.2);
    }
  if (guided) {
    const rows = listen ? original : round.notes;
    if (!live || firstVisible > rows.length) firstVisible = 0;
    while (firstVisible < rows.length && rows[firstVisible].b + rows[firstVisible].d < b - 0.5)
      firstVisible++;
    for (let i = firstVisible; i < rows.length && rows[i].b < b + 4.2; i++) {
      const n = rows[i],
        geo = geometry.get(n.m);
      if (!geo || n.status === 'miss' || n.status === 'wrong') continue;
      const x = w * geo.mid,
        y = h - (n.b - b) * scale,
        thick = Math.min(45, scale * 0.62, Math.max(14, n.d * scale * 0.85));
      const ww = Math.min(96, w * geo.width * (geo.isBlack ? 0.94 : 0.78));
      ctx.fillStyle = n.hand
        ? '#ffbe8a'
        : geo.isBlack
          ? '#ff96ca'
          : colors[Math.floor(geo.mid / geo.width) % 7];
      if (n.d >= 1.45) {
        ctx.globalAlpha = 0.55;
        ctx.fillRect(x - ww * 0.18, y - n.d * scale, ww * 0.36, n.d * scale);
        ctx.globalAlpha = 1;
      }
      if (n.status === 'ok' || y > h + thick) continue;
      ctx.beginPath();
      ctx.roundRect(x - ww / 2, y - thick, ww, thick, Math.min(11, ww / 3));
      ctx.fill();
      ctx.fillStyle = '#231e39';
      ctx.font = '800 ' + Math.min(17, Math.max(9, ww * 0.34), thick * 0.6) + 'px system-ui';
      if (level !== 2 || listen) ctx.fillText(MUSIC.name(n.m, false), x, y - thick / 2, ww * 0.92);
    }
  } else {
    ctx.fillStyle = '#ebe3ff';
    ctx.font = 'bold 17px system-ui';
    ctx.fillText(
      level === 4
        ? 'Siga a pauta ↑'
        : level === 6
          ? 'O palco é seu'
          : game === 5
            ? 'Ouça e responda'
            : 'Toque de memória',
      w / 2,
      h * 0.55,
    );
    if (!silent && b >= 0) {
      ctx.font = '800 28px system-ui';
      ctx.fillStyle = '#d5fb7d';
      ctx.fillText((Math.floor(b) % 4) + 1, w / 2, h * 0.76);
    }
  }
  const now = performance.now();
  sparks = sparks.filter((s) => live && now - s.start < 320);
  for (const s of sparks) {
    const k = (now - s.start) / 320;
    ctx.fillStyle = '#e4ff92';
    ctx.globalAlpha = 1 - k;
    for (let j = -3; j <= 3; j++) {
      ctx.beginPath();
      ctx.arc(s.x * w + j * 14 * k, h - 80 * k * (1 - Math.abs(j) / 7), 3.8 * (1 - k), 0, 2 * Math.PI);
      ctx.fill();
    }
  }
  ctx.globalAlpha = 1;
  $('progress').firstChild.style.width = 100 * MUSIC.clamp(b / beats, 0, 1) + '%';
  $('count').textContent = live && b < 0 ? Math.min(4, Math.ceil(-b)) : '';
  $('flash').textContent = performance.now() < flashUntil ? flashText : '';
  pulses.forEach((p, i) =>
    p.classList.toggle('lit', live && !silent && ((Math.floor(b) % 4) + 4) % 4 === i),
  );
  markScore(b, listen);
}

// O relógio de áudio governa a animação, a avaliação e o agendamento.
// Agendar só os próximos 140 ms permite pausar sem enfileirar uma música inteira.
function schedule() {
  if (!['play', 'demo', 'listen'].includes(phase)) return;
  while (planIndex < plan.length && zero + plan[planIndex].t < sound.now() + 0.14) {
    let { m, t, len, vol, type } = plan[planIndex++];
    if (zero + t + len > sound.now()) sound.tone(m, zero + t, len, vol, type);
  }
  timer = setTimeout(schedule, 35);
}
function startClock(offset = -4) {
  const hear = phase === 'demo' || phase === 'listen';
  const microphone = source === 'Microfone' && !hear;
  plan = [];
  planIndex = 0;
  firstVisible = 0;
  seenBar = -1;
  flashUntil = 0;
  const add = (m, b, d, vol, type) => plan.push({ m, t: b * spb, len: d * spb, vol, type });
  if (hear) for (const n of original) add(n.m, n.b, n.d * 0.93, 0.35);
  if (!hear && game === 5) {
    add(60, -3, 0.65, 0.32);
    for (const n of events) add(n.m, n.b - 1, 0.62, 0.4);
  }
  for (let i = -4; i < beats; i++) {
    if (i < 0 || (metronome && !microphone && (level !== 6 || hear) && game !== 5))
      add(i % 4 === 0 ? 87 : 81, i, 0.072 / spb, i < 0 ? 0.21 : 0.09, 'click');
    if (
      i >= 0 &&
      !microphone &&
      band &&
      game !== 5 &&
      level !== 6 &&
      !backing.length &&
      song.parts.length === 1
    ) {
      if (song === ODE && i % 2 === 0)
        add([43, 38, 38, 43, 43, 38, 43, 38][(lo * 2 + i / 2) % 8], i, 1.5, 0.18, 'Baixo');
      if (song === PRACTICE && i % 2 === 0) add(i % 4 === 0 ? 40 : 47, i, 1.35, 0.14, 'Baixo');
      if (person().stars >= 6 && i % 2 === 1) add(95, i, 0.07, 0.038, 'click');
    }
  }
  if (!hear && !microphone && band && level !== 6)
    for (const n of backing) add(n.m, n.b, n.d * 0.95, 0.2);
  plan.sort((x, y) => x.t - y.t);
  zero = sound.now() - offset * spb + 0.025;
  sound.listener.reset();
  lock();
  schedule();
  frame();
}
async function begin(kind = 'play') {
  if (!canEdit()) return;
  if (kind === 'play' && !events.length) return;
  if (kind === 'play' && source === 'Microfone') {
    if (events.some((n, i) => i && n.b === events[i - 1].b)) {
      tell('O microfone escuta uma nota de cada vez. Escolha Melodia simplificada ou use MIDI.');
      return;
    }
    if (game === 5) {
      tell('Use as teclas ou MIDI para evitar que o microfone responda ao próprio som.');
      return;
    }
  }
  if (kind === 'play' && [1, 5].includes(game) && sound.muted) {
    tell('Ligue o som para este desafio.');
    return;
  }
  prepare();
  const token = cycle;
  phase = kind === 'play' && game === 1 ? 'demo' : kind;
  lock();
  try {
    await sound.ready();
  } catch {
    prepare();
    tell('Não foi possível ativar o áudio. Tente outro navegador.');
    return;
  }
  if (token !== cycle) return;
  $('toast').hidden = true;
  const bounds = document.querySelector('.stage').getBoundingClientRect();
  if (bounds.top < 0 || bounds.bottom > innerHeight) document.querySelector('.stage').scrollIntoView();
  startClock();
}
function pause() {
  if (phase === 'paused' || phase === 'idle') return;
  position = currentTime();
  resumePhase = phase;
  phase = 'paused';
  clearTimeout(timer);
  cancelAnimationFrame(raf);
  sound.silence();
  held.clear();
  pendingPedal.clear();
  lock();
  render(position / spb);
  msg('Pausa · retome a partir deste ponto.');
}
async function resume() {
  const token = cycle;
  await sound.ready();
  if (token !== cycle || phase !== 'paused') return;
  phase = resumePhase;
  zero = sound.now() - position;
  planIndex = plan.findIndex((e) => e.t >= position);
  if (planIndex < 0) planIndex = plan.length;
  for (const e of plan.slice(0, planIndex))
    if (e.t + e.len > position + 0.06)
      sound.tone(e.m, sound.now(), e.t + e.len - position, e.vol, e.type);
  sound.listener.reset();
  lock();
  schedule();
  frame();
}
function flash(text, duration = 450) {
  flashText = text;
  flashUntil = performance.now() + duration;
}
function frame() {
  if (['paused', 'idle'].includes(phase)) return;
  const t = currentTime(),
    b = t / spb;
  const wait = source === 'Microfone' ? 0.115 : 0;
  if (phase === 'play') {
    if (round.expire(t - latency - wait).length) {
      flash('Próxima nota!', 300);
      updateScore();
    }
    if (b < -0.2)
      msg(
        game === 5
          ? b < -1
            ? 'Referência · Dó4 no segundo pulso.'
            : 'Ouça e responda no próximo pulso.'
          : 'Prepare-se · entre depois da contagem.',
      );
    else if (game === 5) msg(Math.floor(b) % 2 === 0 ? 'Sua vez!' : 'Ouça a nota…');
    else if (performance.now() > flashUntil)
      msg(
        level === 6
          ? 'O palco é seu.'
          : repeat
            ? 'Repetição ativa · mantenha a pulsação.'
            : 'Siga o pulso · ' + (round.notes.length - round.next) + ' notas pela frente.',
      );
  } else msg(phase === 'demo' ? 'Memorize a frase. Depois é sua vez.' : 'Ouça e acompanhe a música.');
  render(b);
  if (
    t >=
    Math.max(beats * spb, (round.notes.at(-1)?.time || 0) + 0.23) +
      (phase === 'play' ? wait + Math.max(0, latency) : 0)
  ) {
    clearTimeout(timer);
    sound.silence();
    if (phase === 'demo') {
      phase = 'play';
      startClock();
      return;
    }
    if (phase === 'listen') {
      if (repeat) startClock(0);
      else {
        prepare();
        msg('Sua vez! Aperte Tocar.');
      }
    } else finish();
    return;
  }
  raf = requestAnimationFrame(frame);
}
function grade(m, t) {
  if (phase !== 'play' || t < -0.23) return;
  const n = round.attack(m, t);
  let text;
  if (!n) text = 'Toque extra';
  else if (n.status === 'wrong') {
    text =
      level >= 5
        ? 'Outra tecla'
        : Math.abs(n.m - m) === 12
          ? m > n.m
            ? 'Uma oitava abaixo'
            : 'Uma oitava acima'
          : 'Era ' + MUSIC.name(n.m);
    const key = keys.get(m);
    key?.classList.add('wrong');
    setTimeout(() => key?.classList.remove('wrong'), 210);
  } else {
    burst(m);
    const timing = Math.abs(n.dt) <= 80 ? 'Perfeito!' : n.dt < 0 ? 'Um pouco cedo' : 'Um pouco tarde';
    text = round.combo % 10 === 0 ? round.combo + ' em série!' : timing;
  }
  flash(text);
  msg(text + (n?.status === 'ok' ? ' · ' + (n.dt > 0 ? '+' : '') + n.dt + ' ms' : ''));
  updateScore();
  return n;
}
function input(m, id, stamp) {
  if (held.has(id) || $('modal').open || phase === 'paused') return;
  if (source !== 'Teclas' && !id.startsWith('m')) return;
  if (source !== 'MIDI' && id.startsWith('m')) return;
  if (!sound.ctx || sound.ctx.state === 'suspended')
    sound.ready().catch(() => tell('Áudio indisponível.'));
  // Reatacar a mesma tecla encerra a nota anterior, mesmo com o pedal abaixado.
  if (pendingPedal.has(id)) endNote(id, pendingPedal.get(id));
  if (source === 'Teclas' || (source === 'MIDI' && synthMIDI)) sound.down(m, id);
  // Converter o instante DOM da tecla para o relógio musical.
  const elapsed = stamp ? MUSIC.clamp((performance.now() - stamp) / 1000, 0, 0.15) : 0;
  const n = phase === 'play' ? grade(m, currentTime() - elapsed - latency) : null;
  held.set(id, { m, n });
  keys.get(m)?.classList.add('pressed');
  if (canEdit()) msg(MUSIC.name(m) + ' · toque livre');
}
function endNote(id, entry) {
  pendingPedal.delete(id);
  if (phase === 'play' && entry.n) round.release(entry.n, currentTime() - latency);
  sound.up(id);
}
function liftPedal() {
  sound.pedal = false;
  for (const [id, entry] of pendingPedal) endNote(id, entry);
}
function release(id) {
  const entry = held.get(id);
  if (!entry) return;
  if (sound.pedal) pendingPedal.set(id, entry);
  else endNote(id, entry);
  held.delete(id);
  keys.get(entry.m)?.classList.remove('pressed');
}
let synthMIDI = false;
function midiEvent(e) {
  const [s, m, v] = e.data,
    status = s & 240,
    id = 'm' + (s % 16) + '-' + m;
  if (status === 144 && v) input(m, id, e.timeStamp);
  else if (status === 144 || status === 128) release(id);
  else if (status === 176 && m === 64) {
    if (v >= 64) sound.pedal = true;
    else liftPedal();
  }
}
function disconnect() {
  if (port) {
    port.onmidimessage = null;
    port = null;
  }
  if (midiAccess) midiAccess.onstatechange = null;
  sound.closeMic();
  sound.silence();
  held.clear();
  pendingPedal.clear();
  latest = null;
  lastMicTest = 0;
  source = 'Teclas';
  $('source').textContent = 'Entradas';
}
function lost(reason) {
  disconnect();
  prepare();
  tell(reason + ' Rodada cancelada sem penalidade.');
}
async function connect(kind) {
  if (!canEdit()) prepare();
  disconnect();
  if (kind === 'Teclas') {
    closeModal();
    prepare();
    return;
  }
  const token = ++cycle;
  try {
    if (kind === 'MIDI') {
      if (!navigator.requestMIDIAccess)
        throw Error('MIDI indisponível. Use Chrome em HTTPS e conecte o USB.');
      midiAccess = await navigator.requestMIDIAccess({ sysex: false });
      if (token !== cycle) return;
      const devices = [...midiAccess.inputs.values()].filter((p) => p.state === 'connected');
      if (!devices.length)
        throw Error('Nenhum teclado encontrado. Conecte-o por USB e tente outra vez.');
      const selectDevice = (p) => {
        port = p;
        port.onmidimessage = midiEvent;
        midiAccess.onstatechange = () => {
          if (port?.state === 'disconnected') lost('MIDI desconectado.');
        };
        source = 'MIDI';
        $('source').textContent = source;
        closeModal();
        prepare();
        tell('Conectado a ' + port.name);
      };
      if (devices.length > 1) {
        modal('Teclado MIDI', devices.map((p, i) => pick(i, p.name)).join(''), (i) =>
          selectDevice(devices[i]),
        );
        return;
      }
      selectDevice(devices[0]);
      return;
    }
    await sound.mic(
      (m, time) => {
        if (phase === 'play' && !$('modal').open && time - zero > -0.23) {
          grade(m, time - zero - latency);
          const k = keys.get(m);
          k?.classList.add('heard');
          setTimeout(() => k?.classList.remove('heard'), 170);
        }
      },
      (p) => {
        latest = p;
        if (p && canEdit()) lastMicTest = performance.now();
        if (phase === 'play' && p && currentTime() >= -0.1) micReady = true;
        if (canEdit() && source === 'Microfone') {
          const m = p?.midi - sound.offset / 100;
          const s = p
            ? 'Ouvindo ' +
              MUSIC.name(MUSIC.clamp(Math.round(m), 0, 127)) +
              ' · ' +
              Math.round((m - Math.round(m)) * 100) +
              ' cents'
            : 'Microfone ligado · toque uma nota de cada vez.';
          msg(s);
          if ($('micMeter')) $('micMeter').textContent = s;
        }
      },
      () => lost('Microfone interrompido.'),
    );
    if (token !== cycle) {
      sound.closeMic();
      return;
    }
    source = kind;
    $('source').textContent = kind;
    closeModal();
    prepare();
    tell('Use fones. A base fica em silêncio durante a avaliação pelo microfone.');
  } catch (error) {
    disconnect();
    tell(
      error.name === 'NotAllowedError'
        ? 'Permissão negada. As teclas e a tela continuam disponíveis.'
        : error.message,
    );
  }
}
function inputs() {
  if (!canEdit()) pause();
  modal(
    'Como você vai tocar?',
    pick(
      'Teclas',
      'Tela ou teclado do computador',
      'Use as letras indicadas ou toque nas teclas.',
      source === 'Teclas',
    ) +
      pick(
        'MIDI',
        'Teclado MIDI',
        'Reconhece acordes, oitavas, soltura e pedal de sustentação.',
        source === 'MIDI',
      ) +
      pick(
        'Microfone',
        'Microfone',
        'Uma nota por vez, com fones. O áudio fica no aparelho.',
        source === 'Microfone',
      ) +
      (source === 'Microfone'
        ? '<p id="micMeter"></p>' +
          pick('tune', 'Ajustar afinação', 'Segure um Lá4 e pressione aqui. Ajuste opcional.')
        : '') +
      (source !== 'Teclas'
        ? pick('Teclas', 'Desconectar ' + source, 'Encerra a captura e a rodada atual.')
        : '') +
      (!canEdit() ? '<small>Trocar a entrada encerra a rodada sem penalidade.</small>' : ''),
    (action) => {
      if (action === 'tune') {
        if (!latest || Math.abs(latest.midi - 69) > 0.6) {
          tell('Segure o Lá4 perto de 440 Hz e tente de novo.');
          return;
        }
        sound.offset = Math.round((latest.midi - 69) * 100);
        tell('Afinação compensada em ' + sound.offset + ' cents.');
        return;
      }
      connect(action);
    },
  );
}

function challengeKey() {
  return [song.id, game, track(), lo, hi, level, bpm(), source].join('/');
}
function record(r) {
  const u = person(),
    key = challengeKey(),
    now = Date.now(),
    day = dailyKey();
  const skill = u.practice[key] || { passes: 0, stars: 0 };
  if (!r.passed) {
    const faults = (u.faults ??= {});
    for (const n of round.notes)
      if (n.status === 'wrong' || n.status === 'miss') {
        const pair = [song.id, n.bar, n.m].join('/');
        faults[pair] = (faults[pair] || 0) + 1;
      }
  }
  const earned = Math.max(0, r.stars - skill.stars);
  u.stars += earned;
  skill.passes = r.passed ? skill.passes + 1 : 0;
  skill.stars = Math.max(r.stars, skill.stars);
  if (r.passed && !skill.learned && ![2, 5].includes(game) && !practiceReturn) {
    Object.assign(skill, {
      learned: now,
      song: song.id,
      track: track(),
      lo,
      hi,
      bpm: bpm(),
      reviews: [],
    });
  }
  if (review) {
    review.skill.reviews.push({ when: now, days: review.days, pct: r.pct });
    review = null;
  }
  u.practice[key] = skill;
  const medals = [];
  for (const [ok, label] of [
    [r.pct === 100 && !r.extra, 'Sem deslizes'],
    [r.best >= 10, 'Dez em série'],
    [level >= 5 && r.passed, 'De memória'],
    [game === 4 && r.passed, 'Em sintonia'],
    [game === 6 && r.passed, 'Show completo'],
  ]) {
    if (ok && !u.badges.includes(label)) {
      u.badges.push(label);
      medals.push(label);
    }
  }
  const log = {
    ...r,
    date: now,
    song: song.title,
    id: song.id,
    level,
    game,
    lo,
    hi,
    bpm: bpm(),
    source,
    part: track(),
  };
  u.history.unshift(log);
  u.history.length = Math.min(u.history.length, 300);
  const d = u.daily[day] || { rounds: 0, best: 0 };
  d.rounds++;
  d.best = Math.max(d.best, r.best);
  u.daily[day] = d;
  if (d.rounds >= 3 && d.best >= 4 && !d.completed) {
    d.completed = true;
    u.stars += 2;
    medals.push('Missão diária +2 ★');
  }
  if (
    db.week?.date === startOfWeek() &&
    db.week.id === song.id &&
    r.passed &&
    hi - lo >= Math.min(2, song.bars) &&
    u.week !== db.week.date
  ) {
    u.week = db.week.date;
    u.stars += 3;
    medals.push('Desafio semanal +3 ★');
  }
  for (const [limit, title] of [
    [3, 'Sinos'],
    [6, 'Aurora e percussão'],
    [9, 'Órgão'],
    [15, 'Festival e coroa'],
  ])
    if (u.stars >= limit && !u.unlocks?.includes(limit)) {
      (u.unlocks ??= []).push(limit);
      medals.push('Liberou ' + title);
    }
  refreshUser();
  save();
  return { medals, passes: skill.passes, earned };
}
function follow(action, r) {
  closeModal();
  if (action === 'home') {
    prepare();
    return;
  }
  if (action === 'repair') {
    if (!practiceReturn) practiceReturn = { lo, hi, bpm: bpm() };
    lo = r.weak;
    hi = lo + 1;
    // Se a dificuldade é a entrada de um compasso, inclua a transição anterior.
    if (r.weakEntry && lo > practiceReturn.lo && practiceReturn.hi - practiceReturn.lo > 2) lo--;
    $('bpm').value = Math.max(25, bpm() - 8);
  }
  if (action === 'join' && practiceReturn) {
    ({ lo, hi } = practiceReturn);
    $('bpm').value = practiceReturn.bpm;
    practiceReturn = null;
  }
  if (action === 'faster') $('bpm').value = Math.min(song.bpm, bpm() + 4);
  if (action === 'slower') $('bpm').value = Math.max(25, bpm() - 8);
  if (action === 'fade') level = Math.min(6, level + 1);
  if (action === 'more') {
    lo = hi;
    hi = Math.min(song.bars, lo + 2);
    level = 1;
  }
  if (action === 'shuffle') bonus = null;
  prepare();
  begin();
}
function finish() {
  phase = 'idle';
  lock();
  if (source === 'Microfone' && !micReady) {
    prepare();
    tell('Nenhum sinal musical confiável. Verifique a entrada e tente novamente. Rodada sem nota.');
    return;
  }
  const r = round.result();
  r.weakEntry = round.notes.find((n) => n.bar === r.weak)?.status !== 'ok';
  const { medals, passes, earned } = record(r);
  const free = game === 2 || game === 5;
  let action = '',
    button = '',
    tip = '';
  if (free) {
    action = 'shuffle';
    button = 'Sortear outra';
    tip = 'Tente outra sequência para treinar o reconhecimento.';
  } else if (practiceReturn && r.passed) {
    action = 'join';
    button = 'Juntar a frase';
    tip = 'Boa! Agora encaixe o trecho na música.';
  } else if (r.passed && passes >= 2 && bpm() < song.bpm) {
    action = 'faster';
    button = 'Subir andamento';
    tip = 'Aumente quatro batidas por minuto e mantenha o pulso.';
  } else if (r.passed && passes >= 2 && level < 6 && [0, 4, 6].includes(game)) {
    action = 'fade';
    button = 'Menos pistas';
    tip = 'Duas rodadas seguras. Vamos tentar com menos ajuda?';
  } else if (r.passed && passes >= 2 && hi < song.bars && game === 0) {
    action = 'more';
    button = 'Próximo trecho';
    tip = 'Continue a música.';
  } else if (r.passed)
    tip =
      level >= 5
        ? 'Experimente tocar fora da tela. Amanhã, volte sem ouvir antes.'
        : 'Repita com a mesma precisão para consolidar.';
  else if (
    hi - lo > 1 &&
    game !== 6 &&
    !practiceReturn &&
    (r.pct < 80 ||
      round.notes.some(
        (n) => n.status !== 'ok' && person().faults?.[[song.id, n.bar, n.m].join('/')] >= 3,
      ))
  ) {
    action = 'repair';
    button = 'Treinar trecho';
    tip = 'Vamos trabalhar o compasso ' + (r.weak + 1) + ' mais devagar e depois juntá-lo à frase.';
  } else if (r.short)
    tip =
      level < 4
        ? 'Segure as notas longas até a barra terminar.'
        : 'Sustente as notas longas pela duração indicada.';
  else if (r.extra) tip = 'Espere a linha verde e solte a tecla antes de repetir.';
  else if (r.pct < 80 && bpm() > 25) {
    action = 'slower';
    button = 'Mais devagar';
    tip = 'Ouça a frase e volte com menos velocidade.';
  } else if (r.hits === r.total)
    tip =
      r.early > r.late ? 'Espere um pouco mais pela batida.' : 'Prepare o dedo antes de chegar à linha.';
  else tip = 'Observe as notas marcadas no resumo e repita o trecho.';
  if (action === 'repair') {
    const i = round.notes.findIndex((n) => n.bar === r.weak && n.status !== 'ok');
    if (i >= 0) {
      const note = round.notes[i],
        prev = round.notes[i - 1];
      if (prev?.m === note.m) tip = 'Solte ' + MUSIC.name(note.m) + ' e toque de novo. ' + tip;
      else if (prev)
        tip =
          'Pratique a passagem de ' + MUSIC.name(prev.m) + ' para ' + MUSIC.name(note.m) + '. ' + tip;
    }
  }
  if (repeat) {
    prepare();
    begin();
    return;
  }
  const chips = round.notes
    .slice(0, 250)
    .map((n) => {
      const cut = n.d >= 1.45 && n.held != null && n.held < n.d * 0.62;
      const status =
        n.status === 'ok'
          ? cut
            ? 'curta'
            : Math.abs(n.dt) <= 80
              ? '✓'
              : n.dt < 0
                ? 'cedo'
                : 'tarde'
          : n.status === 'wrong'
            ? 'tocou ' + MUSIC.name(n.played)
            : 'faltou';
      return (
        '<span class="' + (cut ? 'cut' : n.status) + '">' + MUSIC.name(n.m) + ' · ' + status + '</span>'
      );
    })
    .join('');
  const duo =
    game === 4
      ? [1, 0]
          .map((h) => {
            const group = round.notes.filter((n) => n.hand === h);
            return (
              (h ? 'Baixo' : 'Melodia') +
              ' ' +
              group.filter((n) => n.status === 'ok').length +
              '/' +
              group.length
            );
          })
          .join(' · ')
      : '';
  modal(
    r.passed ? 'Frase dominada!' : 'Resumo da rodada',
    '<div class="summary">' +
      cat +
      '<div><b>' +
      r.hits +
      '/' +
      r.total +
      ' · ' +
      '★'.repeat(r.stars) +
      '☆'.repeat(3 - r.stars) +
      '</b><small>' +
      r.pct +
      '% no tempo · ' +
      r.best +
      ' em série · +' +
      earned +
      ' ★ novas</small></div></div>' +
      '<p>' +
      r.tight +
      ' no pulso · ' +
      r.early +
      ' cedo · ' +
      r.late +
      ' tarde · ' +
      r.wrong +
      ' trocas · ' +
      r.miss +
      ' omitidas · ' +
      r.extra +
      ' extras · ' +
      r.short +
      ' curtas</p>' +
      (duo ? '<b>' + duo + '</b>' : '') +
      '<div class="chips">' +
      chips +
      '</div>' +
      (medals.length ? '<b>' + medals.join(' · ') + '</b>' : '') +
      '<p class="hint">' +
      tip +
      '</p><div class="row"><button data-pick="again">Repetir</button>' +
      (action ? '<button class="primary" data-pick="' + action + '">' + button + '</button>' : '') +
      '</div>' +
      (practiceReturn && action !== 'join' ? '<button data-pick="join">Voltar à frase</button>' : ''),
    (key) => follow(key, r),
  );
  prepare();
}
function profile() {
  const u = person();
  const rows = u.history
    .slice(0, 8)
    .map((h) =>
      pick(
        'log:' + u.history.indexOf(h),
        h.song + ' · ' + h.hits + '/' + h.total,
        new Date(h.date).toLocaleDateString('pt-BR') +
          ' · ' +
          h.source +
          ' · ' +
          h.bpm +
          ' BPM · ' +
          levels[h.level][0],
      ),
    )
    .join('');
  modal(
    'Meu progresso',
    '<div class="summary">' +
      cat +
      '<div><b>' +
      esc(u.nick) +
      ' · ' +
      u.stars +
      ' ★</b><small>' +
      (u.stars >= 15 ? 'Maestro' : u.stars >= 6 ? 'Solista' : 'Aprendiz') +
      ' · ' +
      u.history.length +
      ' rodadas recentes</small></div></div>' +
      '<label>Perfil local<select id="who">' +
      db.people.map((v, i) => option(i, v.nick)).join('') +
      '</select></label>' +
      '<div class="row"><input id="nick" maxlength="22" placeholder="Apelido" aria-label="Novo apelido"><button data-pick="new">Criar perfil</button></div>' +
      '<small>Use apelidos. Quem usa este navegador pode ver o histórico. Não há conta online.</small>' +
      '<h3>Conquistas</h3><p>' +
      esc(u.badges.join(' · ') || 'Complete uma rodada sem errar para ganhar uma medalha.') +
      '</p>' +
      '<p class="hint">Novas estrelas por recorde · 3 ★ Sinos · 6 ★ Aurora e percussão · 9 ★ Órgão · 15 ★ Festival e coroa. Selecione as recompensas em Ajustes.</p>' +
      '<h3>Últimas rodadas</h3>' +
      rows,
    (k) => {
      if (k === 'new') {
        const name = $('nick').value.trim();
        if (!name || db.people.some((v) => v.nick === name)) {
          tell('Escolha um apelido novo.');
          return;
        }
        db.current = db.people.push(student(name)) - 1;
        changeUser();
      } else {
        const item = u.history[+k.split(':')[1]];
        if (!songs.has(item.id)) {
          tell('Carregue a partitura original para repetir.');
          return;
        }
        closeModal();
        game = item.game;
        song = songs.get(item.id);
        parts();
        $('track').value = item.part;
        level = item.level;
        lo = item.lo;
        hi = item.hi;
        $('bpm').value = item.bpm;
        practiceReturn = review = bonus = null;
        prepare();
      }
    },
  );
  $('who').value = db.current;
  $('who').onchange = (e) => {
    db.current = +e.target.value;
    changeUser();
  };
}
function changeUser() {
  disconnect();
  save();
  refreshUser();
  closeModal();
  review = practiceReturn = null;
  repeat = false;
  prepare();
}
function missions() {
  const u = person(),
    d = u.daily[dailyKey()] || { rounds: 0, best: 0 },
    week = db.week?.date === startOfWeek() ? db.week : null;
  const due = [];
  for (const s of Object.values(u.practice)) {
    if (!s.learned || !songs.has(s.song)) continue;
    const days = [1, 7].find(
      (days) => Date.now() - s.learned >= days * 86400000 && !s.reviews.some((r) => r.days === days),
    );
    if (days) due.push({ skill: s, days });
  }
  modal(
    'Missões e revisões',
    pick(
      'day',
      'Hoje · ' + Math.min(3, d.rounds) + '/3 rodadas',
      'Complete três rodadas e faça quatro acertos em série. Melhor sequência de hoje: ' +
        d.best +
        '. ' +
        (d.completed ? 'Concluída!' : 'Vale 2 ★'),
    ) +
      (week
        ? pick(
            'week',
            'Esta semana · ' + week.title,
            'Domine dois compassos do desafio do professor. ' +
              (u.week === week.date ? 'Concluído!' : 'Vale 3 ★'),
          )
        : '<p>O professor pode escolher a música da semana no painel da turma.</p>') +
      '<h3>Revisar sem pistas</h3><small>Ao dominar um trecho, volte depois de 24 horas e de sete dias. A primeira tentativa fica registrada. Para arquivos locais, reabra a mesma partitura.</small>' +
      (due
        .map(({ skill: s, days }, i) =>
          pick(
            i,
            songs.get(s.song).title + ' · ' + days + ' dia(s)',
            'Compassos ' + (s.lo + 1) + ' a ' + s.hi,
          ),
        )
        .join('') || '<p>Sem revisões pendentes neste aparelho.</p>'),
    (k) => {
      if (k === 'week' && !songs.has(week.id)) {
        tell('Reabra a partitura escolhida.');
        return;
      }
      closeModal();
      game = 0;
      repeat = false;
      level = 1;
      if (k === 'day' || k === 'week') chooseSong(k === 'day' ? ODE : songs.get(week.id), false);
      else {
        const s = due[k].skill;
        chooseSong(songs.get(s.song), false);
        review = due[k];
        $('track').value = s.track;
        lo = s.lo;
        hi = s.hi;
        $('bpm').value = s.bpm;
        level = 5;
        prepare();
        begin();
      }
    },
  );
}
function teacher() {
  const info = db.people
    .map((u) => {
      const logs = u.history,
        avg = (rows) =>
          rows.length ? Math.round(rows.reduce((a, h) => a + h.pct, 0) / rows.length) + '%' : '—';
      const counts = {};
      for (const h of logs)
        if (h.miss + h.wrong > 0) {
          const key = h.song + ' · c. ' + (h.weak + 1);
          counts[key] = (counts[key] || 0) + 1;
        }
      const focus = Object.keys(counts).sort((a, b) => counts[b] - counts[a])[0] || '—';
      const reviews = Object.values(u.practice).flatMap((s) => s.reviews || []);
      return (
        '<div class="hint"><strong>' +
        esc(u.nick) +
        ' · ' +
        logs.length +
        ' rodadas</strong>Com pistas ' +
        avg(logs.filter((h) => h.level < 5)) +
        ' · Sem pistas ' +
        avg(logs.filter((h) => h.level >= 5)) +
        '<br>Revisão 24 h ' +
        avg(reviews.filter((h) => h.days === 1)) +
        ' · 7 dias ' +
        avg(reviews.filter((h) => h.days === 7)) +
        '<br>Treinar ' +
        esc(focus) +
        '</div>'
      );
    })
    .join('');
  modal(
    'Painel do professor',
    '<p>Perfis deste navegador · últimas 300 rodadas por pessoa. Compare as tentativas sem ajuda no mesmo instrumento.</p>' +
      '<label>Música da semana<select id="weekly">' +
      [...songs.values()].map((s) => option(s.id, s.title)).join('') +
      '</select></label>' +
      '<div class="row"><button data-pick="set">Definir desafio</button><button data-pick="csv">Exportar CSV</button></div>' +
      info,
    (k) => {
      if (k === 'set') {
        const { title, id } = songs.get($('weekly').value);
        db.week = { title, id, date: startOfWeek() };
        save();
        tell('Desafio disponível em Missões.');
        return;
      }
      const out = [
        [
          'Apelido',
          'Data',
          'Música',
          'Entrada',
          'Modo',
          'Fase',
          'BPM',
          'Início',
          'Fim',
          'Acertos',
          'Total',
          'Extras',
          'Trocas',
          'Omissões',
          'Cedo',
          'Tarde',
          'Curtas',
        ],
      ];
      for (const u of db.people)
        for (const h of u.history)
          out.push([
            u.nick,
            new Date(h.date).toISOString(),
            h.song,
            h.source,
            modes[h.game][0],
            levels[h.level][0],
            h.bpm,
            h.lo + 1,
            h.hi,
            h.hits,
            h.total,
            h.extra,
            h.wrong,
            h.miss,
            h.early,
            h.late,
            h.short,
          ]);
      const csv = out
        .map((line) =>
          line
            .map(
              (c) =>
                '"' +
                String(c)
                  .replace(/^\s*[=+@-]/, "'$&")
                  .replaceAll('"', '""') +
                '"',
            )
            .join(';'),
        )
        .join('\r\n');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' }));
      link.download = 'ritmo-turma.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    },
  );
  $('weekly').value = db.week?.id || song.id;
}

function settings() {
  const u = person();
  const choices = (id, label, entries, value) =>
    '<label>' +
    label +
    '<select id="' +
    id +
    '">' +
    entries
      .map(
        ([name, price]) =>
          '<option ' +
          (name === value ? 'selected ' : '') +
          (price > u.stars ? 'disabled' : '') +
          ' value="' +
          name +
          '">' +
          name +
          (price > u.stars ? ' · ' + price + ' ★' : '') +
          '</option>',
      )
      .join('') +
    '</select></label>';
  modal(
    'Ajustes do palco',
    choices(
      'instrument',
      'Timbre',
      [
        ['Piano', 0],
        ['Sinos', 3],
        ['Órgão', 9],
      ],
      u.instrument,
    ) +
      choices(
        'scene',
        'Palco',
        [
          ['Noite', 0],
          ['Aurora', 6],
          ['Festival', 15],
        ],
        u.scene,
      ) +
      '<label>Atraso da entrada em milissegundos<input type="number" min="-250" max="500" id="delay" value="' +
      Math.round(latency * 1000) +
      '"></label>' +
      '<small>Se os ataques aparecem 80 ms atrasados de forma consistente, experimente 80. Use fones com fio.</small>' +
      pick(
        'beat',
        'Metrônomo · ' + (metronome ? 'ligado' : 'desligado'),
        'A contagem inicial permanece ativa.',
      ) +
      pick(
        'base',
        'Acompanhamento · ' + (band ? 'ligado' : 'desligado'),
        'Silenciado ao avaliar o microfone e na apresentação.',
      ) +
      pick(
        'synth',
        'Som local para MIDI · ' + (synthMIDI ? 'ligado' : 'desligado'),
        'Ligue para controladores sem som próprio.',
      ) +
      (game === 4 ? pick('swap', 'Trocar os papéis', 'Inverte os grupos de teclas do dueto.') : '') +
      '<button class="primary" data-pick="save">Concluir</button>',
    (k) => {
      u.instrument = $('instrument').value;
      u.scene = $('scene').value;
      latency = MUSIC.clamp(Number($('delay').value) || 0, -250, 500) / 1000;
      if (k === 'beat') metronome = !metronome;
      if (k === 'base') band = !band;
      if (k === 'synth') synthMIDI = !synthMIDI;
      if (k === 'swap') duoSwap = !duoSwap;
      save();
      refreshUser();
      prepare();
      if (k === 'save' || k === 'swap') closeModal();
      else settings();
    },
  );
}
const catalog = new Map();
async function getCatalog() {
  if (window.localScores) {
    for (const [file, { label }] of Object.entries(window.localScores)) catalog.set(file, label);
    return;
  }
  try {
    const response = await fetch('partituras-list', { cache: 'no-store' });
    if (!response.ok) throw Error();
    for (const item of await response.json()) catalog.set(item.file, item.label);
  } catch {
    catalog.set('ode_a_alegria.musicxml', 'Ode à Alegria');
    catalog.set('sadness_and_sorrow.musicxml', 'Sadness and Sorrow');
  }
}
const loading = getCatalog();
async function importScore(bytes, label) {
  const xml = await MUSIC.unpack(bytes);
  let hash = 2166136261;
  for (let i = 0; i < xml.length; i++) hash = Math.imul(hash ^ xml.charCodeAt(i), 16777619);
  const s = MUSIC.parse(xml, 'xml-' + (hash >>> 0), label);
  if (!canEdit()) return;
  s.xml = xml;
  songs.set(s.id, s);
  studio = true;
  if (![1, 3, 6].includes(game)) {
    game = 0;
    level = 3;
  }
  closeModal();
  chooseSong(s, game !== 1);
  tell('Partitura carregada. Selecione a parte e o trecho.');
}
async function openFile(file) {
  if (!file || !canEdit()) return;
  try {
    if (file.size > 12e6) throw Error('Use uma partitura de até 12 MB.');
    if (!/\.(musicxml|xml|mxl)$/i.test(file.name))
      throw Error('Abra .musicxml, .xml ou .mxl. Exporte PDFs como MusicXML.');
    await importScore(new Uint8Array(await file.arrayBuffer()), file.name.replace(/\.[^.]+$/, ''));
  } catch (e) {
    tell(e.message);
  }
}
async function library() {
  await loading;
  if (!canEdit()) return;
  modal(
    'Escolha uma música',
    [...songs.values()]
      .map((s) =>
        pick(
          s.id,
          s.title,
          s.bars +
            ' compassos · ' +
            s.bpm +
            ' BPM · ' +
            (s === PRACTICE
              ? 'tema simplificado'
              : s === DUO
                ? 'duas mãos'
                : s === CHORDS
                  ? 'acordes'
                  : s.parts.join(', ')),
          s.id === song.id,
        ),
      )
      .join('') +
      '<h3>Partituras do Estúdio</h3>' +
      [...catalog]
        .map(([file, title]) => pick('file:' + file, title, 'MusicXML · arranjo do catálogo'))
        .join('') +
      '<button class="primary" data-pick="import">Abrir MusicXML ou MXL</button>',
    async (k) => {
      if (k === 'import') {
        $('file').click();
        return;
      }
      if (!k.startsWith('file:')) {
        closeModal();
        if (![1, 3, 6].includes(game)) {
          game = 0;
          level = 1;
        }
        repeat = false;
        chooseSong(songs.get(k), game === 1 ? false : studio);
        return;
      }
      const file = k.slice(5);
      try {
        tell('Abrindo partitura…');
        let bytes;
        if (window.localScores)
          bytes = Uint8Array.from(atob(window.localScores[file].data), (c) => c.charCodeAt(0));
        else {
          const response = await fetch('partituras/' + encodeURIComponent(file));
          if (!response.ok) throw Error('O catálogo não respondeu. Tente abrir o arquivo local.');
          bytes = new Uint8Array(await response.arrayBuffer());
        }
        await importScore(bytes, catalog.get(file));
      } catch (e) {
        tell(e.message);
      }
    },
  );
}
$('returnFull').onclick = () => follow('join');
$('close').onclick = closeModal;
$('inputs').onclick = inputs;
$('start').onclick = () => (canEdit() ? begin() : phase === 'paused' ? resume() : pause());
$('listen').onclick = () => {
  review = null;
  begin('listen');
};
$('stop').onclick = prepare;
$('mute').onclick = () => {
  sound.muted = !sound.muted;
  sound.volume();
  $('mute').innerHTML = icon(sound.muted ? 'off' : 'sound');
  $('mute').title = sound.muted ? 'Ligar som' : 'Desligar som';
};
$('settings').onclick = settings;
$('teacher').onclick = teacher;
$('profile').onclick = profile;
$('daily').onclick = missions;
$('games').onclick = () =>
  modal('Sete maneiras de tocar', modes.map(([t, d], i) => pick(i, t, d, i === game)).join(''), (i) => {
    closeModal();
    bonus = null;
    setGame(+i);
  });
$('song').onclick = library;
$('practice').onclick = () => {
  studio = false;
  setGame(0);
  if (song.parts.length > 1 && song !== DUO) {
    $('track').value = 'melody';
    prepare();
  }
};
$('studio').onclick = () => {
  studio = true;
  setGame(0);
  hi = song.bars;
  prepare();
};
$('loop').onclick = () => {
  repeat = !repeat;
  lock();
  tell(repeat ? 'Repetição ativada. Use Encerrar para sair.' : 'Repetição desativada.');
};
$('bpm').oninput = () => {
  spb = 60 / bpm();
  $('tempo').textContent = bpm() + ' BPM';
};
$('bpm').onchange = () => {
  review = null;
  prepare();
};
$('level').onchange = () => {
  level = +$('level').value;
  review = null;
  prepare();
};
$('track').onchange = () => {
  practiceReturn = review = null;
  prepare();
};
$('from').onchange = $('to').onchange = () => setSection($('from').value, $('to').value);
$('originalScore').onclick = async () => {
  // O visor completo só é necessário para a edição MusicXML original.
  // O jogo e a pauta de estudo funcionam também sem o CDN.
  if (!song.xml || !canEdit()) return;
  modal('Partitura original', '<div id="engraving">Carregando a edição completa…</div>');
  const target = $('engraving');
  try {
    if (!window.opensheetmusicdisplay)
      await new Promise((ok, fail) => {
        const script = document.createElement('script');
        script.src =
          'https://cdn.jsdelivr.net/npm/opensheetmusicdisplay@1.8.7/build/opensheetmusicdisplay.min.js';
        script.integrity = 'sha384-UpTlBV/GbMJcbC+ezlY3sL57mynxUUNFRgfvv6Ev7IojgFhnNJaqwYd1uwvwiw14';
        script.crossOrigin = 'anonymous';
        script.onload = ok;
        script.onerror = fail;
        document.head.append(script);
      });
    if (!target.isConnected || !$('modal').open) return;
    target.textContent = '';
    const reader = new opensheetmusicdisplay.OpenSheetMusicDisplay(target, { autoResize: false });
    await reader.load(song.xml);
    reader.zoom = 0.68;
    reader.render();
  } catch {
    target.textContent =
      'A edição completa requer internet. A pauta de estudo continua disponível no Estúdio.';
  }
};
$('paper').onclick = (e) => {
  const b = e.target.closest('[data-bar]');
  if (b && canEdit() && game !== 6) setSection(+b.dataset.bar + 1, +b.dataset.bar + 1);
};
$('load').onclick = () => $('file').click();
$('file').onchange = (e) => {
  openFile(e.target.files[0]);
  e.target.value = '';
};
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => {
  e.preventDefault();
  openFile(e.dataTransfer.files[0]);
});
$('info').onclick = () => {
  if (!canEdit()) pause();
  modal(
    'Como jogar',
    `<p><b>1. Ouça.</b> Escolha uma música pelo título. Ouça a frase e localize as notas. O número ao lado do nome indica a oitava. Dó4 é o dó central.</p>
  <p><b>2. Toque.</b> Depois dos quatro pulsos, aperte as letras do piano ou toque na tela. Para uma nota repetida, solte e toque outra vez. Segure as barras compridas. Em Entradas, escolha MIDI ou microfone.</p>
  <p><b>3. Melhore.</b> Acerte pelo menos 87,5% dos ataques e 62,5% no centro do pulso, sem teclas extras nem cortes nas notas longas. Depois de duas rodadas assim, tente menos pistas.</p>
  <p><b>4. Explore.</b> Use o botão de jogo no alto para mudar a atividade. Em Estúdio, selecione os compassos e use ${icon('loop')} para repetir. No dueto, compartilhe um teclado ou toque com as duas mãos.</p>
  <p>Espaço inicia ou pausa fora dos controles. Esc encerra. Ao sair desta aba, a partida pausa e o microfone é desligado.</p>`,
  );
};
window.addEventListener('keydown', (e) => {
  if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || $('modal').open) return;
  if (e.key === 'Escape') {
    prepare();
    return;
  }
  if (e.key === ' ' && !e.target.closest('button,input,select,a')) {
    e.preventDefault();
    $('start').click();
    return;
  }
  const m = bindings.get(e.key.toUpperCase());
  if (m != null && !e.target.matches('input[type=text],textarea')) {
    e.preventDefault();
    input(m, 'k' + (e.code || e.key), e.timeStamp);
  }
});
window.addEventListener('keyup', (e) => release('k' + (e.code || e.key)));
window.addEventListener('blur', () => {
  liftPedal();
  for (const id of held.keys()) release(id);
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) return;
  if (source === 'Microfone') lost('Captura desativada ao sair da aba.');
  else pause();
});
window.addEventListener('pagehide', () => {
  disconnect();
  prepare();
});
window.addEventListener('resize', () => {
  if (canEdit()) render(-0.42);
  else if (phase === 'paused') render(position / spb);
});
refreshUser();
chooseSong(song, studio);
