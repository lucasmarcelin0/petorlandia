'use strict';
class Sound {
  voices = new Set();
  active = new Map();
  muted = false;
  instrument = 'Piano';
  listener = new MUSIC.Listener();
  offset = 0;
  pedal = false;
  async ready() {
    if (!this.ctx) {
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      this.gain = this.ctx.createGain();
      const limiter = this.ctx.createDynamicsCompressor();
      this.gain.connect(limiter).connect(this.ctx.destination);
      this.volume();
    }
    await this.ctx.resume();
  }
  volume() {
    if (this.gain) this.gain.gain.value = this.muted ? 0 : 0.62;
  }
  now() {
    return this.ctx.currentTime;
  }
  tone(m, time, length, vol = 0.3, type = this.instrument) {
    const ctx = this.ctx,
      voice = ctx.createGain();
    voice.connect(this.gain);
    const parts =
      type === 'Piano'
        ? [
            [1, 1],
            [2, 0.28],
            [3, 0.1],
            [4, 0.05],
          ]
        : type === 'Sinos'
          ? [
              [1, 1],
              [2.005, 0.45],
              [4.02, 0.14],
            ]
          : type === 'Órgão'
            ? [
                [1, 0.8],
                [2, 0.32],
                [3, 0.2],
              ]
            : [[1, 1]];
    const oscillators = [];
    for (const [ratio, amp] of parts) {
      const o = ctx.createOscillator(),
        g = ctx.createGain();
      o.type = type === 'Baixo' ? 'triangle' : 'sine';
      o.frequency.value = MUSIC.frequency(m) * ratio;
      g.gain.value = amp;
      o.connect(g).connect(voice);
      oscillators.push(o);
    }
    const start = Math.max(this.now(), time),
      end = start + length;
    const env = voice.gain;
    env.setValueAtTime(0.0001, start);
    env.exponentialRampToValueAtTime(vol, start + 0.006);
    env.exponentialRampToValueAtTime(
      type === 'Órgão' ? vol * 0.8 : vol * 0.28,
      start + Math.min(0.35, length * 0.6),
    );
    // Só a reprodução programada tem duração conhecida. No toque ao vivo,
    // a soltura da tecla ou do pedal dispara o final do envelope.
    if (Number.isFinite(end)) env.exponentialRampToValueAtTime(0.0001, end + 0.09);
    const stop = () => {
      const t = this.now();
      env.cancelScheduledValues(t);
      env.setTargetAtTime(0.0001, t, 0.012);
      for (const o of oscillators) o.stop(t + 0.045);
    };
    this.voices.add(stop);
    oscillators[0].onended = () => {
      this.voices.delete(stop);
      voice.disconnect();
    };
    for (const o of oscillators) {
      o.start(start);
      if (Number.isFinite(end)) o.stop(end + 0.12);
    }
    return stop;
  }
  down(m, id) {
    this.active.get(id)?.();
    if (this.ctx) this.active.set(id, this.tone(m, this.now(), Infinity));
  }
  up(id) {
    this.active.get(id)?.();
    this.active.delete(id);
  }
  silence() {
    for (const stop of this.voices) stop();
    this.voices.clear();
    this.active.clear();
    this.pedal = false;
  }
  async mic(onNote, onSignal, onLost, { echoCancellation = false, vocal = false } = {}) {
    await this.ready();
    const ctx = this.ctx;
    if (ctx.state === 'closed') return;
    if (!navigator.mediaDevices?.getUserMedia)
      throw Error('Microfone indisponível. Use HTTPS ou teste com as teclas.');
    this.closeMic();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation,
        noiseSuppression: false,
        autoGainControl: false,
      },
    });
    if (ctx.state === 'closed') {
      for (const t of stream.getTracks()) t.stop();
      return;
    }
    this.stream = stream;
    const anal = ctx.createAnalyser();
    anal.fftSize = vocal && ctx.sampleRate > 52000 ? 4096 : 2048;
    this.source = ctx.createMediaStreamSource(stream);
    if (vocal) {
      // Filtra ruído grave e agudos antes de procurar o período de uma voz baixa.
      const high = ctx.createBiquadFilter(), low = ctx.createBiquadFilter();
      high.type = 'highpass';
      high.frequency.value = 70;
      low.type = 'lowpass';
      low.frequency.value = 1500;
      const gain = ctx.createGain();
      gain.gain.value = 10;
      this.silent = ctx.createGain();
      this.silent.gain.value = 0;
      // Mantém o processamento ativo em navegadores móveis sem retornar a voz.
      this.source.connect(high).connect(low).connect(gain).connect(anal)
        .connect(this.silent).connect(ctx.destination);
    } else this.source.connect(anal);
    const data = new Float32Array(anal.fftSize);
    const track = stream.getAudioTracks()[0];
    track.onended = track.onmute = () => {
      if (this.stream === stream) onLost();
    };
    this.listener.reset();
    this.interval = setInterval(() => {
      anal.getFloatTimeDomainData(data);
      const now = this.now() - data.length / (2 * ctx.sampleRate);
      let p = MUSIC.detect(data, ctx.sampleRate, vocal ? .72 : .82);
      let peak = 0;
      if (vocal) {
        if (p && (p.hz < 65 || p.hz > 1150)) p = null;
        for (const v of data) peak = Math.max(peak, Math.abs(v));
      }
      onSignal(p, now, peak);
      const attack = this.listener.sample(p, now, this.offset);
      if (attack) onNote(attack.m, attack.time);
    }, 16);
  }
  closeMic() {
    clearInterval(this.interval);
    this.source?.disconnect();
    this.silent?.disconnect();
    for (const track of this.stream?.getTracks() || []) track.stop();
    this.stream = null;
  }
}
