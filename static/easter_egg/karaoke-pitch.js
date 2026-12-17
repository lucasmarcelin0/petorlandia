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
    if (this.mode === 'free') return this.note;
    return this.root + (this.mode === 'scale' ? PitchGuide.scale[this.step] : 0);
  }

  get reference() {
    if (this.mode !== 'free' || !this.history.length) return this.root;
    return Math.round(this.history.at(-1).pitch);
  }

  clearSignal() {
    this.recent = [];
    this.note = this.pitch = this.hold = null;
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
    const { history, note, target, mode, root, step } = guide;
    const end = history.at(-1)?.time ?? 0;
    let min = mode === 'scale' ? root : target ?? history.at(-1)?.pitch ?? root;
    let max = mode === 'scale' ? root + 7 : min;
    for (const point of history) {
      min = Math.min(min, point.pitch);
      max = Math.max(max, point.pitch);
    }
    // A janela acompanha a região cantada sem saltar a cada vibrato.
    const bottom = Math.round(min), top = Math.round(max);
    const span = Math.max(8, top - bottom + 2);
    this.top = MUSIC.clamp(Math.floor((bottom + top + span) / 2), 36 + span, 86);
    this.row = (h - 28) / span;
    const y = m => 14 + (this.top - m) * this.row;
    const head = Math.round(w * (mode === 'scale' ? .48 : .78));
    const x = t => head - (end - t) / 6000 * (head - 50);
    ctx.clearRect(0, 0, w, h);
    ctx.font = '600 12px system-ui';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (let i = 0; i <= span; i++) {
      const m = this.top - i;
      const active = m === target;
      ctx.fillStyle = active ? '#65f3d12b' : MUSIC.black(m) ? '#100e2470' : '#ffffff04';
      ctx.fillRect(0, y(m) - this.row / 2, w, this.row);
      ctx.fillStyle = active ? '#65f3d1' : '#ffffff18';
      ctx.fillRect(47, y(m), w - 47, 1);
      // Dá prioridade ao nome do alvo se o trecho abrange muitas oitavas.
      if (!active && (i % Math.ceil(15 / this.row) ||
          (target != null && Math.abs(y(m) - y(target)) < 15))) continue;
      ctx.fillStyle = active ? '#65f3d1' : m === note ? '#ffde81' : '#bcb8d9';
      ctx.fillText(MUSIC.name(m), 42, y(m));
    }
    ctx.fillStyle = '#ffffff12';
    for (let i = 1; i <= 6; i++) ctx.fillRect(x(end - i * 1000), 0, 1, h);
    ctx.fillStyle = '#ffde8160';
    ctx.fillRect(head, 0, 1, h);
    if (target != null) {
      ctx.fillStyle = '#65f3d1';
      ctx.fillRect(head, y(target) - 3, mode === 'scale' ? 22 : w - head, 6);
    }
    ctx.font = '600 11px system-ui';
    ctx.fillStyle = '#bcb8d9';
    if (y(max) > 21) ctx.fillText('Agudo ↑', w - 9, 11);
    if (y(min) < h - 21) ctx.fillText('Grave ↓', w - 9, h - 11);
    if (mode === 'scale') {
      if (guide.hold != null) {
        ctx.fillStyle = '#65f3d15c';
        ctx.fillRect(47, y(target) - this.row / 2, (head - 47) * (end - guide.hold) / 500, this.row);
      }
      const next = PitchGuide.scale.slice(step + 1);
      const width = (w - head - 28) / 8;
      ctx.fillStyle = '#bda4fb';
      next.forEach((offset, i) => ctx.fillRect(head + 25 + i * width, y(root + offset) - 3, width - 3, 6));
    }
    ctx.strokeStyle = '#ffde81';
    ctx.lineWidth = 3;
    ctx.lineCap = 'round';
    ctx.beginPath();
    let prev;
    for (const p of history) {
      if (!prev || p.time - prev.time > 120) ctx.moveTo(x(p.time), y(p.pitch));
      else ctx.lineTo(x(p.time), y(p.pitch));
      prev = p;
    }
    ctx.stroke();
    if (note != null) {
      ctx.fillStyle = '#ffde81';
      ctx.beginPath();
      ctx.arc(head, y(guide.pitch), 6, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
}
