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
      if (info.duration > 0) this.duration = info.duration;
      if (Number.isFinite(info.volume) && !this.ducked) {
        // O player confirmou o volume devolvido: a anotação cumpriu o papel.
        if (this.restoring && info.volume === this.loud) {
          this.restoring = false;
          try { localStorage.removeItem(Clip.memory); } catch {}
        }
        if (!(performance.now() - this.turned < 1500)) this.loud = info.volume;
      }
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
  // Depois do fim, o vídeo recomeça, a não ser que você diga de onde.
  play(from = this.state === 0 ? 0 : null) {
    this.starting = !this.known;
    if (from != null) this.seek(from);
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
  // Parte do volume escolhido pela pessoa, de 0 a 100. O YouTube guarda o
  // último volume, então o original fica anotado até ser devolvido.
  static memory = 'petorlandia.karaoke.volume';
  volume(share) {
    if (!this.ducked) {
      try { this.loud = Number(localStorage.getItem(Clip.memory)) || this.loud; } catch {}
      if (share === 100 && !this.loud) return;
      this.loud ||= 100;
    }
    this.ducked = share !== 100;
    this.restoring = !this.ducked;
    this.turned = performance.now();
    if (this.ducked) try { localStorage.setItem(Clip.memory, this.loud); } catch {}
    this.command('setVolume', Math.round(this.loud * share / 100));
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
    // O microfone também ouve a caixa? Ela cobre a voz de quem canta?
    this.leaks = this.covered = false;
    this.next = 0;
    this.prior = this.key = key;
    this.guide = guide;
    this.checks = guide.map(() => ({ seen: 0, sung: 0, hit: 0, onTime: false }));
    this.bins = Array(12).fill(0);
    this.played = this.voiced = this.held = this.streak = 0;
    this.octave = 0;
    this.notes = [];
    this.classes = new Set();
    this.last = this.current = null;
  }

  // A guia espera voz perto deste instante? null se não houver guia.
  expects(time, margin = .35) {
    if (time == null || !this.guide.length) return null;
    return this.guide.some(n => time >= n.start - margin && time < n.end + margin);
  }

  // Aceita a nota vizinha por um instante: a caixa de som, o microfone e o
  // jeito de cada um atrasam ou adiantam a troca de nota.
  goal(midi, time) {
    if (time == null) return -1;
    let best = -1, distance = Infinity;
    this.guide.forEach((n, i) => {
      if (time < n.start - .18 || time >= n.end + .18) return;
      const delta = midi - n.m;
      const cents = Math.abs(delta - 12 * Math.round(delta / 12));
      const away = cents + (time >= n.start && time < n.end ? 0 : .3);
      if (away < distance) [best, distance] = [i, away];
    });
    return best;
  }

  // Sequência de acertos: conta cada nota da guia quando ela termina.
  passed(time) {
    if (time == null) return;
    if (this.at != null && time < this.at - .5)
      this.next = Math.max(0, this.guide.findIndex(n => n.end > time));
    this.at = time;
    while (this.next < this.guide.length && this.guide[this.next].end + .2 < time) {
      const { seen, hit } = this.checks[this.next++];
      if (seen > .05) this.streak = hit >= .5 * seen ? this.streak + 1 : 0;
    }
  }

  // midi: altura já suavizada ou null. now: ms. time: segundos do vídeo.
  sample(midi, now, time = null) {
    const dt = this.last == null ? 0 : Math.min(.05, (now - this.last) / 1000);
    this.last = now;
    this.played += dt;
    const index = time == null ? -1 : this.guide.findIndex(n => time >= n.start && time < n.end);
    if (index >= 0) this.checks[index].seen += dt;
    this.passed(time);
    if (midi == null) {
      if (this.current && now - this.current.now > 100) this.closeNote();
      return null;
    }
    const chosen = this.goal(midi, time);
    const goal = this.guide[chosen], check = this.checks[chosen];
    // Com a melodia do cantor original, o que soa fora dela não vale nota.
    if (this.guide.length && time != null && !goal) {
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
    if (check) check.sung += dt;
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
    if (!this.guide.length) this.streak = c.tuned >= .5 * c.length ? this.streak + 1 : 0;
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
      // A melodia aprendida de ouvido tem notas a mais, sobretudo em trechos sem
      // voz. Vale o que foi cantado, desde que seja a maior parte da música.
      const sung = seen.filter(n => n.sung > .2 * n.seen);
      const share = Math.min(1, sung.length / (.6 * seen.length));
      const mean = f => share * sung.reduce((sum, n) => sum + f(n), 0) / (sung.length || 1);
      pitch = pct(mean(n => Math.min(1, n.hit / (.7 * n.seen))) / .85);
      second = pct(mean(n => n.onTime ? 1 : 0) / .85);
      presence = pct(this.voiced / (.65 * seen.reduce((sum, n) => sum + n.seen, 0)));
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
      // Com a caixa ligada, sobras da música não podem virar nota.
      enough: this.voiced >= 5 && !this.covered && !(this.leaks && this.voiced < .15 * this.played), guided,
      total: Math.round(.65 * pitch + .2 * second + .15 * presence),
      parts: [['Afinação', pitch], [guided ? 'Ritmo' : 'Sustentação', second], ['Participação', presence]],
    };
  }
}

// A guia pertence ao vídeo (cada versão tem seu tempo) e fica no aparelho.
const Guides = {
  id: video => 'petorlandia.karaoke.guia.' + video,
  // Melodia que o jogo aprendeu ouvindo o cantor original neste aparelho.
  learned(video) {
    try {
      const { tune, notes } = JSON.parse(localStorage.getItem(Guides.id('original.' + video)));
      return { tune, notes: notes.map(([start, end, m]) => ({ start, end, m })) };
    } catch { return null; }
  },
  // Já foi ouvido? Um karaokê de outro arranjo fica marcado, mas sem melodia.
  heard(video) {
    try { return localStorage.getItem(Guides.id('original.' + video)) != null; } catch { return false; }
  },
  unfit(video) {
    try { localStorage.setItem(Guides.id('original.' + video), 'null'); } catch {}
  },
  learn(video, { tune, notes }) {
    const round = v => Math.round(v * 100) / 100;
    try {
      localStorage.setItem(Guides.id('original.' + video), JSON.stringify({
        tune: round(tune), notes: notes.map(n => [round(n.start), round(n.end), n.m]),
      }));
      return true;
    } catch { return false; }
  },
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
    try {
      localStorage.removeItem(Guides.id(video));
      localStorage.removeItem(Guides.id('original.' + video));
    } catch {}
  },
};

// Grava só o microfone, na memória desta tela. Recarregar apaga tudo.
class Take {
  static type() {
    return ['audio/mp4;codecs=mp4a.40.2', 'audio/webm;codecs=opus', 'audio/mp4', 'audio/webm']
      .find(type => window.MediaRecorder?.isTypeSupported(type));
  }
  constructor(stream) {
    const mimeType = Take.type();
    // Em que ponto do vídeo está cada trecho: { at, end, clip, rate }.
    this.marks = [];
    if (!mimeType || !stream) return;
    try {
      const parts = [];
      this.recorder = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 128000 });
      this.recorder.ondataavailable = event => { if (event.data.size) parts.push(event.data); };
      this.began = performance.now();
      this.recorder.onstart = () => { this.began = performance.now(); };
      this.done = new Promise(resolve => {
        // Um pedacinho de segundo não vale a pena ouvir.
        this.recorder.onstop = () => resolve(parts.length && performance.now() - this.began > 1500
          ? { blob: new Blob(parts, { type: mimeType.split(';')[0] }), marks: this.marks } : null);
      });
      this.recorder.start(1000);
    } catch { this.recorder = null; }
  }
  // Anote enquanto grava: é o que permite tocar a voz junto com o vídeo.
  mark(time, rate) {
    if (time == null || !this.recorder) return;
    const at = (performance.now() - this.began) / 1000, last = this.marks.at(-1);
    const off = last ? time - (last.clip + (at - last.at) * last.rate) : Infinity;
    // Pausa, volta ou outra velocidade começam um trecho novo.
    if (last?.rate === rate && Math.abs(off) < .25) {
      last.count++;
      last.clip += off / last.count;
      last.end = at;
    } else this.marks.push({ at, end: at, clip: time, rate, count: 1 });
  }
  // Chame antes de desligar o microfone.
  stop() {
    if (!this.recorder) return Promise.resolve(null);
    if (this.recorder.state !== 'inactive') this.recorder.stop();
    return this.done;
  }
}

// Toca a voz gravada junto com o vídeo. O som do YouTube não passa pelo jogo:
// quem manda é o relógio do vídeo, e a gravação corre atrás dele.
class Duet {
  static memory = 'petorlandia.karaoke.atraso';
  // Tempo entre a música sair do aparelho e a voz ser gravada, em segundos.
  static get delay() {
    try { return Number(localStorage.getItem(Duet.memory) ?? .13); } catch { return .13; }
  }
  constructor({ url, marks, voice }, clip, music) {
    this.marks = marks.filter(m => m.end - m.at > .3);
    this.clip = clip;
    this.music = music;
    this.delay = Duet.delay;
    this.audio = new Audio(url);
    this.audio.preload = 'auto';
    // O toque da pessoa libera o som. A voz entra quando o vídeo andar.
    this.audio.play().then(() => { if (!this.on) this.audio.pause(); }, () => {});
    this.boost(voice);
    this.timer = setInterval(() => this.follow(), 100);
    this.follow();
  }
  // A voz sai do microfone bem mais baixa que a música do vídeo.
  async boost(voice) {
    try {
      const ctx = this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      await Promise.race([ctx.resume(), new Promise(r => setTimeout(r, 500))]);
      // Sem o amplificador, a gravação toca direto, só que mais baixa.
      if (this.closed || ctx.state !== 'running') return;
      const gain = ctx.createGain();
      gain.gain.value = MUSIC.clamp(.14 / (voice || .04), 1, 10);
      ctx.createMediaElementSource(this.audio).connect(gain)
        .connect(ctx.createDynamicsCompressor()).connect(ctx.destination);
    } catch {}
  }
  // Ponto da gravação para este instante do vídeo. Vale a última tentativa.
  find(time) {
    const mark = this.marks.findLast(m => time >= m.clip && time <= m.clip + (m.end - m.at) * m.rate);
    if (!mark) return null;
    if (mark.rate !== this.clip.wanted) this.clip.speed(mark.rate);
    return mark.at + (time - mark.clip) / mark.rate;
  }
  follow() {
    const { audio, clip } = this;
    // Um vídeo recém-aberto ignora pedidos até responder pela primeira vez.
    if (!clip.known) return;
    if (!this.begun) {
      this.begun = true;
      const [first] = this.marks;
      clip.speed(first.rate);
      clip.volume(this.music);
      clip.play(first.clip);
    }
    const time = clip.time();
    const at = clip.state === 1 && time != null ? this.find(time) : null;
    this.on = at != null;
    if (!this.on) return audio.pause();
    const want = Math.max(0, at + this.delay), gap = want - audio.currentTime;
    if (audio.paused || Math.abs(gap) > .3) audio.currentTime = want;
    // Diferenças pequenas se acertam correndo ou esperando um pouquinho.
    else audio.playbackRate = Math.abs(gap) < .025 ? 1 : 1 + MUSIC.clamp(gap, -.06, .06);
    if (audio.paused && !audio.ended) audio.play().catch(() => {});
  }
  shift(seconds) {
    this.delay = MUSIC.clamp(this.delay + seconds, -.5, 1);
    try { localStorage.setItem(Duet.memory, this.delay.toFixed(2)); } catch {}
  }
  close() {
    this.closed = true;
    this.on = false;
    clearInterval(this.timer);
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.ctx?.close().catch(() => {});
  }
}
