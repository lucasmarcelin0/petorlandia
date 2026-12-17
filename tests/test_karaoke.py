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
    for name in ("ritmo-core.js", "ritmo-sound.js", "karaoke-core.js", "karaoke-audio.js", "karaoke-pitch.js", "karaoke-hits.js", "karaoke.js", "karaoke.css"):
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
