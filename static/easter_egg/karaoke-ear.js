'use strict';

// Aprende a melodia do cantor original a partir do som do vídeo, no próprio
// aparelho. Guarda só alturas e tempos. O áudio passa e não é armazenado.
class MelodyEar {
  static size = 4096;
  static low = 45; // Lá2
  static high = 84; // Dó6
  static steps = 5; // por semitom
  static harmonics = 10;

  constructor(rate) {
    const n = MelodyEar.size;
    this.rate = rate;
    this.window = Float32Array.from({ length: n }, (_, i) => .5 - .5 * Math.cos(2 * Math.PI * i / n));
    this.bins = (MelodyEar.high - MelodyEar.low) * MelodyEar.steps + 1;
    this.cos = Float32Array.from({ length: n / 2 }, (_, i) => Math.cos(2 * Math.PI * i / n));
    this.sin = Float32Array.from({ length: n / 2 }, (_, i) => -Math.sin(2 * Math.PI * i / n));
    this.weights = Float32Array.from({ length: MelodyEar.harmonics }, (_, h) => .84 ** h);
    this.frames = [];
    this.tuneX = this.tuneY = 0;
  }

  fft(re, im) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        [re[i], re[j]] = [re[j], re[i]];
        [im[i], im[j]] = [im[j], im[i]];
      }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const half = len >> 1, step = n / len;
      for (let i = 0; i < n; i += len) {
        for (let k = 0; k < half; k++) {
          const c = this.cos[k * step], s = this.sin[k * step], a = i + k, b = a + half;
          const x = re[b] * c - im[b] * s, y = re[b] * s + im[b] * c;
          re[b] = re[a] - x;
          im[b] = im[a] - y;
          re[a] += x;
          im[a] += y;
        }
      }
    }
  }

  // Dois canais numa FFT. A voz costuma estar no centro do estéreo, então o
  // que está mais de um lado que do outro perde peso.
  spectrum(left, right) {
    const n = MelodyEar.size, half = n / 2;
    const re = new Float32Array(n), im = new Float32Array(n), mag = new Float32Array(half);
    const full = new Float32Array(half);
    for (let i = 0; i < n; i++) {
      re[i] = left[i] * this.window[i];
      im[i] = right[i] * this.window[i];
    }
    this.fft(re, im);
    for (let k = 1; k < half; k++) {
      const a = re[k], b = im[k], c = re[n - k], d = im[n - k];
      const lr = (a + c) / 2, li = (b - d) / 2, rr = (b + d) / 2, ri = (c - a) / 2;
      const mid = Math.hypot(lr + rr, li + ri) / 2, side = Math.hypot(lr - rr, li - ri) / 2;
      mag[k] = mid * Math.max(0, 1 - 1.5 * side / (mid + 1e-9));
      full[k] = Math.hypot(mid, side);
    }
    return { mag, full };
  }

  // Acordes do acompanhamento: servem para casar duas versões da música.
  chroma(mag, hz) {
    const chroma = new Float32Array(12);
    for (let k = Math.ceil(110 / hz); k < 2100 / hz; k++) {
      if (mag[k] <= mag[k - 1] || mag[k] < mag[k + 1]) continue;
      const m = Math.round(69 + 12 * Math.log2(k * hz / 440));
      chroma[((m % 12) + 12) % 12] += Math.sqrt(mag[k]);
    }
    return chroma;
  }

  // Um quadro de som no instante `time` do vídeo.
  listen(left, right, time) {
    const { mag, full } = this.spectrum(left, right);
    const hz = this.rate / MelodyEar.size;
    const { low, steps, harmonics } = MelodyEar;
    const salience = new Float32Array(this.bins);
    let loudest = 0;
    const last = Math.min(mag.length - 2, Math.floor(5000 / hz));
    for (let k = Math.ceil(90 / hz); k <= last; k++) loudest = Math.max(loudest, mag[k]);
    for (let k = Math.ceil(90 / hz); k <= last; k++) {
      const b = mag[k];
      if (b <= mag[k - 1] || b < mag[k + 1] || b < loudest * .01) continue;
      // Pico real entre dois pontos da FFT.
      const a = Math.log(mag[k - 1] + 1e-12), p = Math.log(b), c = Math.log(mag[k + 1] + 1e-12);
      const f = (k + .5 * (a - c) / (a - 2 * p + c)) * hz;
      const amount = Math.sqrt(b);
      if (f > 200 && f < 2000) {
        const turn = 2 * Math.PI * 12 * Math.log2(f / 440);
        this.tuneX += b * Math.cos(turn);
        this.tuneY += b * Math.sin(turn);
      }
      for (let h = 1; h <= harmonics; h++) {
        const at = (69 + 12 * Math.log2(f / h / 440) - low) * steps;
        if (at < -2) break;
        if (at > this.bins + 1) continue;
        for (let i = Math.max(0, Math.ceil(at - 2.5)); i <= Math.min(this.bins - 1, at + 2.5); i++) {
          const near = Math.cos((i - at) / 2.5 * Math.PI / 2);
          salience[i] += amount * this.weights[h - 1] * near * near;
        }
      }
    }
    this.frames.push({ time, salience, chroma: this.chroma(full, hz) });
  }

  // Caminho mais provável da voz: forte, contínuo e sem saltos à toa.
  contour() {
    const { frames, bins } = this;
    if (frames.length < 20) return [];
    const { low, steps } = MelodyEar;
    const tops = frames.map(f => f.salience.reduce((a, b) => Math.max(a, b), 0));
    const loud = [...tops].sort((a, b) => a - b)[Math.floor(tops.length * .9)] || 1;
    let score = new Float32Array(bins);
    const from = frames.map(() => new Int16Array(bins));
    const reach = 2 * steps;
    frames.forEach(({ salience }, t) => {
      const next = new Float32Array(bins);
      let best = 0;
      for (let i = 1; i < bins; i++) if (score[i] > score[best]) best = i;
      for (let i = 0; i < bins; i++) {
        let value = score[best] - MelodyEar.jump, source = best;
        for (let j = Math.max(0, i - reach); j <= Math.min(bins - 1, i + reach); j++) {
          const v = score[j] - MelodyEar.slide * Math.abs(i - j);
          if (v > value) [value, source] = [v, j];
        }
        next[i] = value + salience[i] / (.5 * tops[t] + .5 * loud);
        from[t][i] = source;
      }
      const top = next[best];
      for (let i = 0; i < bins; i++) next[i] -= top;
      score = next;
    });
    let i = score.indexOf(Math.max(...score));
    const path = [];
    for (let t = frames.length - 1; t >= 0; t--) {
      path[t] = { time: frames[t].time, m: low + i / steps, strength: frames[t].salience[i] / loud };
      i = from[t][i];
    }
    return path;
  }
  // Afinação dos instrumentos, em semitons.
  tuning() {
    return Math.atan2(this.tuneY, this.tuneX) / (2 * Math.PI);
  }

  // Notas da melodia: { start, end, m } em segundos do vídeo, e a diferença de
  // afinação da gravação (em semitons) para o Lá de 440 Hz.
  melody() {
    const path = this.contour();
    if (!path.length) return { tune: 0, notes: [] };
    const strength = path.map((_, i) => {
      const near = path.slice(Math.max(0, i - 3), i + 4);
      return near.reduce((sum, p) => sum + p.strength, 0) / near.length;
    });
    const gate = MelodyEar.split(strength);
    let x = 0, y = 0, voiced = 0;
    path.forEach((p, i) => {
      if (strength[i] < gate) return;
      x += Math.cos(2 * Math.PI * p.m);
      y += Math.sin(2 * Math.PI * p.m);
      voiced++;
    });
    const tune = Math.hypot(x, y) > .12 * voiced ? Math.atan2(y, x) / (2 * Math.PI) : 0;
    // Vibrato e portamento ficam dentro da nota: trocar de semitom tem custo.
    const { low, high } = MelodyEar, count = high - low + 3;
    let cost = new Float32Array(count);
    const from = [];
    path.forEach((p, i) => {
      let best = 0;
      for (let n = 1; n < count; n++) if (cost[n] < cost[best]) best = n;
      const step = i ? Math.max(0, p.time - path[i - 1].time) : 0;
      const next = new Float32Array(count), source = new Int16Array(count);
      for (let n = 0; n < count; n++) {
        const change = cost[best] + .055;
        source[n] = cost[n] <= change ? n : best;
        next[n] = Math.min(cost[n], change) - cost[best] +
          (strength[i] < gate ? 0 : step * Math.min(2.5, Math.abs(p.m - tune - (low - 1 + n))));
      }
      from.push(source);
      cost = next;
    });
    let n = cost.indexOf(Math.min(...cost));
    const names = [];
    for (let i = path.length - 1; i >= 0; i--) {
      names[i] = low - 1 + n;
      n = from[i][n];
    }
    const notes = [];
    let note = null;
    path.forEach((p, i) => {
      const on = strength[i] >= gate && Math.abs(p.m - tune - names[i]) < .9;
      if (note && (names[i] !== note.m || p.time - note.end > .09 || p.time < note.end)) {
        notes.push(note);
        note = null;
      }
      if (!on) return;
      if (note) note.end = p.time;
      else note = { start: p.time, end: p.time, m: names[i] };
    });
    if (note) notes.push(note);
    const kept = notes.filter(n => n.end - n.start >= .11);
    // Restos do acompanhamento costumam ficar longe da região do cantor.
    const middle = kept.map(n => n.m).sort((a, b) => a - b)[Math.floor(kept.length / 2)];
    return { tune, notes: kept.filter(n => Math.abs(n.m - middle) <= 14) };
  }

  // Corte entre "com voz" e "sem voz": o que melhor separa dois grupos.
  static split(values) {
    const sorted = [...values].sort((a, b) => a - b);
    const total = sorted.reduce((a, b) => a + b, 0);
    let sum = 0, best = -1, cut = .45;
    sorted.forEach((v, i) => {
      sum += v;
      const a = i + 1, b = sorted.length - a;
      if (!b) return;
      const gap = sum / a - (total - sum) / b;
      if (a * b * gap * gap > best) [best, cut] = [a * b * gap * gap, v];
    });
    return MUSIC.clamp(cut, .6, .8);
  }

  // Quadros de acordes regulares, a cada `step` segundos do vídeo.
  static grid(frames, step) {
    const last = frames.reduce((max, f) => Math.max(max, f.time), 0);
    const rows = Array.from({ length: Math.ceil(last / step) + 1 }, () => new Float32Array(12));
    for (const { time, chroma } of frames) {
      const row = rows[Math.round(time / step)];
      if (row) for (let i = 0; i < 12; i++) row[i] += chroma[i];
    }
    for (const row of rows) {
      const mean = row.reduce((a, b) => a + b, 0) / 12;
      for (let i = 0; i < 12; i++) row[i] -= mean;
      const size = Math.hypot(...row) || 1;
      for (let i = 0; i < 12; i++) row[i] /= size;
    }
    // Sem a média da música inteira sobra o que muda: a troca de acordes.
    const usual = Array.from({ length: 12 }, (_, i) => rows.reduce((sum, row) => sum + row[i], 0) / rows.length);
    for (const row of rows) {
      if (!row.some(Boolean)) continue;
      for (let i = 0; i < 12; i++) row[i] -= .7 * usual[i];
      const size = Math.hypot(...row) || 1;
      for (let i = 0; i < 12; i++) row[i] /= size;
    }
    return rows;
  }

  // Alinhamento temporal clássico (DTW) entre as duas versões.
  static path(a, b, shift) {
    const n = a.length, m = b.length;
    const from = new Uint8Array(n * m);
    let before = new Float32Array(m).fill(Infinity);
    for (let i = 0; i < n; i++) {
      const now = new Float32Array(m);
      for (let j = 0; j < m; j++) {
        let same = 0;
        for (let k = 0; k < 12; k++) same += a[i][k] * b[j][(k + shift) % 12];
        const distance = 1 - same;
        // Introdução e final podem ter tamanhos diferentes.
        const edge = i === 0 || i === n - 1 || j === 0 || j === m - 1;
        const skip = edge ? .68 : distance + .25;
        const diagonal = i && j ? before[j - 1] + 1.7 * distance : i + j ? Infinity : distance;
        const up = i ? before[j] + skip : Infinity;
        const left = j ? now[j - 1] + skip : Infinity;
        // Compare antes de gravar: Float32Array arredonda o valor.
        const move = diagonal <= up && diagonal <= left ? 0 : up <= left ? 1 : 2;
        from[i * m + j] = move;
        now[j] = [diagonal, up, left][move];
      }
      before = now;
    }
    const pairs = [];
    let i = n - 1, j = m - 1;
    while (i > 0 || j > 0) {
      const move = from[i * m + j];
      if (move === 0) pairs.push([i, j]);
      if (move !== 2) i--;
      if (move !== 1) j--;
    }
    return { cost: before[m - 1] / (n + m), pairs: pairs.reverse() };
  }

  // Leva a melodia do original para o tempo e o tom do karaokê.
  static transfer(notes, original, karaoke) {
    const coarse = [MelodyEar.grid(original, .5), MelodyEar.grid(karaoke, .5)];
    const tries = Array.from({ length: 12 }, (_, shift) =>
      ({ shift, cost: MelodyEar.path(...coarse, shift).cost })).sort((a, b) => a.cost - b.cost);
    const { shift } = tries[0], step = .125;
    const [rowsA, rowsB] = [MelodyEar.grid(original, step), MelodyEar.grid(karaoke, step)];
    const { pairs } = MelodyEar.path(rowsA, rowsB, shift);
    const confidence = tries[1].cost / (tries[0].cost || 1e-6);
    if (pairs.length < 40) return { notes: [], shift, confidence };
    // Andamento geral: a inclinação mais comum entre pontos distantes 10 s.
    const slopes = pairs.map(([i, j]) => {
      const far = pairs.find(p => p[0] >= i + 80);
      return far ? (far[1] - j) / (far[0] - i) : NaN;
    }).filter(v => v > .7 && v < 1.4).sort((x, y) => x - y);
    const pace = slopes[Math.floor(slopes.length / 2)] ?? 1;
    // O caminho sozinho treme até meio segundo. Em cada ponto, procura perto
    // dele o encaixe que melhor sobrepõe os acordes de um trecho de 20 s.
    const half = 80;
    const fit = center => {
      const near = pairs.filter(([i]) => Math.abs(i - center) <= half);
      if (near.length < 24) return null;
      const guesses = near.map(([i, j]) => j - pace * (i - center)).sort((x, y) => x - y);
      const middle = guesses[Math.floor(guesses.length / 2)];
      let best = { score: -1 };
      for (let bend = -4; bend <= 4; bend++) {
        const slope = pace * (1 + bend * .01);
        for (let move = -8; move <= 8; move += .25) {
          let score = 0, count = 0;
          for (let i = Math.max(0, center - half); i <= Math.min(rowsA.length - 1, center + half); i++) {
            const at = middle + move + slope * (i - center), j = Math.floor(at), part = at - j;
            const a = rowsA[i], b = rowsB[j], c = rowsB[j + 1];
            if (!b || !c) continue;
            for (let k = 0; k < 12; k++) {
              const to = (k + shift) % 12;
              score += a[k] * ((1 - part) * b[to] + part * c[to]);
            }
            count++;
          }
          score = count > half / 2 ? score / count - .002 * Math.abs(bend) : -1;
          if (score > best.score) best = { score, slope, center, at: middle + move };
        }
      }
      return best.score > .35 ? best : null;
    };
    const every = 24, spots = [];
    for (let center = 0; center < rowsA.length + every; center += every) spots.push(fit(center));
    // Entre dois pontos, passa de um encaixe ao outro aos poucos.
    const place = time => {
      const at = time / step, i = Math.floor(at / every), part = at / every - i;
      const [a, b] = [spots[i], spots[i + 1]].map(s => s && { slope: s.slope, at: s.at + s.slope * (at - s.center) });
      if (!a || !b || Math.abs(a.at - b.at) > 4) return null;
      return { time: ((1 - part) * a.at + part * b.at) * step, slope: (1 - part) * a.slope + part * b.slope };
    };
    const move = shift > 6 ? shift - 12 : shift;
    const moved = [];
    for (const n of notes) {
      const spot = place((n.start + n.end) / 2);
      // Trecho que só existe numa das versões fica sem melodia.
      if (!spot) continue;
      const half = (n.end - n.start) / 2 * spot.slope;
      const start = Math.max(moved.at(-1)?.end ?? 0, spot.time - half);
      if (spot.time + half - start > .08) moved.push({ start, end: spot.time + half, m: n.m + move });
    }
    return { notes: moved, shift: move, confidence };
  }

  static enough = 40;
  static jump = 1.2;
  static slide = .05;
}

// Som do vídeo para aprender: a própria guia do navegador, em cópia direta, ou,
// onde isso não existe (celular), o microfone ouvindo a caixa de som.
class Listening {
  static async open() {
    let stream = null;
    // Só o Chrome e parentes, no computador, entregam o som da guia.
    if (navigator.mediaDevices?.getDisplayMedia && /Chrome\//.test(navigator.userAgent) && !/Android/.test(navigator.userAgent)) {
      const audio = { echoCancellation: false, noiseSuppression: false, autoGainControl: false };
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: true, audio, preferCurrentTab: true, selfBrowserSurface: 'include', surfaceSwitching: 'exclude',
      });
      if (!stream.getAudioTracks().length) {
        for (const track of stream.getTracks()) track.stop();
        stream = null;
      }
    }
    const direct = !!stream;
    return new Listening(stream ?? await Listening.air(), direct);
  }
  // Sem cancelar eco: aqui o som da caixa é justamente o que interessa.
  static air() {
    return navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
  }
  constructor(stream, direct) {
    this.direct = direct;
    this.wire(stream);
  }
  wire(stream) {
    this.stream = stream;
    this.ctx = silentContext();
    this.ctx.resume().catch(() => {});
    const source = this.ctx.createMediaStreamSource(stream);
    const split = this.ctx.createChannelSplitter(2);
    // Um microfone mono vira dois canais iguais, em vez de um lado mudo.
    const both = this.ctx.createGain();
    both.channelCount = 2;
    both.channelCountMode = 'explicit';
    source.connect(both).connect(split);
    this.sides = [0, 1].map(i => {
      const analyser = this.ctx.createAnalyser();
      analyser.fftSize = MelodyEar.size;
      split.connect(analyser, i);
      return analyser;
    });
    this.data = this.sides.map(() => new Float32Array(MelodyEar.size));
    this.clock = -1;
    this.alive = performance.now();
    // O som da guia só para se a pessoa mandar. O microfone pode cair sozinho.
    stream.getAudioTracks()[0].onended = () => { if (this.direct) this.lost?.(); };
  }
  // O celular pode congelar a captura quando o vídeo começa: religa sozinha.
  async rewire() {
    if (this.wiring) return;
    this.wiring = true;
    const { ctx, stream } = this;
    try {
      ctx.close().catch(() => {});
      if (!this.direct) for (const track of stream.getTracks()) track.stop();
      if (++this.falls > 5) throw Error('sem captura');
      const next = this.direct ? stream : await Listening.air();
      if (this.closed) for (const track of next.getTracks()) track.stop();
      else this.wire(next);
    } catch {
      if (!this.closed) this.lost?.();
    }
    this.wiring = false;
  }
  falls = 0;
  // Demora típica entre o vídeo tocar e o som chegar aqui, em segundos.
  static delay = .07;
  // Ouve enquanto o vídeo toca. O quadro vale para o meio da janela de som.
  hear(clip) {
    this.ear = new MelodyEar(this.ctx.sampleRate);
    let last = -1;
    clearInterval(this.timer);
    this.timer = setInterval(() => {
      if (this.wiring) return;
      const now = performance.now();
      const { currentTime } = this.ctx, moved = currentTime !== this.clock;
      this.clock = currentTime;
      if (moved && this.stream.getAudioTracks()[0].readyState === 'live') this.alive = now;
      else if (now - this.alive > 1300) return void this.rewire();
      if (clip.state !== 1 || !moved) return;
      const time = clip.time() - (Listening.delay + MelodyEar.size / 2 / this.ctx.sampleRate) * clip.rate;
      if (time <= last) return;
      last = time;
      this.sides.forEach((side, i) => side.getFloatTimeDomainData(this.data[i]));
      this.ear.listen(...this.data, time);
    }, 18);
  }
  rest() {
    clearInterval(this.timer);
    return this.ear;
  }
  close() {
    this.closed = true;
    clearInterval(this.timer);
    for (const track of this.stream.getTracks()) track.stop();
    if (this.ctx.state !== 'closed') this.ctx.close();
  }
}

// Acompanha quem canta mesmo com a música vazando da caixa para o microfone.
// Procura a altura com mais harmônicos na mistura, segue o caminho contínuo e
// decide, quadro a quadro, se aquilo é a voz ou o acompanhamento.
class VoiceFinder {
  static low = 40; // Mi2
  static high = 84; // Dó6
  static steps = 5;
  // Pesos de uma regressão treinada com vozes e acompanhamentos separados,
  // misturados em vários volumes, e com a música sem ninguém cantando.
  // A ordem é a de `measure`.
  static weights = [7.82, -0.888, -3.12, 0.293, 0.185, -0.995, 4.26, 0.519, 1.59, -0.643, -0.671, -0.37, -0.57, 1.33, -2.62, 4.15];
  static bias = -4.42;

  constructor(rate) {
    // Aparelhos a 96 kHz ou mais: junta amostras para manter a mesma janela.
    this.skip = Math.max(1, Math.round(rate / 48000));
    this.rate = rate / this.skip;
    this.ear = new MelodyEar(this.rate);
    this.bins = (VoiceFinder.high - VoiceFinder.low) * VoiceFinder.steps + 1;
    this.path = new Float32Array(this.bins);
    this.recent = [];
    this.levels = [];
    this.odds = [];
    this.count = 0;
    // Volume de quem canta e do que sobra nas pausas: a música que vaza.
    this.voices = [];
    this.gaps = [];
    this.voice = this.music = null;
    this.leaks = this.speaker = false;
  }
  static middle(values) {
    return values.length < 15 ? null : [...values].sort((a, b) => a - b)[values.length >> 1];
  }
  // Quem canta precisa soar mais alto que a caixa. Se não der, não há nota justa.
  covered(times = 1.6) {
    return this.leaks && this.voice != null && this.voice < times * this.music;
  }
  // O vídeo foi abaixado: o vazamento diminui, mas a caixa continua lá.
  // As medidas anteriores não valem mais.
  forget() {
    this.speaker = true;
    this.voices = [];
    this.gaps = [];
    this.voice = this.music = null;
  }
  get samples() { return MelodyEar.size * this.skip; }

  // Altura mais provável neste quadro e o quanto ela se destaca do resto.
  track(wave) {
    const n = MelodyEar.size, half = n / 2, { low, steps } = VoiceFinder, { bins, ear, skip } = this;
    const re = new Float32Array(n), im = new Float32Array(n), mag = new Float32Array(half);
    let energy = 0;
    for (let i = 0; i < n; i++) {
      let v = 0;
      for (let j = 0; j < skip; j++) v += wave[i * skip + j];
      v /= skip;
      energy += v * v;
      re[i] = v * ear.window[i];
    }
    ear.fft(re, im);
    const hz = this.rate / n, first = Math.ceil(75 / hz), last = Math.floor(5000 / hz);
    let loudest = 0, total = 1e-9, middle = 1e-9, bright = 1e-9;
    for (let k = first - 1; k <= last + 1; k++) mag[k] = Math.hypot(re[k], im[k]);
    for (let k = first; k <= last; k++) {
      loudest = Math.max(loudest, mag[k]);
      const power = mag[k] * mag[k];
      total += power;
      if (k * hz > 2000) bright += power;
      else if (k * hz > 500) middle += power;
    }
    const salience = new Float32Array(bins), peaks = [];
    for (let k = first; k <= last; k++) {
      const b = mag[k];
      if (b <= mag[k - 1] || b < mag[k + 1] || b < loudest * .01) continue;
      const a = Math.log(mag[k - 1] + 1e-12), p = Math.log(b), c = Math.log(mag[k + 1] + 1e-12);
      const f = (k + .5 * (a - c) / (a - 2 * p + c)) * hz;
      peaks.push([f, b]);
      // Os graves são quase sempre do acompanhamento.
      const amount = b ** .65 * Math.min(1, Math.sqrt(f / 500));
      for (let h = 1; h <= MelodyEar.harmonics; h++) {
        const at = (69 + 12 * Math.log2(f / h / 440) - low) * steps;
        if (at < -2) break;
        if (at > bins + 1) continue;
        for (let i = Math.max(0, Math.ceil(at - 2.5)); i <= Math.min(bins - 1, at + 2.5); i++) {
          const near = Math.cos((i - at) / 2.5 * Math.PI / 2);
          salience[i] += amount * ear.weights[h - 1] * near * near;
        }
      }
    }
    let top = 1e-9;
    for (const v of salience) top = Math.max(top, v);
    const { path } = this, next = new Float32Array(bins);
    let best = 0;
    for (let i = 1; i < bins; i++) if (path[i] > path[best]) best = i;
    for (let i = 0; i < bins; i++) {
      let value = path[best] - 1.2;
      for (let j = Math.max(0, i - 2 * steps); j <= Math.min(bins - 1, i + 2 * steps); j++)
        value = Math.max(value, path[j] - .06 * Math.abs(i - j));
      next[i] = .7 * value + salience[i] / top;
    }
    let at = 0;
    for (let i = 1; i < bins; i++) if (next[i] > next[at]) at = i;
    const peak = next[at];
    for (let i = 0; i < bins; i++) next[i] -= peak;
    this.path = next;

    const rough = low + at / steps, base = MUSIC.frequency(rough);
    let comb = 1e-9, brightComb = 0, all = 1e-9, bend = 0, weight = 0;
    for (const [f, a] of peaks) {
      all += a * a;
      const h = Math.round(f / base);
      if (h < 1 || h > 16) continue;
      const away = 12 * Math.log2(f / h / base);
      if (Math.abs(away) >= .45) continue;
      comb += a * a;
      if (f > 2000) brightComb += a * a;
      if (h <= 8) {
        bend += a * away;
        weight += a;
      }
    }
    let rival = 0;
    for (let i = 0; i < bins; i++) {
      const d = Math.abs(i - at) / steps;
      if (d > 1.2 && [5, 7, 12, 19, 24].every(octave => Math.abs(d - octave) > .7)) rival = Math.max(rival, salience[i]);
    }
    const midi = rough + (weight ? bend / weight : 0);
    const { recent } = this;
    recent.push(midi);
    if (recent.length > 6) recent.shift();
    let motion = 0;
    for (let i = 1; i < recent.length; i++) motion += Math.min(1, Math.abs(recent[i] - recent[i - 1]));
    return {
      midi, rms: Math.sqrt(energy / n),
      loud: [Math.log(energy / n + 1e-9), Math.log(comb), Math.log(salience[at] + 1e-6)],
      shape: [comb / all, salience[at] / top, rival / (salience[at] + 1e-9), Math.max(-6, Math.log(middle / total)),
        Math.max(-8, Math.log(bright / total)), brightComb / bright, motion / Math.max(1, recent.length - 1)],
    };
  }

  // Compara com os trechos mais baixos e mais altos dos últimos 15 segundos.
  measure({ loud, shape }) {
    const { levels } = this;
    levels.push(loud);
    if (levels.length > 470) levels.shift();
    if (this.count++ % 8 === 0) this.range = loud.map((_, i) => {
      const sorted = levels.map(l => l[i]).sort((a, b) => a - b);
      if (!i) this.floor = Math.exp(sorted[Math.floor(.1 * (sorted.length - 1))] / 2);
      return [.25, .85].map(p => sorted[Math.floor(p * (sorted.length - 1))]);
    });
    return [...shape, ...loud.flatMap((v, i) => {
      const [low, high] = this.range[i];
      return [v - low, v - high, high - low];
    })];
  }

  // Chame a cada 32 ms. Devolve a altura da voz, ou null quando é só música.
  // plain: a altura achada no som puro, que basta quando não há vazamento.
  hear(wave, plain = null) {
    const frame = this.track(wave), measures = this.measure(frame);
    const odds = measures.reduce((sum, v, i) => sum + v * VoiceFinder.weights[i], VoiceFinder.bias);
    this.odds.push(odds);
    if (this.odds.length > 3) this.odds.shift();
    const sung = this.odds.reduce((a, b) => a + b, 0) / this.odds.length > 0;
    const side = odds > 0 ? this.voices : this.gaps;
    side.push(frame.rms);
    if (side.length > 300) side.shift();
    if (this.count % 8 === 1) {
      this.voice = VoiceFinder.middle(this.voices);
      this.music = VoiceFinder.middle(this.gaps);
    }
    // Com fone, as pausas são silêncio e a detecção direta é a mais fina.
    const clean = this.music != null && this.music < Math.max(.0015, (this.voice ?? 0) / 25);
    // Com caixa, nem nos respiros há silêncio. Quem canta de fone respira.
    this.leaks = this.speaker || (!clean && Math.min(this.music, 2 * this.floor) > .006);
    const midi = clean && plain != null ? plain : sung ? frame.midi : null;
    return { midi, sung: midi != null, rms: frame.rms };
  }
}

// Sem fone, abaixa o vídeo aos poucos até a voz se destacar da caixa.
class Ducker {
  static steps = [100, 65, 45, 30];
  // known: a rodada anterior já mostrou que há caixa de som.
  // enough: quantas vezes mais alta que a caixa a voz precisa ficar.
  constructor(apply, known = false, enough = 2.5) {
    this.apply = apply;
    this.enough = enough;
    // Quem canta de fone sem pausa também não deixa silêncio: espere um respiro.
    this.wait = known ? 2500 : 6000;
    this.level = 0;
    this.at = null;
  }
  // Devolve true quando abaixou agora.
  check(finder, now) {
    this.at ??= now;
    if (now - this.at < (this.level ? 2500 : this.wait) || !finder.leaks) return false;
    const { voice, music } = finder;
    // Ainda na introdução, um passo só. Depois, quem manda é a comparação.
    if (voice == null ? this.level > 0 : voice > this.enough * music) return false;
    if (this.level === Ducker.steps.length - 1) return false;
    this.apply(Ducker.steps[++this.level]);
    this.at = now;
    finder.forget();
    return true;
  }
  get lowest() { return this.level === Ducker.steps.length - 1; }
}
