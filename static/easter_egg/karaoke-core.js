'use strict';

const KARAOKE = (() => {
  // Letras adaptadas para o jogo. Cada sílaba tem uma nota MIDI, com duração
  // em pulsos. Cada acorde da base acompanha dois pulsos.
  const chords = {
    C: [48, 52, 55], F: [41, 45, 48], G: [43, 47, 50], Am: [45, 48, 52],
  };
  const dynamics = { Suave: -6, Natural: 0, Forte: 5 };
  const star = ['Bri|lha, |bri|lha, |es|tre|li|nha', [60, 60, 67, 67, 69, 69, 67, 67], 'C C F C', 'Natural'];
  const sky = ['Lá |no |céu, |a |cin|ti|lar', [65, 65, 64, 64, 62, 62, [60, 2]], 'F C G C', 'Suave'];
  const songs = [
    {
      title: 'Brilha, brilha, estrelinha', bpm: 96,
      lines: [
        star, sky,
        ['Meu |ga|ti|nho |na |ja|ne|la', [67, 67, 65, 65, 64, 64, 62, 62], 'C F C G', 'Forte'],
        ['O|lha |o |céu |pra |te |ver', [67, 67, 65, 65, 64, 64, [62, 2]], 'C F C G', 'Natural'],
        star, sky,
      ],
    },
    {
      title: 'Dorme, gatinho', bpm: 84,
      lines: [
        ['Dor|me, |ga|to, |dor|me, |ga|to', [60, 62, 64, 60, 60, 62, 64, 60], 'C C C C', 'Suave'],
        ['Vem |so|nhar, |vem |so|nhar', [64, 65, [67, 2], 64, 65, [67, 2]], 'C G C G', 'Natural'],
        ['Já |nas|ceu |a |lu|a', [[67, .5], [69, .5], [67, .5], [65, .5], 64, 60], 'F C', 'Forte'],
        ['Já |nas|ceu |a |lu|a', [[67, .5], [69, .5], [67, .5], [65, .5], 64, 60], 'F C', 'Natural'],
        ['Lá |no |mar, |lá |no |mar', [60, 55, [60, 2], 60, 55, [60, 2]], 'G C G C', 'Suave'],
      ],
    },
    {
      title: 'Ode à alegria', bpm: 112,
      lines: [
        ['Ho|je |é |di|a |de |fes|ta', [64, 64, 65, 67, 67, 65, 64, 62], 'C G G C', 'Natural'],
        ['Va|mos |jun|tos |ce|le|brar', [60, 60, 62, 64, [64, 1.5], [62, .5], [62, 2]], 'C G C G', 'Forte'],
        ['Ca|da |voz |é |u|ma |no|ta', [64, 64, 65, 67, 67, 65, 64, 62], 'C G G C', 'Suave'],
        ['To|do |mun|do |vai |can|tar', [60, 60, 62, 64, [62, 1.5], [60, .5], [60, 2]], 'Am C G C', 'Forte'],
      ],
    },
  ];

  function arrange(song, shift, speed) {
    const beat = 60 / (song.bpm * speed);
    const notes = [], backing = [];
    let pulse = 0;
    song.lines.forEach(([lyrics, melody, harmony, force], line) => {
      const syllables = lyrics.split('|');
      harmony.split(' ').forEach((chord, i) => {
        backing.push({ start: (pulse + 2 * i) * beat, chord: chords[chord].map(m => m + shift) });
      });
      melody.forEach((item, i) => {
        const [m, length] = Array.isArray(item) ? item : [item, 1];
        const start = pulse * beat;
        pulse += length;
        notes.push({
          line, syllable: syllables[i], m: m + shift, start, end: pulse * beat,
          force, db: dynamics[force],
        });
      });
    });
    return { notes, backing, beat, duration: pulse * beat };
  }

  const pitchTolerance = 40; // cents
  const volumeTolerance = 3.5; // dB em relação ao "lá" de referência
  const timingTolerance = .105; // segundos

  class Performance {
    constructor(score, reference) {
      this.notes = score.notes;
      this.reference = reference;
      this.levels = [];
      this.lastTime = 0;
      this.stats = this.notes.map(() => ({ voiced: 0, tuned: 0, strength: 0, offset: null }));
    }

    // Um ataque só pode pertencer a uma sílaba. Sustentar uma nota repetida
    // não conta como uma nova entrada no tempo certo.
    attack(time) {
      const i = this.notes.findIndex(n => n.start >= time);
      const prev = i < 0 ? this.notes.length - 1 : i - 1;
      const index = i >= 0 && (i === 0 || this.notes[i].start - time < time - this.notes[prev].start)
        ? i : prev;
      const offset = time - this.notes[index].start;
      if (Math.abs(offset) <= .28 && this.stats[index].offset === null)
        this.stats[index].offset = offset;
    }

    sample(signal, time) {
      // Nunca atribua um intervalo longo sem amostras a um único quadro.
      const from = Math.max(this.lastTime, time - .05);
      this.lastTime = time;
      const i = this.notes.findIndex(n => time >= n.start && time < n.end);
      if (i < 0 || !signal) return null;
      const n = this.notes[i], s = this.stats[i];
      const dt = Math.max(0, time - Math.max(n.start, from));
      // Aceita outra oitava, mas mantém a trajetória da voz ao mudar o alvo.
      // Ex.: segurar Dó enquanto a guia sobe a Sol ainda pede "suba".
      const delta = signal.midi - n.m;
      if (this.octave == null || Math.abs(delta - this.octave) > 10)
        this.octave = 12 * Math.round(delta / 12);
      const cents = Math.round(100 * (delta - this.octave));
      // Ajusta a referência nas primeiras vogais, já durante a música.
      if (this.reference == null) {
        this.levels.push(signal.rms / 10 ** (n.db / 20));
        this.levels.sort((a, b) => a - b);
        if (this.levels.length >= 24) this.reference = this.levels[12];
      }
      const baseline = this.reference ?? this.levels[Math.floor(this.levels.length / 2)];
      const db = 20 * Math.log10(signal.rms / baseline);
      const tuned = Math.abs(cents) <= pitchTolerance;
      const strength = Math.abs(db - n.db) <= volumeTolerance;
      s.voiced += dt;
      if (tuned) s.tuned += dt;
      if (strength) s.strength += dt;
      return { note: n, cents, db, tuned, strength };
    }

    result(line) {
      // Reserva 20% de cada sílaba para consoantes e respiração.
      const totals = { pitch: 0, rhythm: 0, force: 0 };
      let count = 0;
      this.notes.forEach((n, i) => {
        if (line != null && n.line !== line) return;
        count++;
        const s = this.stats[i];
        const coverage = span => Math.min(1, span / (.8 * (n.end - n.start)));
        const onTime = s.offset !== null && Math.abs(s.offset) <= timingTolerance;
        totals.pitch += coverage(s.tuned);
        totals.rhythm += coverage(s.voiced) * (onTime ? 1 : .4);
        totals.force += coverage(s.strength);
      });
      for (const key in totals) totals[key] = Math.round(100 * totals[key] / count);
      return totals;
    }
  }

  return { songs, arrange, Performance, timingTolerance, volumeTolerance };
})();
