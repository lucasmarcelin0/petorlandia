"""Contratos do palco musical, detector e critérios de avaliação."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
ARCADE = ROOT / "static" / "easter_egg"


@pytest.mark.parametrize("page", ["musica", "estudio"])
def test_entradas_musicais(client, page):
    resp = client.get(f"/surpresa/{page}.html")
    assert resp.status_code == 200
    assert "no-store" in resp.headers["Cache-Control"]
    policy = resp.headers["Permissions-Policy"]
    assert "microphone=(self)" in policy and "midi=(self)" in policy
    assert "camera=()" in policy
    for name in ("core", "view", "sound", "songs", "app"):
        path = f"ritmo-{name}.js"
        assert path in resp.get_data(as_text=True)
        asset = client.get("/surpresa/" + path)
        assert asset.status_code == 200
        assert "no-store" in asset.headers["Cache-Control"]


def test_arcade_mantem_microfone_bloqueado(client):
    assert "microphone=()" in client.get("/surpresa").headers["Permissions-Policy"]


def test_notas_e_ritmo():
    if not shutil.which("node"):
        pytest.skip("Testes do motor requerem Node")
    src = "\n".join(
        (ARCADE / f"ritmo-{name}.js").read_text(encoding="utf-8")
        for name in ("core", "songs")
    )
    subprocess.run(["node"], input=src + r"""
const assert = require('node:assert/strict');
for(const rate of [44100,48000]){
  for(const amp of [.1,.5,1])for(const f of [246.94,293.66,329.63,440]){
    const sample = Float32Array.from({length:2048},(_,i)=>amp*Math.sin(2*Math.PI*f*i/rate));
    assert.ok(Math.abs(MUSIC.detect(sample,rate).hz-f)<.7);
  }
}
assert.equal(MUSIC.detect(new Float32Array(2048),44100),null);
let seed=91;
const noise=Float32Array.from({length:2048},()=>((seed=seed*16807%2147483647)/2147483647)-.5);
assert.equal(MUSIC.detect(noise,48000),null);
const listen=new MUSIC.Listener();
const p={midi:71,rms:.08};
assert.equal(listen.sample(p,0),null);
assert.equal(listen.sample(p,.03).m,71);
assert.equal(listen.sample(p,.4),null);
listen.sample(null,.5);listen.sample(null,.6);
listen.sample(p,.8);
assert.equal(listen.sample(p,.84).m,71);
const notes=ODE.notes.slice(0,8);
let round=new MUSIC.Round(notes,60);
assert.equal(round.result().miss,8);
round=new MUSIC.Round(notes,60);
round.attack(71,0);
assert.equal(round.result().hits,1);
assert.equal(round.result().miss,7);
round=new MUSIC.Round(notes,60);
assert.equal(round.attack(83,0).status,'wrong');
assert.equal(round.attack(71,.1),null);
assert.equal(round.attack(71,1.4),null);
assert.equal(round.attack(72,1.88).status,'ok');
assert.equal(round.attack(74,3.12).status,'ok');
const r=round.result();
assert.deepEqual([r.early,r.late,r.extra,r.miss,r.wrong],[1,1,2,5,1]);
assert.equal(MUSIC.select(DUO,'melody').some(n=>n.hand!==0),false);
round=new MUSIC.Round(CHORDS.notes.slice(0,3),60);
for(const m of [67,60,64])round.attack(m,.01);
assert.equal(round.result().passed,true);
round=new MUSIC.Round(CHORDS.notes.slice(0,3),60);
for(const m of [60,64,67])round.release(round.attack(m,0),.5);
assert.equal(round.result().short,3);
assert.equal(round.result().passed,false);
round=new MUSIC.Round(notes,72);
for(const n of notes)round.attack(n.m,n.b*60/72);
assert.equal(round.result().stars,3);
assert.equal(PRACTICE.notes.length,92);
assert.equal(PRACTICE.starts.at(-1),136);
""", cwd=ROOT, text=True, check=True)
