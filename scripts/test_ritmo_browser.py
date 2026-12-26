"""Fluxos reais de interface e rodadas com tempo controlado, sem rede nem banco.

Execute com Playwright para Python e Chromium instalado. As entradas de hardware
são simuladas. O caminho opcional testa também o HTML portátil.
"""
import io
import os
from pathlib import Path
import shutil
import sys
import zipfile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / 'static' / 'easter_egg'
URL = 'https://ritmo.test/surpresa/'


# Player mínimo com o mesmo protocolo de mensagens do YouTube incorporado.
PLAYER = """<body style="background:#345"><script>
let state = -1, time = 0, rate = 1, volume = 100, heard = false;
const send = info => parent.postMessage(JSON.stringify({event: 'infoDelivery', info}), '*');
const all = () => heard && send({currentTime: time, playerState: state, playbackRate: rate, volume});
addEventListener('message', e => {
  const d = JSON.parse(e.data);
  if (d.event === 'listening') heard = true;
  if (d.func === 'playVideo') state = 1;
  if (d.func === 'pauseVideo') state = 2;
  if (d.func === 'seekTo') time = d.args[0];
  if (d.func === 'setPlaybackRate') rate = d.args[0];
  if (d.func === 'setVolume') volume = d.args[0];
  if (d.func === 'end') state = 0;
  all();
});
setInterval(() => { if (state === 1) time += .1 * rate; all(); }, 100);
</script>"""


def serve(route):
    if route.request.url.startswith('https://www.youtube-nocookie.com/embed/'):
        return route.fulfill(content_type='text/html', body=PLAYER)
    path = route.request.url.split('?')[0].split('/surpresa/')[-1]
    if path == 'partituras-list':
        route.fulfill(json=[{'file': f.name, 'label': f.stem} for f in
                            sorted((ROOT / 'partituras').glob('*.musicxml'))])
    elif path == 'portatil.html' and len(sys.argv) == 2:
        route.fulfill(path=Path(sys.argv[1]))
    elif (ROOT / path).is_file() and ROOT in (ROOT / path).resolve().parents:
        route.fulfill(path=ROOT / path)
    else:
        route.abort()


# Uma voz tem harmônicos: um tom puro não serve para testar quem canta.
VOICE = """() => osc.setPeriodicWave(ctx.createPeriodicWave(new Float32Array(9),
  Float32Array.of(0, 1, .5, .33, .25, .2, .17, .14, .12), { disableNormalization: true }))"""


def test_flow(page):
    ev, click = page.evaluate, page.click
    page.goto(URL + 'musica.html')
    assert ev('events.length') == 6
    assert ev('dailyKey(new Date(2026, 0, 1, 23, 59))') == '2026-01-01'
    for w, h in [(320, 600), (390, 844), (768, 1024), (844, 390), (1280, 800)]:
        page.set_viewport_size({'width': w, 'height': h})
        assert ev('document.documentElement.scrollWidth<=innerWidth')
        if h < 500:
            ev('document.querySelector(".stage").scrollIntoView()')
        assert ev('$("keys").getBoundingClientRect().bottom<innerHeight')
    click('#song')
    click('[data-pick="ode"]')
    click('#listen')
    page.wait_for_function('sound.now()>0 && phase==="listen"')
    ev('zero=sound.now()-1.1*spb')
    click('#start')
    assert ev('phase==="paused" && position>spb')
    click('#start')
    assert ev('phase==="listen"&&currentTime()>spb')
    click('#stop')
    click('#start')
    ev('zero=sound.now()')
    page.keyboard.down('d')
    assert ev('round.hits===1')
    ev('zero=sound.now()-spb')
    page.keyboard.down('d')
    page.keyboard.up('d')
    assert ev('round.hits===1')
    ev('zero=sound.now()-beats*spb-.3; frame()')
    assert ev('person().history[0].miss===7')
    click('[data-pick="repair"]')
    assert ev('hi-lo===1 && bpm()===64')
    click('#stop')
    print('Layout, audição, pausa, teclado, omissões e treino dirigido: OK')

    ev('chooseSong(ODE,false)')
    perfect = """async () => {
      await begin();
      if (phase==='demo'){zero=sound.now()-beats*spb-.5;frame()}
      for (const n of round.notes) grade(n.m,n.time);
      const r=round.result();finish();return r;
    }"""
    for i in range(2):
        assert ev(perfect)['passed']
        if i == 0:
            click('#close')
    click('[data-pick="fade"]')
    assert ev('level===2')
    click('#stop')
    for mode in range(7):
        click('#games')
        click(f'[data-pick="{mode}"]')
        assert ev('game') == mode
        assert ev(perfect)['passed']
        click('#close')
    assert ev('person().stars>=15')
    click('#settings')
    page.select_option('#instrument', 'Órgão')
    page.select_option('#scene', 'Festival')
    click('[data-pick="save"]')
    page.reload()
    assert ev('sound.instrument==="Órgão" && person().scene==="Festival"')
    ev('Object.values(person().practice).find(s=>s.learned).learned-=86401000')
    click('#daily')
    click('[data-pick="0"]')
    assert ev('level===5 && phase==="play"')
    ev('finish()')
    assert ev('Object.values(person().practice).some(s=>s.reviews?.length===1)')
    click('#close')
    click('#profile')
    page.fill('#nick', 'Música')
    click('[data-pick="new"]')
    assert ev('person().stars===0 && person().nick==="Música"')
    click('#teacher')
    click('[data-pick="set"]')
    with page.expect_download() as data:
        click('[data-pick="csv"]')
    assert 'Visitante' in data.value.path().read_text()
    click('#close')
    print('Progressão, sete jogos, perfis, revisões e professor: OK')

    page.goto(URL + 'estudio.html')
    assert ev('studio && hi===16')
    click('#song')
    click('[data-pick="file:sadness_and_sorrow.musicxml"]')
    page.wait_for_function('song.parts.length===2')
    assert ev('events[0].m===80 && events[1].m===81 && events[1].b===2')
    page.select_option('#track', 'all')
    assert ev('events.filter(n=>n.b===0).length===4')
    page.select_option('#track', '1')
    assert ev('events[0].m===57')
    page.click('#paper button[data-bar="1"]')
    assert ev('lo===1&&hi===2')
    mxl = io.BytesIO()
    with zipfile.ZipFile(mxl,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('META-INF/container.xml','<container><rootfile full-path="ode.xml"/></container>')
        z.write(ROOT/'partituras'/'ode_a_alegria.musicxml','ode.xml')
    page.set_input_files('#file', {'name':'minha.mxl','mimeType':'application/zip','buffer':mxl.getvalue()})
    page.wait_for_function('song.title==="minha"')
    assert ev('events.length===62 && events[12].d===1.5 && events[13].b===13.5')
    ev('render(1)')
    assert ev('Math.abs(+document.getElementById("cursor").getAttribute("x")-173.75)<.1')
    click('#loop')
    click('#listen')
    ev('zero=sound.now()-beats*spb-.3;frame()')
    assert ev('phase==="listen" && currentTime()<.3')
    click('#stop')
    print('MusicXML, vozes, MXL, cursor, duração e loop: OK')

    ev("""() => {
      window.device={state:'connected',name:'Teste'};
      Object.defineProperty(navigator,'requestMIDIAccess',{value:async()=>({inputs:new Map([['a',device]])})});
    }""")
    click('#inputs')
    click('[data-pick="MIDI"]')
    click('#start')
    assert ev("""() => {
      zero=sound.now();device.onmidimessage({data:[144,71,120]});device.onmidimessage({data:[144,71,0]});
      zero=sound.now()-spb;device.onmidimessage({data:[144,59,120]});device.onmidimessage({data:[128,59,0]});
      return round.hits===1&&round.notes[1].status==='wrong'&&held.size===0;
    }""")
    click('#stop')
    # A segunda nota sob o pedal deve terminar só quando o pedal subir.
    ev("chooseSong(CHORDS, true); synthMIDI=true")
    click('#start')
    assert ev("""() => {
      const send=data=>device.onmidimessage({data});
      zero=sound.now();send([176,64,127]);
      for (const m of [60,64,67]) {send([144,m,100]);send([128,m,0]);}
      if (round.notes[0].held!=null || pendingPedal.size!==3 || held.size!==0) return false;
      zero=sound.now()-2*spb;send([144,60,100]);
      send([176,64,0]);
      return round.notes.slice(0,3).every(n=>n.held>1.8) && pendingPedal.size===0 &&
          sound.active.size===1 && round.notes[3].held==null;
    }""")
    click('#stop')
    ev("synthMIDI=false;chooseSong(ODE,false)")
    ev("device.state='disconnected';midiAccess.onstatechange()")
    assert ev("phase==='idle' && source==='Teclas'")
    ev("""() => {
      window.osc=sound.ctx.createOscillator();osc.frequency.value=MUSIC.frequency(71);
      const dest=sound.ctx.createMediaStreamDestination();osc.connect(dest);
      Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async ()=>dest.stream}});
    }""")
    click('#inputs')
    click('[data-pick="Microfone"]')
    click('#start')
    ev('zero=sound.now()+.045;osc.start()')
    page.wait_for_function('round.hits===1')
    page.wait_for_timeout(350)
    assert ev('round.extra===0 && round.hits===1')
    ev("sound.stream.getAudioTracks()[0].onmute();osc.stop()")
    assert ev("phase==='idle' && !sound.stream && source==='Teclas'")
    page.keyboard.down('d')
    page.wait_for_timeout(3550)
    assert ev('sound.active.size===1 && sound.voices.size===1')
    page.keyboard.up('d')
    page.wait_for_function('sound.active.size===0 && sound.voices.size===0')
    print('MIDI, pedal, som sustentado, oitavas, microfone via Web Audio e interrupção: OK')
    if len(sys.argv)==2:
        page.goto(URL+'portatil.html')
        click('#song')
        click('[data-pick="file:ode_a_alegria.musicxml"]')
        page.wait_for_function('song.id.startsWith("xml-") && events.length===62')
        assert ev(perfect)['hits']==62
        print('Edição portátil: OK')


def test_karaoke(page):
    ev, click = page.evaluate, page.click
    page.goto(URL + 'karaoke.html')
    for w, h in [(320, 600), (390, 844), (844, 390), (1280, 800)]:
        page.set_viewport_size({'width': w, 'height': h})
        assert ev('document.documentElement.scrollWidth <= innerWidth')
    ev("""() => {
      window.requests = 0;
      navigator.mediaDevices.getUserMedia = async () => {
        requests++;
        throw new DOMException('Bloqueado', 'NotAllowedError');
      };
    }""")
    assert page.locator('.pick').count() >= 25
    page.fill('#search', 'secchin serasa')
    assert page.locator('.pick').count() == 1
    click('.heart')
    click('.pick')
    page.wait_for_selector('iframe')
    assert ev("document.querySelector('iframe').src.includes('/embed/70-y9nXCVwU')")
    assert 'Serasa%20do%20Amor' in page.get_attribute('#spotify', 'href')
    click('#backSongs')
    page.wait_for_selector('#library')
    assert not page.locator('iframe').count()
    page.fill('#search', '')
    click('.filters button:last-child')
    assert page.locator('.pick').count() == 1
    click('.filters button:first-child')
    click('.pick')
    page.wait_for_selector('iframe')
    assert ev("$('hitTitle').textContent === 'All of Me'")
    assert ev("document.querySelector('iframe').src.includes('/embed/dnASBEzJugI')")
    click('#original')
    assert ev("document.querySelector('iframe').src.includes('/embed/450p7goxZqg')")
    # O treino usa a música aberta, mais lenta e com repetição de trecho.
    click('#trainTab')
    page.wait_for_function('location.hash === "#treino-all-of-me" && show?.clip.known && show.clip.rate === .75')
    assert ev('!$("trainBar").hidden && $("hitTitle").textContent === "All of Me"')
    page.set_viewport_size({'width': 844, 'height': 390})
    click('#bigScreen')
    page.wait_for_timeout(120)
    assert ev('''$("pitchChart").clientHeight > 110 && $("trainBar").getBoundingClientRect().bottom <=
      $("pitchChart").getBoundingClientRect().top + 1''')
    click('#bigScreen')
    ev('show.clip.seek(40)')
    page.wait_for_function('show.clip.time() >= 40')
    click('#repeat')
    page.wait_for_function('show.clip.playing && show.clip.time() < 30')
    ev('show.clip.seek(loop[1] - .1)')
    page.wait_for_function('show.clip.time() < 30')
    click('#repeat')
    assert ev('loop === null')
    click('#modeLink')
    page.wait_for_selector('#training')
    page.select_option('#song', label='Perfect · Ed Sheeran')
    page.wait_for_function('$("hitTitle").textContent === "Perfect" && !$("trainBar").hidden')
    click('#modeLink')
    page.wait_for_selector('#training')
    assert ev('$("song").selectedOptions[0].textContent.startsWith("Brilha")')
    page.select_option('#song', label='Ode à alegria')
    page.select_option('#key', '-5')
    page.select_option('#speed', '.75')
    # A guia usa o player nativo e precisa andar sem microfone ou AudioContext.
    click('#listen')
    page.wait_for_function('position > .1')
    assert ev('requests === 0 && score.notes[0].m === 59 && !session.guide.silent')
    ev('session.guide.audio.currentTime = session.guide.intro + score.notes[8].start + .1')
    page.wait_for_function('$("line").textContent.includes("Vamos")')
    click('#stop')
    # Simula play() pendente para sempre, como em navegadores internos.
    ev("""() => {
      window.nativePlay = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = () => new Promise(() => {});
    }""")
    click('#listen')
    page.wait_for_function('session.guide.silent && position > -1.5')
    ev('() => { HTMLMediaElement.prototype.play = nativePlay; }')
    click('#retrySound')
    page.wait_for_function('!session.guide.silent && session.guide.audio.currentTime > 2')
    click('#stop')
    click('#sing')
    page.wait_for_function('$("status").textContent.includes("bloqueado")')
    assert ev('requests === 1 && !session')

    # A permissão pode chegar depois de Parar.
    ev("""() => {
      window.ctx = new AudioContext();
      window.late = ctx.createMediaStreamDestination();
      navigator.mediaDevices.getUserMedia = () => new Promise(r => window.grant = r);
    }""")
    click('#sing')
    page.wait_for_function('!!window.grant')
    click('#stop')
    ev('grant(late.stream)')
    page.wait_for_function("late.stream.getAudioTracks()[0].readyState === 'ended'")
    assert ev('!session')

    ev("""() => {
      window.osc = ctx.createOscillator();
      window.level = ctx.createGain();
      window.output = ctx.createMediaStreamDestination();
      level.gain.value = .003;
      osc.frequency.value = MUSIC.frequency(59);
      osc.connect(level).connect(output);
      navigator.mediaDevices.getUserMedia = async () => output.stream;
    }""")
    click('#sing')
    # A música já começa no silêncio. O volume está abaixo do limite do piano.
    page.wait_for_function('session.guide && position > .04')
    ev('osc.start()')
    page.wait_for_function('$("pitch").textContent === "Afinou!"')
    assert ev('!$("meter").hidden && !$("meter").querySelector("b").hidden')
    page.wait_for_function('session.judge.stats[0].tuned > .42')
    ev('osc.frequency.value = MUSIC.frequency(57); level.gain.value = .0015')
    page.wait_for_function('$("pitch").textContent.includes("Suba") && $("force").textContent === "Mais força"')
    ev('osc.frequency.value = MUSIC.frequency(66); level.gain.value = .014')
    page.wait_for_function('$("pitch").textContent.includes("Desça") && $("force").textContent === "Suavize"')
    ev('session.guide.audio.currentTime = session.guide.audio.duration - .05')
    page.wait_for_function('$("line").textContent.includes("pontos")')
    assert ev("!session && output.stream.getAudioTracks()[0].readyState === 'ended'")
    assert ev('!$("review").hidden && $("excerpt").textContent.includes("Vamos")')
    click('#listen')
    page.wait_for_function('session.guide && session.guide.audio.currentTime > .05')
    assert ev('$("review").hidden && $("staff").clientWidth > 0')
    click('#stop')
    ev("""() => {
      window.live = ctx.createMediaStreamDestination();
      osc.frequency.value = 440;
      level.connect(live);
      navigator.mediaDevices.getUserMedia = async () => live.stream;
    }""")
    click('#hitsTab')
    click('.pick')
    page.wait_for_selector('#pitchChart')
    for w, h in [(320, 600), (844, 390), (1280, 800), (390, 844)]:
        page.set_viewport_size({'width': w, 'height': h})
        assert ev('document.documentElement.scrollWidth <= innerWidth')
    ev(VOICE)
    click('#tune')
    page.wait_for_function('$("lowest").textContent === "Lá4"')
    assert ev('$("liveNote").textContent === "Lá4" && $("frequency").textContent.includes("440 Hz")')
    page.select_option('#rootNote', '71')
    page.wait_for_function('$("liveHint").textContent.includes("Suba até Si4")')
    ev('osc.frequency.value = MUSIC.frequency(72)')
    page.wait_for_function('$("highest").textContent === "Dó5"')
    assert ev('$("liveHint").textContent.includes("Desça até Si4")')
    y = ev('14 + (chart.top - 69) * chart.row')
    page.locator('#pitchChart').click(position={'x': 30, 'y': y})
    assert ev('$("practiceMode").value === "fixed" && $("rootNote").value === "69"')
    click('#hearNote')
    page.wait_for_function('preview?.voices.size && chart.guide.note === null')
    assert ev('muteUntil > performance.now()')
    page.select_option('#rootNote', '60')
    page.select_option('#practiceMode', 'scale')
    ev('osc.frequency.value = MUSIC.frequency(60)')
    page.wait_for_function('chart.guide.step === 1')
    assert ev('$("targetLabel").textContent.includes("Ré4") && $("lowest").textContent === "Dó4"')
    # Rodada completa: palco inteiro, nota no fim do vídeo e canto salvo como guia.
    # Exercícios não pontuam, não tocam o vídeo e não param quando ele termina.
    assert ev('!show.round && mic && $("tune").textContent === "Desligar microfone"')
    ev('show.clip.command("end")')
    page.wait_for_function('show.clip.state === 0')
    assert ev('mic && !$("result").open')
    click('#tune')
    assert ev('!mic && !$("result").open && $("tune").textContent === "Ativar microfone"')
    page.select_option('#practiceMode', 'free')
    assert ev('$("tune").textContent === "Cantar com nota"')
    ev('() => { live = ctx.createMediaStreamDestination(); level.connect(live); }')
    click('#bigScreen')
    for w, h in [(1920, 1080), (1280, 720), (844, 390), (390, 844)]:
        page.set_viewport_size({'width': w, 'height': h})
        page.wait_for_timeout(120)
        assert ev("""() => ['player', 'pitchChart', 'tune', 'bigScreen'].every(id => {
          const r = $(id).getBoundingClientRect();
          return r.width > 60 && r.height > 30 && r.top >= 0 && r.left >= 0 &&
            r.bottom <= innerHeight + 1 && r.right <= innerWidth + 1;
        }) && $('pitchChart').clientHeight > 110 &&
          $('player').getBoundingClientRect().bottom <= $('pitchChart').getBoundingClientRect().top + 1""")
    click('#tune')
    page.wait_for_function('show.round && show.clip.playing')
    # Ao trocar para um exercício, a gravação para de verdade.
    mode = 'm => { $("practiceMode").value = m; $("practiceMode").dispatchEvent(new Event("change")); }'
    ev('() => { window.recorder = show.take.recorder; }')
    ev(mode, 'scale')
    assert ev('mic && !show.take && recorder.state === "inactive"')
    ev(mode, 'free')
    page.wait_for_function('show.round && show.take.recorder.state === "recording"')
    for m in [68, 70, 72, 73, 75, 73, 72, 70, 68, 65]:
        ev(f'osc.frequency.value = MUSIC.frequency({m})')
        page.wait_for_timeout(700)
    assert ev('!$("scoreBox").hidden && +$("points").textContent > 60 && +$("streak").textContent >= 5')
    page.locator('#pitchChart').click()
    assert ev('chart.guide.mode === "free" && !!show.round')
    ev('show.clip.command("end")')
    page.wait_for_function('$("result").open')
    assert ev("+$('resultTotal').textContent > 60 && !mic && live.stream.getAudioTracks()[0].readyState === 'ended'")
    # O canto fica gravado só nesta tela, para ouvir e baixar.
    page.wait_for_selector('#resultTake audio')
    page.wait_for_function('Number.isFinite(document.querySelector("#resultTake audio").duration)')
    assert ev('document.querySelector("#resultTake audio").duration > 5')
    with page.expect_download() as download:
        click('#resultTake a')
    assert download.value.suggested_filename.startswith('karaoke-')
    assert Path(download.value.path()).stat().st_size > 10_000
    click('#saveGuide')
    assert ev('Guides.load(show.id).length >= 8 && !$("forgetGuide").hidden')
    click('#closeResult')
    click('#bigScreen')
    assert ev('!document.body.classList.contains("theater")')
    page.on('dialog', lambda d: d.accept())
    click('#forgetGuide')
    assert ev('!Guides.load(show.id).length && !show.notes.length')
    click('#backSongs')
    page.wait_for_selector('#library')
    assert ev("!mic && !preview && live.stream.getAudioTracks()[0].readyState === 'ended'")
    ev('osc.stop(); ctx.close()')
    assert page.locator('#takeList audio').count() == 1
    page.reload()
    assert ev('$("takes").hidden && !document.querySelector("#takeList audio")')
    print('Karaokê, guia, permissão, afinação, força e liberação do microfone: OK')


def test_unstable_mic(page):
    """O áudio do celular cai quando o vídeo começa: a música segue e a voz volta."""
    ev, click = page.evaluate, page.click
    page.goto(URL + 'karaoke.html')
    ev("""() => {
      window.ctx = new AudioContext();
      window.osc = ctx.createOscillator();
      window.level = ctx.createGain();
      level.gain.value = .02;
      osc.frequency.value = MUSIC.frequency(68);
      osc.connect(level);
      osc.start();
      window.asked = [];
      navigator.mediaDevices.getUserMedia = async ({ audio }) => {
        asked.push(audio.echoCancellation);
        if (window.refuse) throw new DOMException('Ocupado', 'NotReadableError');
        const out = ctx.createMediaStreamDestination();
        level.connect(out);
        return out.stream;
      };
      // Congela o relógio, como o Android ao trocar a saída de som.
      window.freeze = () => {
        const sound = mic.sound;
        sound.ctx.resume = async () => {};
        return sound.ctx.suspend();
      };
    }""")
    ev(VOICE)
    click('.pick')
    page.wait_for_function('show?.clip.known')
    click('#tune')
    page.wait_for_function('show.round && show.clip.playing')
    assert ev('asked[0] === true && asked.length === 1')
    page.wait_for_timeout(1700)
    ev('() => { window.round = show.round; window.old = mic.sound; }')
    # A primeira tentativa de religar ainda é recusada pelo aparelho.
    ev('() => { window.refuse = true; freeze(); }')
    page.wait_for_function('asked.length === 3')
    ev('() => { window.refuse = false; }')
    page.wait_for_function('mic?.sound?.stream && mic.sound !== old && $("liveStatus").textContent.includes("ligado de novo")')
    assert ev('show.round === round && show.clip.playing && !$("result").open && asked.length === 4')
    # A captura encerrada pelo sistema também volta.
    page.wait_for_timeout(1700)
    ev('() => { window.old = mic.sound; old.stream.getTracks().forEach(t => t.stop()); }')
    page.wait_for_function('mic?.sound?.stream && mic.sound !== old && $("liveStatus").textContent.includes("ligado de novo")')
    before = ev('show.round.voiced')
    for m in [68, 70, 72, 73, 75, 73, 72, 70, 68, 65]:
        ev(f'osc.frequency.value = MUSIC.frequency({m})')
        page.wait_for_timeout(500)
    assert ev('show.round === round && show.round.voiced') > before + 3
    ev('show.clip.command("end")')
    page.wait_for_function('$("result").open')
    assert ev('+$("resultTotal").textContent > 50')
    page.wait_for_function('document.querySelectorAll("#resultTake audio").length === 3')
    click('#closeResult')
    # Aparelho sem conserto: sem culpar a voz e sem parar o vídeo.
    click('#tune')
    page.wait_for_function('show.round && show.clip.playing')
    ev('() => { window.refuse = true; freeze(); }')
    page.wait_for_function('!mic', timeout=15000)
    assert ev('show.clip.playing && !$("result").open && $("liveStatus").textContent.includes("A música continua")')
    assert ev('$("tune").textContent === "Cantar com nota"')
    # E o próximo toque tenta de novo.
    ev('() => { window.refuse = false; }')
    click('#tune')
    page.wait_for_function('show.round && mic?.ready')
    click('#backSongs')
    ev('ctx.close()')
    print('Microfone instável, partes da gravação e nova tentativa: OK')


def test_speaker(page):
    """Sem fone: a música não vale nota, o vídeo abaixa e a voz aparece."""
    ev, click = page.evaluate, page.click
    page.goto(URL + 'karaoke.html')
    ev("""() => {
      window.ctx = new AudioContext();
      window.osc = ctx.createOscillator();
      window.level = ctx.createGain();
      level.gain.value = 0;
      osc.connect(level);
      osc.start();
      // Acordes na caixa de som. O volume do player muda o vazamento.
      window.leak = ctx.createGain();
      const wave = ctx.createPeriodicWave(new Float32Array(6), Float32Array.of(0, 1, .4, .2, .1, .05), { disableNormalization: true });
      const band = [44, 60, 63, 68, 72].map(m => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.setPeriodicWave(wave);
        o.frequency.value = MUSIC.frequency(m);
        g.gain.value = 0;
        o.connect(g).connect(leak);
        o.start();
        return [o, g, m];
      });
      let step = 0;
      setInterval(() => {
        step++;
        for (const [o, g, m] of band) {
          o.frequency.value = MUSIC.frequency(m + [0, -3, 5, -5][(step >> 2) % 4]);
          g.gain.setValueAtTime(1, ctx.currentTime);
          g.gain.setTargetAtTime(.1, ctx.currentTime, .22);
        }
      }, 500);
      window.volume = 100;
      window.loudness = .018;
      addEventListener('message', event => {
        const { info } = JSON.parse(event.data);
        if (info?.volume != null) volume = info.volume;
        leak.gain.value = show?.clip.state === 1 ? loudness * volume / 100 : 0;
      });
      navigator.mediaDevices.getUserMedia = async () => {
        const out = ctx.createMediaStreamDestination();
        level.connect(out);
        leak.connect(out);
        return out.stream;
      };
    }""")
    ev(VOICE)
    click('.pick')
    page.wait_for_function('show?.clip.known')
    # Ninguém canta: a caixa sozinha não pode ganhar nota.
    click('#tune')
    page.wait_for_function('show.round && show.clip.playing')
    page.wait_for_function('volume === 65 && $("liveStatus").textContent.includes("abaixei o vídeo")', timeout=8000)
    page.wait_for_timeout(6000)
    silent = ev('[show.round.voiced, show.round.played]')
    assert silent[0] < .15 * silent[1], silent
    click('#tune')
    assert ev('$("resultTotal").textContent === "—" && $("resultPhrase").textContent.includes("caixa")')
    page.wait_for_function('volume === 100 && !localStorage.getItem(Clip.memory)')
    assert page.locator('#resultTake button').count() <= 1
    # Agora alguém canta por cima da mesma caixa.
    click('#singAgain')
    page.wait_for_function('show.round && show.clip.playing')
    for i, m in enumerate([68, 70, 72, 73, 75, 73, 72, 70, 68, 65, 63, 68] * 2):
        ev(f'() => {{ osc.frequency.value = MUSIC.frequency({m}); level.gain.value = .05; }}')
        page.wait_for_timeout(450)
        ev('level.gain.value = 0')
        page.wait_for_timeout(120)
    heard = ev('[show.round.voiced, show.round.played, show.round.streak, show.finder.voice / show.finder.music]')
    assert heard[0] > .4 * heard[1], heard
    click('#tune')
    assert ev('+$("resultTotal").textContent > 60'), ev('$("resultTotal").textContent')
    page.wait_for_function('volume === 100')
    # Trocar para o treino no meio da rodada também devolve o volume.
    click('#singAgain')
    page.wait_for_function('show.round && volume < 100', timeout=8000)
    assert ev('show.ducker.enough > show.margin'), 'O vídeo pararia de abaixar antes de a voz valer nota.'
    ev('selectGuide("scale", 60)')
    page.wait_for_function('!show.round && volume === 100')
    ev('selectGuide("free")')
    click('#tune')
    click('#closeResult')
    click('#tune')
    page.wait_for_function('show.round')
    click('#tune')
    # Se a página fechar com o vídeo baixo, o volume certo volta na próxima vez.
    ev('localStorage.setItem(Clip.memory, 80)')
    click('#singAgain')
    page.wait_for_function('volume === 80 && !localStorage.getItem(Clip.memory)')
    click('#backSongs')
    ev('ctx.close()')
    print('Caixa de som, volume do vídeo e voz por cima da música: OK')


def test_duet(page):
    """A gravação toca sozinha ou acompanhando o vídeo, no ponto certo."""
    ev, click = page.evaluate, page.click
    page.goto(URL + 'karaoke.html')
    ev("""() => {
      window.ctx = new AudioContext();
      window.osc = ctx.createOscillator();
      window.level = ctx.createGain();
      level.gain.value = .02;
      osc.frequency.value = MUSIC.frequency(68);
      osc.connect(level);
      osc.start();
      navigator.mediaDevices.getUserMedia = async () => {
        const out = ctx.createMediaStreamDestination();
        level.connect(out);
        return out.stream;
      };
    }""")
    ev(VOICE)
    click('.pick')
    page.wait_for_function('show?.clip.known')
    ev('show.clip.seek(30)')
    click('#tune')
    page.wait_for_function('show.round && show.clip.playing')
    page.wait_for_timeout(2500)
    # Volta 10 segundos no meio: a gravação tem dois trechos do vídeo.
    ev('show.clip.seek(20)')
    page.wait_for_timeout(3500)
    click('#tune')
    page.wait_for_selector('#resultTake button')
    marks = ev('show && takes.length && $("resultTake").querySelectorAll("audio").length')
    assert marks == 1
    assert 'Só a voz' in page.inner_text('#resultTake')
    # Com outra música aberta, ele volta sozinho para a certa.
    click('#closeResult')
    click('#backSongs')
    page.locator('.pick').nth(1).click()
    page.wait_for_function('show?.title === "Rolling in the Deep"')
    page.locator('#takeList button').click()
    page.wait_for_function('show.title === "All of Me" && duet && show.clip.state === 1 && !duet.audio.paused')
    assert ev('location.hash === "#all-of-me" && !$("duetBar").hidden && duet.marks.length === 2')
    assert ev('Math.abs(duet.marks[0].clip - 30) < 1 && Math.abs(duet.marks[1].clip - 20) < 1')
    page.wait_for_timeout(1500)
    apart = 'Math.abs(duet.audio.currentTime - duet.find(show.clip.time()) - duet.delay)'
    assert ev(apart) < .12, ev(apart)
    assert ev('duet.ctx.state === "running" && show.clip.ducked')
    # Pausar e avançar pelo vídeo leva a voz junto. Fora do que foi gravado, silêncio.
    ev('show.clip.command("pauseVideo")')
    page.wait_for_function('duet.audio.paused')
    ev('() => { show.clip.seek(21); show.clip.play(); }')
    page.wait_for_function('!duet.audio.paused && duet.audio.currentTime > 2.5')
    page.wait_for_timeout(900)
    assert ev(apart) < .12, ev(apart)
    ev('show.clip.seek(60)')
    page.wait_for_function('duet.audio.paused && show.clip.state === 1')
    click('#duetEarly')
    assert abs(ev('Duet.delay') - .17) < .001
    ev('() => { $("duetMusic").value = 0; $("duetMusic").dispatchEvent(new Event("input")); }')
    click('#duetStop')
    assert ev('!duet && $("duetBar").hidden && !show.clip.ducked')
    page.wait_for_function('show.clip.state === 2')
    # Com o vídeo já no fim, ele volta ao trecho gravado, e não ao começo.
    ev('show.clip.command("end")')
    page.wait_for_function('show.clip.state === 0')
    page.locator('#takeList button').click()
    page.wait_for_function('duet && !duet.audio.paused && show.clip.time() > 29')
    click('#duetStop')
    ev('show.clip.seek(50)')
    page.wait_for_function('show.clip.time() === 50')
    ev('show.clip.command("end")')
    page.wait_for_function('show.clip.state === 0')
    ev('$("repeat").onclick()')
    page.wait_for_function('show.clip.state === 1')
    page.wait_for_timeout(300)
    assert 34 < ev('show.clip.time()') < 40, ev('show.clip.time()')
    ev('$("repeat").onclick()')
    # Cantar de novo durante a audição encerra a audição.
    page.locator('#takeList button').click()
    page.wait_for_function('duet && !duet.audio.paused')
    for w, h in [(320, 600), (390, 844), (844, 390), (1280, 800)]:
        page.set_viewport_size({'width': w, 'height': h})
        assert ev('document.documentElement.scrollWidth <= innerWidth')
    click('#tune')
    page.wait_for_function('!duet && show.round')
    click('#backSongs')
    ev('ctx.close()')
    print('Voz sozinha, voz com a música, pausa, avanço e ajuste de tempo: OK')


def test_lesson(page):
    """O jogo ouve o original e o karaokê e monta as barras sozinho."""
    ev, click = page.evaluate, page.click
    page.goto(URL + 'karaoke.html')
    ev('''() => {
      // Som da guia: voz no centro e acordes nos lados, seguindo o vídeo aberto.
      const tune = [68, 70, 72, 68, 73, 72, 70, 65, 68, 67, 63, 65, 70, 68, 67, 75,
        72, 70, 68, 77, 73, 70, 72, 68, 65, 67, 68, 72, 70, 67, 63, 68, 70, 72, 73, 68,
        65, 67, 70, 72, 68, 70, 73, 72, 67, 65, 63, 68];
      const chords = [[53, 56, 60], [49, 53, 56], [44, 48, 51], [51, 55, 58]];
      window.sheet = tune;
      window.ctx = new AudioContext();
      const out = ctx.createMediaStreamDestination();
      const source = (volume, pan) => {
        const osc = ctx.createOscillator(), gain = ctx.createGain(), side = ctx.createStereoPanner();
        osc.type = 'sawtooth';
        gain.gain.value = 0;
        side.pan.value = pan;
        osc.connect(gain).connect(side).connect(out);
        osc.start();
        return (m, on) => {
          if (on) osc.frequency.setTargetAtTime(MUSIC.frequency(m), ctx.currentTime, .003);
          gain.gain.setTargetAtTime(on ? volume : 0, ctx.currentTime, .008);
        };
      };
      const voice = source(.2, 0), notes = [-.8, .8, .8].map(pan => source(.05, pan));
      const clips = { '450p7goxZqg': [2, 1, 0, true], 'dnASBEzJugI': [4, 1.05, -2, false] };
      setInterval(() => {
        const [intro, pace, shift, sung] = clips[show?.id] ?? [0, 1, 0, false];
        const at = (show?.clip.time() ?? 0) / pace - intro, k = Math.floor(at / .5);
        const playing = show?.clip.state === 1;
        chords[Math.floor(Math.max(0, at) / 2) % 4].forEach((m, i) => notes[i](m + shift, playing));
        voice((tune[k] ?? 60) + shift, playing && sung && tune[k] && at / .5 - k < .85);
        if (playing && at > tune.length / 2 + 1) show.clip.command('end');
      }, 8);
      window.asks = 0;
      navigator.mediaDevices.getDisplayMedia = async () => {
        asks++;
        return new MediaStream(out.stream.getAudioTracks().map(t => t.clone()));
      };
    }''')
    click('.pick')
    page.wait_for_function('show?.clip.known')
    assert ev('!$("lesson").hidden && $("learn").textContent === "Aprender com John Legend"')
    left = ev('tracks.filter(t => !learnedAll(t)).length')
    # Parar no meio devolve tudo ao normal e não guarda nada.
    click('#learn')
    page.wait_for_function('lesson?.listening?.ear?.frames.length > 5')
    click('#learn')
    assert ev('!lesson && !show.official && !Guides.heard("450p7goxZqg") && $("lessonBar").hidden')
    click('#learn')
    page.wait_for_function('show.id === "450p7goxZqg" && show.clip.rate === 1.5 && $("lessonText").textContent.includes("Ouvindo John Legend")')
    page.wait_for_function('!lesson', timeout=50000)
    assert ev('asks') == 2
    assert 'Pronto!' in page.inner_text('#lessonText'), page.inner_text('#lessonText')
    page.wait_for_function('show.official && show.clip.known')
    right = '''([id, intro, pace, shift]) => sheet.filter((m, i) => Guides.learned(id).notes.some(n =>
      n.m === m + shift && Math.abs(n.start - (intro + i / 2) * pace) < .25)).length'''
    for args, least in [(['450p7goxZqg', 2, 1, 0], 42), (['dnASBEzJugI', 4, 1.05, -2], 38)]:
        found = ev(right, args)
        assert found >= least, (args, found, ev('id => Guides.learned(id)', args[0]))
    assert ev('show.id === "dnASBEzJugI" && show.clip.wanted === 1 && show.notes.length >= 40')
    assert ev('$("learn").hidden') and f'({left - 1})' in ev('$("learnAll").textContent')
    # Fica guardado no aparelho, e a música já abre com as barras.
    page.reload()
    page.wait_for_function('show?.official && show.notes.length >= 40')
    assert ev('$("lesson").hidden && !$("forgetGuide").hidden')
    page.once('dialog', lambda d: d.accept())
    click('#forgetGuide')
    assert ev('!show.official && !show.notes.length && !$("lesson").hidden')
    # Recusar a permissão não impede de cantar.
    ev('''() => { navigator.mediaDevices.getDisplayMedia = async () => {
      throw new DOMException('Recusado', 'NotAllowedError'); }; }''')
    click('#learn')
    page.wait_for_function('!lesson && $("lessonText").textContent.includes("Você ainda pode cantar")')
    assert ev('!$("tune").disabled')
    print('Melodia do cantor original, parada, memória e recusa: OK')


if __name__=='__main__':
    with sync_playwright() as engine:
        browser=engine.chromium.launch(executable_path=os.getenv('CHROMIUM') or shutil.which('chromium'))
        page=browser.new_page()
        page.set_default_timeout(5000)
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',serve)
        try:
            test_flow(page)
            test_karaoke(page)
            test_unstable_mic(page)
            test_speaker(page)
            test_duet(page)
            test_lesson(page)
            assert not errors, errors
        finally:
            if errors:
                print(errors)
            browser.close()
