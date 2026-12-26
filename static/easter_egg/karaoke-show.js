'use strict';

// Relógio e controles do vídeo incorporado, pelo protocolo de mensagens do
// player. Não carrega script externo nem lê o áudio do vídeo.
class Clip {
  static origin = 'https://www.youtube-nocookie.com';

  constructor(frame, onEnd) {
    this.frame = frame;
    this.known = false;
    this.state = -1;
    this.rate = this.wanted = 1;
    this.base = 0;
    this.at = 0;
    this.receive = event => {
      if (event.source !== frame.contentWindow || event.origin !== Clip.origin) return;
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      const info = data?.info;
      if (!info || typeof info !== 'object') return;
      if (!this.known) {
        this.known = true;
        clearInterval(this.hello);
        if (this.wanted !== 1) this.speed(this.wanted);
        if (this.starting) this.play();
      }
      // Congela a posição estimada antes de mudar estado ou velocidade.
      this.base = this.time() ?? 0;
      this.at = performance.now();
      if (Number.isFinite(info.currentTime)) this.base = info.currentTime;
      if (Number.isFinite(info.playbackRate)) this.rate = info.playbackRate;
      if (Number.isFinite(info.playerState) && info.playerState !== this.state) {
        this.state = info.playerState;
        if (this.state === 0) onEnd();
      }
    };
    window.addEventListener('message', this.receive);
    this.hello = setInterval(() => this.post({ event: 'listening', id: 1, channel: 'widget' }), 400);
  }
  post(message) {
    // Antes de carregar, o quadro ainda tem outra origem e recusa a mensagem.
    this.frame.contentWindow?.postMessage(JSON.stringify(message), Clip.origin);
  }
  command(func, ...args) { this.post({ event: 'command', func, args }); }
  // Sem resposta do player, a rodada segue pelo relógio do microfone.
  get playing() { return !this.known || this.state === 1; }
  time() {
    if (!this.known) return null;
    const elapsed = this.state === 1 ? Math.min(2, (performance.now() - this.at) / 1000) : 0;
    return this.base + elapsed * this.rate;
  }
  play() {
    this.starting = !this.known;
    if (this.state === 0) this.seek(0);
    this.command('playVideo');
  }
  pause() {
    this.starting = false;
    // Encerrado, o vídeo precisa voltar ao início na próxima vez.
    if (this.state !== 0) this.command('pauseVideo');
  }
  seek(time) {
    this.command('seekTo', Math.max(0, time), true);
    this.base = Math.max(0, time);
    this.at = performance.now();
  }
  speed(rate) {
    this.wanted = rate;
    this.command('setPlaybackRate', rate);
  }
  close() {
    clearInterval(this.hello);
    window.removeEventListener('message', this.receive);
  }
}

// Avalia uma apresentação livre. Com uma guia salva, compara nota por nota.
// Sem ela, confere se a voz cai nas notas do tom da música.
class SongRound {
  static scale = [0, 2, 4, 5, 7, 9, 11];
  static majors = ['Dó', 'Ré♭', 'Ré', 'Mi♭', 'Mi', 'Fá', 'Sol♭', 'Sol', 'Lá♭', 'Lá', 'Si♭', 'Si'];
  static minors = ['Lá', 'Si♭', 'Si', 'Dó', 'Dó♯', 'Ré', 'Mi♭', 'Mi', 'Fá', 'Fá♯', 'Sol', 'Sol♯'];
  static keyName(key) {
    return SongRound.majors[key] + ' maior / ' + SongRound.minors[key] + ' menor';
  }
  static inKey(key, m) {
    return SongRound.scale.includes((((m - key) % 12) + 12) % 12);
  }

  constructor(key = null, guide = []) {
    this.prior = this.key = key;
    this.guide = guide;
    this.checks = guide.map(() => ({ seen: 0, hit: 0, onTime: false }));
    this.bins = Array(12).fill(0);
    this.played = this.voiced = this.held = this.streak = 0;
    this.octave = 0;
    this.notes = [];
    this.classes = new Set();
    this.last = this.current = null;
  }

  // midi: altura já suavizada ou null. now: ms. time: segundos do vídeo.
  sample(midi, now, time = null) {
    const dt = this.last == null ? 0 : Math.min(.05, (now - this.last) / 1000);
    this.last = now;
    this.played += dt;
    const index = time == null ? -1 : this.guide.findIndex(n => time >= n.start && time < n.end);
    const goal = this.guide[index], check = this.checks[index];
    if (check) check.seen += dt;
    if (midi == null) {
      if (this.current && now - this.current.now > 100) this.closeNote();
      return null;
    }
    this.voiced += dt;
    const nearest = Math.round(midi);
    if (Math.abs(midi - nearest) <= .35) this.bins[((nearest % 12) + 12) % 12] += dt;

    let target = nearest, tolerance = .35;
    if (goal) {
      // Homem, mulher ou criança podem cantar a mesma guia em outra oitava.
      const delta = midi - goal.m;
      if (Math.abs(delta - this.octave) > 7) this.octave = 12 * Math.round(delta / 12);
      target = goal.m + this.octave;
      tolerance = .5;
    } else if (this.key != null && !SongRound.inKey(this.key, nearest)) {
      target = midi > nearest ? nearest + 1 : nearest - 1;
    }
    const tuned = Math.abs(midi - target) <= tolerance;
    if (check && tuned) {
      check.hit += dt;
      if (time - goal.start <= .35) check.onTime = true;
    }

    const c = this.current;
    const jumped = c && c.end != null && time != null && Math.abs(time - c.end) > .6;
    if (!c || jumped || Math.abs(midi - c.m) > .8) {
      this.closeNote();
      this.current = { m: nearest, start: time, end: time, now, length: 0, tuned: 0 };
    } else {
      c.length += dt;
      if (tuned) c.tuned += dt;
      c.end = time;
      c.now = now;
    }
    return { target, tuned };
  }

  closeNote() {
    const c = this.current;
    this.current = null;
    if (!c || c.length < .15) return;
    if (c.length >= .22) this.held += c.length;
    this.classes.add(((c.m % 12) + 12) % 12);
    this.streak = c.tuned >= .5 * c.length ? this.streak + 1 : 0;
    this.findKey();
    if (c.start == null || c.end <= c.start) return;
    // Ao repetir um trecho, vale a tentativa mais recente.
    this.notes = this.notes.filter(n => n.end <= c.start || n.start >= c.end);
    this.notes.push({ start: c.start, end: c.end, m: c.m });
  }

  // A versão karaokê pode estar em outro tom: a voz corrige o tom inicial.
  findKey() {
    const total = this.bins.reduce((a, b) => a + b, 0);
    if (this.prior == null && total < 4) return;
    let best = -1;
    for (let key = 0; key < 12; key++) {
      let score = SongRound.scale.reduce((sum, s) => sum + this.bins[(key + s) % 12], 0);
      if (key === this.prior) score += 5 + .08 * total;
      if (score > best) {
        best = score;
        this.key = key;
      }
    }
  }

  melody() {
    return [...this.notes].sort((a, b) => a.start - b.start);
  }

  result() {
    const pct = v => Math.round(100 * MUSIC.clamp(v, 0, 1));
    const seen = this.guide.map((n, i) => ({ ...this.checks[i], length: n.end - n.start }))
      .filter(n => n.seen > .4 * n.length);
    const guided = seen.length >= 5;
    let pitch, second, presence;
    if (guided) {
      const mean = f => seen.reduce((sum, n) => sum + f(n), 0) / seen.length;
      pitch = pct(mean(n => Math.min(1, n.hit / (.7 * n.seen))));
      second = pct(mean(n => n.onTime ? 1 : 0));
      presence = pct(this.voiced / (.8 * seen.reduce((sum, n) => sum + n.seen, 0)));
    } else {
      const inTune = this.bins.reduce((sum, v, pc) =>
        sum + (this.key == null || SongRound.inKey(this.key, pc) ? v : 0), 0);
      // Notas ao acaso caem no tom cerca de 40% do tempo: isso vale zero.
      // Uma nota só, repetida, também não conta como melodia.
      pitch = pct(Math.min(1, (inTune / (this.voiced || 1) - .4) / .4) * Math.min(1, this.classes.size / 4));
      second = pct(this.held / (this.voiced || 1) / .7);
      // Introdução, pausas e final instrumental não tiram pontos.
      presence = pct(this.voiced / (.3 * this.played || 1));
    }
    return {
      enough: this.voiced >= 5, guided,
      total: Math.round(.65 * pitch + .2 * second + .15 * presence),
      parts: [['Afinação', pitch], [guided ? 'Ritmo' : 'Sustentação', second], ['Participação', presence]],
    };
  }
}

// A guia pertence ao vídeo (cada versão tem seu tempo) e fica no aparelho.
const Guides = {
  id: video => 'petorlandia.karaoke.guia.' + video,
  load(video) {
    try {
      return JSON.parse(localStorage.getItem(Guides.id(video)))
        .map(([start, end, m]) => ({ start, end, m }))
        .filter(n => n.end > n.start && n.m > 20 && n.m < 110);
    } catch { return []; }
  },
  // Um trecho novo substitui só a parte cantada.
  merge(old, notes) {
    if (!notes.length) return old;
    const from = notes[0].start, to = notes.at(-1).end;
    return [...old.filter(n => n.end <= from || n.start >= to), ...notes]
      .sort((a, b) => a.start - b.start);
  },
  save(video, notes) {
    const round = v => Math.round(v * 100) / 100;
    try {
      localStorage.setItem(Guides.id(video),
        JSON.stringify(notes.map(n => [round(n.start), round(n.end), n.m])));
      return true;
    } catch { return false; }
  },
  remove(video) {
    try { localStorage.removeItem(Guides.id(video)); } catch {}
  },
};
