'use strict';

// Uma trilha PCM curta, tocada pelo player nativo do celular. Não é preciso
// abrir o microfone nem inicializar o AudioContext para ouvir a guia.
function accompaniment(score, melody) {
  const rate = 22050;
  const { beat, duration, notes, backing } = score;
  const intro = beat * 4;
  const samples = new Float32Array(Math.ceil((intro + duration) * rate));
  const sine = Float32Array.from({ length: 4096 }, (_, i) => Math.sin(2 * Math.PI * i / 4096));
  function tone(at, midi, seconds, volume, sustain = false) {
    const begin = Math.round(at * rate);
    const len = Math.min(samples.length - begin, Math.round(seconds * rate));
    const step = MUSIC.frequency(midi) * sine.length / rate;
    const decay = Math.exp(-(sustain ? .45 : 3.4) / len);
    for (let i = 0, phase = 0; i < len; i++, phase += step) {
      const env = Math.min(1, i / 110, (len - i) / 650);
      samples[begin + i] += volume * env * (sine[phase & 4095] +
        .24 * sine[(2 * phase) & 4095] + .09 * sine[(3 * phase) & 4095]);
      volume *= decay;
    }
  }
  for (let b = 0; b < 4; b++) tone(b * beat, b ? 76 : 81, .095, .23);
  tone(0, notes[0].m, beat * 1.5, .17, true);
  for (const { start, chord } of backing) {
    const at = intro + start;
    tone(at, chord[0] - 12, beat * 1.9, .18);
    tone(at, chord[0], beat * 1.6, .11);
    tone(at + beat * .5, chord[2], beat * 1.4, .10);
    tone(at + beat, chord[1] + 12, beat, .115);
    tone(at + beat * 1.5, chord[2], beat * .5, .09);
  }
  if (melody) for (const n of notes)
    tone(intro + n.start, n.m, (n.end - n.start) * .94, .19 * 10 ** (n.db / 20), true);

  const bytes = new ArrayBuffer(44 + samples.length * 2);
  const wav = new DataView(bytes);
  const tag = (offset, value) => new Uint8Array(bytes, offset, 4).set(new TextEncoder().encode(value));
  tag(0, 'RIFF');
  wav.setUint32(4, bytes.byteLength - 8, true);
  tag(8, 'WAVE');
  tag(12, 'fmt ');
  wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true);
  wav.setUint16(22, 1, true);
  wav.setUint32(24, rate, true);
  wav.setUint32(28, rate * 2, true);
  wav.setUint16(32, 2, true);
  wav.setUint16(34, 16, true);
  tag(36, 'data');
  wav.setUint32(40, bytes.byteLength - 44, true);
  samples.forEach((v, i) => wav.setInt16(44 + i * 2, MUSIC.clamp(v, -1, 1) * 32767, true));
  return new Blob([bytes], { type: 'audio/wav' });
}

// O relógio visual assume se o aparelho negar reprodução ou deixar o player
// em espera. Um novo toque recoloca o áudio na posição atual.
class Guide {
  constructor(score, melody, onBlocked) {
    this.intro = score.beat * 4;
    this.onBlocked = onBlocked;
    this.url = URL.createObjectURL(accompaniment(score, melody));
    this.audio = new Audio(this.url);
    this.audio.onplay = () => {
      if (this.silent || this.closed) this.audio.pause();
    };
    this.play();
  }
  play() {
    this.silent = false;
    this.moved = performance.now();
    this.last = this.audio.currentTime;
    const attempt = this.audio.play();
    this.attempt = attempt;
    attempt.catch(() => {
      if (!this.closed && attempt === this.attempt) this.fallback();
    });
  }
  fallback() {
    if (this.silent) return;
    this.silent = true;
    this.audio.pause();
    this.onBlocked();
  }
  time() {
    const t = this.audio.currentTime;
    const now = performance.now();
    if (!this.silent) {
      if (t !== this.last) {
        this.last = t;
        this.moved = now;
      } else if (now - this.moved > 1500 && !this.audio.ended) this.fallback();
    }
    return this.last + (this.silent ? (now - this.moved) / 1000 : 0) - this.intro;
  }
  retry() {
    this.audio.currentTime = this.time() + this.intro;
    this.play();
  }
  close() {
    this.closed = true;
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
    URL.revokeObjectURL(this.url);
  }
}

function micError(error) {
  return error.name === 'NotAllowedError'
    ? 'Microfone bloqueado. Libere a permissão do site ou abra no Chrome ou Safari.'
    : 'Microfone indisponível. Confira a entrada de áudio e abra a página no Chrome ou Safari.';
}

// Quando o vídeo começa, o celular pode trocar a saída de som e congelar o áudio
// da página. A escuta não toca nada: sem saída, o relógio dela não depende disso.
function silentContext() {
  const Context = window.AudioContext || window.webkitAudioContext;
  try { return new Context({ sinkId: { type: 'none' } }); } catch { return new Context(); }
}

// A captura tem seu próprio relógio. Compense só a idade da amostra,
// sem pressupor que a reprodução e o microfone começaram juntos.
// Se ela cair no meio da música, religa sozinha, mudando o jeito de captar.
class Microphone {
  // Sem o cancelamento de eco, a caixa de som cobre a voz: é o último recurso.
  static plans = [
    { echo: true }, { echo: true, output: true }, { echo: false }, { echo: false, output: true },
  ];
  // O jeito que funcionou neste aparelho vale para as próximas músicas.
  static plan = 0;

  constructor(lost, { falling = () => {}, back = () => {} } = {}) {
    this.lost = lost;
    this.falling = falling;
    this.back = back;
    this.failures = 0;
  }
  async open(sample, attack = () => {}) {
    this.sample = sample;
    this.attack = attack;
    this.first = setTimeout(() => {
      if (this.sound?.ctx?.state !== 'running')
        this.lost('O navegador não iniciou o áudio. Abra no Chrome ou Safari e tente novamente.');
      else this.first = setTimeout(() => {
        this.lost('A permissão do microfone não chegou. Confira as permissões do site e tente novamente.');
      }, 25000);
    }, 4500);
    try {
      await this.start();
    } finally {
      clearTimeout(this.first);
    }
  }
  async start() {
    const { echo, output } = Microphone.plans[Microphone.plan];
    const sound = this.sound = new Sound();
    if (!output) sound.ctx = silentContext();
    const mine = () => this.sound === sound && !this.closed;
    try {
      await sound.mic(
        (_, time) => { if (mine()) this.attack(sound.now() - time); },
        (signal, time, peak) => {
          if (!mine()) return;
          if (peak > 0) this.heard = performance.now();
          this.sample(signal, sound.now() - time, peak);
        },
        () => {},
        { echoCancellation: echo, vocal: true },
      );
    } finally {
      if (!mine()) this.drop(sound);
    }
    if (mine()) this.guard(sound);
  }
  // Um silêncio curto do sistema passa sozinho. Só religa o que parou de fato.
  guard(sound) {
    const track = sound.stream.getAudioTracks()[0];
    track.onended = track.onmute = null;
    const opened = performance.now();
    let clock = -1, healthy = opened, tick = opened;
    this.heard = opened;
    clearInterval(this.watch);
    this.watch = setInterval(() => {
      const now = performance.now();
      // A própria página ficou parada: não é culpa do microfone.
      if (now - tick > 1000) healthy = this.heard = now;
      tick = now;
      const time = sound.now(), live = track.readyState === 'live' && !track.muted;
      if (live && time !== clock) healthy = now;
      clock = time;
      if (healthy - opened > 15000) this.failures = 0;
      if (now - healthy > 500 && sound.ctx.state !== 'running') sound.ctx.resume().catch(() => {});
      if (now - healthy > 1300) this.restart(!live ? 'captura' : 'relógio ' + sound.ctx.state);
      // Zero absoluto não é silêncio, é captura morta. Vale uma tentativa.
      else if (!this.deaf && now - this.heard > 4000) {
        this.deaf = true;
        this.restart('sem sinal');
      }
    }, 200);
  }
  // O som cru mais recente, com todos os harmônicos da voz.
  wave(samples) {
    const { sound } = this;
    if (!sound?.source) return null;
    if (this.tapped !== sound || this.tap.fftSize !== samples) {
      this.tapped = sound;
      this.tap = sound.ctx.createAnalyser();
      this.tap.fftSize = samples;
      sound.source.connect(this.tap);
      this.data = new Float32Array(samples);
    }
    this.tap.getFloatTimeDomainData(this.data);
    return this.data;
  }
  async restart(reason) {
    clearInterval(this.watch);
    if (this.closed) return;
    this.falling();
    this.drop(this.sound);
    if (++this.failures > 5)
      return this.lost('O microfone deste aparelho não ficou ligado. A música continua. Toque em Cantar para tentar de novo. (' + reason + ')');
    Microphone.plan = (Microphone.plan + 1) % Microphone.plans.length;
    let late;
    try {
      await Promise.race([
        this.start(),
        new Promise((_, no) => { late = setTimeout(() => no(Error('demorou')), 5000); }),
      ]);
      if (!this.closed) this.back();
    } catch (error) {
      if (this.closed) return;
      this.drop(this.sound);
      this.sound = null;
      if (error.name === 'NotAllowedError') return this.lost(micError(error));
      this.watch = setTimeout(() => this.restart(error.name + ' ' + error.message), 300);
    } finally {
      clearTimeout(late);
    }
  }
  drop(sound) {
    sound?.closeMic();
    if (sound?.ctx && sound.ctx.state !== 'closed') sound.ctx.close().catch(() => {});
  }
  close() {
    this.closed = true;
    clearTimeout(this.first);
    clearInterval(this.watch);
    this.drop(this.sound);
  }
}
