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

let mic, catalogScroll = 0;
const liveTip = 'Toque no vídeo para começar. O afinador mede sua voz em relação à nota mais próxima.';
function closeTuner(message = liveTip) {
  mic?.close();
  mic = null;
  $('liveStatus').textContent = message;
  $('tune').textContent = 'Ativar microfone';
  $('power').value = 0;
  $('pointer').hidden = true;
  cue('liveNote', '—');
  cue('liveHint', 'Afinador vocal');
  cue('frequency', 'Use fones para isolar a sua voz.');
}

function showVoice(signal, lag, peak) {
  $('power').value = MUSIC.clamp((20 * Math.log10(peak || 1e-8) + 54) / 54, 0, 1);
  $('pointer').hidden = !signal;
  if (!signal) {
    cue('liveNote', '—');
    cue('liveHint', peak < .001 ? 'Sem sinal' : 'Ouvindo…');
    cue('frequency', 'Cante uma nota perto do microfone.');
    return;
  }
  const m = Math.round(signal.midi);
  const cents = Math.round((signal.midi - m) * 100);
  const tuned = Math.abs(cents) <= 15;
  cue('liveNote', MUSIC.name(m));
  cue('liveHint', tuned ? 'Nota centrada' : cents < 0 ? '↑ Suba um pouco' : '↓ Desça um pouco',
    tuned ? 'good' : 'adjust');
  cue('frequency', Math.round(signal.hz) + ' Hz · ' + (cents > 0 ? '+' : '') + cents + ' cents');
  $('pointer').style.left = (50 + cents) + '%';
}

$('tune').onclick = async () => {
  if (mic) return closeTuner();
  $('tune').textContent = 'Cancelar';
  $('liveStatus').textContent = 'Permita o acesso ao microfone.';
  const input = new Microphone(message => { if (mic === input) closeTuner(message); });
  mic = input;
  try {
    await input.open(showVoice);
    if (mic !== input) return;
    $('tune').textContent = 'Desligar microfone';
    $('liveStatus').textContent = 'Microfone ligado. O afinador mede a nota mais próxima. Sua voz fica neste aparelho.';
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
