'use strict';

// Título, intérprete, repertório nacional, vídeo com voz, karaokê (quando disponível).
// Apenas links públicos. Não captura áudio do player nem lê dados do Spotify.
const tracks = [
  ['All of Me', 'John Legend', false, '450p7goxZqg', 'dnASBEzJugI'],
  ['Rolling in the Deep', 'Adele', false, 'rYEDA3JcQqw', 'NAaYI9PQy0c'],
  ['Serasa do Amor', 'Julio Secchin', true, '70-y9nXCVwU'],
  ['Velha Infância', 'Tribalistas', true, 'iyJDuJggiEM', 'lDaLPv_InjE'],
  ['Perfect', 'Ed Sheeran', false, '2Vv-BfVoq4g', '--lBqSIU3D0'],
  ['Die With a Smile', 'Lady Gaga e Bruno Mars', false, 'kPa7bsKwL-c', 'znwQTQBYPHk'],
  ['Fio de Cabelo', 'Chitãozinho e Xororó', true, '48kf5eG5yeY'],
  ['Shallow', 'Lady Gaga e Bradley Cooper', false, 'bo_efYhYU2A', 'hoNBxI-7CPQ'],
  ['Someone Like You', 'Adele', false, 'hLQl3WQQoQ0'],
  ['Infiel', 'Marília Mendonça', true, 'eCyMh-mZ1B0'],
  ['Yellow', 'Coldplay', false, 'yKNxeF4KMsY', '-1RO5lCeWMw'],
  ['A Thousand Years', 'Christina Perri', false, 'rtOvBOTyX00', 'GqZnqfjkxl0'],
  ['Trem-Bala', 'Ana Vilela', true, 'sWhy1VcvvgY'],
  ['When I Was Your Man', 'Bruno Mars', false, 'ekzHIouo8Q4', '7zHernHSEpM'],
  ['Lover', 'Taylor Swift', false, '-BjZmE2gtdo', '9JUzX4FdTgY'],
  ['Anunciação', 'Alceu Valença', true, null, 'Qpy9qJbGQ50'],
  ['Photograph', 'Ed Sheeran', false, 'nSDgHBxUbVQ', 'anX2-G2Op0g'],
  ['Birds of a Feather', 'Billie Eilish', false, 'V9PVRfjEBTI', 'BHFcIej7_CU'],
  ['Tempo Perdido', 'Legião Urbana', true, 'qku-HL1pmYs'],
  ['Viva la Vida', 'Coldplay', false, 'dvgZkm1xWPE'],
  ['Count on Me', 'Bruno Mars', false, '6k8cpUkKK4c', 'iBBNCzZDm2Q'],
  ['Jovem', 'Julio Secchin', true, 'aVGPLa8iyM4'],
  ['Easy on Me', 'Adele', false, 'U3ASj1L6_sY', 'sP1a6sd3l0k'],
  ['Set Fire to the Rain', 'Adele', false, 'uJdu4Lfy8aI', 'pWEMmYTQVOc'],
  ['Aliança', 'Tribalistas', true, 'moINq-uxPtY'],
  ['Eu Sei de Cor', 'Marília Mendonça', true, 'sS2yCCi2Mek'],
  ['La Belle de Jour', 'Alceu Valença', true, 'UxvTdW9CLfI'],
  ['Monte Castelo', 'Legião Urbana', true, 'YMQ4YFz7iL0'],
];

// Ponto de partida para a guia: tônica maior (0 = Dó) ou relativa da menor.
// Se o vídeo estiver em outro tom, SongRound corrige pela voz.
const keys = {
  'All of Me': 8, 'Rolling in the Deep': 3, 'Perfect': 8, 'Die With a Smile': 9, 'Shallow': 7,
  'Someone Like You': 9, 'Yellow': 11, 'A Thousand Years': 10, 'When I Was Your Man': 0,
  'Lover': 7, 'Photograph': 4, 'Birds of a Feather': 2, 'Viva la Vida': 8, 'Count on Me': 0,
  'Easy on Me': 5, 'Set Fire to the Rain': 5,
};

const favoriteKey = 'petorlandia.karaoke.favorites';
let favorites = new Set();
try {
  favorites = new Set(JSON.parse(localStorage.getItem(favoriteKey)));
} catch { /* Navegador privado ou dados inválidos. */ }

const normalizeTitle = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const songHash = title => '#' + normalizeTitle(title).replace(/[^a-z0-9]+/g, '-');
const trainHash = title => '#treino-' + songHash(title).slice(1);
const filters = document.querySelectorAll('.filters button');
let filter = 0;
function listTracks() {
  const words = normalizeTitle($('search').value).trim().split(/\s+/);
  $('tracks').replaceChildren();
  tracks.forEach((track, i) => {
    const [title, artist, br, video, karaoke] = track;
    const id = video || karaoke;
    const favorite = favorites.has(id);
    if (![true, br, !br, favorite][filter]) return;
    const text = normalizeTitle(title + ' ' + artist);
    if (!words.every(word => text.includes(word))) return;
    const row = document.createElement('div');
    row.className = 'songRow';
    row.style.setProperty('--color', [261, 338, 184, 221, 24, 280][i % 6]);
    const select = document.createElement('button');
    select.className = 'pick';
    select.innerHTML = '<i aria-hidden="true"></i><span><b></b><small></small></span>';
    select.querySelector('b').textContent = title;
    select.querySelector('small').textContent = artist + (karaoke ? ' · Karaokê' : ' · Com voz');
    select.onclick = () => { location.hash = songHash(title); };
    const heart = document.createElement('button');
    heart.className = 'heart';
    heart.setAttribute('aria-label', 'Favoritar ' + title);
    function setFavorite(on) {
      heart.textContent = on ? '♥' : '♡';
      heart.setAttribute('aria-pressed', String(on));
    }
    setFavorite(favorite);
    heart.onclick = () => {
      if (favorites.has(id)) favorites.delete(id);
      else favorites.add(id);
      try { localStorage.setItem(favoriteKey, JSON.stringify([...favorites])); } catch {}
      setFavorite(favorites.has(id));
      if (filter === 3) listTracks();
    };
    row.append(select, heart);
    $('tracks').append(row);
  });
  $('noTracks').hidden = !!$('tracks').children.length;
}
filters.forEach((button, index) => {
  button.onclick = () => {
    filters[filter].setAttribute('aria-pressed', 'false');
    filter = index;
    button.setAttribute('aria-pressed', 'true');
    listTracks();
  };
});
$('search').oninput = listTracks;

let mic, preview, catalogScroll = 0, muteUntil = 0;
// Música aberta: { title, id, clip, notes, round }.
let show = null, loop = null, showFrame, lastTrack;
const chart = new PitchChart($('pitchChart'));
const liveTip = 'Toque em Cantar com nota para começar o vídeo e receber a pontuação.';
for (let m = 36; m <= 84; m++) $('rootNote').add(new Option(MUSIC.name(m), m));

function refreshGuide() {
  const g = chart.guide;
  const scale = g.mode === 'scale';
  const target = g.target;
  const label = target == null ? 'Nota mais próxima' : 'Alvo · ' + MUSIC.name(target);
  const key = g.mode === 'free' ? show?.round?.key : null;
  cue('targetLabel', key != null && g.note == null ? 'Tom: ' + SongRound.keyName(key) : scale ? (g.step + 1) + '/' + PitchGuide.scale.length + ' · ' + label : label);
  cue('lowest', g.low == null ? '—' : MUSIC.name(g.low));
  cue('highest', g.high == null ? '—' : MUSIC.name(g.high));
  cue('liveNote', g.note == null ? '—' : MUSIC.name(g.note));
  if (g.pitch == null) {
    cue('liveHint', g.complete ? 'Escala completa!' : mic ? 'Ouvindo…' : 'Guia de notas');
    cue('frequency', scale ? 'Sustente cada alvo por ½ segundo.' : 'Use fones para isolar a sua voz.');
  } else {
    const cents = Math.round(100 * (g.pitch - target));
    const tuned = g.mode === 'free' && g.hit != null ? g.hit : Math.abs(cents) <= (scale ? 25 : 15);
    cue('liveHint', g.complete ? 'Escala completa!' : tuned ? (scale ? 'Sustente…' : 'Afinou!')
      : (cents < 0 ? '↑ Suba até ' : '↓ Desça até ') + MUSIC.name(target),
      tuned || g.complete ? 'good' : 'adjust');
    cue('frequency', Math.round(MUSIC.frequency(g.pitch)) + ' Hz · ' +
      (cents > 0 ? '+' : '') + cents + ' cents');
  }
  // Com vídeo, o quadro de animação já redesenha a pista.
  if (!chart.song || g.mode !== 'free') chart.draw();
}

function tuneLabel() {
  $('tune').textContent = show?.round ? 'Terminar e ver a nota' : mic ? 'Desligar microfone'
    : chart.guide.mode === 'free' ? 'Cantar com nota' : 'Ativar microfone';
}

// Só o modo Música pontua e toca o vídeo. Escala e nota fixa são
// exercícios independentes, no tempo do cantor.
function syncRound() {
  if (!show || !mic?.ready) return tuneLabel();
  if (chart.guide.mode !== 'free') {
    show.round = null;
    $('scoreBox').hidden = true;
  } else if (!show.round) {
    show.round = new SongRound(keys[show.title] ?? null, show.notes);
    show.clip.play();
  }
  tuneLabel();
}

function selectGuide(mode, root) {
  const g = chart.guide;
  g.select(mode, root);
  g.hit = null;
  $('practiceMode').value = mode;
  $('rootNote').value = mode === 'free' ? '' : g.root;
  for (const option of $('rootNote').options) {
    option.disabled = !option.value || (mode === 'scale' && Number(option.value) > 77);
  }
  $('liveStatus').textContent = mode === 'scale' ? 'Suba e desça no seu ritmo. A escala é independente do vídeo.'
    : mode === 'fixed' ? 'Ouça a nota escolhida e leve sua voz até a faixa verde.'
    : mic ? 'Siga a letra no vídeo. Verde é na nota, rosa é fora.' : liveTip;
  syncRound();
  refreshGuide();
}

$('practiceMode').onchange = () => selectGuide($('practiceMode').value, chart.guide.reference);
$('rootNote').onchange = () => selectGuide(chart.guide.mode === 'scale' ? 'scale' : 'fixed', Number($('rootNote').value));
$('pitchChart').onclick = event => {
  // Um toque sem querer na pista não pode descartar a pontuação.
  if (!show?.round) selectGuide('fixed', chart.noteAt(event.clientY));
};

function stopPreview() {
  preview?.ctx?.close();
  preview = null;
  muteUntil = 0;
}

$('hearNote').onclick = async () => {
  const g = chart.guide;
  if (g.mode === 'free') selectGuide('fixed', g.reference);
  if (g.complete) selectGuide('scale', g.root);
  const sound = preview ??= new Sound();
  try {
    await sound.ready();
    if (preview !== sound || g !== chart.guide || g.mode === 'free') return;
    sound.silence();
    // Não conte o próprio tom de referência entre as notas do cantor.
    muteUntil = performance.now() + 950;
    sound.tone(g.target, sound.now(), .72, .2, 'Órgão');
  } catch {
    $('liveStatus').textContent = 'Não consegui tocar a nota. Confira o som do aparelho.';
  }
};

function closeTuner(message = liveTip) {
  mic?.close();
  mic = null;
  if (show) show.round = null;
  $('scoreBox').hidden = true;
  stopPreview();
  $('liveStatus').textContent = message;
  tuneLabel();
  $('tune').setAttribute('aria-pressed', 'false');
  $('power').value = 0;
  chart.guide.clearSignal();
  refreshGuide();
}

function showVoice(signal, lag, peak) {
  const now = performance.now();
  if (now < muteUntil) {
    signal = null;
    peak = 0;
  }
  $('power').value = MUSIC.clamp((20 * Math.log10(peak || 1e-8) + 54) / 54, 0, 1);
  const g = chart.guide;
  const completed = g.complete;
  g.sample(signal?.midi, now);
  const { clip, round } = show ?? {};
  const time = clip?.time();
  const reading = round && clip.playing
    ? round.sample(signal ? g.pitch : null, now, time == null ? null : time - lag * clip.rate) : null;
  if (signal) {
    g.aim = reading?.target ?? null;
    g.hit = reading ? reading.tuned : null;
    g.history.at(-1).hit = g.hit;
  }
  if (g.complete && !completed) $('liveStatus').textContent = 'Você acertou as nove notas! Toque em Ouvir para repetir.';
  refreshGuide();
}

// Chamado no fim do vídeo, pelo botão ou se o microfone cair no meio.
function finishRound(message = 'Microfone desligado. Toque em Cantar com nota para repetir.') {
  const round = show?.round;
  if (!round) return closeTuner(message);
  round.closeNote();
  show.clip.pause();
  const { low, high } = chart.guide;
  closeTuner(message);
  showResult(round, low, high);
}

function showResult(round, low, high) {
  const result = round.result();
  const notes = round.melody();
  const { id } = show;
  $('resultSong').textContent = show.title;
  $('resultTotal').textContent = result.enough ? result.total : '—';
  $('resultPhrase').textContent = !result.enough
    ? 'Ouvi pouca voz para dar uma nota. Chegue mais perto do microfone e tente de novo.'
    : result.total >= 85 ? 'Que apresentação!' : result.total >= 65 ? 'Mandou bem!'
    : result.total >= 40 ? 'Está no caminho!' : 'Vamos cantar de novo?';
  $('resultParts').replaceChildren(...(result.enough ? result.parts : []).map(([label, value]) => {
    const row = document.createElement('label');
    const bar = document.createElement('progress');
    bar.max = 100;
    bar.value = value;
    row.append(label + ' ' + value + '%', bar);
    return row;
  }));
  $('resultHow').textContent = !result.enough ? ''
    : (result.guided ? 'Comparada nota por nota com a guia salva.'
      : 'Afinação calculada pelo tom da música' + (round.key == null ? '.' : ' (' + SongRound.keyName(round.key) + ').')) +
      (low == null ? '' : ' Você foi de ' + MUSIC.name(low) + ' a ' + MUSIC.name(high) + '.');
  $('saveGuide').hidden = !result.enough || notes.length < 5;
  $('saveGuide').disabled = false;
  $('saveGuide').textContent = show.notes.length ? 'Atualizar a guia com este canto' : 'Usar este canto como guia';
  $('saveGuide').onclick = () => {
    const merged = Guides.merge(Guides.load(id), notes);
    const saved = Guides.save(id, merged);
    $('saveGuide').disabled = saved;
    $('saveGuide').textContent = saved ? 'Guia salva! As barras aparecem na próxima vez.' : 'Não consegui salvar neste navegador.';
    if (saved && show?.id === id) {
      show.notes = merged;
      $('forgetGuide').hidden = false;
    }
  };
  $('result').showModal();
}
$('closeResult').onclick = () => $('result').close();
$('singAgain').onclick = () => {
  $('result').close();
  show?.clip.seek(loop ? loop[0] : 0);
  $('tune').click();
};

function songFrame() {
  if (!show) return;
  const { clip, round } = show;
  const time = clip.time();
  if (loop && time != null && time >= loop[1]) clip.seek(loop[0]);
  if (round) {
    const { enough, total } = round.result();
    $('scoreBox').hidden = false;
    cue('points', enough ? String(total) : '…');
    cue('streak', String(round.streak));
  }
  if (chart.guide.mode === 'free') chart.draw();
  showFrame = requestAnimationFrame(songFrame);
}

function setLoop(range) {
  loop = range;
  $('repeat').setAttribute('aria-pressed', String(!!range));
  $('repeat').textContent = range ? 'Parar repetição' : 'Repetir últimos 15 s';
}
$('repeat').onclick = () => {
  const time = show?.clip.time();
  if (loop || !time) return setLoop(null);
  setLoop([Math.max(0, time - 15), time]);
  show.clip.seek(loop[0]);
  show.clip.play();
};
$('rewind').onclick = () => {
  const time = show?.clip.time();
  if (time != null) show.clip.seek(time - 10);
};
$('rate').onchange = () => show?.clip.speed(Number($('rate').value));
$('forgetGuide').onclick = () => {
  if (!show || !confirm('Apagar a guia salva desta música?')) return;
  Guides.remove(show.id);
  show.notes = [];
  $('forgetGuide').hidden = true;
};

// O modo amplia o palco inteiro, com pista e nota. A tela cheia do YouTube
// mostraria só o vídeo. Sem a API (iPhone), o palco ainda ocupa a página.
function bigScreen(on) {
  document.body.classList.toggle('theater', on);
  $('bigScreen').textContent = on ? 'Sair da tela cheia' : '⛶ Tela cheia';
  if (on) document.documentElement.requestFullscreen?.()?.catch(() => {});
  else if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
$('bigScreen').onclick = () => bigScreen(!document.body.classList.contains('theater'));
document.addEventListener('fullscreenchange', () => {
  if (!document.fullscreenElement) bigScreen(false);
});

$('tune').onclick = async () => {
  if (mic) return show?.round ? finishRound() : closeTuner();
  const { mode, root } = chart.guide;
  chart.guide = new PitchGuide();
  selectGuide(mode, root);
  $('tune').textContent = 'Cancelar';
  $('liveStatus').textContent = 'Permita o acesso ao microfone.';
  const input = new Microphone(message => { if (mic === input) finishRound(message); });
  mic = input;
  try {
    await input.open((...args) => {
      if (mic === input) showVoice(...args);
    });
    if (mic !== input) return;
    input.ready = true;
    syncRound();
    $('tune').setAttribute('aria-pressed', 'true');
    $('liveStatus').textContent = chart.guide.mode === 'scale'
      ? 'Sustente cada nota por meio segundo para avançar.'
      : chart.guide.mode === 'fixed' ? 'Microfone ligado. Toque numa linha para mudar a nota.'
      : 'Siga a letra no vídeo. Verde é na nota, rosa é fora. Se o vídeo não começar, toque nele.';
    if (!document.body.classList.contains('theater')) document.querySelector('.studio').scrollIntoView({ block: 'start' });
  } catch (error) {
    if (mic === input) closeTuner(micError(error));
  }
};

function closeShow() {
  cancelAnimationFrame(showFrame);
  show?.clip.close();
  show = chart.song = null;
  setLoop(null);
}

function page(name) {
  closeTuner();
  closeShow();
  if ($('result').open) $('result').close();
  if (name !== 'concert') bigScreen(false);
  $('player').replaceChildren();
  for (const id of ['library', 'concert', 'training']) $(id).hidden = id !== name;
  $('hitsTab').setAttribute('aria-pressed', String(name !== 'training'));
  $('trainTab').setAttribute('aria-pressed', String(name === 'training'));
  window.scrollTo(0, name === 'library' ? catalogScroll : 0);
}

function openTrack([title, artist, br, video, karaoke], training) {
  catalogScroll = scrollY;
  page('concert');
  lastTrack = title;
  $('trainBar').hidden = !training;
  $('hitsTab').setAttribute('aria-pressed', String(!training));
  $('trainTab').setAttribute('aria-pressed', String(training));
  $('modeLink').href = training ? '#treino' : trainHash(title);
  $('modeLink').textContent = training ? 'Exercícios curtos com letra e notas' : 'Treinar esta música devagar, por trechos';
  $('rate').value = training ? '.75' : '1';
  chart.guide = new PitchGuide();
  selectGuide('free', 60);
  $('hitTitle').textContent = title;
  $('artist').textContent = artist + (karaoke ? '' : ' · Versão com voz');
  $('spotify').href = 'https://open.spotify.com/search/' + encodeURIComponent(title + ' ' + artist);
  $('versions').hidden = !karaoke || !video;
  function load(id) {
    closeTuner();
    closeShow();
    const player = document.createElement('iframe');
    player.title = title + ' • ' + artist;
    player.src = 'https://www.youtube-nocookie.com/embed/' + id + '?playsinline=1&cc_load_policy=1&enablejsapi=1&fs=0&rel=0&origin=' +
      encodeURIComponent(location.origin);
    player.allow = 'autoplay; encrypted-media; picture-in-picture';
    player.referrerPolicy = 'strict-origin-when-cross-origin';
    $('player').replaceChildren(player);
    const clip = new Clip(player, () => {
      if (show?.clip !== clip) return;
      if (show.round) finishRound();
      else $('liveStatus').textContent = 'O vídeo terminou. Para receber uma nota, toque em Cantar com nota.';
    });
    clip.speed(Number($('rate').value));
    show = chart.song = { title, id, clip, notes: Guides.load(id), round: null };
    $('forgetGuide').hidden = !show.notes.length;
    songFrame();
    $('youtube').href = 'https://www.youtube.com/watch?v=' + id;
    $('original').setAttribute('aria-pressed', String(id === video));
    $('instrumental').setAttribute('aria-pressed', String(id === karaoke));
  }
  $('original').onclick = () => load(video);
  $('instrumental').onclick = () => load(karaoke);
  load(karaoke || video);
  $('backSongs').focus({ preventScroll: true });
}
function routeKaraoke() {
  stop();
  const track = tracks.find(([title]) => [songHash(title), trainHash(title)].includes(location.hash));
  if (track) openTrack(track, trainHash(track[0]) === location.hash);
  else page(location.hash === '#treino' ? 'training' : 'library');
}
// O treino segue a última música aberta. Os exercícios continuam na lista.
$('trainTab').onclick = () => { location.hash = lastTrack ? trainHash(lastTrack) : 'treino'; };
const repertoire = document.createElement('optgroup');
repertoire.label = 'Músicas do repertório';
for (const [title, artist] of tracks) repertoire.append(new Option(title + ' · ' + artist, trainHash(title)));
$('song').prepend(repertoire);
let exercise = $('song').value;
$('song').addEventListener('change', event => {
  const { value } = $('song');
  if (!value.startsWith('#')) {
    exercise = value;
    return;
  }
  // Músicas do repertório treinam com o próprio vídeo.
  event.stopPropagation();
  $('song').value = exercise;
  location.hash = value;
});
$('backSongs').onclick = $('hitsTab').onclick = () => { location.hash = 'sucessos'; };
window.addEventListener('hashchange', routeKaraoke);
window.addEventListener('pagehide', () => closeTuner());
document.addEventListener('visibilitychange', () => {
  if (document.hidden && mic) finishRound('Microfone desligado ao sair da tela.');
});
document.querySelector('.headline').append(document.querySelector('.singer').cloneNode(true));
listTracks();
routeKaraoke();
