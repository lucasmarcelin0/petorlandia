/* Unidades do repertório: semínimas, alturas MIDI e compassos a partir de zero.
   Apenas o avaliador converte o tempo da partitura em segundos. */
'use strict';
const MUSIC = (() => {
  const names = ['Dó', 'Dó♯', 'Ré', 'Ré♯', 'Mi', 'Fá', 'Fá♯', 'Sol', 'Sol♯', 'Lá', 'Lá♯', 'Si'];
  const name = (m, octave = true) => names[m % 12] + (octave ? Math.floor(m / 12) - 1 : '');
  const black = (m) => names[m % 12].includes('♯');
  const frequency = (m) => 440 * 2 ** ((m - 69) / 12);
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const fmt = (n) => Math.round(n * 100000) / 100000;

  // Correlação normalizada por energia. O primeiro pico forte evita múltiplos
  // do período. A interpolação parabólica reduz erros entre amostras.
  function detect(buffer, rate, confidence = 0.82) {
    const size = Math.floor(buffer.length / 2);
    let avg = 0,
      power = 0;
    for (let i = 0; i < buffer.length; i++) avg += buffer[i];
    avg /= buffer.length;
    for (let i = 0; i < size; i++) power += (buffer[i] - avg) ** 2;
    const rms = Math.sqrt(power / size);
    if (rms < 0.006) return null;
    let a = 1,
      b = 1,
      falling = false;
    for (let lag = 1; lag < Math.min(size, rate / 49); lag++) {
      let cross = 0,
        second = 0;
      for (let i = 0; i < size; i += 2) {
        let y = buffer[i + lag] - avg;
        cross += (buffer[i] - avg) * y;
        second += y * y;
      }
      const c = cross / Math.sqrt(power * 0.5 * second || 1);
      if (c < 0.55) falling = true;
      if (falling && b > confidence && b > a && b >= c && lag > rate / 2000) {
        const hz = rate / (lag - 1 + (0.5 * (a - c)) / (a - 2 * b + c));
        const midi = 69 + 12 * Math.log2(hz / 440);
        return { hz, midi, rms, confidence: Math.min(1, b) };
      }
      a = b;
      b = c;
    }
    return null;
  }

  // Um ataque por início estável, mudança de nota ou novo ataque de energia.
  class Listener {
    constructor() {
      this.reset();
    }
    reset() {
      this.last = null;
      this.candidate = null;
      this.floor = 0;
      this.quiet = null;
    }
    sample(p, time, cents = 0) {
      if (!p || p.rms < 0.008) {
        this.candidate = null;
        if (this.quiet == null) this.quiet = time;
        if (time - this.quiet > 0.045) this.last = null;
        return null;
      }
      this.quiet = null;
      const m = Math.round(p.midi - cents / 100);
      if (m === this.last && p.rms < this.floor * 2.4) {
        this.floor = Math.min(p.rms, this.floor * 1.08);
        this.candidate = null;
        return null;
      }
      if (this.candidate?.m !== m) this.candidate = { m, time };
      if (time - this.candidate.time < 0.023) return null;
      this.last = m;
      this.floor = p.rms;
      const event = this.candidate;
      this.candidate = null;
      return event;
    }
  }

  function make(id, title, parts, starts, notes, bpm = 72) {
    notes.sort((x, y) => x.b - y.b || x.m - y.m);
    if (starts.length < 2 || !notes.length) throw Error('A partitura não contém notas tocáveis.');
    return { id, title, parts, starts, notes, bpm, bars: starts.length - 1 };
  }
  function pattern(id, title, right, left = [], bpm = 72) {
    const notes = [],
      starts = [0];
    right.forEach((bar, i) => {
      for (const [hand, row] of [
        [0, bar],
        [1, left[i] || []],
      ]) {
        let b = 4 * i;
        for (let item of row) {
          const [ms, d] = Array.isArray(item) ? item : [item, 1];
          for (const m of [ms].flat()) if (m != null) notes.push({ m, b, d, hand, voice: '1', bar: i });
          b += d;
        }
      }
      starts.push(4 * i + 4);
    });
    return make(id, title, left.length ? ['Direita', 'Esquerda'] : ['Melodia'], starts, notes, bpm);
  }

  // Lê MusicXML partwise sem inferir a voz a partir da nota mais aguda
  // de todo o teclado. Cada par instrumento/pauta vira uma parte selecionável.
  function parse(xml, id, title) {
    if (/<!ENTITY/i.test(xml)) throw Error('XML com entidades externas não é aceito.');
    const doc = new DOMParser().parseFromString(xml, 'application/xml');
    if (doc.querySelector('parsererror') || doc.documentElement.localName !== 'score-partwise')
      throw Error('Selecione MusicXML no formato score-partwise.');
    const child = (e, k) => Array.from(e.children).find((c) => c.localName === k);
    const value = (e, k, def = '') => child(e, k)?.textContent.trim() || def;
    const parts = [],
      notes = [],
      lengths = [],
      ties = new Map();
    const labels = Array.from(doc.querySelectorAll('score-part')).map((x) => value(x, 'part-name'));
    const sourceParts = Array.from(doc.documentElement.children).filter((x) => x.localName === 'part');
    let bpm = +doc.querySelector('sound[tempo]')?.getAttribute('tempo') || 72;
    sourceParts.forEach((part, idx) => {
      const hands = new Map();
      let div = 1,
        meter = 4,
        trans = 0;
      Array.from(part.children)
        .filter((x) => x.localName === 'measure')
        .forEach((measure, bar) => {
          let time = 0,
            last = 0,
            end = 0;
          for (const e of measure.children) {
            const d = (+value(e, 'duration') || 0) / div;
            switch (e.localName) {
              case 'attributes': {
                div = +value(e, 'divisions') || div;
                const sig = child(e, 'time'),
                  shift = child(e, 'transpose');
                if (sig)
                  meter = (4 * Number(value(sig, 'beats'))) / Number(value(sig, 'beat-type')) || 4;
                if (shift)
                  trans = +value(shift, 'chromatic') + 12 * Number(value(shift, 'octave-change'));
                break;
              }
              case 'backup':
                time = Math.max(0, time - d);
                break;
              case 'forward':
                time += d;
                end = Math.max(time, end);
                break;
              case 'note': {
                if (child(e, 'grace') || d <= 0) break;
                const chord = !!child(e, 'chord');
                if (!chord) {
                  last = time;
                  time += d;
                }
                end = Math.max(end, last + d);
                const pitch = child(e, 'pitch');
                if (!pitch) break;
                const staff = value(e, 'staff', '1'),
                  voice = value(e, 'voice', '1');
                if (!hands.has(staff)) {
                  hands.set(staff, parts.length);
                  parts.push((labels[idx] || 'Parte ' + (idx + 1)) + ' · pauta ' + staff);
                }
                const hand = hands.get(staff);
                const m =
                  12 * (1 + Number(value(pitch, 'octave'))) +
                  { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 }[value(pitch, 'step')] +
                  Number(value(pitch, 'alter')) +
                  trans;
                if (!Number.isInteger(m) || m < 0 || m > 127) continue;
                const types = Array.from(e.querySelectorAll('tie,tied')).map((t) =>
                  t.getAttribute('type'),
                );
                const key = [hand, voice, m].join('/');
                let n = types.includes('stop') ? ties.get(key) : null;
                if (n) n.d += d;
                else {
                  n = { bar, hand, voice, m, d, b: fmt(last) };
                  notes.push(n);
                }
                if (types.includes('start')) ties.set(key, n);
                else ties.delete(key);
                break;
              }
            }
          }
          lengths[bar] = Math.max(lengths[bar] || 0, fmt(end || meter));
        });
    });
    const starts = [0];
    for (const length of lengths) starts.push(fmt(starts.at(-1) + length));
    if (!Number.isFinite(starts.at(-1)) || starts.at(-1) > 100000 || notes.length > 50000)
      throw Error('Use uma partitura menor.');
    for (const n of notes) n.b = fmt(n.b + starts[n.bar]);
    return make(id, title, parts, starts, notes, clamp(Math.round(bpm), 25, 160));
  }

  // Leitura local do diretório de um MXL (ZIP armazenado ou deflate).
  async function unpack(bytes) {
    if (bytes.byteLength > 12e6) throw Error('Use um arquivo de até 12 MB.');
    const decode = (b) => new TextDecoder().decode(b);
    if (bytes[0] !== 80 || bytes[1] !== 75) return decode(bytes);
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    const u16 = (i) => view.getUint16(i, true),
      u32 = (i) => view.getUint32(i, true);
    let pos = bytes.length - 22;
    while (pos >= 0 && u32(pos) !== 0x06054b50) pos--;
    if (pos < 0) throw Error('Arquivo MXL incompleto.');
    const count = u16(pos + 10),
      files = new Map();
    pos = u32(pos + 16);
    for (let i = 0; i < count; i++) {
      if (u32(pos) !== 0x02014b50) throw Error('Diretório MXL inválido.');
      const len = u16(pos + 28);
      files.set(decode(bytes.slice(pos + 46, pos + 46 + len)), pos);
      pos += 46 + len + u16(pos + 30) + u16(pos + 32);
    }
    async function read(key) {
      const offset = files.get(key);
      if (offset == null) throw Error('Partitura ausente no MXL.');
      const local = u32(offset + 42);
      const start = local + 30 + u16(local + 26) + u16(local + 28);
      const data = bytes.slice(start, start + u32(offset + 20));
      if (u16(offset + 10) === 0) return decode(data);
      if (u16(offset + 10) !== 8 || !window.DecompressionStream)
        throw Error('Exporte como .musicxml neste navegador.');
      const reader = new Blob([data])
        .stream()
        .pipeThrough(new DecompressionStream('deflate-raw'))
        .getReader();
      const chunks = [];
      let size = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if ((size += value.length) > 15e6) {
          await reader.cancel();
          throw Error('Partitura muito grande.');
        }
        chunks.push(value);
      }
      return new Blob(chunks).text();
    }
    const meta = await read('META-INF/container.xml');
    const root = new DOMParser().parseFromString(meta, 'application/xml').querySelector('rootfile');
    return read(root?.getAttribute('full-path'));
  }

  function select(song, part = 'melody') {
    if (part === 'all') return song.notes;
    if (part === 'melody') {
      const first = song.notes.find((n) => n.hand === 0);
      const top = new Map();
      for (const n of song.notes) {
        if (n.hand === 0 && n.voice === first.voice && (!top.has(n.b) || n.m > top.get(n.b).m))
          top.set(n.b, n);
      }
      return [...top.values()];
    }
    return song.notes.filter((n) => String(n.hand) === part || n.hand + ':' + n.voice === part);
  }

  // Uma janela por ataque, limitada pelos vizinhos. Notas simultâneas
  // compartilham janela e precisam de ataques independentes.
  class Round {
    constructor(notes, bpm, level = 1) {
      this.spb = 60 / bpm;
      this.notes = notes.map((n) => ({ ...n, time: n.b * this.spb, status: 'wait' }));
      this.extra = 0;
      this.combo = 0;
      this.best = 0;
      this.next = 0;
      this.hits = 0;
      const times = [...new Set(this.notes.map((n) => n.time))];
      const widths = new Map(
        times.map((t, i) => [
          t,
          Math.min(
            level < 3 ? 0.215 : level < 6 ? 0.175 : 0.135,
            0.46 * (t - (times[i - 1] ?? -Infinity)),
            0.46 * ((times[i + 1] ?? Infinity) - t),
          ),
        ]),
      );
      for (const n of this.notes) n.width = widths.get(n.time);
    }
    expire(t) {
      const old = this.next;
      while (this.next < this.notes.length) {
        const n = this.notes[this.next];
        if (n.status === 'wait') {
          if (t <= n.time + n.width) break;
          n.status = 'miss';
          this.combo = 0;
        }
        this.next++;
      }
      return this.notes.slice(old, this.next).filter((n) => n.status === 'miss');
    }
    attack(m, t) {
      this.expire(t);
      const pending = [];
      for (let i = this.next; i < this.notes.length; i++) {
        const n = this.notes[i];
        if (n.time - n.width > t) break;
        if (n.status === 'wait') pending.push(n);
      }
      if (!pending.length) {
        this.extra++;
        this.combo = 0;
        return null;
      }
      const n = pending.find((n) => n.m === m) || pending[0];
      n.dt = Math.round(1000 * (t - n.time));
      n.played = m;
      n.status = n.m === m ? 'ok' : 'wrong';
      if (n.status === 'ok') {
        this.hits++;
        this.best = Math.max(this.best, ++this.combo);
      } else this.combo = 0;
      return n;
    }
    release(n, t) {
      if (n?.status === 'ok') n.held = Math.max(0, (t - n.time - n.dt / 1000) / this.spb);
    }
    result() {
      this.expire(Infinity);
      const ok = this.notes.filter((n) => n.status === 'ok');
      const tight = ok.filter((n) => Math.abs(n.dt) <= 80).length;
      const total = this.notes.length;
      const wrong = this.notes.filter((n) => n.status === 'wrong').length;
      const short = ok.filter((n) => n.d >= 1.45 && n.held != null && n.held < n.d * 0.62).length;
      const passed = this.hits >= total * 0.875 && tight >= total * 0.625 && !this.extra && !short;
      const counts = new Map();
      for (const n of this.notes) {
        const w = n.status !== 'ok' ? 2 : Math.abs(n.dt) > 80 ? 1 : 0;
        counts.set(n.bar, (counts.get(n.bar) || 0) + w);
      }
      const weak = [...counts.keys()].sort((a, b) => counts.get(b) - counts.get(a))[0];
      const pct = Math.round((this.hits * 100) / total);
      return {
        pct,
        total,
        hits: this.hits,
        wrong,
        tight,
        short,
        miss: total - this.hits - wrong,
        extra: this.extra,
        best: this.best,
        passed,
        weak,
        stars: passed
          ? 3
          : pct >= 70 && this.extra <= total * 0.25
            ? 2
            : pct >= 40 && this.extra < total
              ? 1
              : 0,
        early: ok.filter((n) => n.dt < -80).length,
        late: ok.filter((n) => n.dt > 80).length,
      };
    }
  }
  return { name, frequency, black, clamp, detect, Listener, parse, pattern, unpack, select, Round };
})();
