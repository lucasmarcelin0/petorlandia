"""A segunda entrada musical é de canto. A primeira mantém o estúdio."""
from pathlib import Path
import shutil
import subprocess

import pytest


ARCADE = Path(__file__).resolve().parents[1] / "static" / "easter_egg"


def test_karaoke_no_arcade(client):
    arcade = client.get("/surpresa").get_data(as_text=True)
    assert arcade.index("/surpresa/musica.html") < arcade.index("/surpresa/karaoke.html")
    assert "/surpresa/estudio.html" not in arcade
    assert 'id="studio"' in client.get("/surpresa/ritmo-view.js").get_data(as_text=True)
    page = client.get("/surpresa/karaoke.html")
    assert page.status_code == 200
    assert "no-store" in page.headers["Cache-Control"]
    assert page.headers["Permissions-Policy"] == (
        "camera=(), microphone=(self), midi=(), geolocation=()"
    )
    for name in ("ritmo-core.js", "ritmo-sound.js", "karaoke-core.js", "karaoke-audio.js", "karaoke-pitch.js", "karaoke-hits.js", "karaoke-show.js", "karaoke-ear.js", "karaoke.js", "karaoke.css"):
        assert name in page.get_data(as_text=True)
        asset = client.get("/surpresa/" + name)
        assert asset.status_code == 200
        assert "no-store" in asset.headers["Cache-Control"]
        assert "microphone=()" in asset.headers["Permissions-Policy"]


def test_guia_vocal_no_video():
    if not shutil.which("node"):
        pytest.skip("A guia de notas requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-pitch.js"))
    subprocess.run(["node"], check=True, text=True, input=code + r"""
const assert = require('node:assert/strict');
const guide = new PitchGuide();
let time = 0;
function hold(midi, ms) {
  for (let t = 0; t <= ms; t += 50) {
    guide.sample(midi, time);
    time += 50;
  }
}
hold(60.1, 200);
hold(80, 0);
assert.equal(guide.note, 60);
assert.equal(guide.target, 60);
hold(48, 400);
hold(null, 250);
assert.equal(guide.note, null);
assert.equal(guide.reference, 48);
assert.deepEqual([guide.low, guide.high], [48, 60]);

guide.select('fixed', 60);
hold(72, 400);
assert.equal(guide.note, 72);
assert.equal(guide.target, 60);
assert.deepEqual([guide.low, guide.high], [48, 72]);

guide.select('scale', 60);
hold(72, 600);
hold(60.3, 600);
hold(60, 400);
hold(null, 200);
hold(60, 300);
assert.equal(guide.step, 0);
for (const m of [60, 62, 64, 65, 67, 65, 64, 62, 60]) {
  assert.equal(guide.complete, false);
  assert.equal(guide.target, m);
  hold(m - .1, 650);
}
assert.equal(guide.complete, true);
assert.ok(time - 50 - guide.history[0].time <= 6000);
assert.deepEqual([guide.low, guide.high], [48, 72]);
guide.select('scale', 84);
assert.equal(guide.complete, false);
assert.equal(guide.target, 77);
""")


def test_pontuacao_no_video():
    if not shutil.which("node"):
        pytest.skip("A pontuação requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-show.js"))
    subprocess.run(["node"], check=True, text=True, input=code + r"""
const assert = require('node:assert/strict');
const melody = [68, 70, 72, 73, 75, 73, 72, 70, 68, 65, 63, 68]; // Lá♭ maior
function sing(round, notes, { shift = 0, from = 0, video = true, late = 0 } = {}) {
  let t = from;
  for (const m of notes) {
    for (let i = 0; i < 40; i++, t += .016) {
      const quiet = i < 3 + late || i > 37;
      round.sample(quiet ? null : m + shift, t * 1000, video ? t : null);
    }
    for (let i = 0; i < 12; i++, t += .016) round.sample(null, t * 1000, video ? t : null);
  }
  round.closeNote();
  return round;
}
const good = sing(new SongRound(8), melody);
assert.equal(good.key, 8);
assert.ok(good.result().enough && good.result().total >= 90, JSON.stringify(good.result()));
assert.equal(good.streak, melody.length);
// Sem o tempo do vídeo ainda há nota, mas não há guia para salvar.
const offline = sing(new SongRound(8), melody, { video: false });
assert.ok(offline.result().total >= 90);
assert.deepEqual(offline.melody(), []);
// Karaokê transposto: a voz corrige o tom inicial.
assert.equal(sing(new SongRound(8), [...melody, ...melody, ...melody], { shift: 1 }).key, 9);
assert.equal(sing(new SongRound(), [...melody, 67, ...melody]).key, 8);
// Entre as notas, notas ao acaso e uma nota só não ganham pontos de afinação.
const pitch = r => r.result().parts[0][1];
assert.equal(pitch(sing(new SongRound(8), melody, { shift: .5 })), 0);
assert.ok(pitch(sing(new SongRound(8), [60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71])) < 50);
assert.ok(pitch(sing(new SongRound(8), Array(12).fill(68))) <= 25);
assert.equal(new SongRound(8).result().enough, false);

// O canto vira guia, e outra pessoa é avaliada nota por nota, em qualquer oitava.
const guide = good.melody();
assert.deepEqual(guide.map(n => n.m), melody);
const low = sing(new SongRound(8, guide), melody, { shift: -12 }).result();
assert.ok(low.guided && low.total >= 90, JSON.stringify(low));
const wrong = sing(new SongRound(8, guide), melody.map(m => m + 2)).result();
assert.ok(wrong.parts[0][1] <= 10 && wrong.total < 30, JSON.stringify(wrong));
const silent = new SongRound(8, guide);
for (let t = 0; t < 9; t += .016) silent.sample(null, t * 1000, t);
assert.equal(silent.result().total, 0);
const late = sing(new SongRound(8, guide), melody, { late: 25 }).result();
assert.ok(late.parts[1][1] === 0);

// Repetir um trecho fica com a última tentativa. A guia só muda ali.
sing(good, [70, 70], { from: 0 });
assert.deepEqual(good.melody().slice(0, 3).map(n => n.m), [70, 70, 72]);
const merged = Guides.merge(guide, [{ start: guide[2].start, end: guide[3].end, m: 60 }]);
assert.deepEqual(merged.map(n => n.m), [68, 70, 60, 75, 73, 72, 70, 68, 65, 63, 68]);
""")


def test_voz_separada_da_musica():
    if not shutil.which("node"):
        pytest.skip("O filtro de voz requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-show.js", "karaoke-ear.js"))
    subprocess.run(["node"], check=True, text=True, timeout=60, input=code + r"""
const assert = require('node:assert/strict');
// Introdução de 4 s, depois uma nota a cada segundo com pausa de 300 ms.
const tune = [68, 70, 72, 73, 75, 73, 72, 70, 68, 65, 63, 68];
const guide = Array.from({ length: 24 }, (_, i) => ({ start: 4 + i, end: 4.7 + i, m: tune[i % 12] }));
const rate = 48000, hop = 1536, seconds = 30;
let seed = 7;
const noise = () => (seed = seed * 16807 % 2147483647) / 2147483647 - .5;
const sum = (phase, weights) => weights.reduce((v, w, h) => v + w * Math.sin((h + 1) * phase), 0);
// Voz com vibrato e harmônicos fortes no meio, como uma vogal.
const voice = new Float32Array(rate * seconds), music = new Float32Array(rate * seconds);
let phase = 0;
for (let i = 0; i < voice.length; i++) {
  const t = i / rate, n = guide.find(n => t >= n.start && t < n.end);
  if (!n) continue;
  phase += 2 * Math.PI * MUSIC.frequency(n.m + .25 * Math.sin(35 * t)) / rate;
  voice[i] = Math.min(1, (t - n.start) / .04, (n.end - t) / .06) * sum(phase, [.6, 1, .8, .4, .2, .25, .15, .1]);
}
// Acordes do mesmo tom, batidos a cada meio segundo.
for (let i = 0; i < music.length; i++) {
  const t = i / rate, root = [44, 41, 49, 51][Math.floor(t / 2) % 4];
  for (const m of [0, 12, 16, 19, 24])
    music[i] += Math.exp(-3 * (t % .5)) * sum(2 * Math.PI * MUSIC.frequency(root + m) * t, [.5, .25, .12, .06]);
}
// Uma rodada pelo som, como no jogo. O vídeo abaixa quando o jogo pede.
function play(sing, leak, notes = []) {
  const finder = new VoiceFinder(rate), round = new SongRound(8, notes);
  let volume = 100, asked = 0;
  const ducker = new Ducker(v => { volume = v; asked++; });
  const heard = new Float32Array(rate * seconds);
  for (let end = hop; end <= heard.length; end += hop) {
    for (let i = end - hop; i < end; i++)
      heard[i] = sing * voice[i] + leak * volume / 100 * music[i] + .001 * noise();
    if (end < finder.samples) continue;
    const { midi } = finder.hear(heard.subarray(end - finder.samples, end));
    ducker.check(finder, 1000 * end / rate);
    round.leaks = finder.leaks;
    const time = end / rate - .073;
    round.sample(finder.covered() || round.expects(time) === false ? null : midi, 1000 * end / rate, time);
  }
  round.closeNote();
  return { ...round.result(), volume, asked, voiced: round.voiced };
}
const show = result => JSON.stringify(result);
// Com fone: nota alta e ninguém mexe no volume da música.
const phones = play(.04, 0);
assert.ok(phones.enough && phones.total >= 80 && phones.asked === 0, show(phones));
// Voz baixa com fone continua valendo.
const soft = play(.012, 0);
assert.ok(soft.enough && soft.total >= 75 && soft.asked === 0, show(soft));
// Só a caixa tocando, alta ou baixa: nunca vira nota, com ou sem guia.
for (const leak of [.04, .015]) for (const notes of [[], guide]) {
  const nobody = play(0, leak, notes);
  assert.ok(!nobody.enough, show(nobody));
}
// Voz bem acima da caixa: a nota sai e ninguém mexe no volume.
const near = play(.04, .025);
assert.ok(near.enough && near.total >= 70 && near.asked === 0, show(near));
// Caixa tão alta quanto a voz: o vídeo abaixa e a nota sai.
const mixed = play(.04, .06);
assert.ok(mixed.enough && mixed.total >= 70 && mixed.volume < 100, show(mixed));
const guided = play(.04, .06, guide);
assert.ok(guided.enough && guided.guided && guided.total >= 70, show(guided));
// Quem canta fora do tom não ganha nota pela música certa que sai da caixa.
{
  const wrong = guide.map(n => ({ ...n, m: n.m + 3 }));
  const lost = play(.04, .015, wrong);
  assert.ok(!lost.enough || lost.parts[0][1] < 35, show(lost));
}
// Notas que o jogo ouviu a mais na introdução não tiram ponto de quem canta,
// mas cantar só um pedacinho da música não vale nota cheia.
{
  const line = Array.from({ length: 30 }, (_, i) => ({ start: i, end: i + .8, m: 60 + i % 5 }));
  const part = (from, to) => {
    const round = new SongRound(null, line);
    for (let t = 0; t < 30; t += .016) {
      const n = line[Math.floor(t)];
      round.sample(t >= from && t < to && t < n.end ? n.m : null, t * 1000, t);
    }
    return round.result();
  };
  assert.ok(part(6, 30).total >= 95, JSON.stringify(part(6, 30)));
  assert.ok(part(0, 6).total <= 45, JSON.stringify(part(0, 6)));
}
// Cantar fora da guia, na introdução ou em solos, não soma nem tira.
const extra = new SongRound(8, guide);
for (let t = 0; t < 3; t += .016) assert.equal(extra.sample(61, t * 1000, t), null);
assert.equal(extra.voiced, 0);
""")


def test_microfone_religa_sem_parar_a_musica():
    if not shutil.which("node"):
        pytest.skip("A captura de voz requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-audio.js"))
    subprocess.run(["node"], check=True, text=True, timeout=60, input="var window = globalThis;\n" + code + r"""
const assert = require('node:assert/strict');
const wait = ms => new Promise(r => setTimeout(r, ms));
const until = async test => { for (let i = 0; i < 120 && !test(); i++) await wait(50); assert.ok(test()); };
const opened = [], contexts = [];
let refuse = false;
window.AudioContext = class {
  constructor(options) { this.options = options; this.state = 'running'; this.start = performance.now(); contexts.push(this); }
  get currentTime() { return this.frozen ?? (performance.now() - this.start) / 1000; }
  async resume() {}
  async close() { this.state = 'closed'; }
};
window.Sound = class {
  now() { return this.ctx.currentTime; }
  async mic(note, signal, lost, options) {
    if (refuse) throw Object.assign(Error('ocupado'), { name: 'NotReadableError' });
    this.ctx ??= new AudioContext();
    const track = { readyState: 'live', muted: false, stop() { this.readyState = 'ended'; } };
    this.track = track;
    this.stream = { getAudioTracks: () => [track], getTracks: () => [track] };
    this.timer = setInterval(() => signal({ midi: 60 }, this.now(), .2), 16);
    opened.push({ ...options, sink: this.ctx.options?.sinkId?.type });
  }
  closeMic() { clearInterval(this.timer); this.track?.stop(); }
};
(async () => {
  let lost = null, falls = 0, backs = 0, heard = 0;
  const mic = new Microphone(m => { lost = m; }, { falling: () => falls++, back: () => backs++ });
  await mic.open(() => heard++);
  assert.deepEqual(opened[0], { echoCancellation: true, vocal: true, sink: 'none' });

  // O relógio congela, como no celular quando o vídeo começa.
  const first = mic.sound;
  first.ctx.frozen = first.ctx.currentTime;
  await until(() => backs === 1);
  assert.notEqual(mic.sound, first);
  assert.equal(first.track.readyState, 'ended');
  assert.equal(opened.length, 2);
  // O cancelamento de eco segura a caixa de som: só sai em último caso.
  assert.equal(opened[1].echoCancellation, true);
  assert.equal(opened[1].sink, undefined);

  // Um corte rápido do sistema não derruba nada. Um longo religa.
  mic.sound.track.muted = true;
  await wait(500);
  mic.sound.track.muted = false;
  await wait(1200);
  assert.equal(falls, 1);
  mic.sound.track.muted = true;
  await until(() => backs === 2);
  const before = heard;
  await wait(200);
  assert.ok(heard > before && lost === null);

  // Sem conserto, avisa uma vez só e desliga ao fechar.
  refuse = true;
  mic.sound.ctx.frozen = 1;
  await until(() => lost);
  assert.match(lost, /A música continua/);
  mic.close();
  const calls = opened.length;
  await wait(700);
  assert.equal(opened.length, calls);
  // As tentativas recusadas não deixam áudio aberto no aparelho.
  assert.ok(contexts.length >= 4 && contexts.every(c => c.state === 'closed'));
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
""")


def test_aprende_a_melodia_do_cantor():
    if not shutil.which("node"):
        pytest.skip("O ouvido do jogo requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-ear.js"))
    subprocess.run(["node"], check=True, text=True, input=code + r"""
const assert = require('node:assert/strict');
const rate = 24000, n = MelodyEar.size, beat = .5;
const chords = [[53, 56, 60], [49, 53, 56], [44, 48, 51], [51, 55, 58], [53, 56, 60], [46, 49, 53], [44, 48, 51], [51, 55, 58]];
const tune = [68, 70, 72, 68, 73, 72, 70, 65, 68, 67, 63, 65, 70, 68, 67, 75, 72, 70, 68, 77, 73, 70, 72, 68, 65, 67, 68, 72, 70, 67, 63, 68];
const wave = (m, t, partials, vibrato = 0) => {
  const f = MUSIC.frequency(m), p = 2 * Math.PI * f * t + vibrato * Math.sin(2 * Math.PI * 5.5 * t);
  let v = 0;
  for (let h = 1; h <= partials; h++) v += Math.sin(h * p) / h;
  return v;
};
// Voz no centro com vibrato, acordes nos lados, compasso de introdução.
function perform({ shift = 0, intro = 2, pace = 1, voice = true }) {
  const ear = new MelodyEar(rate), length = (intro + tune.length * beat + 1) * pace;
  const left = new Float32Array(length * rate), right = new Float32Array(length * rate);
  for (let i = 0; i < left.length; i++) {
    const t = i / rate, at = t / pace - intro, k = Math.floor(at / beat), inside = at / beat - k;
    const chord = chords[Math.floor(Math.max(0, at) / (4 * beat)) % 8];
    chord.forEach((m, c) => {
      const v = .05 * wave(m + shift, t, 4);
      left[i] += v * (c === 0 ? 1 : .25);
      right[i] += v * (c === 0 ? .25 : 1);
    });
    if (voice && tune[k] && inside < .85) {
      const v = .16 * wave(tune[k] + shift, t, 8, .25) * Math.min(1, inside * 12, (.85 - inside) * 12);
      left[i] += v;
      right[i] += v;
    }
  }
  for (let s = 0; s + n < left.length; s += 600)
    ear.listen(left.subarray(s, s + n), right.subarray(s, s + n), (s + n / 2) / rate);
  return ear;
}
const singer = perform({});
const { notes, tune: detune } = singer.melody();
assert.ok(Math.abs(detune) < .1);
const found = (list, shift, place, slack = .12) => tune.filter((m, i) => list.some(note =>
  note.m === m + shift && Math.abs(note.start - place(i * beat)) < slack)).length;
assert.ok(found(notes, 0, t => 2 + t) >= 29, JSON.stringify(notes));
assert.ok(notes.length <= 36);

// Karaokê sem voz, em outro tom, outro andamento e com outra introdução.
for (const [shift, intro, pace] of [[-3, 5, 1.06], [2, 1, .95]]) {
  const other = perform({ shift, intro, pace, voice: false });
  const moved = MelodyEar.transfer(notes, singer.frames, other.frames);
  assert.equal(moved.shift, shift);
  assert.ok(moved.confidence >= 1.35, String(moved.confidence));
  // A folga é a mesma que o jogo dá para trocar de nota.
  const right = found(moved.notes, shift, t => (intro + t) * pace, .18);
  assert.ok(right >= 29, right + ' ' + JSON.stringify(moved.notes));
}
""")


def test_afinacao_ritmo_e_forca():
    if not shutil.which("node"):
        pytest.skip("O avaliador de canto requer Node")
    code = "\n".join((ARCADE / name).read_text(encoding="utf-8")
                     for name in ("ritmo-core.js", "karaoke-core.js"))
    subprocess.run(["node"], check=True, text=True, input=code + r"""
const assert = require('node:assert/strict');
const { arrange, songs, Performance: Judge } = KARAOKE;

function sing(score, shift = 0, delay = 0, gain = 1, held = 1) {
  const judge = new Judge(score, .08);
  for (const n of score.notes) {
    judge.attack(n.start + delay);
    const signal = {midi: n.m + shift, rms: .08 * gain * 10 ** (n.db / 20)};
    for (let t = n.start; t < n.start + held * (n.end - n.start); t += .016)
      judge.sample(signal, t);
  }
  return judge.result();
}

for (const song of songs) {
  const score = arrange(song, 0, 1);
  const low = arrange(song, -5, .75);
  assert.ok(Math.abs(low.duration * .75 - score.duration) < 1e-6);
  assert.equal(low.notes[0].m, score.notes[0].m - 5);
  assert.equal(low.backing[0].chord[0], score.backing[0].chord[0] - 5);
  for (const [line, [lyrics]] of song.lines.entries()) {
    const notes = score.notes.filter(n => n.line === line);
    assert.deepEqual(notes.map(n => n.syllable), lyrics.split('|'));
    assert.ok(notes.every(n => Number.isFinite(n.db) && n.end > n.start));
  }
  const last = score.backing.at(-1);
  assert.ok(Math.abs(last.start + 2 * score.beat - score.duration) < 1e-6);
  assert.deepEqual(new Judge(score, .08).result(), {pitch: 0, rhythm: 0, force: 0});
  assert.deepEqual(sing(low, -12), {pitch: 100, rhythm: 100, force: 100});
  assert.deepEqual(sing(score, .6), {pitch: 0, rhythm: 100, force: 100});
  assert.deepEqual(sing(score, 0, 0, .5), {pitch: 100, rhythm: 100, force: 0});
  assert.equal(sing(score, 0, 0, 2).force, 0);
  for (const delay of [-.15, .15]) assert.ok(sing(low, 0, delay).rhythm < 60);
  assert.ok(sing(score, 0, 0, 1, .2).pitch < 30);
}

const score = arrange(songs[0], 0, 1);
const judge = new Judge(score, .08);
judge.attack(-.12);
judge.attack(.04);
assert.equal(judge.stats[0].offset, -.12);
assert.equal(judge.stats[1].offset, null);
assert.equal(judge.sample(null, 0), null);
for (const [midi, cents] of [[47, -100], [48, 0], [49, 100]]) {
  const f = MUSIC.frequency(midi);
  const sample = Float32Array.from({length: 2048}, (_, i) => {
    const t = 2 * Math.PI * f * i / 48000;
    return .1 * Math.sin(t) + .04 * Math.sin(2 * t);
  });
  const voice = MUSIC.detect(sample, 48000);
  assert.ok(Math.abs(judge.sample(voice, .05).cents - cents) < 2);
}
assert.equal(judge.sample({midi: 48, rms: .08}, score.notes[2].start).cents, -700);
""")
