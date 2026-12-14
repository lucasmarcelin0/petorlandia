'use strict';
const $ = (id) => document.getElementById(id);
const cat = `<svg viewBox="0 0 76 73" class="cat" aria-hidden="true">
<path d="M12 44C4 1 72 0 64 44" fill="none" stroke="#20203a" stroke-width="6"/>
<path d="M12 44L17 13Q18 10 21 12L33 22Q38 21 43 22L56 12Q59 10 60 15L65 44Q69 67 38 67T12 44" fill="#26233e"/>
<path d="M20 18L28 25 18 28M55 18L48 25 58 28" fill="#ff998f"/>
<g fill="#9777ff" stroke="#232039" stroke-width="2"><rect x="3" y="35" width="13" height="22" rx="6"/><rect x="60" y="35" width="13" height="22" rx="6"/></g>
<g stroke="#edffc2" stroke-linecap="round" stroke-width="3" fill="none"><path d="M23 43q4-7 9 0M44 43q4-7 9 0M33 51q5 6 10 0"/></g>
<path d="M35 47h6l-3 3" fill="#ffad95"/><g stroke="#ff9a9b" stroke-width="3" stroke-linecap="round"><path d="M23 50h3m24 0h3"/></g>
<path class="crown" fill="#ffb84d" stroke="#29203b" stroke-width="1.5" d="M30 20L26 5 34 10 38 2 43 10 51 5 46 20Z"/></svg>`;
const icons = {
  play: 'M6 4L20 12 6 20Z',
  pause: 'M8 5v14M16 5v14',
  stop: 'M5 5h14v14H5Z',
  listen: 'M3 15v-3a9 9 0 0 1 18 0v3M3 13h4v7H5q-2 0-2-2zm18 0h-4v7h2q2 0 2-2z',
  sound: 'M3 9h4l5-4v14l-5-4H3ZM16 8q4 4 0 8M19 5q7 7 0 14',
  off: 'M3 9h4l5-4v14l-5-4H3ZM16 9l6 6m0-6-6 6',
  close: 'M5 5l14 14M5 19L19 5',
  back: 'M20 12H4m7-7-7 7 7 7',
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  down: 'M7 10l5 5 5-5',
  loop: 'M3 11V9q0-3 3-3h14l-4-4m4 4-4 4M21 13v2q0 3-3 3H4l4 4m-4-4 4-4',
  keyboard: 'M2 5h20v14H2zM6 5v8m4-8v8m4-8v8m4-8v8',
  sliders: 'M4 7h3m4 0h9M4 17h9m4 0h3M7 5h4v4H7zM13 15h4v4h-4z',
  cup: 'M7 4h10v6a5 5 0 0 1-10 0ZM7 6H3q0 7 4 7M17 6h4q0 7-4 7M12 15v5M8 21h8',
  game: 'M7 6h10q4 0 5 11 0 6-6-1H8q-6 7-6 1Q3 6 7 6ZM6 11h4m-2-2v4m7-2h.1m2.9-2h.1',
  note: 'M9 17V5l11-2v12M9 17a3 3 0 1 1-3-3h3M20 15a3 3 0 1 1-3-3h3',
};
function icon(key) {
  return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="${['play', 'stop'].includes(key) ? 'currentColor' : 'none'}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[key]}"/></svg>`;
}
document.body.insertAdjacentHTML(
  'afterbegin',
  `
<main>
<header>
  <a class="brand" href="/surpresa" title="Voltar ao Arcade">${cat}<div>Clube do Ritmo<small>PetOrlândia</small></div></a>
  <nav><button id="practice">Prática</button><button id="studio">Estúdio</button></nav>
  <div class="user"><button class="round" title="Desligar som" id="mute">${icon('sound')}</button>
  <button id="profile">${icon('cup')}<span id="nickname">Visitante</span><b id="stars">0 ★</b></button></div>
</header>
<div class="mission"><button id="games" aria-label="Escolher jogo">${icon('game')} <span class="menuName">Jogos ·</span> <span id="gameName"></span> ${icon('down')}</button><span id="objective"></span><button id="daily">Missões ${icon('arrow')}</button></div>
<div class="layout">
<section class="stage" aria-label="Palco">
 <div class="score"><div><b id="hits">0/8</b> acertos</div><div class="pulse"><i></i><i></i><i></i><i></i></div><div><b id="combo">0</b> em série</div></div>
 <div id="progress"><i></i></div>
 <div id="staff" aria-label="Partitura da frase"></div>
 <div id="road"><canvas id="lanes"></canvas><div id="count"></div><div id="flash"></div></div>
 <div id="keys"></div>
 <div id="message" role="status"></div>
</section>
<aside>
 <div class="row"><span class="tag" id="label">Repertório</span><button id="inputs" class="link">${icon('keyboard')} <span id="source">Entradas</span></button></div>
 <button id="song" aria-label="Escolher música"><span id="title"></span>${icon('down')}</button>
 <div class="muted" id="range"></div>
 <div class="play">
   <button id="listen">${icon('listen')} Ouvir</button>
   <button id="start" class="primary"></button>
   <button id="stop" title="Encerrar" hidden>${icon('stop')}</button>
 </div>
 <div class="field" id="tracks"><label for="track">Parte a tocar</label><select id="track"></select></div>
 <div class="row" id="measures"><b>Compassos</b><div class="row small"><input type="number" id="from" min="1" aria-label="Primeiro compasso"><span>até</span><input type="number" id="to" min="1" aria-label="Último compasso"><button id="loop" title="Repetir trecho" aria-pressed="false">${icon('loop')}</button></div></div>
 <div class="field"><div class="row"><label for="bpm">Andamento</label><b id="tempo"></b></div><input type="range" min="25" max="160" id="bpm"></div>
 <div class="field"><div class="row"><label for="level">Ajuda visual</label><span id="number"></span></div><select id="level"></select></div>
 <div class="hint"><strong id="tipTitle"></strong><span id="tip"></span>
 <button class="link" id="returnFull" hidden>Voltar à frase inteira</button></div>
 <div class="row"><button id="settings" class="link">${icon('sliders')} Ajustes</button><button id="teacher" class="link">Professor ${icon('arrow')}</button></div>
</aside>
</div>
<div id="studioTools" hidden><div class="row"><b>Estúdio de prática</b><button id="load">Abrir MusicXML</button></div><p>Arraste uma partitura para esta página ou abra o catálogo. Escolha uma voz para treinar a melodia separadamente.</p><button hidden id="originalScore">Ver edição original</button><div id="paper"></div></div>
<footer><a href="/surpresa">${icon('back')} Arcade</a><span id="saveNote">Progresso salvo neste navegador</span><button class="link" id="info">Como jogar</button></footer>
<input type="file" hidden id="file" accept=".mxl,.musicxml,.xml">
<dialog id="modal"><div class="row"><h2 id="heading"></h2><button class="round" id="close" aria-label="Fechar">${icon('close')}</button></div><div id="content"></div></dialog>
<div id="toast" role="status" hidden></div>
</main>`,
);
const esc = (s) =>
  String(s).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const colors = ['#78e8c5', '#ffae87', '#d3fb7b', '#86d5ff', '#bbabff', '#ffd57c', '#f6a9d9'];

const clef = `<path d="M31 60 C19 55 28 40 39 45 C54 52 43 72 27 67 C12 63 13 47 24 37 C35 26 42 18 37 6 C30 10 28 24 30 33 L38 74 Q40 89 27 84 Q23 82 25 79" stroke="currentColor" stroke-width="2.8" fill="none"/><circle cx="27" cy="79" r="4"/>`;

// Pauta proporcional ao instante do ataque. As mesmas notas alimentam o palco,
// o caderno completo e o cursor. Pautas graves usam clave de fá.
function sheet(notes, span, labels = false, bar = 1, cursor = false) {
  const low = notes.length && notes.reduce((a, n) => a + n.m, 0) / notes.length < 58;
  const shift = low ? 25 : 37; // Sol2 ou Mi4 em graus diatônicos desde Dó−1

  const chords = new Map();
  let min = 0,
    max = 94;
  let body = low
    ? '<path d="M17 57Q45 39 31 29Q18 22 16 36Q22 43 23 35" stroke="currentColor" stroke-width="3" fill="none"/><circle cx="40" cy="31" r="2"/><circle cx="40" cy="41" r="2"/>'
    : clef;
  for (let i = 0; i < 5; i++) body += '<path stroke="#b0a9c5" d="M8 ' + (26 + i * 10) + 'H512"/>';
  body +=
    '<path d="M512 26v40" stroke="currentColor"/><text x="6" y="13" font-size="11">' + bar + '</text>';
  for (const n of notes) {
    const x = 75 + (427 * n.b) / span,
      step = Math.floor(n.m / 12) * 7 + [0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6][n.m % 12];
    const y = 66 - 5 * (step - shift),
      up = y > 46,
      stem = up ? 6 : -6;
    min = Math.min(min, y - 36);
    max = Math.max(max, y + 36);
    if (y >= 76 || y <= 16)
      for (let v = y >= 76 ? 76 : 16; y >= 76 ? v <= y : v >= y; v += y >= 76 ? 10 : -10)
        body += '<path d="M' + (x - 10) + ' ' + v + 'h20" stroke="currentColor"/>';
    body += `<g stroke="currentColor" stroke-width="2"><ellipse cx="${x}" cy="${y}" rx="6" ry="4.2" transform="rotate(-20 ${x} ${y})" fill="${n.d >= 2 ? 'white' : 'currentColor'}"/>`;
    if (n.d < 4) body += `<path d="M${x + stem} ${y}v${up ? -28 : 28}"/>`;
    for (let f = 0; f < (n.d <= 0.25 ? 2 : n.d < 0.9 ? 1 : 0); f++)
      body += `<path d="M${x + stem} ${y + (up ? -1 : 1) * (28 - f * 6)}q12 ${up ? 10 : -10} 7 ${up ? 17 : -17}" fill="none"/>`;
    if ([0.75, 1.5, 3].includes(n.d))
      body += `<circle cx="${x + 12}" cy="${y % 10 === 6 ? y - 5 : y}" r="1.4"/>`;
    body += '</g>';
    if (MUSIC.black(n.m)) body += `<text x="${x - 21}" y="${y + 6}" font-size="18">♯</text>`;
    chords.set(x, [...(chords.get(x) || []), MUSIC.name(n.m, false)]);
  }
  if (!notes.length) body += '<rect x="253" y="36" width="13" height="5"/>';
  if (labels) {
    min -= 8;
    for (const [x, group] of chords)
      body += `<text x="${x}" y="${min + 14}" text-anchor="middle" font-size="13" fill="#574194" font-weight="700">${group.join('·')}</text>`;
  }
  if (cursor)
    body += '<rect id="cursor" width="17" y="19" height="55" rx="5" fill="#6747ff" opacity=".28"/>';
  return `<svg viewBox="0 ${min} 524 ${max - min}" fill="currentColor" aria-label="Compasso ${bar}">${body}</svg>`;
}
