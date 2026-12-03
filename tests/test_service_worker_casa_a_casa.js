/* Service worker: a tela do Casa a Casa abre com a cópia guardada quando o servidor falha ou o sinal trava. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const fonte = fs.readFileSync(path.join(__dirname, '../static/service-worker.js'), 'utf8');
const TELA = 'https://petorlandia.test/sfa/entomologia/casa-a-casa';

const resposta = (status, corpo, extra = {}) => Object.assign({ status, ok: status >= 200 && status < 300, redirected: false, corpo,
  clone() { return resposta(status, corpo, extra); } }, extra);

function ambiente({ rede, guardada, relogioNaHora = false }) {
  const ouvintes = {};
  const guardados = new Map(guardada ? [['/sfa/entomologia/casa-a-casa', guardada]] : []);
  const cache = {
    put: async (chave, valor) => { guardados.set(chave, valor); },
    match: async chave => guardados.get(typeof chave === 'string' ? chave : chave.url) || null,
    addAll: async () => {},
  };
  const contexto = vm.createContext({
    URL, Promise,
    setTimeout: relogioNaHora ? (fn => { Promise.resolve().then(fn); return 1; }) : setTimeout,
    clearTimeout: relogioNaHora ? (() => {}) : clearTimeout,
    self: { addEventListener: (tipo, fn) => { ouvintes[tipo] = fn; }, location: { origin: 'https://petorlandia.test' },
      skipWaiting() {}, clients: { claim() {} }, registration: {} },
    caches: { open: async () => cache, match: async chave => (chave === '/static/offline.html' ? resposta(200, 'offline') : null),
      keys: async () => [], delete: async () => true },
    fetch: rede,
  });
  vm.runInContext(fonte, contexto);
  async function navegar(url = TELA) {
    let respondida;
    const evento = { request: { method: 'GET', url, mode: 'navigate', headers: { get: () => null } },
      respondWith(promessa) { respondida = promessa; } };
    ouvintes.fetch(evento);
    return respondida;
  }
  return { navegar, guardados };
}

(async () => {
  const copia = resposta(200, 'tela guardada');

  // Servidor fora do ar (Heroku reiniciando, erro 500/503): abre a tela guardada em vez da página de erro.
  for (const status of [500, 502, 503, 504]) {
    const a = ambiente({ rede: async () => resposta(status, 'erro'), guardada: copia });
    assert.equal((await a.navegar()).corpo, 'tela guardada', `status ${status}`);
  }
  // Sem cópia guardada, mostra o que o servidor mandou (não esconde o problema).
  const b = ambiente({ rede: async () => resposta(503, 'erro do servidor') });
  assert.equal((await b.navegar()).corpo, 'erro do servidor');

  // Sinal que trava (conexão aberta e nada chega): passado o prazo, abre a cópia guardada.
  const c = ambiente({ rede: () => new Promise(() => {}), guardada: copia, relogioNaHora: true });
  assert.equal((await c.navegar()).corpo, 'tela guardada');
  // Sem cópia, continua esperando a rede (nada melhor para mostrar): a promessa não se resolve pelo prazo.
  let chegou = false;
  const d = ambiente({ rede: () => new Promise(pronto => setTimeout(() => pronto(resposta(200, 'tela nova')), 30)), relogioNaHora: true });
  const pedido = d.navegar().then(r => { chegou = true; return r; });
  assert.equal((await pedido).corpo, 'tela nova');
  assert.ok(chegou);

  // Com rede boa, vem a página do servidor e a cópia é renovada.
  const e = ambiente({ rede: async () => resposta(200, 'tela nova'), guardada: copia });
  assert.equal((await e.navegar()).corpo, 'tela nova');
  await new Promise(pronto => setTimeout(pronto, 5));
  assert.equal(e.guardados.get('/sfa/entomologia/casa-a-casa').corpo, 'tela nova');
  // Erro do servidor não substitui a cópia boa.
  const f = ambiente({ rede: async () => resposta(500, 'erro'), guardada: copia });
  await f.navegar();
  await new Promise(pronto => setTimeout(pronto, 5));
  assert.equal(f.guardados.get('/sfa/entomologia/casa-a-casa').corpo, 'tela guardada');
  // Sessão vencida (redireciona para o login): segue para o login, como antes.
  const g = ambiente({ rede: async () => resposta(200, 'login', { redirected: true }), guardada: copia });
  assert.equal((await g.navegar()).corpo, 'login');
  // Sem rede nenhuma: a cópia, como antes.
  const h = ambiente({ rede: async () => { throw new TypeError('Failed to fetch'); }, guardada: copia });
  assert.equal((await h.navegar()).corpo, 'tela guardada');

  console.log('service_worker_casa_a_casa: servidor fora do ar, sinal travado e rede boa verificados.');
})().catch(erro => { console.error(erro); process.exitCode = 1; });
