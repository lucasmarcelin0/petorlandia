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
    for name in ("ritmo-core.js", "ritmo-sound.js", "karaoke-core.js", "karaoke-audio.js", "karaoke-pitch.js", "karaoke-hits.js", "karaoke-show.js", "karaoke.js", "karaoke.css"):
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
