'use strict';

const $ = id => document.getElementById(id);
const { songs, arrange, Performance: VocalPerformance, volumeTolerance, timingTolerance } = KARAOKE;
const staff = $('staff');
const pen = staff.getContext('2d');
const band = document.querySelector('#meter i');
const needle = document.querySelector('#meter b');
const idleTip = 'Use fones de ouvido. Sua voz é analisada neste aparelho, sem gravar ou enviar áudio.';
let score, session, lineIndex, lineParts, frame;
let position = 0;

function status(text, error = false) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
}

function cue(id, text, color = '') {
  const node = $(id);
  if (node.textContent !== text) node.textContent = text;
  node.className = color;
}

function lyrics(note) {
  if (note.line !== lineIndex) {
    lineIndex = note.line;
    lineParts = score.notes.filter(n => n.line === lineIndex).map(n => {
      const span = document.createElement('span');
      span.textContent = n.syllable;
      return { n, span };
    });
    $('line').replaceChildren(...lineParts.map(part => part.span));
    $('next').textContent = score.notes.filter(n => n.line === lineIndex + 1)
      .map(n => n.syllable).join('');
  }
  for (const { n, span } of lineParts)
    span.className = position >= n.end ? 'past' : n === note ? 'current' : '';
}

function meter(target, volume) {
  const percent = db => MUSIC.clamp((db + 15) / 30 * 100, 0, 100) + '%';
  band.style.left = percent(target - volumeTolerance);
  band.style.width = (2 * volumeTolerance / 30 * 100) + '%';
  needle.hidden = volume == null;
  if (!needle.hidden) needle.style.left = percent(volume);
}

function feedback(note, index) {
  const singing = session?.singing && position >= 0;
  const voice = singing && session.signal;
  const reading = singing && session.reading?.note === note && session.reading;
  const name = MUSIC.name(note.m);
  const bpm = Math.round(60 / score.beat) + ' BPM';
  cue('note', voice ? MUSIC.name(Math.round(voice.midi)) + ' → ' + MUSIC.name(note.m, false) : 'Alvo · ' + name);
  cue('dynamic', 'Meta · ' + note.force.toLowerCase());
  meter(note.db, reading ? reading.db : null);
  if (!singing) {
    cue('pitch', name);
    cue('note', 'Nota da guia');
    cue('rhythm', bpm);
    cue('beat', position < 0 ? 'Prepare-se' : 'Andamento');
    cue('force', note.force);
    cue('dynamic', 'Intensidade');
    return;
  }

  if (reading) {
    cue('pitch', reading.tuned ? 'Afinou!' : reading.cents < 0 ? '↑ Suba' : '↓ Desça',
      reading.tuned ? 'good' : 'adjust');
    cue('force', reading.strength ? 'Na medida' : reading.db < note.db ? 'Mais força' : 'Suavize',
      reading.strength ? 'good' : 'adjust');
  } else {
    cue('pitch', 'Cante');
    cue('force', note.force);
  }
  const offset = session.judge.stats[index].offset;
  cue('beat', bpm);
  if (offset === null) {
    cue('rhythm', position - note.start < .18 ? 'Entre agora' : voice ? 'Nova sílaba' : 'Atrasou');
  } else if (Math.abs(offset) > timingTolerance) {
    cue('rhythm', offset < 0 ? 'Adiantou' : 'Atrasou', 'adjust');
    cue('beat', Math.abs(Math.round(offset * 1000)) + ' ms');
  } else {
    cue('rhythm', position - note.start > .36 && note.end - position > .18 ? 'Sustente' : 'No tempo', 'good');
  }
}

// A linha amarela fica fixa. Partitura e rastro da voz usam a mesma escala.
function draw() {
  const w = staff.clientWidth, h = staff.clientHeight;
  const ratio = Math.min(devicePixelRatio, 2);
  if (!w || !h) return;
  if (staff.width !== Math.round(w * ratio) || staff.height !== Math.round(h * ratio)) {
    staff.width = Math.round(w * ratio);
    staff.height = Math.round(h * ratio);
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
  }
  pen.clearRect(0, 0, w, h);
  const { notes, beat } = score;
  const pitches = notes.map(n => n.m);
  const low = Math.min(...pitches) - 1, high = Math.max(...pitches) + 1;
  const head = w * .23;
  const scale = Math.max(52, w / 10) / beat;
  const x = t => head + (t - position) * scale;
  const y = m => MUSIC.clamp(12 + (high - m) / (high - low) * (h - 24), 5, h - 5);
  const bar = Math.min(28, Math.max(17, h / 10));
  pen.fillStyle = '#ffffff0d';
  for (const m of new Set(pitches)) pen.fillRect(0, y(m), w, 1);
  for (let b = Math.floor((position - head / scale) / beat); x(b * beat) < w; b++) {
    pen.fillStyle = b % 4 === 0 ? '#c0adff30' : '#c0adff10';
    pen.fillRect(x(b * beat), 0, 1, h);
  }
  pen.fillStyle = '#09062466';
  pen.fillRect(0, 0, head, h);
  pen.textAlign = 'center';
  pen.textBaseline = 'middle';
  pen.font = 'bold ' + (w < 530 ? 11 : 13) + 'px system-ui';
  for (const n of notes) {
    if (x(n.end) < 0 || x(n.start) > w) continue;
    const left = x(n.start) + 2, width = (n.end - n.start) * scale - 4;
    const active = n.start <= position && position < n.end;
    pen.fillStyle = active ? '#9bffe6' : position >= n.end ? '#527587' : '#52d5c4';
    pen.beginPath();
    pen.roundRect(left, y(n.m) - bar / 2, width, bar, bar / 2);
    pen.fill();
    pen.fillStyle = '#0e2934';
    if (width > 20) pen.fillText(MUSIC.name(n.m, false), left + width / 2, y(n.m), width - 4);
  }

  pen.fillStyle = '#ffde81';
  pen.fillRect(head - 1, 0, 2, h);
  pen.beginPath();
  pen.moveTo(head - 7, 0);
  pen.lineTo(head + 7, 0);
  pen.lineTo(head, 10);
  pen.fill();
  if (!session?.singing) return;
  pen.lineWidth = 4;
  pen.lineCap = 'round';
  pen.strokeStyle = '#ffde81';
  pen.beginPath();
  let prev;
  for (const point of session.trace) {
    if (x(point.t) < 0) continue;
    if (!prev || point.t - prev.t > .06) pen.moveTo(x(point.t), y(point.m));
    else pen.lineTo(x(point.t), y(point.m));
    prev = point;
  }
  pen.stroke();
  if (prev && position - prev.t < .12) {
    pen.beginPath();
    pen.arc(head, y(prev.m), 6, 0, 2 * Math.PI);
    pen.fill();
  }
}

function clock(seconds) {
  return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0');
}

function render() {
  const { notes, duration, beat } = score;
  const index = notes.findIndex(n => n.end > position);
  const note = notes[index < 0 ? notes.length - 1 : index];
  lyrics(note);
  feedback(note, Math.max(0, index));
  $('progress').value = Math.max(0, position / duration);
  cue('clock', clock(Math.max(0, position)) + ' / ' + clock(duration));
  $('count').hidden = position >= 0;
  if (position < 0) cue('count', String(Math.min(4, Math.ceil(-position / beat))));
  draw();
}

function reset() {
  $('review').hidden = true;
  document.body.classList.remove('finished');
  score = arrange(songs[$('song').selectedIndex], Number($('key').value), Number($('speed').value));
  position = 0;
  lineIndex = null;
  $('meter').hidden = false;
  render();
  status(idleTip);
}

function togglePlaying(playing) {
  document.body.classList.toggle('playing', playing);
  $('settings').disabled = $('guideChoice').hidden = playing;
  $('mode').hidden = !playing;
  if (playing) cue('mode', session.singing ? 'Aguardando acesso' : 'Ouvindo a guia');
  $('sing').hidden = $('listen').hidden = $('help').hidden = playing;
  $('stop').hidden = !playing;
}

function stop(message, error = false) {
  if (!session) return;
  const { sound } = session;
  clearTimeout(session.timeout);
  session = null;
  cancelAnimationFrame(frame);
  sound.closeMic();
  sound.silence();
  sound.ctx?.close();
  togglePlaying(false);
  reset();
  if (message) status(message, error);
}

function finish() {
  const { judge } = session;
  stop();
  if (!judge) {
    status('Guia concluída. Agora é sua vez de cantar!');
    return;
  }
  const result = judge.result();
  const { pitch, rhythm, force } = result;
  const total = Math.round((pitch + rhythm + force) / 3);
  const focus = Object.keys(result).sort((a, b) => result[a] - result[b])[0];
  const lines = songs[$('song').selectedIndex].lines;
  const worst = lines.map((_, i) => judge.result(i)[focus]);
  const line = worst.indexOf(Math.min(...worst));
  document.body.classList.add('finished');
  $('review').hidden = false;
  $('line').textContent = total + ' de 100 pontos';
  $('next').textContent = total >= 85 ? 'Que apresentação!' : 'Vamos cantar de novo?';
  $('progress').value = 1;
  $('meter').hidden = true;
  for (const [id, value] of Object.entries(result))
    cue(id, value + '%', value >= 75 ? 'good' : 'adjust');
  cue('note', 'Na nota');
  cue('beat', 'No tempo');
  cue('dynamic', 'Na intensidade');
  cue('reviewTitle', total === 0 ? 'Confira o microfone'
    : total === 100 ? 'Você acertou todos os trechos!' : 'Treine o trecho ' + (line + 1));
  cue('excerpt', total === 0 || total === 100 ? '' : lines[line][0].replaceAll('|', ''));
  cue('tip', total === 0 ? 'Não detectei sua voz durante a música. Tente de novo com fones de ouvido.'
    : total === 100 ? 'Experimente outra música ou aumente a velocidade.'
    : focus === 'rhythm' ? 'Reduza a velocidade e comece cada sílaba na linha amarela.'
    : focus === 'force' ? 'Use uma voz ' + lines[line][3].toLowerCase() + ' e mantenha a mesma distância do microfone.'
    : 'Ouça a guia mais uma vez ou ajuste o tom para sua voz.');
  status('Microfone desligado. Toque em Cantar para repetir a música.');
}

function tick() {
  const { sound, zero } = session;
  position = sound.now() - zero;
  if (position >= score.duration) {
    finish();
    return;
  }
  render();
  frame = requestAnimationFrame(tick);
}

// O relógio do Web Audio também comanda o desenho e a avaliação.
function play(s) {
  const { sound } = s;
  clearTimeout(s.timeout);
  $('meter').hidden = false;
  const { beat, notes, backing } = score;
  const lead = !s.singing || $('guide').checked;
  const start = sound.now() + .08;
  s.zero = start + 4 * beat;
  for (let b = 0; b < 4; b++) sound.tone(b ? 76 : 81, start + b * beat, .07, .15, 'Sinos');
  // A nota de entrada soa antes da música, mesmo sem a guia.
  sound.tone(notes[0].m, start, beat * 1.6, .14, 'Órgão');
  for (const { start, chord } of backing) {
    const at = s.zero + start;
    sound.tone(chord[0], at, beat * 1.75, .11, 'Baixo');
    sound.tone(chord[1], at + beat, beat * .8, .075);
    sound.tone(chord[2], at + beat, beat * .8, .075);
  }
  if (lead) for (const n of notes)
    sound.tone(n.m, s.zero + n.start, (n.end - n.start) * .9, .16 * 10 ** (n.db / 20), 'Órgão');
  status(s.singing ? 'Siga a linha amarela e cante a sílaba em destaque.'
    : 'Guia · Ouça a melodia e acompanhe a letra. O microfone está desligado.');
  tick();
}

function listen(s, signal, now) {
  if (session !== s) return;
  if (!s.judge) {
    if (!signal) {
      if (now - s.lastVoice > .15 && s.levels.length) {
        s.levels.length = 0;
        $('progress').value = 0;
        cue('pitch', '—');
      }
      return;
    }
    s.lastVoice = now;
    s.levels.push(signal.rms);
    cue('pitch', MUSIC.name(Math.round(signal.midi)));
    $('progress').value = s.levels.length / 32;
    if (s.levels.length >= 32) {
      // A mediana reduz o efeito de estalos e do ataque inicial.
      const reference = s.levels.sort((a, b) => a - b)[16];
      s.judge = new VocalPerformance(score, reference);
      s.sound.listener.reset();
      play(s);
    }
    return;
  }
  const time = now - s.zero;
  s.signal = signal;
  s.reading = s.judge.sample(signal, time);
  if (s.reading) {
    s.trace.push({ t: time, m: s.reading.note.m + s.reading.cents / 100 });
    while (s.trace[0].t < time - 3) s.trace.shift();
  }
}

async function start(singing) {
  if (session) return;
  reset();
  const sound = new Sound();
  const s = { singing, sound, levels: [], trace: [] };
  session = s;
  togglePlaying(true);
  try {
    if (!singing) {
      await sound.ready();
      if (session === s) play(s);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      stop('Microfone indisponível. Abra em HTTPS ou use Ouvir guia para ensaiar.', true);
      return;
    }
    status('Permita o acesso ao microfone para cantar.');
    await sound.mic(
      (_, now) => s.judge?.attack(now - s.zero),
      (signal, now) => listen(s, signal, now),
      () => {
        if (session === s) stop('Microfone interrompido. Reconecte e tente de novo.', true);
      },
      { echoCancellation: true },
    );
    if (session !== s) return;
    cue('mode', '● Microfone ligado');
    s.timeout = setTimeout(() => {
      if (session === s) stop('Não detectei uma nota contínua. Confira o microfone e tente de novo.', true);
    }, 20000);
    $('line').textContent = 'Sustente um “lá”';
    $('next').textContent = 'Use seu volume natural';
    lineIndex = null;
    cue('pitch', '—');
    cue('note', 'Sua nota');
    cue('rhythm', 'Ajustando');
    cue('beat', 'Microfone');
    cue('force', 'Natural');
    cue('dynamic', 'Sem forçar');
    $('meter').hidden = true;
    status('Cante “lá” até preencher a barra. Depois, espere quatro batidas.');
  } catch (error) {
    if (session === s) stop(error.name === 'NotAllowedError'
      ? 'Microfone bloqueado. Libere o acesso no navegador ou use Ouvir guia.'
      : 'Não foi possível iniciar o áudio. Verifique seu dispositivo e tente de novo.', true);
  } finally {
    // A permissão pode ser concedida depois de sair da página ou cancelar.
    if (session !== s) sound.closeMic();
  }
}

songs.forEach(song => $('song').add(new Option(song.title)));
$('settings').addEventListener('change', reset);
$('sing').onclick = () => start(true);
$('listen').onclick = () => start(false);
$('stop').onclick = () => stop();
$('help').onclick = () => $('instructions').showModal();
window.addEventListener('pagehide', () => stop());
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stop('Música interrompida ao sair da tela. Você pode começar de novo.');
});
new ResizeObserver(draw).observe(staff);
reset();
