'use strict';

// As alturas são absolutas. Não dobrar oitavas aqui: o cantor quer ver
// a diferença, por exemplo, entre um Dó3 e um Dó4.
class PitchGuide {
  static scale = [0, 2, 4, 5, 7, 5, 4, 2, 0];

  constructor() {
    this.history = [];
    this.low = this.high = null;
    this.clearSignal();
    this.select('free', 60);
  }

  select(mode, root) {
    this.mode = mode;
    this.root = MUSIC.clamp(root, 36, mode === 'scale' ? 77 : 84);
    this.step = 0;
    this.hold = null;
    this.complete = false;
  }

  get target() {
    if (this.mode === 'free') return this.aim ?? this.note;
    return this.root + (this.mode === 'scale' ? PitchGuide.scale[this.step] : 0);
  }

  get reference() {
    if (this.mode !== 'free' || !this.history.length) return this.root;
    return Math.round(this.history.at(-1).pitch);
  }

  clearSignal() {
    this.recent = [];
    this.note = this.pitch = this.hold = this.aim = this.hit = null;
    this.candidate = null;
  }

  sample(midi, now) {
    const last = this.history.at(-1);
    // Breves consoantes não apagam a nota; pausas quebram o traço.
    if (this.pitch != null && now - last.time > 120) this.clearSignal();
    if (midi == null) return;
    this.recent.push(midi);
    if (this.recent.length > 3) this.recent.shift();
    this.pitch = this.recent.length === 3 ? [...this.recent].sort((a, b) => a - b)[1] : midi;
    this.note = Math.round(this.pitch);
    if (this.note !== this.candidate) {
      this.candidate = this.note;
      this.since = now;
    }
    if (now - this.since >= 150) {
      this.low = Math.min(this.low ?? this.note, this.note);
      this.high = Math.max(this.high ?? this.note, this.note);
    }
    this.history.push({ time: now, pitch: this.pitch });
    while (now - this.history[0].time > 6000) this.history.shift();

    if (this.mode !== 'scale' || this.complete) return;
    if (Math.abs(this.pitch - this.target) > .25) {
      this.hold = null;
      return;
    }
    this.hold ??= now;
    if (now - this.hold >= 500) {
      if (this.step === PitchGuide.scale.length - 1) this.complete = true;
      else this.step++;
      this.hold = null;
    }
  }
}

class PitchChart {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.guide = new PitchGuide();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  noteAt(clientY) {
    const y = clientY - this.canvas.getBoundingClientRect().top;
    return MUSIC.clamp(Math.round(this.top - (y - 14) / this.row), 36, 84);
  }

  draw() {
    const { canvas, ctx, guide } = this;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const ratio = Math.min(devicePixelRatio, 2);
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    }
    const { note, target, mode, root, step } = guide;
    // No canto com vídeo, o tempo corre também nas pausas da voz.
    const song = mode === 'free' ? this.song : null;
    const end = song ? performance.now() : guide.history.at(-1)?.time ?? 0;
    const history = song ? guide.history.filter(p => end - p.time < 6000) : guide.history;
    const unit = MUSIC.clamp(h / 230, 1, 2.4), gutter = 47 * unit;
    const bars = [];
    const clipTime = song?.clip.time();
    if (clipTime != null) for (const n of song.notes) {
      const from = (n.start - clipTime) / song.clip.rate, to = (n.end - clipTime) / song.clip.rate;
      if (to > -3 && from < 6) bars.push({ from, to, m: n.m + (song.round?.octave ?? 0) });
    }
    let min = mode === 'scale' ? root : target ?? history.at(-1)?.pitch ?? root;
    let max = mode === 'scale' ? root + 7 : min;
    for (const point of history) {
      min = Math.min(min, point.pitch);
      max = Math.max(max, point.pitch);
    }
    for (const bar of bars) {
      min = Math.min(min, bar.m);
      max = Math.max(max, bar.m);
    }
    // A janela acompanha a região cantada sem saltar a cada vibrato.
    const bottom = Math.round(min), top = Math.round(max);
    const span = Math.max(8, top - bottom + 2);
    this.top = MUSIC.clamp(Math.floor((bottom + top + span) / 2), 36 + span, 86);
    this.row = (h - 28) / span;
    const y = m => 14 + (this.top - m) * this.row;
    const head = Math.round(w * (mode === 'scale' ? .48 : song?.notes.length ? .33 : .78));
    const pace = song?.notes.length ? (w - gutter) / 7000 : (head - gutter - 3) / 6000;
    const x = t => head - (end - t) * pace;
    ctx.clearRect(0, 0, w, h);
    ctx.font = '600 ' + 12 * unit + 'px system-ui';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (let i = 0; i <= span; i++) {
      const m = this.top - i;
      const active = m === target;
      const key = song?.round?.key;
      ctx.fillStyle = active ? '#65f3d12b' : key != null && SongRound.inKey(key, m) ? '#65f3d10f' : MUSIC.black(m) ? '#100e2470' : '#ffffff04';
      ctx.fillRect(0, y(m) - this.row / 2, w, this.row);
      ctx.fillStyle = active ? '#65f3d1' : '#ffffff18';
      ctx.fillRect(gutter, y(m), w - gutter, 1);
      // Dá prioridade ao nome do alvo se o trecho abrange muitas oitavas.
      if (!active && (i % Math.ceil(15 * unit / this.row) ||
          (target != null && Math.abs(y(m) - y(target)) < 15 * unit))) continue;
      ctx.fillStyle = active ? '#65f3d1' : m === note ? '#ffde81' : '#bcb8d9';
      ctx.fillText(MUSIC.name(m), gutter - 5, y(m));
    }
    for (const bar of bars) {
      const left = Math.max(gutter, head + bar.from * 1000 * pace + 1);
      const right = Math.min(w, head + bar.to * 1000 * pace - 1);
      if (right <= left) continue;
      const tall = MUSIC.clamp(this.row * .8, 8, 34);
      const active = bar.from <= 0 && bar.to > 0;
      ctx.fillStyle = active ? (guide.hit ? '#65f3d1' : '#e3d5ff') : bar.to <= 0 ? '#6d6296' : '#a78bf5';
      ctx.beginPath();
      ctx.roundRect(left, y(bar.m) - tall / 2, right - left, tall, Math.min(tall, right - left) / 2);
      ctx.fill();
    }
    ctx.fillStyle = '#ffffff12';
    for (let i = 1; i <= 6; i++) ctx.fillRect(x(end - i * 1000), 0, 1, h);
    ctx.fillStyle = '#ffde8160';
    ctx.fillRect(head, 0, 1, h);
    // Com barras de melodia, a linha do alvo esconderia as próximas notas.
    if (target != null && !song?.notes.length) {
      ctx.fillStyle = '#65f3d1';
      ctx.fillRect(head, y(target) - 3, mode === 'scale' ? 22 : w - head, 6);
    }
    ctx.font = '600 ' + 11 * unit + 'px system-ui';
    ctx.fillStyle = '#bcb8d9';
    if (y(max) > 21) ctx.fillText('Agudo ↑', w - 9, 11);
    if (y(min) < h - 21) ctx.fillText('Grave ↓', w - 9, h - 11);
    if (mode === 'scale') {
      if (guide.hold != null) {
        ctx.fillStyle = '#65f3d15c';
        ctx.fillRect(gutter, y(target) - this.row / 2, (head - gutter) * (end - guide.hold) / 500, this.row);
      }
      const next = PitchGuide.scale.slice(step + 1);
      const width = (w - head - 28) / 8;
      ctx.fillStyle = '#bda4fb';
      next.forEach((offset, i) => ctx.fillRect(head + 25 + i * width, y(root + offset) - 3, width - 3, 6));
    }
    ctx.lineWidth = 3 * unit;
    ctx.lineCap = 'round';
    let prev, color;
    ctx.beginPath();
    for (const p of history) {
      if (x(p.time) < gutter) continue;
      // Verde: na nota. Rosa: fora. Amarelo: sem avaliação.
      const next = p.hit == null ? '#ffde81' : p.hit ? '#65f3d1' : '#ff8fae';
      const joined = prev && p.time - prev.time <= 120;
      if (next !== color) {
        ctx.stroke();
        ctx.beginPath();
        ctx.strokeStyle = color = next;
        if (joined) ctx.moveTo(x(prev.time), y(prev.pitch));
      }
      if (joined) ctx.lineTo(x(p.time), y(p.pitch));
      else ctx.moveTo(x(p.time), y(p.pitch));
      prev = p;
    }
    ctx.stroke();
    if (note != null) {
      ctx.fillStyle = '#ffde81';
      ctx.beginPath();
      ctx.arc(head, y(guide.pitch), 6 * unit, 0, 2 * Math.PI);
      ctx.fill();
    }
    if (song?.round) this.party(w, h, unit, head, note == null ? null : y(guide.pitch));
  }

  // Faíscas enquanto a voz está na nota e o grito da torcida a cada sequência.
  // É só enfeite: não entra na pontuação.
  sparks = [];
  still = matchMedia('(prefers-reduced-motion: reduce)');
  shout(text) { this.cheer = { text, at: performance.now() }; }
  party(w, h, unit, head, voice) {
    const { ctx } = this, now = performance.now();
    if (voice != null && this.guide.hit && !this.still.matches && this.sparks.length < 70)
      this.sparks.push({ x: head, y: voice, at: now, vx: 30 + 120 * Math.random(), vy: 130 * (Math.random() - .6), hue: 40 + 130 * Math.random() });
    this.sparks = this.sparks.filter(s => now - s.at < 650);
    for (const s of this.sparks) {
      const t = (now - s.at) / 1000;
      ctx.fillStyle = `hsla(${s.hue}, 95%, 72%, ${1 - t / .65})`;
      ctx.beginPath();
      ctx.arc(s.x + s.vx * t * unit, s.y + (s.vy * t + 190 * t * t) * unit, 2.4 * unit, 0, 2 * Math.PI);
      ctx.fill();
    }
    const age = this.cheer ? (now - this.cheer.at) / 1000 : 2;
    if (age >= 1.6) return;
    const size = Math.min(34 * unit, w / 9) * (this.still.matches ? 1 : 1 + .35 * Math.max(0, 1 - age / .18));
    ctx.save();
    ctx.globalAlpha = Math.min(1, (1.6 - age) / .4);
    ctx.font = '800 ' + size + 'px system-ui';
    ctx.textAlign = 'center';
    ctx.lineJoin = 'round';
    ctx.lineWidth = size / 5;
    ctx.strokeStyle = '#100e24';
    ctx.strokeText(this.cheer.text, w / 2, h * .24);
    ctx.fillStyle = '#ffde81';
    ctx.fillText(this.cheer.text, w / 2, h * .24);
    ctx.restore();
  }
}
