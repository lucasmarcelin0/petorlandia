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

const favoriteKey = 'petorlandia.karaoke.favorites';
let favorites = new Set();
try {
  favorites = new Set(JSON.parse(localStorage.getItem(favoriteKey)));
} catch { /* Navegador privado ou dados inválidos. */ }

const normalizeTitle = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const songHash = title => '#' + normalizeTitle(title).replace(/[^a-z0-9]+/g, '-');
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
const chart = new PitchChart($('pitchChart'));
const liveTip = 'Ative o microfone e cante. Toque numa linha para treinar aquela nota.';
for (let m = 36; m <= 84; m++) $('rootNote').add(new Option(MUSIC.name(m), m));

function refreshGuide() {
  const g = chart.guide;
  const scale = g.mode === 'scale';
  const target = g.target;
  const label = target == null ? 'Nota mais próxima' : 'Alvo · ' + MUSIC.name(target);
  cue('targetLabel', scale ? (g.step + 1) + '/' + PitchGuide.scale.length + ' · ' + label : label);
  cue('lowest', g.low == null ? '—' : MUSIC.name(g.low));
  cue('highest', g.high == null ? '—' : MUSIC.name(g.high));
  cue('liveNote', g.note == null ? '—' : MUSIC.name(g.note));
  if (g.pitch == null) {
    cue('liveHint', g.complete ? 'Escala completa!' : mic ? 'Ouvindo…' : 'Guia de notas');
    cue('frequency', scale ? 'Sustente cada alvo por ½ segundo.' : 'Use fones para isolar a sua voz.');
  } else {
    const cents = Math.round(100 * (g.pitch - target));
    const tuned = Math.abs(cents) <= (scale ? 25 : 15);
    cue('liveHint', g.complete ? 'Escala completa!' : tuned ? (scale ? 'Sustente…' : 'Afinou!')
      : (cents < 0 ? '↑ Suba até ' : '↓ Desça até ') + MUSIC.name(target),
      tuned || g.complete ? 'good' : 'adjust');
    cue('frequency', Math.round(MUSIC.frequency(g.pitch)) + ' Hz · ' +
      (cents > 0 ? '+' : '') + cents + ' cents');
  }
  chart.draw();
}

function selectGuide(mode, root) {
  const g = chart.guide;
  g.select(mode, root);
  $('practiceMode').value = mode;
  $('rootNote').value = mode === 'free' ? '' : g.root;
  for (const option of $('rootNote').options) {
    option.disabled = !option.value || (mode === 'scale' && Number(option.value) > 77);
  }
  $('liveStatus').textContent = mode === 'scale' ? 'Suba e desça no seu ritmo. A escala é independente do vídeo.'
    : mode === 'fixed' ? 'Ouça a nota escolhida e leve sua voz até a faixa verde.'
    : mic ? 'Toque numa linha para treinar aquela nota.' : liveTip;
  refreshGuide();
}

$('practiceMode').onchange = () => selectGuide($('practiceMode').value, chart.guide.reference);
$('rootNote').onchange = () => selectGuide(chart.guide.mode === 'scale' ? 'scale' : 'fixed', Number($('rootNote').value));
$('pitchChart').onclick = event => selectGuide('fixed', chart.noteAt(event.clientY));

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
  stopPreview();
  $('liveStatus').textContent = message;
  $('tune').textContent = 'Ativar microfone';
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
  if (g.complete && !completed) $('liveStatus').textContent = 'Você acertou as nove notas! Toque em Ouvir para repetir.';
  refreshGuide();
}

$('tune').onclick = async () => {
  if (mic) return closeTuner();
  const { mode, root } = chart.guide;
  chart.guide = new PitchGuide();
  selectGuide(mode, root);
  $('tune').textContent = 'Cancelar';
  $('liveStatus').textContent = 'Permita o acesso ao microfone.';
  const input = new Microphone(message => { if (mic === input) closeTuner(message); });
  mic = input;
  try {
    await input.open((...args) => {
      if (mic === input) showVoice(...args);
    });
    if (mic !== input) return;
    $('tune').textContent = 'Desligar microfone';
    $('tune').setAttribute('aria-pressed', 'true');
    $('liveStatus').textContent = chart.guide.mode === 'scale'
      ? 'Sustente cada nota por meio segundo para avançar.'
      : 'Microfone ligado. Toque numa linha para fixar a nota.';
    document.querySelector('.studio').scrollIntoView({ block: 'start' });
  } catch (error) {
    if (mic === input) closeTuner(micError(error));
  }
};

function page(name) {
  closeTuner();
  $('player').replaceChildren();
  for (const id of ['library', 'concert', 'training']) $(id).hidden = id !== name;
  $('hitsTab').setAttribute('aria-pressed', String(name !== 'training'));
  $('trainTab').setAttribute('aria-pressed', String(name === 'training'));
  window.scrollTo(0, name === 'library' ? catalogScroll : 0);
}

function openTrack([title, artist, br, video, karaoke]) {
  catalogScroll = scrollY;
  page('concert');
  chart.guide = new PitchGuide();
  selectGuide('free', 60);
  $('hitTitle').textContent = title;
  $('artist').textContent = artist + (karaoke ? '' : ' · Versão com voz');
  $('spotify').href = 'https://open.spotify.com/search/' + encodeURIComponent(title + ' ' + artist);
  $('versions').hidden = !karaoke || !video;
  function load(id) {
    const player = document.createElement('iframe');
    player.title = title + ' • ' + artist;
    player.src = 'https://www.youtube-nocookie.com/embed/' + id + '?playsinline=1&cc_load_policy=1';
    player.allow = 'encrypted-media; fullscreen; picture-in-picture';
    player.referrerPolicy = 'strict-origin-when-cross-origin';
    $('player').replaceChildren(player);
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
  const track = tracks.find(([title]) => songHash(title) === location.hash);
  if (track) openTrack(track);
  else page(location.hash === '#treino' ? 'training' : 'library');
}
$('trainTab').onclick = () => { location.hash = 'treino'; };
$('backSongs').onclick = $('hitsTab').onclick = () => { location.hash = 'sucessos'; };
window.addEventListener('hashchange', routeKaraoke);
window.addEventListener('pagehide', () => closeTuner());
document.addEventListener('visibilitychange', () => {
  if (document.hidden && mic) closeTuner('Microfone desligado ao sair da tela.');
});
document.querySelector('.headline').append(document.querySelector('.singer').cloneNode(true));
listTracks();
routeKaraoke();
