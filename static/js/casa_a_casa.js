/* Casa a casa: mapa em branco dos quarteirões, plano do dia, visita imóvel a imóvel, ao vivo e sem internet. */
(function () {
  'use strict';

  const M = window.CasaACasaModel;
  const cfg = JSON.parse(document.getElementById('cac-config').textContent);
  // Os mesmos nomes que o service worker preserva ao trocar de versão.
  const CACHE_APP = 'petorlandia-casa-a-casa-v1';
  const CACHE_DADOS = 'petorlandia-casa-a-casa-dados-v1';
  const FILA = 'cac:fila:v1', ACOES = 'cac:acoes:v1', RECUSADAS = 'cac:recusadas:v1', PREFS = 'cac:prefs:v1', RASCUNHO = 'cac:rascunho:v1';
  // Aceito pelo servidor, mas com algo para a equipe conferir (telefone incompleto, por exemplo).
  const CONFERIR = 'cac:conferir:v1';
  const SOLICITACOES = 'cac:solicitacoes:v1', CATEGORIAS = 'cac:categorias:v1';
  const ZOOM_CASAS = 16.5, ZOOM_NUMEROS = 17.5, ZOOM_ROTULOS = 14.5, ZOOM_RUAS = 15.5;
  const $ = id => document.getElementById(id);

  // ---------------------------------------------------------------- utilidades
  function h(tag, props, ...filhos) {
    const no = document.createElement(tag);
    for (const [chave, valor] of Object.entries(props || {})) {
      if (valor === null || valor === undefined || valor === false) continue;
      if (chave === 'class') no.className = valor;
      else if (chave === 'style') no.style.cssText = valor;
      else if (chave === 'dataset') Object.assign(no.dataset, valor);
      else if (chave.startsWith('on')) no.addEventListener(chave.slice(2), valor);
      else no.setAttribute(chave, valor === true ? '' : valor);
    }
    for (const filho of filhos.flat(3)) {
      if (filho === null || filho === undefined || filho === false) continue;
      no.append(filho.nodeType ? filho : document.createTextNode(String(filho)));
    }
    return no;
  }
  const lerLocal = (chave, padrao) => { try { return JSON.parse(localStorage.getItem(chave)) ?? padrao; } catch (e) { return padrao; } };
  const salvarLocal = (chave, valor) => { try { localStorage.setItem(chave, JSON.stringify(valor)); return true; } catch (e) { return false; } };
  /* Filas guardadas no aparelho (visitas, conclusões, solicitações, recusadas). O localStorage é o mesmo para
     todas as abas abertas: cada mudança relê o que está gravado, para uma aba não apagar o que a outra acabou de
     guardar. Devolve a lista gravada, ou null se o aparelho não deixou gravar (nada muda nesse caso). */
  function mudarGuardado(chave, mudar) {
    const atual = lerLocal(chave, []);
    const nova = mudar(Array.isArray(atual) ? atual : []);
    return salvarLocal(chave, nova) ? nova : null;
  }
  // Dia de hoje em Orlândia (aaaa-mm-dd), qualquer que seja o fuso ou o idioma do aparelho.
  const hojeNoAparelho = () => {
    const partes = Object.fromEntries(new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', year: 'numeric', month: '2-digit', day: '2-digit' })
      .formatToParts(new Date()).map(parte => [parte.type, parte.value]));
    return `${partes.year}-${partes.month}-${partes.day}`;
  };
  const dataBr = iso => iso ? iso.slice(8, 10) + '/' + iso.slice(5, 7) : '';
  const horaBr = iso => { const t = Date.parse(iso || ''); return Number.isFinite(t) ? new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit' }).format(t) : ''; };
  // Data de outro ano leva o ano: o histórico do imóvel atravessa os ciclos.
  const dataComAno = iso => dataBr(iso) + (iso && iso.slice(0, 4) !== hojeNoAparelho().slice(0, 4) ? '/' + iso.slice(0, 4) : '');
  const somarDias = (iso, n) => { const d = new Date(iso + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
  const plural = (n, um, varios) => n + ' ' + (n === 1 ? um : varios);
  const primeiroNome = nome => String(nome || '').trim().split(/\s+/)[0] || 'Sem nome';

  async function guardarCache(chave, dados) {
    try {
      const cache = await caches.open(CACHE_DADOS);
      await cache.put('/__casa-a-casa/' + chave, new Response(JSON.stringify(dados), { headers: { 'Content-Type': 'application/json' } }));
    } catch (e) { /* sem Cache Storage (http ou navegador antigo): segue só com a rede */ }
  }
  async function lerCache(chave) {
    try {
      const cache = await caches.open(CACHE_DADOS);
      const resposta = await cache.match('/__casa-a-casa/' + chave);
      return resposta ? await resposta.json() : null;
    } catch (e) { return null; }
  }

  // ---------------------------------------------------------------- estado
  const S = {
    base: null, blocos: [], porId: new Map(), casaPorId: new Map(),
    planos: [], visitas: new Map(), doDia: new Map(), ultimas: new Map(), agentes: [],
    hoje: hojeNoAparelho(), cursor: 0, revisao: 0, completo: false, csrf: cfg.csrf,
    fila: lerLocal(FILA, []), acoes: lerLocal(ACOES, []), recusadas: lerLocal(RECUSADAS, []), conferir: lerLocal(CONFERIR, []),
    solicitacoes: lerLocal(SOLICITACOES, []), fotosNaMemoria: new Map(), moradores: new Map(), solicitacoesDoImovel: new Map(),
    movendo: null, removidosLocais: new Set(), posicoesAjustadas: new Map(), blocosAjustados: new Map(),
    prefs: Object.assign({ modo: cfg.registra ? 'rua' : 'escritorio', ruas: false, painel: true, vista: null }, lerLocal(PREFS, {})),
    aba: null, blocoAtivo: null, diaPlano: null, responsavelPlano: undefined, planejando: false,
    selecionados: new Set(), marcados: new Set(), salvandoPlano: false, erroPlano: '', agendaMomento: null, agendaPessoa: 'todos', diaAgenda: null, buscaPlano: '', setorPlano: '', filtroCasas: 'todas',
    atividadePlano: 'VI_ROTINA', relatorio: null, relatorioInicio: null, relatorioFim: null,
    relatorioCasas: null, relatorioSemVisita: false, relatorioImprimindo: false,
    aoVivo: false, enviando: false, precisaEntrar: false, pronto: false, novas: new Set(), historicos: new Map(),
    mapa: null, tela: null, poligonos: new Map(), camadaRotulos: null, camadaCasas: null, camadaRuas: null, camadaVias: null, eu: null,
  };
  if (!cfg.registra) S.prefs.modo = 'escritorio';
  const eu = () => cfg.usuario;
  // Tudo o que espera internet para subir: visitas, mudanças de plano, solicitações e tipos de problema novos.
  const pendentesTotal = () => S.fila.length + S.acoes.length + S.solicitacoes.length + lerLocal('cac:categorias:v1', []).filter(c => c.pendente).length;
  /* Celular compartilhado: cada registro guardado leva quem anotou e só sobe com a conta dessa pessoa. Os
     guardados antes desta versão (sem dono) sobem com quem estiver na tela, como sempre. */
  const dono = () => (eu() ? { por: eu().id, por_nome: eu().nome || '' } : {});
  const daMinhaConta = item => !item || item.por === undefined || item.por === null || !eu() || item.por === eu().id;
  const semDono = ({ por, por_nome, ...resto }) => resto;
  const deOutraConta = () => S.fila.concat(S.acoes, S.solicitacoes).filter(item => !daMinhaConta(item));
  // O que esta conta ainda tem para enviar (o de outra conta espera a dona entrar).
  const pendentesMeus = () => Math.max(0, pendentesTotal() - deOutraConta().length);
  /* Tela aberta de um dia para o outro e sem internet: o dia vira pelo relógio do celular (com internet, vale o
     do servidor). Celular com a data errada (o servidor já mostrou a diferença) mantém o dia que veio dele. */
  function virouODia() {
    const agora = hojeNoAparelho();
    if (!S.base || agora <= S.hoje || S.relogioConfere === false) return false;
    S.hoje = agora;
    for (const [chave, v] of S.doDia) if (v.d !== S.hoje) S.doDia.delete(chave);
    S.completo = false;      // a próxima resposta do servidor traz tudo de novo
    return true;
  }
  // Tipos de recipiente da ficha do SISAWEB (1 a 40), vindos do servidor com a página.
  const GRUPOS_RECIPIENTE = cfg.recipientes || [];
  const TIPO_RECIPIENTE = new Map(GRUPOS_RECIPIENTE.flatMap(grupo => grupo.tipos.map(([numero, nome]) => [numero, { g: grupo.g, grupo: grupo.nome, nome }])));
  const codigoDoTipo = t => (TIPO_RECIPIENTE.has(t) ? TIPO_RECIPIENTE.get(t).g : '') + t;
  // Cada agente com uma cor, na ordem da equipe, para o plano no mapa.
  const CORES_AGENTE = ['#1c7ed6', '#d6336c', '#f08c00', '#2f9e44', '#7048e8', '#0c8599', '#e8590c', '#5c940d'];
  const corDoAgente = id => { const posicao = (cfg.equipe || []).findIndex(p => p.id === id); return posicao < 0 ? '#495057' : CORES_AGENTE[posicao % CORES_AGENTE.length]; };
  const nomeDoProduto = id => (M.PRODUTOS.find(p => p.id === id) || { nome: id }).nome;
  const nomeDoControle = r => (M.CONTROLES.find(c => c.id === r.c) || { nome: r.c }).nome.toLowerCase() + (r.p ? ' ' + nomeDoProduto(r.p) : '');
  const nomeDaParte = parte => (cfg.partes && cfg.partes[parte]) || M.NOME_PARTE[parte] || '';
  const nomeDaAtividade = at => (cfg.atividades && cfg.atividades[at]) || '';
  // Acrescentados em campo entram logo depois do seu número (ou no fim da sua rua), na ordem do boletim.
  const casasDe = bloco => bloco.extras && bloco.extras.length ? M.juntarExtras(bloco.casas, bloco.extras) : bloco.casas;
  const emAberto = bloco => M.EM_ABERTO.has(bloco.estado.tipo);
  // Escolhendo quarteirões para um novo agendamento: o toque no mapa marca e desmarca.
  const escolhendo = () => S.planejando && cfg.registra && S.prefs.modo === 'escritorio';
  const nomeDoBloco = bloco => 'Quarteirão ' + bloco.n;
  // Planos em aberto do passe atual (dois quando o quarteirão está dividido em L).
  function planosAbertos(bloco) {
    const abertos = (bloco.planos || []).filter(p => !p.c && p.d <= S.hoje);
    const ultimo = abertos.reduce((maior, p) => (p.d > maior ? p.d : maior), '');
    return abertos.filter(p => p.d === ultimo);
  }
  // O plano de quem está usando o aparelho; sem um seu, o primeiro em aberto.
  function meuPlano(bloco) {
    const abertos = planosAbertos(bloco);
    return abertos.find(p => eu() && p.ri === eu().id) || abertos[0] || null;
  }
  // Imóveis que cabem a quem está na rua: o seu L quando o quarteirão está dividido.
  function casasDoMeuL(bloco) {
    const plano = meuPlano(bloco);
    return plano && plano.pt && eu() && plano.ri === eu().id ? M.casasDoL(bloco, casasDe(bloco), plano.pt) : casasDe(bloco);
  }
  const concluidosLocais = () => new Set(S.acoes.filter(a => a.acao === 'concluir').flatMap(a => a.blocos));

  function avisar(texto, tipo) {
    const aviso = h('div', { class: 'cac-aviso' + (tipo ? ' ' + tipo : '') }, texto);
    $('cac-avisos').append(aviso);
    setTimeout(() => aviso.classList.add('sai'), 3200);
    setTimeout(() => aviso.remove(), 3700);
  }

  function festa() {
    const palco = h('div', { class: 'cac-festa', 'aria-hidden': 'true' });
    const cores = ['#f59f00', '#2f9e44', '#1c7ed6', '#e64980', '#7950f2'];
    for (let i = 0; i < 70; i += 1) {
      palco.append(h('i', { style: `left:${Math.random() * 100}%;background:${cores[i % cores.length]};animation-delay:${Math.random() * 0.7}s;width:${6 + Math.random() * 7}px;height:${8 + Math.random() * 9}px` }));
    }
    document.body.append(palco);
    setTimeout(() => palco.remove(), 3400);
    if (navigator.vibrate) navigator.vibrate([40, 60, 40, 60, 120]);
  }

  // ---------------------------------------------------------------- dados
  function prepararBase(base) {
    S.base = base;
    S.vias = base.vias && base.vias.pontos ? base.vias : { nomes: [], pontos: [] };
    S.porId.clear(); S.casaPorId.clear();
    S.blocos = base.blocos.map((bloco, posicao) => {
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const poligono of bloco.g) for (const [x, y] of poligono[0]) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
      const pronto = Object.assign({}, bloco, { posicao, casas: [], extras: [], caixa: [x0, y0, x1, y1], estado: null });
      S.porId.set(bloco.id, pronto);
      return pronto;
    });
    for (const [id, x, y, rua, n, cp, posicao] of base.imoveis) {
      const bloco = S.porId.get(S.blocosAjustados.get(id)) || S.blocos[posicao];
      // Excluído ou com o local ajustado neste aparelho: vale o que foi feito aqui até a base nova chegar.
      if (!bloco || S.removidosLocais.has(id)) continue;
      const ajustado = S.posicoesAjustadas.get(id);
      const casa = { id, x: ajustado ? ajustado[1] : x, y: ajustado ? ajustado[0] : y, rua: base.ruas[rua] || '', n, cp, bloco };
      bloco.casas.push(casa);
      S.casaPorId.set(id, casa);
    }
    // Base nova (endereço acrescentado, ajustado ou excluído): o quarteirão aberto no painel passa a ser o novo.
    if (S.blocoAtivo) S.blocoAtivo = S.porId.get(S.blocoAtivo.id) || null;
  }

  async function carregarBase() {
    const guardada = await lerCache('base');
    try {
      const cabecalhos = { Accept: 'application/json' };
      if (guardada) cabecalhos['If-None-Match'] = '"cac-' + guardada.versao + '"';
      const resposta = await fetch(cfg.urls.base, { credentials: 'same-origin', headers: cabecalhos });
      if (resposta.status === 304 && guardada) return guardada;
      if (resposta.ok && !resposta.redirected && (resposta.headers.get('Content-Type') || '').includes('json')) {
        const dados = await resposta.json();
        guardarCache('base', dados);
        return dados;
      }
    } catch (e) { /* sem rede: usa a que está no aparelho */ }
    return guardada;
  }

  /* Na rua o sinal vai e volta: uma conexão que fica pendurada seguraria o envio (e o "Enviando…") por
     minutos. Passado o prazo, desiste; o que estava guardado continua guardado e vai na próxima volta. */
  async function buscarComPrazo(url, opcoes, prazo, ler) {
    const controle = typeof AbortController === 'function' ? new AbortController() : null;
    const relogio = controle ? setTimeout(() => controle.abort(), prazo) : null;
    try {
      const resposta = await fetch(url, controle ? Object.assign({}, opcoes, { signal: controle.signal }) : opcoes);
      return await ler(resposta);
    } catch (erro) {
      if (erro && erro.name === 'AbortError') throw new Error('A internet está lenta demais agora. O que foi anotado continua guardado neste aparelho.');
      throw erro;
    } finally {
      clearTimeout(relogio);
    }
  }

  async function pedir(url, corpo, repetir = true) {
    const opcoes = { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } };
    if (corpo) {
      opcoes.method = 'POST';
      // A página oculta o Referer por privacidade. Em HTTPS, CSRFProtect exige
      // a origem do formulário; envie-a só para este mesmo site, nunca a terceiros.
      opcoes.referrerPolicy = 'same-origin';
      opcoes.headers['Content-Type'] = 'application/json';
      opcoes.headers['X-CSRFToken'] = S.csrf;
      opcoes.body = JSON.stringify(corpo);
    }
    const [resposta, json, dados] = await buscarComPrazo(url, opcoes, corpo ? 45000 : 25000, async resposta => {
      const json = (resposta.headers.get('Content-Type') || '').includes('json');
      if (resposta.redirected || [401, 403, 404].includes(resposta.status)) return [resposta, json, null];
      return [resposta, json, json ? await resposta.json() : null];
    });
    if (resposta.redirected || [401, 403, 404].includes(resposta.status)) { const erro = new Error('Entre de novo para continuar.'); erro.sessao = true; throw erro; }
    const csrfRecusado = resposta.status === 400 && (!json || (dados &&
      (dados.error === 'CSRF token missing or invalid' || (dados.errors && dados.errors.csrf_token))));
    if (corpo && csrfRecusado && repetir) {
      // Token de formulário vencido (a tela ficou aberta ou veio do aparelho): pega um novo e repete uma vez.
      const estado = await pedir(cfg.urls.estado + (cfg.urls.estado.includes('?') ? '&' : '?') + 'desde=' + S.cursor);
      S.csrf = estado.csrf || S.csrf;
      return pedir(url, corpo, false);
    }
    if (!resposta.ok || !dados) {
      const erro = new Error(csrfRecusado ? 'Não foi possível renovar a sessão. Sua seleção e as visitas foram preservadas. Tente salvar novamente.'
        : (dados && (dados.erro || dados.message)) || 'O servidor não respondeu como esperado.');
      erro.conflito = resposta.status === 409;
      erro.status = resposta.status;
      // O servidor leu e recusou o pedido (dado inválido): repetir igual não adianta.
      erro.recusado = !csrfRecusado && [400, 422].includes(resposta.status);
      throw erro;
    }
    return dados;
  }

  function aplicarEstado(dados) {
    if (dados.csrf) S.csrf = dados.csrf;
    // Relógio do celular conferido com o do servidor: sem internet, é ele que diz o dia das visitas. Vale o
    // mesmo dia ou a mesma hora (com folga): perto da meia-noite um dos dois pode diferir por segundos.
    const agoraNoServidor = Date.parse(dados.agora || '');
    if (Number.isFinite(agoraNoServidor) && dados.hoje && !dados.guardado) {
      S.relogioConfere = dados.hoje === hojeNoAparelho() || Math.abs(agoraNoServidor - Date.now()) < 2 * 3600 * 1000;
    }
    if (dados.revisao < S.revisao) return false;
    if (dados.revisao > S.revisao) {
      S.revisao = dados.revisao;
      S.historicos.clear();
      S.novas.clear();
    }
    const mudouDia = dados.hoje && dados.hoje !== S.hoje;
    if (dados.hoje) S.hoje = dados.hoje;
    const assinatura = JSON.stringify(dados.planos);
    let mudou = assinatura !== S.assinaturaPlanos || mudouDia;
    S.assinaturaPlanos = assinatura;
    S.planos = dados.planos || [];
    S.agentes = dados.agentes || [];
    if (!dados.parcial) {
      S.visitas = new Map(); S.doDia = new Map();
      mudou = true;
    }
    for (const v of dados.visitas || []) {
      const anterior = S.visitas.get(v.m);
      S.visitas.set(v.m, M.maisRecente(anterior, v));
      if (v.d === S.hoje) S.doDia.set(v.i, v);
      if (dados.parcial && (!eu() || v.ai !== eu().id)) S.novas.add(v.m);
      mudou = true;
    }
    if (mudouDia) for (const [chave, v] of S.doDia) if (v.d !== S.hoje) S.doDia.delete(chave);
    S.cursor = Math.max(S.cursor, dados.cursor || 0);
    S.completo = !mudouDia;
    if (!dados.parcial || (dados.visitas || []).length || mudou) {
      guardarCache('estado', { hoje: S.hoje, cursor: S.cursor, revisao: S.revisao, planos: S.planos, agentes: S.agentes, visitas: Array.from(S.visitas.values()) });
    }
    if (S.base && dados.versao_base && dados.versao_base !== S.base.versao && !S.recarregandoBase) {
      S.recarregandoBase = true;
      carregarBase().then(base => { if (base && base.versao !== S.base.versao) { prepararBase(base); montarQuarteiroes(); recalcular(); desenhar(); } }).finally(() => { S.recarregandoBase = false; });
    }
    return mudou;
  }

  function recalcular() {
    const daFila = S.fila.map(visita => M.comoRegistro(visita, eu()));
    S.ultimas = M.juntarVisitas(S.visitas.values(), daFila);
    for (const bloco of S.blocos) bloco.extras = [];
    // Endereço acrescentado e depois excluído: as visitas antigas não o trazem de volta ao mapa.
    const removidos = new Set([...(S.base && S.base.removidos || []), ...S.removidosLocais]);
    for (const v of S.ultimas.values()) {
      if (S.casaPorId.has(v.m) || removidos.has(v.m)) continue;
      const bloco = S.porId.get(v.b);
      const ajustado = S.posicoesAjustadas.get(v.m);
      if (bloco) bloco.extras.push({ id: v.m, x: ajustado ? ajustado[1] : v.lo ?? bloco.c[0], y: ajustado ? ajustado[0] : v.la ?? bloco.c[1], rua: v.lg || 'Imóvel acrescentado', n: v.n || 's/n', cp: v.cp || '', bloco, extra: true });
    }
    const planos = new Map();
    for (const plano of S.planos) { if (!planos.has(plano.b)) planos.set(plano.b, []); planos.get(plano.b).push(plano); }
    const agora = new Date().toISOString();
    for (const id of concluidosLocais()) {
      const original = planos.get(id) || [];
      const abertos = original.filter(p => !p.c && p.d <= S.hoje), meus = abertos.filter(p => eu() && p.ri === eu().id);
      // Dividido em L, a conclusão guardada no aparelho fecha só o L de quem concluiu (como o servidor faz).
      const fecha = meus.length && abertos.length > 1 ? new Set(meus) : new Set(abertos);
      const lista = original.map(p => (fecha.has(p) ? Object.assign({}, p, { c: agora, local: true }) : p));
      if (!lista.some(p => p.c && M.dia(p.c) === M.dia(agora))) lista.push({ b: id, d: S.hoje, c: agora, ri: eu() && eu().id, r: eu() ? eu().nome : '', local: true });
      planos.set(id, lista);
    }
    const filaDe = new Map();
    for (const visita of S.fila) { if (!filaDe.has(visita.bloco)) filaDe.set(visita.bloco, []); filaDe.get(visita.bloco).push(visita); }
    for (const bloco of S.blocos) {
      bloco.planos = M.contarFila(planos.get(bloco.id) || [], filaDe.get(bloco.id) || []);
      bloco.estado = M.estadoDoBloco(bloco.planos, casasDe(bloco), S.ultimas, S.hoje, S.base.janela_dias);
    }
  }

  // ---------------------------------------------------------------- envio e atualização
  /* Registro recusado pelo servidor: como uma ficha de papel devolvida, continua guardado no aparelho até a
     pessoa decidir (tentar de novo ou descartar, com confirmação). */
  function guardarRecusadas(itens) {
    const lista = mudarGuardado(RECUSADAS, atuais => atuais.concat(itens.map(item => Object.assign({ em: new Date().toISOString() }, item))));
    if (lista) S.recusadas = lista;
    return Boolean(lista);
  }

  function descreverRecusada(r) {
    const endereco = (rua, n, cp) => `${rua || 'imóvel'}, ${n || 's/n'}${cp ? ' ' + cp : ''}`;
    if (r.visita) {
      const v = r.visita, s = M.POR_ID[v.situacao];
      return `Visita em ${endereco(v.logradouro, v.numero, v.complemento)} (${dataBr(v.data)}${s ? ' · ' + s.nome : ''})`;
    }
    if (r.solicitacao) return `Solicitação “${r.solicitacao.categoria_nome || 'sem tipo'}” em ${endereco(r.solicitacao.logradouro, r.solicitacao.numero, r.solicitacao.complemento)}`;
    if (r.acao) return `Conclusão do ${(r.acao.blocos || []).map(id => (S.porId.get(id) ? nomeDoBloco(S.porId.get(id)).toLowerCase() : 'quarteirão ' + id)).join(', ')}`;
    if (r.categoria) return `Tipo de problema “${r.categoria.nome}”`;
    return 'Registro';
  }

  // Tira das recusadas exatamente os itens informados (outra aba pode ter acrescentado outros).
  function tirarRecusadas(itens) {
    const chaves = new Set(itens.map(item => JSON.stringify(item)));
    const lista = mudarGuardado(RECUSADAS, atuais => atuais.filter(item => !chaves.has(JSON.stringify(item))));
    if (lista) S.recusadas = lista;
    return Boolean(lista);
  }

  function reenviarRecusadas() {
    const lista = lerLocal(RECUSADAS, []);
    if (!lista.length) return;
    const juntar = (chave, novos) => !novos.length || mudarGuardado(chave, atuais => atuais.concat(novos.filter(n => !atuais.some(a => (a.uuid && a.uuid === n.uuid) || JSON.stringify(a) === JSON.stringify(n)))));
    // Volta para a fila antes de sair das recusadas: faltando espaço no meio, fica repetido, nunca perdido.
    const voltou = juntar(FILA, lista.filter(r => r.visita).map(r => r.visita))
      && juntar(ACOES, lista.filter(r => r.acao).map(r => r.acao))
      && juntar(SOLICITACOES, lista.filter(r => r.solicitacao).map(r => r.solicitacao));
    if (!voltou) { avisar('Não foi possível devolver para a fila: o aparelho está sem espaço.', 'ruim'); return; }
    for (const r of lista) if (r.categoria) guardarCategoria(Object.assign({}, r.categoria, { pendente: true }));
    tirarRecusadas(lista);
    S.fila = lerLocal(FILA, []); S.acoes = lerLocal(ACOES, []); S.solicitacoes = lerLocal(SOLICITACOES, []);
    recalcular(); desenhar();
    ciclo();
  }

  function descartarRecusadas() {
    const lista = lerLocal(RECUSADAS, []);
    if (!lista.length) { S.recusadas = []; desenharConexao(); return; }
    const nomes = lista.slice(0, 8).map(r => '• ' + descreverRecusada(r)).join('\n') + (lista.length > 8 ? `\n… e mais ${lista.length - 8}` : '');
    if (!window.confirm(`Descartar ${plural(lista.length, 'registro recusado', 'registros recusados')}? Eles saem deste aparelho e não vão para o servidor.\n\n${nomes}\n\nIsso não pode ser desfeito.`)) return;
    if (!tirarRecusadas(lista)) return;
    for (const r of lista) if (r.solicitacao && r.solicitacao.foto) apagarFoto(r.solicitacao.uuid);
    desenharConexao();
  }

  async function enviarPendentes() {
    if (!cfg.registra || S.enviando || !pendentesMeus()) return;
    S.enviando = true;
    desenharConexao();
    try {
      for (;;) {
        S.fila = lerLocal(FILA, []);  // o que outra aba aberta guardou também sobe
        // O imóvel novo espera a pessoa escolher o lugar dele no mapa: a visita já sobe com o local certo.
        const lote = S.fila.filter(visita => !esperandoLocal(visita) && daMinhaConta(visita)).slice(0, S.tamanhoLote || 100);
        if (!lote.length) break;
        S.lote = new Set(lote.map(visita => visita.uuid));
        let resposta;
        try {
          resposta = await pedir(cfg.urls.visitas, { visitas: lote.map(semDono) });
        } catch (erro) {
          // Lote grande demais para o servidor (muitas observações longas): manda em partes menores.
          if (erro.status === 413 && lote.length > 1) { S.tamanhoLote = Math.ceil(lote.length / 2); continue; }
          throw erro;
        }
        const aceitas = new Set(resposta.aceitas || []);
        const recusadas = new Map((resposta.recusadas || []).map(r => [r.uuid, r.motivo]));
        if ((resposta.avisos || []).length) {
          const conferir = mudarGuardado(CONFERIR, atuais => atuais.concat(resposta.avisos.map(a => a.motivo)
            .filter(texto => texto && !atuais.includes(texto))).slice(-30));
          if (conferir) S.conferir = conferir;
        }
        // Moradores das visitas aceitas passam para a lista guardada do imóvel (vale sem internet depois).
        for (const visita of lote) {
          if (!aceitas.has(visita.uuid) || !(visita.moradores || visita.moradores_removidos) || !S.moradores.has(visita.imovel)) continue;
          S.moradores.set(visita.imovel, M.moradoresDoImovel(S.moradores.get(visita.imovel), [visita], visita.imovel).map(({ pendente, ...m }) => m));
        }
        // A recusada só sai da fila depois de guardada entre as recusadas: nunca fica sem estar em lugar nenhum.
        const tirar = new Set(aceitas);
        const novasRecusadas = lote.filter(visita => recusadas.has(visita.uuid)).map(visita => ({ visita, motivo: recusadas.get(visita.uuid) }));
        if (novasRecusadas.length && guardarRecusadas(novasRecusadas)) for (const uuid of recusadas.keys()) tirar.add(uuid);
        S.fila = mudarGuardado(FILA, fila => fila.filter(visita => !tirar.has(visita.uuid))) || S.fila.filter(visita => !tirar.has(visita.uuid));
        S.lote = null;
        if (!tirar.size) break;
      }
      // Concluir só depois da visita que espera o local: no servidor, ela chegaria com o quarteirão fechado.
      while (!S.fila.some(esperandoLocal)) {
        S.acoes = lerLocal(ACOES, []);
        const acao = S.acoes.find(daMinhaConta);
        if (!acao) break;
        try {
          await pedir(cfg.urls.plano, semDono(acao));
        } catch (erro) {
          // Recusada (quarteirão que saiu da malha, por exemplo): fica guardada à parte, para a pessoa ver, e
          // não segura as outras conclusões nem as solicitações que vêm depois.
          if (!erro.recusado || !guardarRecusadas([{ acao, motivo: erro.message }])) throw erro;
        }
        const chave = JSON.stringify(acao);
        S.acoes = mudarGuardado(ACOES, lista => { const i = lista.findIndex(a => JSON.stringify(a) === chave); return i < 0 ? lista : lista.filter((_, j) => j !== i); }) || S.acoes.slice(1);
      }
      // Tipos de problema criados sem internet sobem antes das solicitações que os usam.
      for (const tipo of lerLocal(CATEGORIAS, []).filter(c => c.pendente)) {
        if (!cfg.urls.categorias) break;
        let resposta;
        try {
          resposta = await pedir(cfg.urls.categorias, { nome: tipo.nome, chave: tipo.chave });
        } catch (erro) {
          if (!erro.recusado || !guardarRecusadas([{ categoria: tipo, motivo: erro.message }])) throw erro;
          guardarCategoria({ chave: tipo.chave, manter: false });
          continue;
        }
        confirmarCategoria(tipo, resposta.categoria);
      }
      while (cfg.urls.solicitacao) {
        S.solicitacoes = lerLocal(SOLICITACOES, []);
        const registro = S.solicitacoes.find(daMinhaConta);
        if (!registro) break;
        const resultado = await enviarSolicitacao(registro);
        if (resultado.repetir) break;
        // Recusada: fica guardada com a foto, para tentar de novo ou a pessoa decidir.
        if (resultado.motivo && !guardarRecusadas([{ solicitacao: registro, motivo: resultado.motivo }])) break;
        S.solicitacoes = mudarGuardado(SOLICITACOES, lista => lista.filter(r => r.uuid !== registro.uuid)) || S.solicitacoes.filter(r => r.uuid !== registro.uuid);
        if (!resultado.motivo) apagarFoto(registro.uuid);
      }
      S.precisaEntrar = false;
    } catch (erro) {
      if (erro.sessao) S.precisaEntrar = true;
    } finally {
      S.enviando = false; S.lote = null;
    }
  }

  async function atualizar() {
    try {
      const sufixo = S.completo && S.cursor
        ? (cfg.urls.estado.includes('?') ? '&' : '?') + 'desde=' + S.cursor + '&revisao=' + S.revisao : '';
      const mudou = aplicarEstado(await pedir(cfg.urls.estado + sufixo));
      S.aoVivo = true; S.precisaEntrar = false;
      if (mudou) { recalcular(); desenhar(); }
    } catch (erro) {
      S.aoVivo = false;
      if (erro.sessao) S.precisaEntrar = true;
    }
  }

  /* Chamado pelo relógio, pela volta do sinal, pelo retorno à tela e por "Enviar agora". Chamado no meio de
     outro, não começa um segundo (cada um deixaria o seu relógio e o celular consultaria o servidor cada vez
     mais vezes): marca para rodar de novo assim que o atual terminar. */
  async function ciclo() {
    if (S.semBase) return;
    if (S.ciclando) { S.cicloDeNovo = true; return; }
    S.ciclando = true;
    clearTimeout(S.relogio);
    try {
      if ((!S.aoVivo || !navigator.onLine) && virouODia()) { recalcular(); desenhar(); }
      if (navigator.onLine) {
        const tinha = pendentesMeus();
        await enviarPendentes();
        await atualizar();
        if (tinha && !pendentesMeus() && S.aoVivo) {
          if (S.ficouFora) avisar(`${plural(tinha, 'registro enviado', 'registros enviados')} para a equipe ✔`, 'bom');
          S.ficouFora = false;
          recalcular(); desenhar();
        }
      } else {
        S.aoVivo = false;
      }
      if (!S.aoVivo && pendentesMeus()) S.ficouFora = true;
      desenharConexao();
    } finally {
      S.ciclando = false;
      clearTimeout(S.relogio);
      const deNovo = S.cicloDeNovo;
      S.cicloDeNovo = false;
      S.relogio = setTimeout(ciclo, deNovo ? 0 : (document.hidden ? 45000 : (S.aoVivo ? 8000 : 15000)));
    }
  }

  // ---------------------------------------------------------------- mapa
  function iniciarMapa() {
    S.mapa = L.map('cac-mapa', { preferCanvas: true, zoomControl: false, attributionControl: false, minZoom: 12, maxZoom: 21, zoomSnap: 0.5, zoomDelta: 0.5 });
    L.control.zoom({ position: 'bottomright', zoomInTitle: 'Aproximar', zoomOutTitle: 'Afastar' }).addTo(S.mapa);
    S.tela = L.canvas({ padding: 0.4 });
    S.camadaQuarteiroes = L.layerGroup().addTo(S.mapa);
    S.camadaVias = L.layerGroup().addTo(S.mapa);
    S.camadaDivisoes = L.layerGroup().addTo(S.mapa);
    S.camadaCasas = L.layerGroup().addTo(S.mapa);
    S.camadaRotulos = L.layerGroup().addTo(S.mapa);
    instalarToqueDasCasas();
    S.mapa.on('moveend', () => {
      const centro = S.mapa.getCenter();
      S.prefs.vista = [centro.lat, centro.lng, S.mapa.getZoom()];
      salvarLocal(PREFS, S.prefs);
      desenharDetalhes();
    });
  }

  /* Toque nas casas. Antes cada número tinha o próprio clique e falhava de vez em quando: o mapa refaz os
     números a cada atualização da equipe (~8 s) e a cada arrasto, um dedo que treme 3 px já virava arrasto
     para o Leaflet e o ponto pequeno, errado por pouco, abria o quarteirão. Agora o mapa inteiro ouve o
     dedo: toque curto que andou até 14 px abre a casa cujo número está sob o dedo ou, não havendo, a mais
     próxima a até 26 px. Segurar um endereço acrescentado em campo continua abrindo o ajuste do local. */
  const RAIO_TOQUE = 26, TREMOR_TOQUE = 14, TOQUE_LONGO = 650;
  // Segurar a casa para arrastar: mais que um toque demorado (que até ~1 s ainda abre a ficha).
  const SEGURAR_MS = 1000, SEGURAR_ANDROID_MS = 450;

  function casaNoPonto(x, y) {
    if (!S.mapa || S.movendo || !S.alvosCasas || !S.alvosCasas.length) return null;
    // Na agenda o toque é no quarteirão; as casas voltam a responder ao abrir um deles.
    if (S.prefs.modo === 'escritorio' && (S.planejando || S.aba === 'plano')) return null;
    const caixa = S.mapa.getContainer().getBoundingClientRect();
    let melhor = null, menor = Infinity;
    for (const alvo of S.alvosCasas) {
      if (alvo.no && alvo.no.isConnected) {
        const r = alvo.no.firstElementChild.getBoundingClientRect();
        if (x >= r.left - 3 && x <= r.right + 3 && y >= r.top - 3 && y <= r.bottom + 3) {
          const d = Math.hypot(x - (r.left + r.right) / 2, y - (r.top + r.bottom) / 2) - 1000;  // dentro do número vence
          if (d < menor) { menor = d; melhor = alvo; }
          continue;
        }
      }
      const p = S.mapa.latLngToContainerPoint(alvo.lugar);
      const d = Math.hypot(x - caixa.left - p.x, y - caixa.top - p.y);
      if (d <= RAIO_TOQUE && d < menor) { menor = d; melhor = alvo; }
    }
    return melhor;
  }

  // Números empilhados no mesmo ponto (casa, fundos, lado...): o toque pergunta qual, em vez de abrir um
  // deles ao acaso. Números só vizinhos continuam abrindo direto o que está sob o dedo.
  const EMPILHADOS_PX = 10;
  function empilhadas(alvo) {
    if (!alvo || !alvo.no || !alvo.no.isConnected) return [alvo];
    const centro = no => { const r = no.firstElementChild.getBoundingClientRect(); return [(r.left + r.right) / 2, (r.top + r.bottom) / 2]; };
    const [cx, cy] = centro(alvo.no);
    return S.alvosCasas.filter(outro => outro === alvo || (outro.no && outro.no.isConnected
      && Math.hypot(centro(outro.no)[0] - cx, centro(outro.no)[1] - cy) <= EMPILHADOS_PX));
  }

  function marcarTocada(alvo) {
    if (!alvo.no || !alvo.no.isConnected) return;
    alvo.no.classList.add('tocada');
    setTimeout(() => alvo.no.classList.remove('tocada'), 350);
  }

  function soltarDedo() {
    const toque = S.toque;
    if (toque) clearTimeout(toque.relogio);
    S.toque = null;
    if (toque && toque.redesenhar) desenharDetalhes();
  }

  function instalarToqueDasCasas() {
    const area = S.mapa.getContainer();
    S.engolirCliqueAte = 0;
    area.addEventListener('pointerdown', evento => {
      if (evento.button > 0) return;
      // Marcas e balões por cima do mapa (Prefeitura integrada) têm o próprio toque.
      if (evento.target.closest && evento.target.closest('.cac-pi-marca, .leaflet-popup')) return;
      if (S.toque) { S.toque.varios = true; clearTimeout(S.toque.relogio); return; }  // pinça: não é toque em casa
      const toque = S.toque = { id: evento.pointerId, x: evento.clientX, y: evento.clientY, t: Date.now(), varios: false, andou: false, longo: false };
      // Segurar a casa (dedo ou mouse parado) faz o número crescer para arrastar. Não depende do menu do
      // navegador: o iPhone não manda contextmenu no toque longo.
      if (cfg.registra && cfg.urls.mover_imovel) toque.relogio = setTimeout(() => {
        if (S.toque === toque && !toque.andou && !toque.varios) segurarCasa(toque.x, toque.y);
      }, SEGURAR_MS);
    }, true);
    area.addEventListener('pointermove', evento => {
      const toque = S.toque;
      if (toque && toque.id === evento.pointerId && Math.hypot(evento.clientX - toque.x, evento.clientY - toque.y) > TREMOR_TOQUE) { toque.andou = true; clearTimeout(toque.relogio); }
      if (!toque && evento.pointerType === 'mouse') area.classList.toggle('cac-sobre-casa', !!casaNoPonto(evento.clientX, evento.clientY));
    }, true);
    area.addEventListener('pointerup', evento => {
      const toque = S.toque;
      if (!toque) return;
      if (toque.id !== evento.pointerId) return;
      // Soltou depois de segurar: o clique que o navegador manda em seguida não pode abrir nada.
      if (toque.longo) S.engolirCliqueAte = Date.now() + 450;
      const valeu = !toque.varios && !toque.andou && !toque.longo && Date.now() - toque.t < TOQUE_LONGO * 1.6;
      const alvo = valeu ? casaNoPonto(toque.x, toque.y) : null;
      soltarDedo();
      if (!alvo) return;
      // O clique que o navegador manda logo depois não pode abrir também o quarteirão nem dar zoom.
      S.engolirCliqueAte = Date.now() + 450;
      marcarTocada(alvo);
      const juntas = empilhadas(alvo);
      if (juntas.length > 1) escolherCasa(juntas.map(a => a.casa));
      else abrirCasa(alvo.casa);
    }, true);
    // O Android pode cancelar o toque longo (pointercancel) em vez de mandar o menu: se o dedo estava parado
    // em cima de uma casa por meio segundo, é o "segurar".
    area.addEventListener('pointercancel', evento => {
      const toque = S.toque;
      const segurou = toque && toque.id === evento.pointerId && !toque.longo && !toque.andou && !toque.varios
        && Date.now() - toque.t >= SEGURAR_ANDROID_MS;
      if (segurou) segurarCasa(toque.x, toque.y);
      soltarDedo();
    }, true);
    // Solto fora do mapa (painel, ficha que abriu): sem isto o mapa ficaria esperando o dedo sair.
    for (const tipo of ['pointerup', 'pointercancel']) {
      window.addEventListener(tipo, evento => {
        if (S.toque && S.toque.id === evento.pointerId && !area.contains(evento.target)) soltarDedo();
      });
    }
    // Na página toda: a ficha abre no soltar do dedo e o clique seguinte cairia no fundo dela, fechando-a.
    window.addEventListener('click', evento => {
      if (Date.now() < S.engolirCliqueAte) { S.engolirCliqueAte = 0; evento.stopPropagation(); evento.preventDefault(); }
    }, true);
    // Segurar a casa: o número cresce para arrastar até o lugar (e o quarteirão) certo.
    function segurarCasa(x, y) {
      if (S.toque && S.toque.longo) return true;  // o relógio e o menu do Android chegam juntos
      const alvo = casaNoPonto(x, y);
      const ajustaveis = alvo ? empilhadas(alvo).map(a => a.casa).filter(podeAjustar) : [];
      if (!ajustaveis.length) return false;
      if (S.toque) { S.toque.longo = true; clearTimeout(S.toque.relogio); }
      if (ajustaveis.length > 1) escolherCasa(ajustaveis, iniciarMover, 'Arrastar qual imóvel?');
      else iniciarMover(ajustaveis[0]);
      return true;
    }
    // O toque longo do Android (~0,5 s) e o botão direito do computador chegam como contextmenu: seguram
    // na hora, como em qualquer app do Android. Sem esse evento (iPhone), vale o relógio (SEGURAR_MS).
    area.addEventListener('contextmenu', evento => {
      if (S.toque && S.toque.longo) { evento.preventDefault(); return; }
      if (segurarCasa(evento.clientX, evento.clientY)) evento.preventDefault();
    }, true);
  }

  function verCidade() {
    const caixas = S.blocos.map(b => b.caixa);
    if (!caixas.length) { S.mapa.setView([-20.72, -47.88], 14); return; }
    S.mapa.fitBounds([[Math.min(...caixas.map(c => c[1])), Math.min(...caixas.map(c => c[0]))], [Math.max(...caixas.map(c => c[3])), Math.max(...caixas.map(c => c[2]))]], { padding: [12, 12] });
  }

  // A cor diz sempre a situação (o que já aconteceu, o que é de agora, o que está por vir), nos dois
  // modos; quem vai fazer aparece no nome dentro do quarteirão.
  function estiloDoBloco(bloco) {
    const tipo = bloco.estado ? bloco.estado.tipo : 'livre', cores = M.BLOCOS[tipo];
    const selecionado = escolhendo() && S.selecionados.has(bloco.id);
    const ativo = S.blocoAtivo === bloco || selecionado;
    return {
      renderer: S.tela, color: ativo ? '#0b6568' : cores.borda, weight: ativo ? 4 : (M.EM_ABERTO.has(tipo) || cores.tracejado || tipo === 'concluido' ? 2.5 : 1),
      fillColor: selecionado ? '#63e6be' : cores.fundo, fillOpacity: S.prefs.ruas ? 0.55 : 1, dashArray: selecionado ? '5 3' : cores.tracejado ? '8 5' : null,
    };
  }

  // Embaixo do número no mapa: quando foi, quanto falta ou para quando está marcado (curto, para caber).
  function situacaoNoRotulo(bloco) {
    const { tipo, plano, prog, futuro, ultimaData } = bloco.estado;
    const conta = prog.total ? `${prog.feitas}/${prog.total}` : '';
    const agora = tipo === 'atrasado' ? `⚠ ${dataBr(plano.d)}`
      : tipo === 'planejado' ? ['Hoje', conta].filter(Boolean).join(' · ')
      : tipo === 'andamento' ? [plano.d < S.hoje ? '⚠' : '', conta || 'começou'].filter(Boolean).join(' ')
      : tipo === 'concluido' ? '✓ hoje'
      : tipo === 'recente' ? `✓ ${dataBr(ultimaData)}` : '';
    return [agora, futuro ? '📅 ' + dataBr(futuro.d) : ''].filter(Boolean);
  }

  function montarQuarteiroes() {
    S.camadaQuarteiroes.clearLayers();
    S.poligonos.clear();
    for (const bloco of S.blocos) {
      const forma = L.polygon(bloco.g.map(poligono => poligono.map(anel => anel.map(([x, y]) => [y, x]))), estiloDoBloco(bloco));
      forma.on('click', evento => { L.DomEvent.stopPropagation(evento); if (S.movendo || Date.now() < S.engolirCliqueAte) return; tocarBloco(bloco); });
      forma.addTo(S.camadaQuarteiroes);
      S.poligonos.set(bloco.id, forma);
    }
  }

  function naVista(caixa, limites) {
    return caixa[2] >= limites.getWest() && caixa[0] <= limites.getEast() && caixa[3] >= limites.getSouth() && caixa[1] <= limites.getNorth();
  }

  /* Nome das ruas, escrito ao longo do eixo quando o mapa está aproximado. Cada rua tem pontos a cada ~70 m;
     entra na tela o que não encosta em outro nome, e o mesmo nome não se repete a poucos passos. */
  function desenharNomesDeRua(zoom, limites) {
    S.camadaVias.clearLayers();
    if (zoom < ZOOM_RUAS || !S.vias.pontos.length) return;
    const letra = zoom >= 18.5 ? 15 : (zoom >= 17.5 ? 13.5 : (zoom >= 16.5 ? 12 : 11));
    const repeticao = zoom >= 18 ? 300 : 220;
    const postos = [];
    for (const [x, y, giro, indice] of S.vias.pontos) {
      if (!limites.contains([y, x])) continue;
      const nome = S.vias.nomes[indice];
      const ponto = S.mapa.latLngToContainerPoint([y, x]);
      const meia = nome.length * letra * 0.29 + 4;
      let cabe = true;
      for (const outro of postos) {
        const dx = ponto.x - outro.x, dy = ponto.y - outro.y, distancia = dx * dx + dy * dy;
        const minima = outro.indice === indice ? repeticao : (meia + outro.meia) * 0.72;
        if (distancia < minima * minima) { cabe = false; break; }
      }
      if (!cabe) continue;
      postos.push({ x: ponto.x, y: ponto.y, meia, indice });
      const icone = L.divIcon({ className: 'cac-via', html: '<span></span>', iconSize: [0, 0] });
      const marcador = L.marker([y, x], { icon: icone, interactive: false, keyboard: false, zIndexOffset: 4000 }).addTo(S.camadaVias);
      const texto = marcador.getElement() && marcador.getElement().querySelector('span');
      if (texto) { texto.textContent = nome; texto.style.cssText = `font-size:${letra}px;transform:translate(-50%,-50%) rotate(${giro}deg)`; }
      if (postos.length >= 150) break;
    }
  }

  function desenharDetalhes() {
    if (!S.mapa || !S.base) return;
    // Com o dedo na tela, não troca os números de lugar debaixo dele: redesenha assim que ele sair.
    if (S.toque && !S.toque.longo) { S.toque.redesenhar = true; return; }
    // Refazer os números no meio do arrasto apagaria o que está sendo arrastado: espera soltar (dragend).
    if (S.movendo && S.movendo.arrastando) { S.movendo.redesenhar = true; return; }
    const zoom = S.mapa.getZoom(), limites = S.mapa.getBounds().pad(0.08);
    S.camadaRotulos.clearLayers();
    S.camadaCasas.clearLayers();
    S.alvosCasas = [];
    desenharNomesDeRua(zoom, limites);
    desenharDivisoes();
    // Em qualquer zoom e mesmo longe do lugar de origem, o número que está sendo ajustado continua no mapa.
    if (S.movendo) desenharCasaMovendo();
    const visiveis = S.blocos.filter(bloco => naVista(bloco.caixa, limites));
    const prioritario = bloco => S.blocoAtivo === bloco || !['livre', 'anterior'].includes(bloco.estado.tipo);
    const prioritarios = visiveis.filter(prioritario);
    const comNumeroDeQuadra = zoom >= ZOOM_ROTULOS
      ? prioritarios.concat(visiveis.filter(bloco => !prioritario(bloco))) : prioritarios;
    const compacto = zoom < ZOOM_CASAS;
    const ocupados = [];
    for (const bloco of comNumeroDeQuadra) {
      const tipo = bloco.estado.tipo;
      const local = [bloco.c[1], bloco.c[0]];
      const situacao = zoom >= ZOOM_RUAS ? situacaoNoRotulo(bloco) : [];
      const plano = zoom >= 16 ? planoDoRotulo(bloco) : null;
      const pessoas = plano ? planosDoRotulo(bloco) : [];
      const nomes = pessoas.map(p => primeiroNome(p.r)).join(' / ');
      if (compacto) {
        const ponto = S.mapa.latLngToContainerPoint(local);
        const meiaLargura = Math.ceil(Math.max(String(bloco.n).length * 3.5,
          nomes.length * 2.8 + (nomes ? 4 : 0), ...situacao.map(linha => linha.length * 2.8)) + 4);
        const meiaAltura = 8 + situacao.length * 6 + (nomes ? 7 : 0);
        const caixa = L.bounds([ponto.x - meiaLargura, ponto.y - meiaAltura], [ponto.x + meiaLargura, ponto.y + meiaAltura]);
        if (!prioritario(bloco) && ocupados.some(outra => caixa.overlaps(outra))) continue;
        ocupados.push(caixa);
      }
      const icone = L.divIcon({
        className: 'cac-rotulo cac-rotulo-' + tipo + (compacto ? ' compacto' : '') + (S.blocoAtivo === bloco ? ' ativo' : ''),
        html: '<div><b></b>' + situacao.map(() => '<i></i>').join('') + (plano ? '<u></u>' : '') + '</div>', iconSize: [0, 0],
      });
      const marcador = L.marker(local, { icon: icone, interactive: false, keyboard: false }).addTo(S.camadaRotulos);
      const no = marcador.getElement();
      if (no) {
        no.querySelector('b').textContent = bloco.n;
        no.querySelectorAll('i').forEach((linha, i) => { linha.textContent = situacao[i]; });
        if (plano) {
          const quem = no.querySelector('u');
          quem.textContent = nomes;
          quem.style.background = pessoas.length > 1 ? '#12343b' : corDoAgente(plano.ri);
        }
      }
    }
    const casas = [];
    if (zoom >= ZOOM_CASAS) for (const bloco of visiveis) for (const casa of casasDe(bloco)) if (limites.contains([casa.y, casa.x]) && !(S.movendo && S.movendo.casa.id === casa.id)) casas.push(casa);
    const comNumero = zoom >= ZOOM_NUMEROS && casas.length <= 420;
    $('cac-dica').textContent = escolhendo() ? 'Toque nos quarteirões que quer agendar'
      : S.prefs.modo === 'escritorio' && S.aba === 'plano' ? 'Toque em um quarteirão para ver a agenda dele'
      : comNumero ? 'Toque no número da casa para registrar'
      : (zoom >= ZOOM_CASAS ? 'Toque no ponto da casa ou aproxime para ver os números' : (S.prefs.modo === 'rua' ? 'Toque em um quarteirão para trabalhar nele' : ''));
    if (zoom < ZOOM_CASAS) return;
    // Casas: ponto colorido; bem perto, o número. O toque não fica no marcador (que é refeito a cada
    // atualização): quem decide qual casa foi tocada é casaNoPonto, pela casa sob o dedo ou a mais próxima.
    const recuo = comNumero ? 13 : 7;
    const centros = new Map();
    for (const casa of casas) {
      const visita = S.ultimas.get(casa.id);
      const cor = M.corDaCasa(visita, casa.bloco.estado.inicio);
      if (!centros.has(casa.bloco)) centros.set(casa.bloco, S.mapa.latLngToContainerPoint([casa.bloco.c[1], casa.bloco.c[0]]));
      const naTela = S.mapa.latLngToContainerPoint([casa.y, casa.x]), centro = centros.get(casa.bloco);
      const dx = centro.x - naTela.x, dy = centro.y - naTela.y, distancia = Math.hypot(dx, dy);
      const lugar = distancia > recuo * 2 ? S.mapa.containerPointToLatLng([naTela.x + dx / distancia * recuo, naTela.y + dy / distancia * recuo]) : [casa.y, casa.x];
      if (comNumero) {
        const icone = L.divIcon({ className: 'cac-casa' + (cor.vazia ? ' vazia' : '') + (cor.apagada ? ' apagada' : '') + (S.novas.has(casa.id) ? ' nova' : ''), html: '<span></span>', iconSize: [0, 0] });
        const marcador = L.marker(lugar, { icon: icone, interactive: false, keyboard: false }).addTo(S.camadaCasas);
        const no = marcador.getElement();
        if (no) {
          const etiqueta = no.querySelector('span');
          etiqueta.textContent = M.rotuloDaCasa(casa);
          etiqueta.style.cssText = `background:${cor.fundo};color:${cor.texto};border-color:${cor.cor}`;
          no.dataset.casa = casa.id;
        }
        S.alvosCasas.push({ casa, lugar: L.latLng(lugar), no });
      } else {
        L.circleMarker(lugar, { renderer: S.tela, radius: 6, color: cor.cor, weight: 1.5, fillColor: cor.fundo, fillOpacity: 1, interactive: false })
          .addTo(S.camadaCasas);
        S.alvosCasas.push({ casa, lugar: L.latLng(lugar), no: null });
      }
    }
    S.novas.clear();
  }

  // ---------------------------------------------------------------- endereços acrescentados em campo
  const ehAcrescentado = casa => String(casa.id || '').startsWith('novo-');
  // Qualquer casa do mapa (da base oficial ou acrescentada) pode ser arrastada para o lugar e o quarteirão certos.
  const podeAjustar = casa => Boolean(cfg.registra && cfg.urls.mover_imovel) && (!casa.extra || ehAcrescentado(casa));
  // Ainda não chegou ao servidor (só nas visitas guardadas no aparelho): o ajuste é feito ali mesmo.
  const soNoAparelho = casa => !S.casaPorId.has(casa.id) && S.fila.some(v => v.imovel === casa.id);

  // Escolhendo o local de um imóvel que ainda não subiu: a visita dele espera (as outras seguem).
  const esperandoLocal = visita => Boolean(S.movendo) && S.movendo.casa.id === visita.imovel && soNoAparelho(S.movendo.casa);
  const enderecoDe = casa => `${casa.rua}, ${casa.n}${casa.cp ? ' ' + casa.cp : ''}`;

  function desenharCasaMovendo() {
    const movendo = S.movendo, casa = movendo.casa;
    const bloco = S.porId.get(casa.bloco.id) || casa.bloco;
    const cor = M.corDaCasa(S.ultimas.get(casa.id), bloco.estado && bloco.estado.inicio);
    const ponto = movendo.ponto || [casa.y, casa.x];
    const icone = L.divIcon({ className: 'cac-casa movendo', html: '<span></span>', iconSize: [0, 0] });
    const marcador = L.marker(ponto, { icon: icone, draggable: true, keyboard: false, zIndexOffset: 1000, autoPan: true }).addTo(S.camadaCasas);
    const no = marcador.getElement();
    if (no) {
      const etiqueta = no.querySelector('span');
      etiqueta.textContent = M.rotuloDaCasa(casa);
      etiqueta.style.cssText = `background:${cor.fundo};color:${cor.texto};border-color:${cor.cor}`;
    }
    marcador.on('dragstart', () => { movendo.arrastando = true; });
    marcador.on('dragend', () => {
      const p = marcador.getLatLng();
      movendo.ponto = [p.lat, p.lng]; movendo.trazido = false; movendo.arrastando = false;
      movendo.destino = M.blocoNoPonto(S.blocos, p.lat, p.lng);
      if (S.movendo !== movendo) return;
      desenharBarraMover();
      if (movendo.redesenhar) { movendo.redesenhar = false; desenharDetalhes(); }
    });
  }

  function desenharBarraMover() {
    let barra = $('cac-mover');
    if (!S.movendo) { if (barra) barra.remove(); return; }
    if (!barra) { barra = h('div', { class: 'cac-mover', id: 'cac-mover', role: 'status' }); document.querySelector('.cac-mapa-area').append(barra); }
    const { casa, ponto, novo, trazido, salvando } = S.movendo;
    const destino = ponto ? (S.movendo.destino !== undefined ? S.movendo.destino : M.blocoNoPonto(S.blocos, ponto[0], ponto[1])) : null;
    const troca = Boolean(ponto && destino && destino.id !== casa.bloco.id);
    const texto = trazido ? `${enderecoDe(casa)} estava longe e veio para o centro do ${nomeDoBloco(casa.bloco).toLowerCase()}. Arraste até o lugar certo e salve.`
      : ponto && !destino ? `Solte o número ${M.rotuloDaCasa(casa)} dentro de um quarteirão.`
      : troca ? `${enderecoDe(casa)} vai do quarteirão ${casa.bloco.n} para o ${destino.n}. Confirme a troca.`
      : ponto ? `Novo local de ${enderecoDe(casa)}. Confira e salve.`
      : `${novo ? enderecoDe(casa) + ' registrado. ' : ''}Arraste o número ${M.rotuloDaCasa(casa)} até o lugar certo.`;
    // No imóvel novo, depois de arrastar, "Deixar aqui" seria ambíguo: vira "Desfazer".
    const desfazer = () => { S.movendo.ponto = null; desenharBarraMover(); desenhar(); };
    const recusar = !novo ? h('button', { type: 'button', class: 'cac-botao', disabled: salvando, onclick: () => pararMover() }, 'Cancelar')
      : ponto ? h('button', { type: 'button', class: 'cac-botao', disabled: salvando, onclick: desfazer }, 'Desfazer')
      : h('button', { type: 'button', class: 'cac-botao', onclick: () => pararMover() }, 'Deixar aqui');
    barra.replaceChildren(h('p', {}, texto),
      h('div', {}, recusar,
        h('button', { type: 'button', class: 'cac-botao forte', disabled: !ponto || !destino || salvando, onclick: () => salvarNovoLocal() },
          salvando ? 'Salvando…' : troca ? `Mudar para o Q ${destino.n}` : 'Salvar local')));
    barra.classList.toggle('troca', troca);
  }

  // Com `depois`, é o imóvel que acabou de ser acrescentado: ele segue quando o local for resolvido.
  function iniciarMover(casa, depois) {
    if (!$('cac-ficha').hidden) fecharFicha(true);
    // Gravado longe do quarteirão (GPS de outro lugar): já começa no centro dele, pronto para ajustar.
    const longe = M.longeDoBloco(casa.bloco, casa.y, casa.x);
    const ponto = longe ? [casa.bloco.c[1], casa.bloco.c[0]] : null;
    // O painel de baixo cobriria o número: recolhe enquanto ajusta e volta como estava depois.
    S.movendo = { casa, ponto, trazido: longe, novo: Boolean(depois), depois, painel: S.movendo ? S.movendo.painel : S.prefs.painel };
    if (window.matchMedia('(max-width: 899px)').matches) abrirPainel(false);
    S.mapa.invalidateSize();
    // Imóvel novo: perto o bastante para ver o número, sem perder as ruas do quarteirão de vista.
    const zoom = Math.max(S.mapa.getZoom(), 18.5);
    S.mapa.setView(ponto || [casa.y, casa.x], depois ? Math.min(zoom, 19) : zoom);
    desenharBarraMover();
    desenhar();
    if (navigator.vibrate) navigator.vibrate(30);
  }
  function pararMover() {
    const { painel, depois } = S.movendo || {};
    S.movendo = null;
    desenharBarraMover();
    if (painel) abrirPainel(true);
    desenhar();
    if (depois) depois();
    if (S.fila.length) ciclo();  // a visita que esperava o local já pode subir
  }

  async function salvarNovoLocal() {
    const movendo = S.movendo, { casa, ponto } = movendo || {};
    if (!casa || !ponto || movendo.salvando) return;
    const destino = M.blocoNoPonto(S.blocos, ponto[0], ponto[1]);
    if (!destino) {
      avisar('Solte a casa dentro de um quarteirão.', 'ruim');
      return;
    }
    const anterior = S.porId.get(casa.bloco.id) || casa.bloco;
    const trocou = destino.id !== anterior.id;
    movendo.salvando = true;
    desenharBarraMover();
    const falhou = texto => { movendo.salvando = false; if (S.movendo === movendo) desenharBarraMover(); avisar(texto, 'ruim'); };
    // A visita deste imóvel está subindo agora: mudar só a cópia do aparelho perderia o ajuste.
    while (S.lote && S.fila.some(v => v.imovel === casa.id && S.lote.has(v.uuid))) await new Promise(pronto => setTimeout(pronto, 150));
    if (soNoAparelho(casa)) {
      const ajustar = fila => fila.map(visita => (visita.imovel === casa.id ? Object.assign({}, visita, { lat: ponto[0], lng: ponto[1], bloco: destino.id }) : visita));
      S.fila = mudarGuardado(FILA, ajustar) || ajustar(S.fila);
    } else {
      try {
        await pedir(cfg.urls.mover_imovel, { imovel: casa.id, lat: ponto[0], lng: ponto[1] });
      } catch (erro) {
        falhou(navigator.onLine ? (erro.message || 'Não foi possível ajustar o local.') : 'Sem internet: ajuste o local quando houver sinal.');
        return;
      }
    }
    for (const alvo of [casa, S.casaPorId.get(casa.id)]) if (alvo) { alvo.y = ponto[0]; alvo.x = ponto[1]; }
    S.posicoesAjustadas.set(casa.id, ponto);
    if (trocou) {
      // Até a base nova chegar, a casa já aparece na lista (e no boletim) do quarteirão certo.
      S.blocosAjustados.set(casa.id, destino.id);
      const daBase = S.casaPorId.get(casa.id);
      if (daBase) {
        anterior.casas = anterior.casas.filter(c => c.id !== casa.id);
        daBase.bloco = destino;
        destino.casas.push(daBase);
      }
      casa.bloco = destino;
    }
    recalcular();
    if (S.movendo === movendo) pararMover(); else desenhar();
    avisar(trocou ? `${enderecoDe(casa)} agora é do quarteirão ${destino.n} ✔` : `Local de ${enderecoDe(casa)} ajustado ✔`, 'bom');
  }

  async function excluirEndereco(casa) {
    const motivo = window.prompt(`Excluir o endereço ${casa.rua}, ${casa.n} do mapa? Diga o motivo (opcional), por exemplo: número errado, endereço repetido.`, '');
    if (motivo === null) return;
    if (soNoAparelho(casa)) {
      if (!window.confirm('Este endereço ainda não foi enviado. As visitas guardadas dele neste aparelho também serão descartadas. Continuar?')) return;
      S.fila = mudarGuardado(FILA, fila => fila.filter(v => v.imovel !== casa.id)) || S.fila.filter(v => v.imovel !== casa.id);
    } else {
      try {
        await pedir(cfg.urls.excluir_imovel, { imovel: casa.id, motivo });
      } catch (erro) {
        avisar(navigator.onLine ? (erro.message || 'Não foi possível excluir o endereço.') : 'Sem internet: exclua quando houver sinal.', 'ruim');
        return;
      }
    }
    if (S.movendo && S.movendo.casa.id === casa.id) { S.movendo = null; desenharBarraMover(); }
    S.removidosLocais.add(casa.id);
    S.casaPorId.delete(casa.id);
    // A base pode ter sido recarregada com a ficha aberta: vale o quarteirão atual.
    const bloco = S.porId.get(casa.bloco.id) || casa.bloco;
    bloco.casas = bloco.casas.filter(c => c.id !== casa.id);
    fecharFicha(true);
    recalcular(); desenhar(); desenharConexao();
    avisar(`Endereço ${casa.rua}, ${casa.n} excluído. O administrador vê no histórico e pode restaurar.`, 'bom');
  }

  // Na ficha de um endereço acrescentado: ajustar o local no mapa ou excluir.
  function enderecoAcrescentado(casa) {
    return h('div', { class: 'cac-acrescentado' },
      h('p', { class: 'cac-nota' }, 'Endereço acrescentado em campo. Se estiver no lugar ou no quarteirão errado, ajuste no mapa (ou segure o número no mapa até ele crescer, solte e arraste).'),
      h('div', { class: 'cac-foto-botoes' },
        h('button', { type: 'button', class: 'cac-botao', onclick: () => iniciarMover(casa) }, '📍 Ajustar local no mapa'),
        cfg.urls.excluir_imovel ? h('button', { type: 'button', class: 'cac-botao perigo', onclick: () => excluirEndereco(casa) }, '🗑️ Excluir endereço') : null));
  }

  // Casa da base oficial no lugar ou no quarteirão errado: arrastar o número no mapa corrige para todos.
  function ajusteDaCasa(casa) {
    return h('button', { type: 'button', class: 'cac-link-botao cac-ajustar-casa', onclick: () => iniciarMover(casa) },
      '📍 Casa no lugar ou no quarteirão errado? Arrastar no mapa');
  }

  // Quem trabalha o quarteirão: no escritório, o plano do dia escolhido; na rua, o plano em aberto.
  function planosDoRotulo(bloco) {
    const e = bloco.estado;
    if (emAberto(bloco)) return planosAbertos(bloco).filter(p => p.r);
    return e.tipo === 'agendado' ? M.planosDoDia(bloco, e.plano.d).filter(p => !p.c && p.r) : [];
  }
  function planoDoRotulo(bloco) { return planosDoRotulo(bloco)[0] || null; }

  // Quarteirão dividido em L: linha tracejada entre as metades e o nome de cada pessoa no seu canto.
  function desenharDivisoes() {
    S.camadaDivisoes.clearLayers();
    if (!S.mapa || S.mapa.getZoom() < 15.5) return;
    const limites = S.mapa.getBounds().pad(0.1);
    for (const bloco of S.blocos) {
      if (!naVista(bloco.caixa, limites)) continue;
      const planos = bloco.estado.tipo === 'agendado' ? M.planosDoDia(bloco, bloco.estado.plano.d) : planosAbertos(bloco);
      const partes = planos.filter(p => p.pt);
      if (!partes.length) continue;
      const [a, b] = M.linhaDaDivisao(bloco, partes[0].pt);
      L.polyline([[a[1], a[0]], [b[1], b[0]]], { renderer: S.tela, color: '#12343b', weight: 2, dashArray: '6 5', interactive: false }).addTo(S.camadaDivisoes);
      for (const p of partes) {
        const canto = M.geometriaDoBloco(bloco).cantos[p.pt].ponto;
        const ponto = [bloco.c[1] + (canto[1] - bloco.c[1]) * 0.55, bloco.c[0] + (canto[0] - bloco.c[0]) * 0.55];
        const icone = L.divIcon({ className: 'cac-l-nome', html: '<span></span>', iconSize: [0, 0] });
        const marcador = L.marker(ponto, { icon: icone, interactive: false, keyboard: false }).addTo(S.camadaDivisoes);
        const texto = marcador.getElement() && marcador.getElement().querySelector('span');
        if (texto) { texto.textContent = `${p.pt} · ${primeiroNome(p.r || 'Sem resp.')}`; texto.style.background = corDoAgente(p.ri); }
      }
    }
  }

  function desenharMapa() {
    for (const bloco of S.blocos) { const forma = S.poligonos.get(bloco.id); if (forma) forma.setStyle(estiloDoBloco(bloco)); }
    desenharDetalhes();
  }

  function irParaBloco(bloco) {
    S.mapa.fitBounds([[bloco.caixa[1], bloco.caixa[0]], [bloco.caixa[3], bloco.caixa[2]]], { padding: [34, 34], maxZoom: 19 });
  }

  function alternarRuas() {
    S.prefs.ruas = !S.prefs.ruas;
    salvarLocal(PREFS, S.prefs);
    aplicarRuas();
    desenharMapa();
  }
  function aplicarRuas() {
    $('cac-ruas').setAttribute('aria-pressed', String(S.prefs.ruas));
    if (S.camadaRuas) { S.mapa.removeLayer(S.camadaRuas); S.camadaRuas = null; }
    if (!S.prefs.ruas) return;
    S.camadaRuas = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', { maxNativeZoom: 19, maxZoom: 21, opacity: 0.8 }).addTo(S.mapa);
    S.camadaRuas.bringToBack();
    if (!navigator.onLine) avisar('As ruas ao fundo aparecem quando houver internet.');
  }

  /* "Onde estou": o 📍 liga o acompanhamento do GPS (ponto azul e círculo da precisão, atualizados enquanto a
     pessoa anda) e centraliza só no primeiro sinal, para não brigar com quem está arrastando o mapa. Tocar de
     novo com o ponto fora da vista volta a centralizar; com o ponto à vista, desliga. Com a tela escondida o
     GPS para, para poupar bateria, e volta sozinho quando a pessoa retorna. */
  function marcarPosicao(posicao) {
    const ponto = [posicao.coords.latitude, posicao.coords.longitude];
    const precisao = Math.max(0, Number(posicao.coords.accuracy) || 0);
    S.posicao = ponto;
    // Sem precisão informada, não dá para confiar no ponto para marcar um imóvel.
    S.gps = { lat: ponto[0], lng: ponto[1], precisao: precisao || Infinity, em: Date.now() };
    // Camada SVG própria, por cima do canvas dos quarteirões: o ponto fica nítido e cada parte tem sua classe.
    if (!S.telaGps) S.telaGps = L.svg({ padding: 0.2 });
    if (S.euPrecisao) S.euPrecisao.setLatLng(ponto).setRadius(precisao);
    else S.euPrecisao = L.circle(ponto, { renderer: S.telaGps, className: 'cac-eu-precisao', radius: precisao, color: '#1c7ed6', weight: 1, fillColor: '#1c7ed6', fillOpacity: 0.12, interactive: false }).addTo(S.mapa);
    if (S.eu) S.eu.setLatLng(ponto);
    else S.eu = L.circleMarker(ponto, { renderer: S.telaGps, className: 'cac-eu', radius: 8, color: '#fff', weight: 3, fillColor: '#1c7ed6', fillOpacity: 1, interactive: false }).addTo(S.mapa);
    S.eu.bringToFront();
    if (S.centralizarNoGps) {
      S.centralizarNoGps = false;
      S.mapa.setView(ponto, Math.max(S.mapa.getZoom(), 18));
    }
    if (precisao > 80 && !S.avisouPrecisao) {
      S.avisouPrecisao = true;
      avisar(`GPS ainda impreciso (cerca de ${Math.round(precisao)} m). Ao ar livre ele melhora em instantes.`);
    }
  }

  function ligarGps() {
    if (S.vigiaGps != null || !navigator.geolocation) return;
    S.vigiaGps = navigator.geolocation.watchPosition(marcarPosicao, erro => {
      if (erro && erro.code === 1) {
        desligarGps();
        avisar('O navegador não deixou usar a localização. Libere a permissão de localização para este site.');
      } else if (!S.posicao) {
        avisar('Ainda sem sinal do GPS. Continuo tentando.');
      }
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 5000 });
  }

  function pausarGps() {
    if (S.vigiaGps != null) navigator.geolocation.clearWatch(S.vigiaGps);
    S.vigiaGps = null;
  }

  function desligarGps() {
    pausarGps();
    S.seguindoGps = false;
    S.centralizarNoGps = false;
    S.gps = null;
    if (S.eu) { S.mapa.removeLayer(S.eu); S.eu = null; }
    if (S.euPrecisao) { S.mapa.removeLayer(S.euPrecisao); S.euPrecisao = null; }
    $('cac-onde').setAttribute('aria-pressed', 'false');
  }

  function ondeEstou() {
    if (!navigator.geolocation) { avisar('Este aparelho não informa a localização.'); return; }
    if (S.seguindoGps) {
      if (S.posicao && !S.mapa.getBounds().contains(S.posicao)) { S.mapa.setView(S.posicao, Math.max(S.mapa.getZoom(), 18)); return; }
      desligarGps();
      return;
    }
    S.seguindoGps = true;
    S.centralizarNoGps = true;
    S.avisouPrecisao = false;
    $('cac-onde').setAttribute('aria-pressed', 'true');
    if (S.posicao && S.eu) S.mapa.setView(S.posicao, Math.max(S.mapa.getZoom(), 18));
    ligarGps();
  }

  // ---------------------------------------------------------------- ações
  function tocarBloco(bloco) {
    if (escolhendo()) { selecionarBloco(bloco); return; }
    S.blocoAtivo = bloco;
    S.aba = 'quarteirao';
    abrirPainel(true);
    desenhar();
    if (S.prefs.modo === 'rua' || S.mapa.getZoom() < 15) irParaBloco(bloco);
  }

  async function mudarPlano(corpo, sucesso) {
    if (S.salvandoPlano) return false;
    if (!navigator.onLine) { avisar('O plano é feito com internet. Tente de novo quando o sinal voltar.'); return false; }
    S.salvandoPlano = true; S.erroPlano = '';
    desenharPainel();
    try {
      const dados = await pedir(cfg.urls.plano, corpo);
      aplicarEstado(Object.assign({ parcial: false }, dados));
      recalcular(); desenhar();
      if (sucesso) avisar(sucesso(dados), 'bom');
      return true;
    } catch (erro) {
      if (erro.conflito) await atualizar().catch(() => {});
      if (erro.sessao) { S.precisaEntrar = true; desenharConexao(); }
      S.erroPlano = erro.message || 'Não deu para salvar o plano.';
      avisar(S.erroPlano, 'ruim');
      return false;
    } finally {
      S.salvandoPlano = false;
      desenharPainel();
    }
  }

  function selecionarBloco(bloco) {
    if (S.salvandoPlano) return;
    if (S.selecionados.has(bloco.id)) S.selecionados.delete(bloco.id);
    else if (S.selecionados.size < 400) S.selecionados.add(bloco.id);
    else { avisar('Selecione até 400 quarteirões por vez.'); return; }
    desenhar();
  }

  // O que a tela mostra do plano de cada quarteirão no dia (as duas metades quando dividido em L).
  function fotografiaPlano(blocos, dia) {
    return blocos.flatMap(b => {
      const planos = M.planosDoDia(b, dia).filter(p => !p.local);
      return planos.length ? planos.map(p => ({ b: b.id, id: p.id, ri: p.ri, c: p.c, v: p.v, pt: p.pt || '' })) : [{ b: b.id }];
    });
  }

  function comecarEscolha() {
    S.planejando = true; S.aba = 'plano'; S.selecionados.clear(); S.marcados.clear();
    // No celular o painel cobriria o mapa: recolhe para tocar nos quarteirões (a busca continua nele).
    if (window.matchMedia('(max-width: 899px)').matches) abrirPainel(false);
    desenhar();
  }
  function terminarEscolha() {
    const estava = S.planejando;
    S.planejando = false; S.selecionados.clear();
    if (estava && S.prefs.modo === 'escritorio') { S.aba = 'plano'; abrirPainel(true); }
    desenhar();
  }
  function desenharBarraDaEscolha() {
    let barra = $('cac-escolha');
    if (!escolhendo()) { if (barra) barra.remove(); return; }
    if (!barra) { barra = h('div', { class: 'cac-mover cac-escolha-mapa', id: 'cac-escolha', role: 'status' }); document.querySelector('.cac-mapa-area').append(barra); }
    const blocos = S.blocos.filter(b => S.selecionados.has(b.id));
    barra.replaceChildren(
      h('p', {}, blocos.length ? `${plural(blocos.length, 'quarteirão escolhido', 'quarteirões escolhidos')} · ${plural(blocos.reduce((n, b) => n + casasDe(b).length, 0), 'imóvel', 'imóveis')}` : 'Toque nos quarteirões que quer agendar'),
      h('div', {}, h('button', { type: 'button', class: 'cac-botao', onclick: terminarEscolha }, 'Cancelar'),
        h('button', { type: 'button', class: 'cac-botao forte', disabled: !blocos.length, onclick: evento => planejamento.agendarEscolhidos(evento.currentTarget) }, 'Continuar')));
  }


  // Divide o quarteirão do dia em dois Ls opostos, um para cada pessoa.
  function dividirBloco(bloco, dia, divisao, esperado, atividade) {
    const nomes = divisao.map(d => `${nomeDaParte(d.parte)} para ${primeiroNome((cfg.equipe.find(p => p.id === d.responsavel_id) || { nome: 'sem responsável' }).nome)}`);
    return mudarPlano({ acao: 'dividir', blocos: [bloco.id], data: dia, divisao, atividade, esperado: esperado || fotografiaPlano([bloco], dia) },
      () => `${nomeDoBloco(bloco)} dividido: ${nomes.join(' e ')}.`);
  }

  function juntarBloco(bloco, dia, responsavelId) {
    return mudarPlano({ acao: 'unir', blocos: [bloco.id], data: dia, responsavel_id: responsavelId, esperado: fotografiaPlano([bloco], dia) },
      () => `${nomeDoBloco(bloco)} voltou a ser um quarteirão inteiro.`);
  }

  // Administrador inclui um trabalhador pelo e-mail da conta; ele passa a aparecer na escolha do responsável.
  async function incluirTrabalhador() {
    const email = window.prompt('E-mail da conta do novo trabalhador (a pessoa precisa ter conta no site):');
    if (!email || !email.trim()) return;
    if (!navigator.onLine) { avisar('Incluir trabalhador precisa de internet.'); return; }
    try {
      const dados = await pedir(cfg.urls.equipe, { email: email.trim() });
      cfg.equipe = dados.equipe || cfg.equipe;
      S.responsavelPlano = dados.id;
      avisar(dados.criado ? 'Trabalhador incluído na equipe ✔' : 'Essa pessoa já fazia parte da equipe.', 'bom');
      desenhar();
    } catch (erro) {
      if (erro.sessao) { S.precisaEntrar = true; desenharConexao(); }
      avisar(erro.message || 'Não deu para incluir o trabalhador.', 'ruim');
    }
  }

  function removerDoPlano(bloco, dia) {
    if (!window.confirm(`Retirar da agenda: ${nomeDoBloco(bloco)} (SC ${bloco.s}), de ${dataBr(dia)}?\n\nAs visitas registradas continuam guardadas.`)) return;
    mudarPlano({ acao: 'remover', blocos: [bloco.id], data: dia, esperado: fotografiaPlano([bloco], dia) },
      dados => dados.feitos ? `${nomeDoBloco(bloco)} retirado da agenda de ${dataBr(dia)}.` : 'Este quarteirão já começou e foi mantido na agenda.');
  }

  function concluirBloco(bloco) {
    if (!S.aoVivo && virouODia()) recalcular();
    // Dividido em L, cada pessoa conclui o seu L (o servidor só fecha a parte de quem envia).
    const prog = M.progresso(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio), faltam = prog.total - prog.feitas;
    const onde = casasDoMeuL(bloco).length !== casasDe(bloco).length ? 'no seu L de ' + nomeDoBloco(bloco) : 'em ' + nomeDoBloco(bloco);
    if (faltam > 0) {
      const faltando = casasDoMeuL(bloco).filter(c => { const v = S.ultimas.get(c.id); return !v || v.d < bloco.estado.inicio; });
      const nomes = faltando.slice(0, 10).map(c => `• ${c.rua}, ${c.n}${c.cp ? ' ' + c.cp : ''}`).join('\n') + (faltando.length > 10 ? `\n… e mais ${faltando.length - 10}` : '');
      if (!window.confirm(`Ainda ${faltam === 1 ? 'falta 1 imóvel' : 'faltam ' + faltam + ' imóveis'} sem registro ${onde}:\n${nomes}\n\nConcluir mesmo assim? (Cancelar mostra a lista do que falta.)`)) {
        S.blocoAtivo = bloco; S.aba = 'quarteirao'; S.filtroCasas = 'faltam'; S.filtroBloco = bloco.id;
        abrirPainel(true); desenharPainel();
        return;
      }
    }
    // Leva o dia e a hora em que foi feita: enviada no dia seguinte, o servidor fecha o plano certo.
    const acoes = mudarGuardado(ACOES, lista => lista.concat(Object.assign({ acao: 'concluir', blocos: [bloco.id], data: S.hoje, em: new Date().toISOString() }, dono())));
    if (!acoes) { avisar('Não foi possível guardar a conclusão. Libere espaço no aparelho e tente de novo.', 'ruim'); return; }
    S.acoes = acoes;
    recalcular(); desenhar();
    festa();
    avisar(`${nomeDoBloco(bloco)} concluído! +${M.XP.quarteirao} pontos 🏁`, 'bom');
    ciclo();
  }

  function reabrirBloco(bloco) {
    const daqui = a => a.acao === 'concluir' && a.blocos.includes(bloco.id);
    if (lerLocal(ACOES, []).some(daqui)) {
      S.acoes = mudarGuardado(ACOES, lista => { const i = lista.findIndex(daqui); return lista.filter((_, j) => j !== i); }) || S.acoes;
      recalcular(); desenhar(); return;
    }
    mudarPlano({ acao: 'reabrir', blocos: [bloco.id] }, () => nomeDoBloco(bloco) + ' reaberto');
  }

  async function abrirExclusaoDeTeste(bloco, dataInicial, origem) {
    if (!cfg.urls.excluir_testes || $('cac-excluir-testes')) return;
    const campo = h('select', { disabled: true }, h('option', { value: '' }, 'Escolha a data'));
    const detalhe = h('p', { role: 'status' }, 'Buscando registros…');
    const erro = h('p', { class: 'cac-alerta-texto', role: 'alert' });
    const excluir = h('button', { type: 'button', class: 'cac-botao perigo', disabled: true }, 'Confirmar exclusão');
    const cancelar = h('button', { type: 'button', class: 'cac-botao', autofocus: true, onclick: () => dialogo.close() }, 'Cancelar');
    const dialogo = h('dialog', { id: 'cac-excluir-testes', class: 'cac-divisao-dialogo cac-agendar', 'aria-labelledby': 'cac-excluir-titulo' },
      h('header', { class: 'cac-divisao-topo' }, h('div', {},
        h('h2', { id: 'cac-excluir-titulo' }, 'Excluir dados de teste'),
        h('p', {}, `${nomeDoBloco(bloco)} · SC ${bloco.s}`))),
      h('div', { class: 'cac-agendar-corpo' },
        h('label', { class: 'cac-campo' }, h('span', {}, 'Data dos registros'), campo),
        detalhe, h('p', {}, 'A confirmação retira todas as visitas e agendamentos deste quarteirão na data escolhida. Confira se todos são de teste.'), erro),
      h('footer', { class: 'cac-agendar-rodape' }, h('div', {}, cancelar, excluir)));
    const dias = new Map();
    let enviando = false;
    const resumo = () => dias.get(campo.value);
    const atualizarDetalhe = () => {
      const dia = resumo();
      excluir.disabled = !dia;
      detalhe.textContent = dia
        ? [plural(dia.visitas, 'visita', 'visitas'), plural(dia.planos, 'registro de agenda', 'registros de agenda'), ...dia.equipe].join(' · ')
        : (dias.size ? 'Selecione a data que deseja excluir.' : 'Nenhum registro de visita ou agenda neste quarteirão.');
    };
    campo.addEventListener('change', atualizarDetalhe);
    dialogo.addEventListener('cancel', evento => { if (enviando) evento.preventDefault(); });
    dialogo.addEventListener('close', () => { dialogo.remove(); origem?.focus(); });
    excluir.addEventListener('click', async () => {
      const dia = resumo();
      if (!dia || enviando) return;
      if (!navigator.onLine) { erro.textContent = 'Conecte à internet para excluir os registros.'; return; }
      enviando = campo.disabled = excluir.disabled = cancelar.disabled = true;
      erro.textContent = '';
      try {
        const dados = await pedir(cfg.urls.excluir_testes, { bloco: bloco.id, data: dia.data, conferencia: dia.conferencia });
        dialogo.close();
        aplicarEstado(dados);
        recalcular(); desenhar();
        avisar('Dados de teste excluídos.', 'bom');
      } catch (falha) {
        erro.textContent = falha.message;
        // Uma nova prévia é necessária se os registros tiverem mudado.
        if (falha.conflito) {
          dias.delete(dia.data);
          campo.selectedOptions[0].remove();
          atualizarDetalhe();
        }
      } finally {
        enviando = cancelar.disabled = false;
        campo.disabled = !dias.size;
        excluir.disabled = !resumo();
      }
    });
    document.body.append(dialogo);
    dialogo.showModal();
    try {
      const dados = await pedir(cfg.urls.excluir_testes + '?bloco=' + encodeURIComponent(bloco.id));
      if (!dialogo.open) return;
      for (const dia of dados.dias) {
        dias.set(dia.data, dia);
        campo.append(h('option', { value: dia.data }, dia.data.split('-').reverse().join('/')));
      }
      if (dias.has(dataInicial)) campo.value = dataInicial;
      campo.disabled = !dias.size;
      atualizarDetalhe();
    } catch (falha) {
      detalhe.textContent = '';
      erro.textContent = falha.message;
    }
  }

  function registrar(casa, dados, seguir, escolherLocal) {
    if (!S.aoVivo && virouODia()) recalcular();
    const bloco = casa.bloco;
    const anterior = S.ultimas.get(casa.id);
    const minhas = () => M.progresso(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio);
    const feitasAntes = minhas().feitas;
    const plano = meuPlano(bloco);
    const visita = Object.assign(M.novaVisita(Object.assign({}, dados, {
      atividade: plano && plano.at ? plano.at : '', bloco: bloco.id, imovel: casa.id, data: S.hoje, logradouro: casa.rua, numero: casa.n, complemento: casa.cp, lat: casa.y, lng: casa.x,
    })), dono());
    const fila = mudarGuardado(FILA, atual => atual.concat(visita));
    if (!fila) { avisar('Não foi possível guardar a visita: o aparelho está sem espaço. Mantenha a ficha aberta e libere espaço para tentar de novo.', 'ruim'); return; }
    S.fila = fila;
    recalcular();
    const recuperou = anterior && M.PENDENCIA.has(anterior.s) && M.INSPECIONADO.has(visita.situacao);
    const ganho = M.XP.visita + (recuperou ? M.XP.recuperada : 0);
    if (navigator.vibrate) navigator.vibrate(25);
    avisar(`${casa.rua}, ${casa.n}: ${M.POR_ID[visita.situacao].nome} · +${ganho} pontos${recuperou ? ' (pendência recuperada 🔑)' : ''}`, 'bom');
    fecharFicha(true);
    desenhar();
    // No imóvel novo, o que vem depois (festa, próxima casa) espera o local dele ser escolhido no mapa.
    if (escolherLocal && podeAjustar(casa)) iniciarMover(casa, () => seguirDepois(casa, seguir, feitasAntes));
    else seguirDepois(casa, seguir, feitasAntes);
    ciclo();
  }

  function seguirDepois(casa, seguir, feitasAntes) {
    // A base pode ter sido recarregada enquanto o local era escolhido: vale o quarteirão atual.
    const bloco = S.porId.get(casa.bloco.id) || casa.bloco;
    const prog = M.progresso(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio);
    const fechou = prog.total > 0 && prog.feitas === prog.total && feitasAntes < prog.total;
    const meuL = meuPlano(bloco) && meuPlano(bloco).pt && casasDoMeuL(bloco).length !== casasDe(bloco).length;
    if (fechou) { festa(); avisar(`Todas as casas ${meuL ? 'do seu L' : 'de ' + nomeDoBloco(bloco)} registradas! Toque em “Concluir”.`, 'bom'); S.blocoAtivo = bloco; S.aba = 'quarteirao'; desenharPainel(); }
    else if (seguir) { const proxima = M.proximaCasa(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio, casa.id); if (proxima) { S.mapa.panTo([proxima.y, proxima.x]); abrirCasa(proxima); } }
  }

  // ---------------------------------------------------------------- ficha do imóvel
  /* Rascunho da ficha aberta. No celular, trocar de aplicativo (WhatsApp, câmera, ligação) pode fazer o
     navegador descartar a aba; a ficha meio preenchida volta como estava quando a página abre de novo.
     Vale só no mesmo dia e para a mesma pessoa, e some ao salvar ou fechar a ficha. */
  function guardarRascunho() {
    const casa = S.fichaCasa;
    if (!casa || !S.fichaSuja || !S.fichaDados || !casa.bloco) return;
    const valor = id => ($(id) ? $(id).value : undefined);
    salvarLocal(RASCUNHO, {
      em: Date.now(), dia: S.hoje, usuario: eu() ? eu().id : null, imovel: casa.id, bloco: casa.bloco.id,
      nova: Boolean(S.fichaNova), pai: casa.pai || '', rua: casa.rua || '', n: casa.n || '', x: casa.x, y: casa.y, d: S.fichaDados,
      campos: S.fichaNova ? { rua: valor('cac-nova-rua'), numero: valor('cac-nova-numero'), complemento: valor('cac-nova-complemento') } : null,
    });
  }
  function esquecerRascunho() { try { localStorage.removeItem(RASCUNHO); } catch (e) { /* sem localStorage */ } }

  function recuperarRascunho() {
    const r = lerLocal(RASCUNHO, null);
    if (!r || !cfg.registra) return;
    const valido = r.dia === S.hoje && (!eu() || r.usuario === eu().id) && Date.now() - (r.em || 0) < 14 * 3600 * 1000;
    const bloco = valido && S.porId.get(r.bloco);
    const casa = !bloco ? null : r.nova
      ? { id: '', rua: r.rua, n: r.n, cp: '', bloco, x: r.x, y: r.y, pai: r.pai || undefined }
      : casasDe(bloco).find(c => c.id === r.imovel);
    if (!casa) { esquecerRascunho(); return; }
    abrirCasa(casa, r.nova, r);
    avisar('Ficha recuperada como estava antes de a página fechar. Confira e salve.', 'bom');
  }

  function fecharFicha(forcar = false) {
    if (forcar !== true && S.fichaSuja && !window.confirm('Sair sem salvar as alterações desta visita?')) return;
    $('cac-ficha').hidden = true; S.fichaCasa = null; S.fichaSuja = false; S.fichaDados = null;
    esquecerRascunho();
    document.querySelector('.cac-corpo').inert = false;
    document.querySelector('.cac-topo').inert = false;
    if (S.focoAnterior && S.focoAnterior.isConnected) S.focoAnterior.focus();
  }

  function contador(rotulo, valor, aoMudar) {
    const campo = h('input', { type: 'number', inputmode: 'numeric', min: '0', max: '999', value: String(valor), 'aria-label': rotulo });
    const mudar = delta => { campo.value = String(Math.max(0, Math.min(999, (parseInt(campo.value, 10) || 0) + delta))); aoMudar(parseInt(campo.value, 10) || 0); };
    campo.addEventListener('input', () => aoMudar(Math.max(0, Math.min(999, parseInt(campo.value, 10) || 0))));
    return h('div', { class: 'cac-contador' }, h('span', {}, rotulo),
      h('div', {}, h('button', { type: 'button', 'aria-label': 'Menos em ' + rotulo, onclick: () => mudar(-1) }, '−'), campo, h('button', { type: 'button', 'aria-label': 'Mais em ' + rotulo, onclick: () => mudar(1) }, '+')));
  }

  // Com `rascunho`, reabre a ficha que estava sendo preenchida quando a página fechou (veja guardarRascunho).
  function abrirCasa(casa, nova, rascunho) {
    if (!cfg.registra) { mostrarVisita(casa); return; }
    if (!rascunho) esquecerRascunho();
    S.fichaCasa = casa;
    S.fichaSuja = Boolean(rascunho);
    S.fichaNova = Boolean(nova);
    S.focoAnterior = document.activeElement;
    S.blocoAtivo = casa.bloco;
    const anterior = S.ultimas.get(casa.id);
    const deHoje = anterior && anterior.d === S.hoje ? anterior : null;
    const versaoAoAbrir = anterior ? anterior.u : null;
    const d = {
      situacao: deHoje ? deHoje.s : '', recipientes_existentes: deHoje ? deHoje.re : 0, recipientes_agua: deHoje ? deHoje.ra : 0,
      recipientes_larva: deHoje ? deHoje.rl : 0, larvas: deHoje ? Boolean(deHoje.l) : false, tubitos: deHoje ? deHoje.t : 0,
      controle_mecanico: deHoje ? Boolean(deHoje.cm) : false, controle_alternativo: deHoje ? Boolean(deHoje.ca) : false,
      tratamento_focal: deHoje ? Boolean(deHoje.tf) : false, observacao: deHoje ? deHoje.o : '',
      recipientes: deHoje && deHoje.rt ? deHoje.rt.map(r => Object.assign({}, r)) : [],
      focal_produto: deHoje && deHoje.fp ? deHoje.fp.split(',').filter(Boolean) : [],
      moradores: [], moradores_removidos: [],
    };
    if (rascunho && rascunho.d) Object.assign(d, rascunho.d);
    S.fichaDados = d;
    const campos = (rascunho && rascunho.campos) || {};
    if (!nova) S.ultimaCasaAberta = casa;
    $('cac-ficha-titulo').textContent = nova ? (casa.pai ? `Outra casa no nº ${casa.n} · ${casa.rua}` : 'Imóvel que não está na lista') : `${casa.rua}, ${casa.n}`;
    const posicaoCasa = casasDe(casa.bloco).findIndex(c => c.id === casa.id) + 1;
    $('cac-ficha-sub').textContent = `${nomeDoBloco(casa.bloco)} · SC ${casa.bloco.s}` + (casa.cp ? ' · ' + casa.cp : '') + (posicaoCasa ? ` · Imóvel ${posicaoCasa} de ${casasDe(casa.bloco).length}` : '');
    const corpo = $('cac-ficha-corpo');
    $('cac-ficha').querySelector('.cac-ficha-acoes')?.remove();
    corpo.replaceChildren();

    if (nova) {
      const doBloco = casasDe(casa.bloco);
      // Ruas na ordem do boletim; começa pela rua da casa de onde a pessoa veio (ou a última aberta aqui).
      const ruas = Array.from(new Set(doBloco.map(c => c.rua)));
      const ultima = S.ultimaCasaAberta && S.ultimaCasaAberta.bloco === casa.bloco ? S.ultimaCasaAberta.rua : '';
      const lista = h('datalist', { id: 'cac-ruas-do-bloco' }, ruas.map(rua => h('option', { value: rua })));
      const campoRua = h('input', { type: 'text', id: 'cac-nova-rua', list: 'cac-ruas-do-bloco', maxlength: '200', value: campos.rua ?? (casa.rua || ultima || ruas[0] || ''), autocomplete: 'off' });
      const campoNumero = h('input', { type: 'text', id: 'cac-nova-numero', maxlength: '20', inputmode: 'text', autocomplete: 'off', value: campos.numero ?? (casa.n || '') });
      const campoComplemento = h('input', { type: 'text', id: 'cac-nova-complemento', maxlength: '60', placeholder: 'fundos, casa 2…', autocomplete: 'off',
        value: campos.complemento ?? (casa.pai ? M.proximoComplemento(doBloco, casa.rua, casa.n) : '') });
      // Um toque preenche o complemento, como o "F2" ou ".1" escrito no papel.
      const atalhos = h('div', { class: 'cac-chips cac-atalhos', role: 'group', 'aria-label': 'Complementos comuns' },
        ['Fundos', 'Fundos 2', 'Fundos 3', 'Frente', 'Casa 2', 'Salão', 'Lado'].map(texto => h('button', { type: 'button', class: 'cac-chip',
          onclick: () => { campoComplemento.value = texto; S.fichaSuja = true; mostrarParecidas(); } }, texto)));
      const parecidas = h('div', { class: 'cac-parecidas', 'aria-live': 'polite' });
      const mostrarParecidas = () => {
        const achadas = M.casasParecidas(doBloco, campoRua.value, campoNumero.value, campoComplemento.value);
        parecidas.replaceChildren(...(achadas.length ? [
          h('p', { class: 'cac-nota' + (achadas[0].igual ? ' forte' : '') }, achadas[0].igual ? 'Este endereço já está na lista. Toque nele para registrar:' : 'Já na lista com esse número (confira se não é um destes):'),
          h('div', { class: 'cac-casas' }, achadas.map(a => linhaDaCasa(a.casa, () => trocarFicha(() => abrirCasa(a.casa)))))] : []));
      };
      for (const campo of [campoRua, campoNumero, campoComplemento]) campo.addEventListener('input', mostrarParecidas);
      corpo.append(h('div', { class: 'cac-nova' },
        h('label', {}, 'Rua', campoRua), lista,
        h('label', {}, 'Número', campoNumero),
        h('label', {}, 'Complemento', campoComplemento), atalhos, parecidas,
        h('p', { class: 'cac-nota' }, casa.pai
          ? `Ao salvar, entra na lista logo depois de ${casa.rua}, ${casa.n}, no mesmo ponto do mapa.`
          : 'Ao salvar, o número aparece no mapa para você arrastar até o lugar certo. Com o 📍 ligado e você no quarteirão, ele já começa onde você está.')));
      mostrarParecidas();
    }
    if (!nova) {
      const s = anterior && M.POR_ID[anterior.s];
      const ultima = anterior ? `Última visita: ${s.icone} ${s.nome}${anterior.l ? ' com larva' : ''} em ${dataBr(anterior.d)}${anterior.a ? ' por ' + primeiroNome(anterior.a) : ''}${anterior.pendente ? ' (ainda não enviada)' : ''}` : '';
      corpo.append(historicoDaCasa(casa, ultima));
      // Fundos, F2, ".1", salão: no papel o agente só escreve mais uma linha; aqui, um toque a partir desta casa.
      if (S.prefs.modo === 'rua') {
        corpo.append(h('button', { type: 'button', class: 'cac-botao cac-outra-casa', onclick: () => trocarFicha(() => abrirCasa(
          { id: '', rua: casa.rua, n: casa.n, cp: '', bloco: casa.bloco, x: casa.x, y: casa.y, pai: casa.id }, true)) }, '＋ Outra casa neste nº (fundos, F2, salão…)'));
      }
      if (podeAjustar(casa)) corpo.append(ehAcrescentado(casa) ? enderecoAcrescentado(casa) : ajusteDaCasa(casa));
      if (cfg.urls.moradores) corpo.append(moradoresDaCasa(casa, d));
      if (cfg.urls.solicitacao) corpo.append(solicitacaoDaCasa(casa));
    }

    const detalhes = h('div', { class: 'cac-detalhes' });
    const acoes = h('div', { class: 'cac-ficha-acoes' });
    const botoes = h('div', { class: 'cac-situacoes', role: 'radiogroup', 'aria-label': 'Situação do imóvel' });
    function desenharDetalhesDaFicha() {
      detalhes.replaceChildren();
      for (const botao of botoes.children) botao.setAttribute('aria-checked', String(botao.dataset.id === d.situacao));
      acoes.hidden = !d.situacao;
      if (!d.situacao) return;
      if (M.INSPECIONADO.has(d.situacao)) {
        const larvas = h('input', { type: 'checkbox', id: 'cac-larvas' });
        larvas.checked = d.larvas;
        larvas.addEventListener('change', () => { d.larvas = larvas.checked; });
        // Controle do imóvel; o focal pede o larvicida (Natular ou Vectobac).
        const produtosDoImovel = h('div', { class: 'cac-chips cac-produtos', role: 'group', 'aria-label': 'Larvicida do tratamento focal' });
        const desenharProdutos = () => {
          produtosDoImovel.hidden = !d.tratamento_focal;
          produtosDoImovel.replaceChildren(h('span', { class: 'cac-nota' }, 'Larvicida:'), ...M.PRODUTOS.map(produto => {
            const marca = h('input', { type: 'checkbox' });
            marca.checked = d.focal_produto.includes(produto.id);
            marca.addEventListener('change', () => {
              d.focal_produto = marca.checked ? d.focal_produto.concat(produto.id) : d.focal_produto.filter(p => p !== produto.id);
            });
            return h('label', { class: 'cac-chip' }, marca, h('span', {}, produto.nome));
          }));
        };
        const chipsDoImovel = {};
        const chip = (rotulo, chave) => {
          const marca = h('input', { type: 'checkbox' });
          marca.checked = d[chave];
          marca.addEventListener('change', () => { d[chave] = marca.checked; if (chave === 'tratamento_focal') desenharProdutos(); });
          chipsDoImovel[chave] = marca;
          return h('label', { class: 'cac-chip' }, marca, h('span', {}, rotulo));
        };
        // O controle anotado num recipiente marca o mesmo controle no imóvel.
        const marcarControle = c => {
          const chave = { M: 'controle_mecanico', A: 'controle_alternativo', F: 'tratamento_focal' }[c];
          if (!chave || d[chave]) return;
          d[chave] = true;
          if (chipsDoImovel[chave]) chipsDoImovel[chave].checked = true;
          if (chave === 'tratamento_focal') desenharProdutos();
        };
        const marcarLarva = v => { if (v > 0 && !larvas.checked) { larvas.checked = true; d.larvas = true; } };
        // Totais do boletim: digitados, ou a soma dos tipos quando há tipo anotado.
        const totais = h('div', { class: 'cac-contadores' });
        const notaTotais = h('p', { class: 'cac-nota' });
        const desenharTotais = () => {
          const soma = M.recipientesPorTipo(d.recipientes).length ? M.somaDosTipos(d.recipientes) : null;
          notaTotais.textContent = soma ? 'Soma dos tipos anotados abaixo' : '';
          notaTotais.hidden = !soma;
          totais.replaceChildren(...(soma
            ? [['Existentes', soma.e], ['Com água', soma.a], ['Com larva', soma.l]].map(([rotulo, valor]) => h('div', { class: 'cac-contador cac-soma' }, h('span', {}, rotulo), h('output', {}, String(valor))))
            : [contador('Existentes', d.recipientes_existentes, v => { d.recipientes_existentes = v; }),
              contador('Com água', d.recipientes_agua, v => { d.recipientes_agua = v; }),
              contador('Com larva', d.recipientes_larva, v => { d.recipientes_larva = v; marcarLarva(v); })]));
        };
        const tipos = h('div', { class: 'cac-tipos' });
        const desenharTipos = () => {
          tipos.replaceChildren(...d.recipientes.map(linha => {
            const info = TIPO_RECIPIENTE.get(linha.t) || { nome: 'Tipo ' + linha.t, grupo: '' };
            const mudar = chave => v => { linha[chave] = v; if (chave === 'l') marcarLarva(v); desenharTotais(); };
            // Um controle por linha: tocar de novo tira; o focal pede o larvicida.
            const controles = h('div', { class: 'cac-tipo-controle', role: 'radiogroup', 'aria-label': 'Controle feito em ' + info.nome },
              h('span', {}, 'Controle:'),
              M.CONTROLES.map(c => h('button', { type: 'button', role: 'radio', 'aria-checked': String(linha.c === c.id),
                onclick: () => { linha.c = linha.c === c.id ? '' : c.id; if (linha.c !== 'F') delete linha.p; marcarControle(linha.c); S.fichaSuja = true; desenharTipos(); } }, c.nome)),
              linha.c === 'F' ? h('span', { class: 'cac-tipo-produto', role: 'radiogroup', 'aria-label': 'Larvicida em ' + info.nome },
                M.PRODUTOS.map(p => h('button', { type: 'button', role: 'radio', 'aria-checked': String(linha.p === p.id),
                  onclick: () => { linha.p = p.id; S.fichaSuja = true; desenharTipos(); } }, p.nome))) : null);
            return h('div', { class: 'cac-tipo' + (linha.c === 'F' && !linha.p ? ' falta' : '') },
              h('div', { class: 'cac-tipo-topo' }, h('strong', {}, codigoDoTipo(linha.t)), h('span', {}, info.nome, info.grupo ? h('small', {}, ' · ' + info.grupo) : null),
                h('button', { type: 'button', class: 'cac-tipo-tirar', 'aria-label': 'Tirar ' + info.nome, onclick: () => { d.recipientes = d.recipientes.filter(r => r !== linha); desenharTipos(); desenharTotais(); } }, '×')),
              h('div', { class: 'cac-contadores' }, contador('Existentes', linha.e || 0, mudar('e')), contador('Com água', linha.a || 0, mudar('a')), contador('Com larva', linha.l || 0, mudar('l'))),
              controles);
          }));
        };
        const escolherTipo = h('select', { class: 'cac-tipo-escolha', 'aria-label': 'Anotar tipo de recipiente' },
          h('option', { value: '' }, '＋ Anotar tipo de recipiente…'),
          GRUPOS_RECIPIENTE.map(grupo => h('optgroup', { label: `${grupo.g} · ${grupo.nome}` }, grupo.tipos.map(([numero, nome]) => h('option', { value: String(numero) }, `${numero} · ${nome}`)))));
        escolherTipo.addEventListener('change', () => {
          const t = parseInt(escolherTipo.value, 10);
          escolherTipo.value = '';
          if (!t) return;
          // O mesmo tipo pode ter mais de uma linha, cada uma com o seu controle.
          // Com tipo anotado, os totais viram a soma dos tipos: o primeiro tipo herda os totais já digitados,
          // senão "com água" e "com larva" sumiriam e a visita seria gravada sem eles.
          const primeiro = !M.recipientesPorTipo(d.recipientes).length;
          const digitado = v => primeiro ? Math.max(0, Math.min(999, parseInt(v, 10) || 0)) : 0;
          const larva = digitado(d.recipientes_larva), agua = Math.max(digitado(d.recipientes_agua), larva);
          d.recipientes.push({ t, e: Math.max(1, digitado(d.recipientes_existentes), agua), a: agua, l: larva });
          desenharTipos(); desenharTotais();
          const linhas = tipos.querySelectorAll('.cac-tipo');
          const posicao = d.recipientes.length - 1;
          if (linhas[posicao]) linhas[posicao].scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        });
        desenharTotais(); desenharTipos();
        detalhes.append(
          h('h3', {}, 'Recipientes'),
          totais, notaTotais,
          ...(GRUPOS_RECIPIENTE.length ? [h('h3', {}, 'Tipos de recipiente'), tipos, escolherTipo] : []),
          h('div', { class: 'cac-larvas' }, h('label', { for: 'cac-larvas' }, larvas, h('span', {}, '🟣 Imóvel com larva')), contador('Tubitos', d.tubitos, v => { d.tubitos = v; })),
          h('h3', {}, 'Controle feito no imóvel'),
          h('div', { class: 'cac-chips' }, chip('Mecânico', 'controle_mecanico'), chip('Alternativo', 'controle_alternativo'), chip('Focal', 'tratamento_focal')),
          produtosDoImovel);
        desenharProdutos();
      }
      const obs = h('textarea', { rows: '2', maxlength: '1000', placeholder: 'Observação (opcional)', 'aria-label': 'Observação' });
      obs.value = d.observacao;
      obs.addEventListener('input', () => { d.observacao = obs.value; });
      detalhes.append(obs);
    }
    for (const s of M.SITUACOES.filter(s => !M.OCULTAS.has(s.id) || s.id === d.situacao)) {
      botoes.append(h('button', { type: 'button', role: 'radio', dataset: { id: s.id }, style: `--cor:${s.cor};--clara:${s.clara}`, onclick: () => { d.situacao = s.id; desenharDetalhesDaFicha(); } },
        h('span', { 'aria-hidden': 'true' }, s.icone), s.nome));
    }
    const salvar = seguir => {
      if (!d.situacao || S.fichaCasa !== casa) return;
      if (M.INSPECIONADO.has(d.situacao)) {
        if (d.recipientes.some(r => r.c === 'F' && !r.p)) { avisar('Escolha o larvicida (Natular ou Vectobac) do recipiente com focal.', 'ruim'); return; }
        if (d.tratamento_focal && !d.focal_produto.length && !d.recipientes.some(r => r.c === 'F')) { avisar('Escolha o larvicida do tratamento focal: Natular ou Vectobac.', 'ruim'); return; }
      }
      const atual = S.ultimas.get(casa.id);
      if ((atual ? atual.u : null) !== versaoAoAbrir) {
        // Outro agente (ou outra aba) registrou a casa com a ficha aberta: mostra o que chegou e deixa salvar
        // a anotação desta ficha também, em vez de obrigar a refazer tudo. As duas ficam no histórico.
        const s = atual && M.POR_ID[atual.s];
        const quem = atual ? ` (${s ? s.nome : atual.s}${atual.a ? ' por ' + primeiroNome(atual.a) : ''}${atual.h ? ' às ' + horaBr(atual.h) : ''})` : '';
        if (!window.confirm(`Chegou outro registro deste imóvel enquanto a ficha estava aberta${quem}.

Salvar a sua visita também? As duas ficam no histórico.`)) return;
      }
      let alvo = casa;
      if (nova) {
        const numero = $('cac-nova-numero').value.trim(), rua = $('cac-nova-rua').value.trim(), complemento = $('cac-nova-complemento').value.trim();
        if (!rua || !numero) { avisar('Informe a rua e o número do imóvel.', 'ruim'); return; }
        // O mesmo endereço já está na lista: registra nele, sem criar outro igual.
        const igual = M.casasParecidas(casasDe(casa.bloco), rua, numero, complemento).find(a => a.igual);
        if (igual) {
          if (window.confirm(`${igual.casa.rua}, ${igual.casa.n}${igual.casa.cp ? ' ' + igual.casa.cp : ''} já está na lista. Abrir esse imóvel para registrar?`)) { S.fichaSuja = false; abrirCasa(igual.casa); }
          return;
        }
        // Unidade do mesmo número fica no ponto da casa de onde veio; senão, onde a pessoa está (se estiver
        // mesmo no quarteirão) ou no centro dele, e em seguida ela arrasta o número até o lugar certo.
        const ponto = casa.pai ? [casa.y, casa.x] : M.localDoImovelNovo(casa.bloco, S.seguindoGps ? S.gps : null, Date.now());
        alvo = { id: 'novo-' + M.uuid().replace(/[^A-Za-z0-9]/g, '').slice(0, 20), rua, n: numero.slice(0, 20), cp: complemento.slice(0, 60), y: ponto[0], x: ponto[1], bloco: casa.bloco, extra: true };
      }
      registrar(alvo, d, seguir, Boolean(nova) && !casa.pai);
    };
    acoes.append(h('p', { class: 'cac-nota-salvar' }, 'Confira o endereço e a situação. A visita fica guardada no aparelho até o envio.'), h('button', { type: 'button', class: 'cac-botao', onclick: () => salvar(false) }, 'Salvar'),
      h('button', { type: 'button', class: 'cac-botao forte', onclick: () => salvar(true) }, 'Salvar e próxima ▶'));
    corpo.append(h('h3', {}, 'Situação do imóvel'), botoes, detalhes);
    $('cac-ficha').querySelector('.cac-folha').append(acoes);
    desenharDetalhesDaFicha();
    $('cac-ficha').hidden = false;
    document.querySelector('.cac-corpo').inert = true;
    document.querySelector('.cac-topo').inert = true;
    corpo.querySelector('button')?.focus();
  }

  // Trocar de imóvel com a ficha aberta: pergunta antes de perder o que já foi marcado.
  function trocarFicha(abrir) {
    if (S.fichaSuja && !window.confirm('Sair sem salvar as alterações desta visita?')) return;
    S.fichaSuja = false;
    abrir();
  }

  // Uma linha da lista de casas: número com a cor da situação, complemento e o que já foi registrado.
  function linhaDaCasa(casa, aoTocar) {
    const visita = S.ultimas.get(casa.id), cor = M.corDaCasa(visita, casa.bloco.estado.inicio);
    const s = visita ? M.POR_ID[visita.s] : null;
    const texto = !visita ? 'toque para registrar'
      : `${s.icone} ${s.nome}${visita.l ? ' · com larva' : ''} · ${visita.d === S.hoje ? horaBr(visita.h) : dataBr(visita.d)}${visita.a ? ' · ' + primeiroNome(visita.a) : ''}${visita.pendente ? ' · a enviar' : ''}`;
    return h('button', { type: 'button', class: 'cac-linha-casa' + (cor.apagada ? ' apagada' : ''), onclick: aoTocar },
      h('span', { class: 'cac-casa-num', style: `background:${cor.fundo};color:${cor.texto};border-color:${cor.cor}` }, casa.n),
      h('span', { class: 'cac-linha-meio' }, casa.cp ? h('small', {}, casa.cp) : null, h('span', {}, texto)));
  }

  // Números empilhados no mapa: a pessoa escolhe qual dos imóveis daquele ponto vai registrar.
  function escolherCasa(casas, aoEscolher = abrirCasa, titulo = 'Qual imóvel?') {
    S.fichaCasa = null; S.fichaSuja = false;
    S.focoAnterior = document.activeElement;
    $('cac-ficha').querySelector('.cac-ficha-acoes')?.remove();
    $('cac-ficha-titulo').textContent = titulo;
    $('cac-ficha-sub').textContent = `${plural(casas.length, 'imóvel', 'imóveis')} no mesmo ponto do mapa`;
    $('cac-ficha-corpo').replaceChildren(h('div', { class: 'cac-casas cac-escolha' }, casas.map(casa => linhaDaCasa(casa, () => aoEscolher(casa)))));
    $('cac-ficha').hidden = false;
    document.querySelector('.cac-corpo').inert = true;
    document.querySelector('.cac-topo').inert = true;
    $('cac-ficha-corpo').querySelector('button')?.focus();
  }

  function mostrarVisita(casa) {
    S.fichaSuja = false;
    $('cac-ficha').querySelector('.cac-ficha-acoes')?.remove();
    const v = S.ultimas.get(casa.id);
    $('cac-ficha-titulo').textContent = `${casa.rua}, ${casa.n}`;
    $('cac-ficha-sub').textContent = `${nomeDoBloco(casa.bloco)} · SC ${casa.bloco.s}`;
    const corpo = $('cac-ficha-corpo');
    corpo.replaceChildren(v ? resumoDaVisita(v) : h('p', { class: 'cac-ultima' }, 'Sem visita registrada no período.'), historicoDaCasa(casa, ''));
    $('cac-ficha').hidden = false;
  }

  // Histórico do imóvel: todas as visitas, buscadas no servidor ao abrir a ficha. Sem internet, mostra o
  // que o aparelho já tem (a última visita e as que ainda não foram enviadas).
  const HISTORICO_VALE_MS = 5 * 60 * 1000;
  async function buscarHistorico(imovel) {
    const guardado = S.historicos.get(imovel);
    if (guardado && Date.now() - guardado.em < HISTORICO_VALE_MS) return guardado;
    const url = cfg.urls.historico + (cfg.urls.historico.includes('?') ? '&' : '?') + 'imovel=' + encodeURIComponent(imovel);
    const dados = await pedir(url);
    const historico = { visitas: dados.visitas || [], mais: Boolean(dados.mais), em: Date.now() };
    S.historicos.set(imovel, historico);
    return historico;
  }

  function historicoDaCasa(casa, ultima) {
    const conta = h('span', { class: 'cac-historico-conta' });
    const lista = h('ol', { class: 'cac-historico-lista' });
    const nota = h('p', { class: 'cac-nota', hidden: true });
    const caixa = h('details', { class: 'cac-historico' }, h('summary', {}, h('span', {}, ultima || 'Histórico do imóvel'), conta), lista, nota);
    const desenharLista = (doServidor, aviso) => {
      // A última visita conhecida entra sempre: pode ter sido enviada depois de o histórico chegar.
      const conhecida = S.visitas.get(casa.id);
      const daFila = S.fila.filter(envio => envio.imovel === casa.id).map(envio => M.comoRegistro(envio, eu()));
      const visitas = M.historicoDoImovel((doServidor || []).concat(conhecida ? [conhecida] : []), daFila, casa.id);
      caixa.hidden = !visitas.length;
      conta.textContent = doServidor ? `Histórico: ${plural(visitas.length, 'visita', 'visitas')}` : 'Ver histórico';
      lista.replaceChildren(...visitas.map(v => h('li', { class: v.pendente ? 'pendente' : null }, resumoDaVisita(v))));
      nota.textContent = aviso || '';
      nota.hidden = !aviso;
    };
    if (!cfg.urls.historico) { desenharLista(null, ''); return caixa; }
    desenharLista(null, 'Buscando as visitas anteriores…');
    buscarHistorico(casa.id)
      .then(historico => desenharLista(historico.visitas, historico.mais ? `Mostrando as ${historico.visitas.length} visitas mais recentes.` : ''))
      .catch(() => desenharLista(null, 'Sem conexão: mostrando só as visitas guardadas neste aparelho.'));
    return caixa;
  }

  /* Moradores e telefones do imóvel. Dado pessoal: só a equipe logada vê, e nada disso vai no mapa.
     O que muda aqui sai junto com a visita salva (funciona sem internet, como a visita). */
  function moradoresDaCasa(casa, d) {
    const conta = h('span', { class: 'cac-historico-conta' });
    const lista = h('ul', { class: 'cac-moradores-lista' });
    const nota = h('p', { class: 'cac-nota', hidden: true });
    const nome = h('input', { type: 'text', maxlength: '120', placeholder: 'Nome', autocomplete: 'off', 'aria-label': 'Nome do morador' });
    const telefone = h('input', { type: 'tel', inputmode: 'tel', maxlength: '20', placeholder: 'Telefone com DDD', autocomplete: 'off', 'aria-label': 'Telefone do morador' });
    const botaoIncluir = h('button', { type: 'button', class: 'cac-botao', onclick: () => incluir() }, 'Incluir');
    const caixa = h('details', { class: 'cac-historico cac-moradores' }, h('summary', {}, h('span', {}, '👪 Moradores'), conta), lista,
      h('div', { class: 'cac-morador-novo' }, nome, telefone, botaoIncluir), nota);
    let doServidor = S.moradores.get(casa.id) || null, aviso = '';
    const daFicha = () => ({ imovel: casa.id, moradores: d.moradores, moradores_removidos: d.moradores_removidos });
    const desenharLista = () => {
      const atuais = M.moradoresDoImovel(doServidor || [], S.fila.concat([daFicha()]), casa.id);
      conta.textContent = atuais.length ? plural(atuais.length, 'morador', 'moradores') : 'Anotar';
      lista.replaceChildren(...atuais.map(m => {
        const conferir = !M.telefoneValido(m.telefone);
        return h('li', { class: conferir ? 'conferir' : null },
          h('span', {}, h('strong', {}, m.nome || 'Sem nome'), m.telefone ? h('a', { href: 'tel:' + m.telefone }, '📞 ' + M.telefoneBr(m.telefone)) : null,
            conferir ? h('small', { class: 'cac-alerta-texto' }, '⚠ telefone incompleto: confira') : null,
            m.pendente ? h('small', {}, 'ainda não enviado') : null),
          conferir ? h('button', { type: 'button', class: 'cac-botao', onclick: () => corrigir(m) }, 'Corrigir') : null,
          h('button', { type: 'button', class: 'cac-tipo-tirar', 'aria-label': 'Tirar ' + (m.nome || 'morador'), onclick: () => tirar(m) }, '×'));
      }));
      const mudou = d.moradores.length || d.moradores_removidos.length;
      nota.textContent = mudou ? 'Os moradores são guardados quando você salva a visita.' : aviso;
      nota.hidden = !nota.textContent;
    };
    const incluir = () => {
      const n = nome.value.trim(), t = telefone.value.trim();
      if (!n && !t) { nome.focus(); return; }
      // Telefone que parece incompleto entra assim mesmo (o que foi anotado não se perde) e fica marcado para conferir.
      if (!M.telefoneValido(t)) avisar('Telefone parece incompleto (use DDD e número, como (16) 99999-9999). Ficou anotado como está: confira e corrija.', 'ruim');
      const novo = { u: corrigindo ? corrigindo.u : M.uuid(), nome: n, telefone: M.telefoneDigitos(t).slice(0, 20) };
      d.moradores = d.moradores.filter(x => x.u !== novo.u).concat(novo);
      corrigindo = null; botaoIncluir.textContent = 'Incluir';
      nome.value = ''; telefone.value = '';
      S.fichaSuja = true;
      desenharLista();
      nome.focus();
    };
    // Corrigir: os dados vão para os campos de cima; ao incluir, substituem os do mesmo morador. Até lá ele
    // continua na lista como estava (nada some se a pessoa desistir da correção).
    let corrigindo = null;
    const corrigir = m => {
      corrigindo = m;
      nome.value = m.nome || ''; telefone.value = m.telefone || '';
      botaoIncluir.textContent = 'Salvar correção';
      telefone.focus();
    };
    const tirar = m => {
      if (!window.confirm(`Tirar ${m.nome || 'este morador'} da lista do imóvel?`)) return;
      const local = d.moradores.findIndex(x => x.u === m.u);
      if (local >= 0) d.moradores.splice(local, 1);
      // Se o servidor ou outra visita guardada já conhecem o morador, a remoção vai junto com a visita.
      if (M.moradoresDoImovel(doServidor || [], S.fila, casa.id).some(x => x.u === m.u)) d.moradores_removidos.push(m.u);
      S.fichaSuja = true;
      desenharLista();
    };
    telefone.addEventListener('keydown', evento => { if (evento.key === 'Enter') { evento.preventDefault(); incluir(); } });
    desenharLista();
    const url = cfg.urls.moradores + (cfg.urls.moradores.includes('?') ? '&' : '?') + 'imovel=' + encodeURIComponent(casa.id);
    pedir(url).then(dados => { doServidor = dados.moradores || []; S.moradores.set(casa.id, doServidor); aviso = ''; desenharLista(); })
      .catch(() => { aviso = doServidor ? 'Sem conexão: lista guardada neste aparelho.' : 'Sem conexão: os moradores já anotados aparecem quando houver internet.'; desenharLista(); });
    return caixa;
  }

  // ---------------------------------------------------------------- solicitações (ofícios)
  const chaveFoto = uuid => '/__casa-a-casa/foto/' + uuid;
  async function guardarFoto(uuid, blob) {
    try {
      const cache = await caches.open(CACHE_DADOS);
      await cache.put(chaveFoto(uuid), new Response(blob, { headers: { 'Content-Type': blob.type || 'image/jpeg' } }));
      return true;
    } catch (e) {
      // Sem Cache Storage: a foto fica na memória até o envio (perde-se se a página recarregar).
      S.fotosNaMemoria.set(uuid, blob);
      return false;
    }
  }
  async function lerFoto(uuid) {
    if (S.fotosNaMemoria.has(uuid)) return S.fotosNaMemoria.get(uuid);
    try {
      const resposta = await (await caches.open(CACHE_DADOS)).match(chaveFoto(uuid));
      return resposta ? await resposta.blob() : null;
    } catch (e) { return null; }
  }
  async function apagarFoto(uuid) {
    S.fotosNaMemoria.delete(uuid);
    try { await (await caches.open(CACHE_DADOS)).delete(chaveFoto(uuid)); } catch (e) { /* sem Cache Storage */ }
  }

  /* Envia dados (JSON no campo "dados") e, se houver, a foto. Devolve { ok, json }, { repetir } (tenta depois)
     ou { motivo } (recusado). Token de formulário vencido: renova e repete uma vez. */
  async function postarComFoto(url, dados, blob, repetirCsrf = true) {
    const corpo = new FormData();
    corpo.append('dados', JSON.stringify(dados));
    if (blob) corpo.append('foto', blob, 'solicitacao.jpg');
    // Foto com sinal fraco demora: prazo maior que o dos outros pedidos.
    const [resposta, json] = await buscarComPrazo(url, { method: 'POST', credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'same-origin',
      headers: { Accept: 'application/json', 'X-CSRFToken': S.csrf }, body: corpo }, 90000, async resposta => [resposta,
      !resposta.redirected && (resposta.headers.get('Content-Type') || '').includes('json') ? await resposta.json().catch(() => null) : null]);
    if (resposta.redirected || [401, 403, 404].includes(resposta.status)) { const erro = new Error('Entre de novo para continuar.'); erro.sessao = true; throw erro; }
    if (resposta.ok && json && json.ok) return { ok: true, json };
    const csrf = resposta.status === 400 && (!json || json.error === 'CSRF token missing or invalid' || Boolean(json.errors && json.errors.csrf_token));
    if (csrf && repetirCsrf) {
      const estado = await pedir(cfg.urls.estado + (cfg.urls.estado.includes('?') ? '&' : '?') + 'desde=' + S.cursor);
      S.csrf = estado.csrf || S.csrf;
      return postarComFoto(url, dados, blob, false);
    }
    if (resposta.status >= 500 || csrf || (json && json.repetir)) return { repetir: true };
    return { motivo: (json && json.erro) || 'Recusado pelo servidor.' };
  }

  // Envia uma solicitação guardada no aparelho; a que chegou entra na lista do imóvel (vale sem internet depois).
  async function enviarSolicitacao(registro) {
    const { foto, por, por_nome, ...dados } = registro;
    const blob = foto ? await lerFoto(registro.uuid) : null;
    // A foto sumiu do aparelho (o navegador liberou espaço): a solicitação vai sem ela, mas a pessoa fica sabendo.
    if (foto && !blob) avisar(`A foto da solicitação em ${registro.logradouro || 'imóvel'}, ${registro.numero || 's/n'} não estava mais guardada neste aparelho. Ela foi enviada sem foto: anexe a foto numa correção.`, 'ruim');
    const resultado = await postarComFoto(cfg.urls.solicitacao, dados, blob);
    const nova = resultado.ok && resultado.json.solicitacao;
    if (nova && S.solicitacoesDoImovel.has(registro.imovel)) {
      S.solicitacoesDoImovel.set(registro.imovel, [nova].concat(S.solicitacoesDoImovel.get(registro.imovel).filter(s => s.id !== nova.id)));
    }
    if (resultado.ok && S.redesenharSolicitacoes) setTimeout(S.redesenharSolicitacoes, 0);
    return resultado;
  }

  // Foto reduzida (até 1600 px) com a faixa de data, hora, endereço e coordenadas gravada na imagem.
  async function carimbarFoto(arquivo, linhas) {
    try {
      const imagem = await createImageBitmap(arquivo, { imageOrientation: 'from-image' });
      const escala = Math.min(1, 1600 / Math.max(imagem.width, imagem.height));
      const largura = Math.round(imagem.width * escala), altura = Math.round(imagem.height * escala);
      const tela = document.createElement('canvas');
      tela.width = largura; tela.height = altura;
      const ctx = tela.getContext('2d');
      ctx.drawImage(imagem, 0, 0, largura, altura);
      const fonte = Math.max(14, Math.round(largura / 42)), linha = Math.round(fonte * 1.35);
      const faixa = linha * linhas.length + Math.round(fonte * 0.8);
      ctx.fillStyle = 'rgba(0, 0, 0, .6)';
      ctx.fillRect(0, altura - faixa, largura, faixa);
      ctx.fillStyle = '#fff';
      ctx.font = `600 ${fonte}px system-ui, sans-serif`;
      ctx.textBaseline = 'top';
      linhas.forEach((texto, i) => ctx.fillText(texto, Math.round(fonte * 0.6), altura - faixa + Math.round(fonte * 0.4) + i * linha, largura - fonte * 1.2));
      const blob = await new Promise(pronto => tela.toBlob(pronto, 'image/jpeg', 0.82));
      if (blob) return blob;
    } catch (e) { /* formato que o navegador não abre (HEIC): vai a foto original, o servidor converte */ }
    return arquivo;
  }

  function posicaoAtual(espera = 15000) {
    return new Promise(pronto => {
      if (!navigator.geolocation) { pronto(null); return; }
      navigator.geolocation.getCurrentPosition(
        p => pronto({ lat: p.coords.latitude, lng: p.coords.longitude, precisao: p.coords.accuracy }),
        () => pronto(null), { enableHighAccuracy: true, timeout: espera, maximumAge: 30000 });
    });
  }

  /* Tipos de problema: a lista única (a mesma da Prefeitura integrada), que a página já traz em ordem
     alfabética, mais os criados ou mudados neste aparelho. "Outro" fica sempre por último. */
  function listaDeCategorias() {
    const daPagina = Array.isArray(cfg.categorias_solicitacao) ? cfg.categorias_solicitacao : [];
    const porChave = new Map(daPagina.map(c => [c.chave, c]));
    for (const c of lerLocal(CATEGORIAS, [])) {
      if (c.ativo === false) porChave.delete(c.chave);
      else porChave.set(c.chave, Object.assign({}, porChave.get(c.chave), c));
    }
    const ehOutro = c => Boolean(c.outro) || c.chave === 'OUTRO' || c.chave === 'outro';
    const todos = Array.from(porChave.values());
    const daLista = todos.filter(c => !ehOutro(c) && !c.pendente);
    const novos = todos.filter(c => !ehOutro(c) && c.pendente);
    return daLista.concat(novos).sort((a, b) => a.nome.localeCompare(b.nome, 'pt-BR')).concat(todos.filter(ehOutro));
  }
  function guardarCategoria(tipo) {
    const locais = lerLocal(CATEGORIAS, []).filter(c => c.chave !== tipo.chave);
    if (tipo.manter !== false) locais.push(tipo);
    salvarLocal(CATEGORIAS, locais);
  }
  // O servidor confirmou o tipo criado sem internet; com nome repetido, ele devolve o tipo que já existia.
  function confirmarCategoria(local, doServidor) {
    guardarCategoria({ chave: local.chave, manter: false });
    if (doServidor.chave !== local.chave) {
      const trocar = lista => lista.map(r => (r.categoria === local.chave ? Object.assign({}, r, { categoria: doServidor.chave, categoria_nome: doServidor.nome }) : r));
      S.solicitacoes = mudarGuardado(SOLICITACOES, trocar) || trocar(S.solicitacoes);
    }
    // Até a página recarregar, o tipo confirmado continua na lista deste aparelho.
    if (!(Array.isArray(cfg.categorias_solicitacao) ? cfg.categorias_solicitacao : []).some(c => c.chave === doServidor.chave)) {
      guardarCategoria({ chave: doServidor.chave, nome: doServidor.nome, propria: true, pode_editar: Boolean(doServidor.nova) || doServidor.chave === local.chave });
    }
  }
  // Ao abrir: some o que a página já traz (já confirmado) e o que foi tirado da lista e a página já não mostra.
  function limparCategoriasLocais() {
    const daPagina = new Set((Array.isArray(cfg.categorias_solicitacao) ? cfg.categorias_solicitacao : []).map(c => c.chave));
    salvarLocal(CATEGORIAS, lerLocal(CATEGORIAS, []).filter(c => c.pendente || (c.ativo === false ? daPagina.has(c.chave) : !daPagina.has(c.chave))));
  }
  const chaveDeCategoria = () => 'U-' + M.uuid().replace(/[^A-Za-z0-9]/g, '').slice(-12).toUpperCase();
  const nomeDeCategoria = valor => { const nome = String(valor || '').replace(/\s+/g, ' ').trim().slice(0, 80); return nome.charAt(0).toUpperCase() + nome.slice(1); };

  /* Problema para outro setor resolver (lixo, terreno, piscina…): tipo, setor, descrição, foto com data e
     coordenadas. Guardada no aparelho e enviada ao escritório, onde vira ofício. Independe da visita. */
  function solicitacaoDaCasa(casa) {
    const categoria = h('select', { 'aria-label': 'Tipo do problema' });
    const editarTipo = h('div', { class: 'cac-tipo-acoes', hidden: true });
    const notaAnimal = h('p', { class: 'cac-nota cac-nota-animal', hidden: true },
      '🐾 Atendido pelo nosso setor.');
    const notaPrefeitura = h('p', { class: 'cac-nota' }, '🏛️ Com ou sem foto, a solicitação também abre uma comunicação no mapa da Prefeitura integrada, com o mesmo tipo; quando a equipe comprovar o serviço, ela fica Resolvida aqui.');
    const desenharCategorias = escolhida => {
      const todas = listaDeCategorias(), animais = todas.filter(c => c.sinantropico);
      categoria.replaceChildren(h('option', { value: '' }, 'Tipo do problema…'),
        ...todas.filter(c => !c.sinantropico).map(c => h('option', { value: c.chave }, c.nome)),
        animais.length ? h('optgroup', { label: 'Animais sinantrópicos (nosso setor)' }, animais.map(c => h('option', { value: c.chave }, c.nome))) : null,
        cfg.urls.categorias ? h('option', { value: '__novo' }, '＋ Criar outro tipo…') : null);
      categoria.value = escolhida && todas.some(c => c.chave === escolhida) ? escolhida : '';
      const atual = todas.find(c => c.chave === categoria.value);
      editarTipo.hidden = !(atual && atual.pode_editar);
      // Animal sinantrópico: atendido pelo próprio setor; a foto ajuda, mas não é obrigatória.
      const animal = Boolean(atual && atual.sinantropico);
      notaAnimal.hidden = !animal;
      if (animal && !destino.value.trim()) destino.value = 'Vigilância Sanitária';
    };
    const criarTipo = () => {
      const nome = nomeDeCategoria(window.prompt('Nome do novo tipo de problema (ex.: Calha entupida):') || '');
      if (!nome) { desenharCategorias(''); return; }
      if (nome.length < 3) { avisar('Dê um nome com 3 letras ou mais.', 'ruim'); desenharCategorias(''); return; }
      const igual = listaDeCategorias().find(c => c.nome.toLocaleLowerCase('pt-BR') === nome.toLocaleLowerCase('pt-BR'));
      if (igual) { desenharCategorias(igual.chave); avisar('Esse tipo já existe: ficou escolhido.'); return; }
      const tipo = { chave: chaveDeCategoria(), nome, propria: true, pode_editar: true, pendente: true };
      guardarCategoria(tipo);
      desenharCategorias(tipo.chave);
      avisar(`Tipo “${nome}” criado. Ele fica disponível para toda a equipe ✔`, 'bom');
      ciclo();
    };
    const mudarTipo = async tirar => {
      const atual = listaDeCategorias().find(c => c.chave === categoria.value);
      if (!atual) return;
      const nome = tirar ? atual.nome : nomeDeCategoria(window.prompt('Novo nome para este tipo de problema:', atual.nome) || '');
      if (!tirar && (!nome || nome === atual.nome)) return;
      if (!tirar && nome.length < 3) { avisar('Dê um nome com 3 letras ou mais.', 'ruim'); return; }
      if (tirar && !window.confirm(`Tirar “${atual.nome}” da lista de tipos? As solicitações já feitas mantêm o nome.`)) return;
      if (atual.pendente) {
        // Ainda não foi para o servidor: muda só aqui.
        guardarCategoria(tirar ? { chave: atual.chave, manter: false } : Object.assign({}, atual, { nome }));
      } else {
        try {
          const resposta = await pedir(cfg.urls.categoria_editar, tirar ? { chave: atual.chave, ativo: false } : { chave: atual.chave, nome });
          guardarCategoria(tirar ? { chave: atual.chave, ativo: false } : Object.assign({}, atual, { nome: resposta.categoria.nome }));
        } catch (erro) {
          avisar(navigator.onLine ? (erro.message || 'Não foi possível mudar o tipo.') : 'Para mudar um tipo que já foi enviado é preciso internet.', 'ruim');
          return;
        }
      }
      desenharCategorias(tirar ? '' : atual.chave);
      avisar(tirar ? 'Tipo tirado da lista.' : 'Tipo renomeado ✔', 'bom');
    };
    editarTipo.append(h('button', { type: 'button', class: 'cac-botao', onclick: () => mudarTipo(false) }, '✏️ Renomear tipo'),
      h('button', { type: 'button', class: 'cac-botao', onclick: () => mudarTipo(true) }, 'Tirar da lista'));
    categoria.addEventListener('change', () => { if (categoria.value === '__novo') criarTipo(); else desenharCategorias(categoria.value); });
    const destino = h('input', { type: 'text', list: 'cac-destinos', maxlength: '120', placeholder: 'Encaminhar para (setor), se souber', 'aria-label': 'Encaminhar para' });
    desenharCategorias('');
    const descricao = h('textarea', { rows: '3', maxlength: '2000', placeholder: 'O que foi encontrado? Ex.: quintal com pneus e entulho acumulando água.', 'aria-label': 'Descrição do problema' });
    const camera = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true });
    const galeria = h('input', { type: 'file', accept: 'image/*', hidden: true });
    const previa = h('div', { class: 'cac-foto-previa' });
    const local = h('p', { class: 'cac-nota cac-local' });
    let foto = null, fotoRemovida = false, posicao = null, buscando = null, endereco = null;
    const desenharLocal = () => {
      local.textContent = posicao ? `📍 ${posicao.lat.toFixed(5)}, ${posicao.lng.toFixed(5)}${posicao.precisao ? ' (± ' + Math.round(posicao.precisao) + ' m)' : ''}`
        : buscando ? '📍 Buscando o GPS…' : `📍 Sem GPS: vale a posição do imóvel no mapa (${casa.y.toFixed(5)}, ${casa.x.toFixed(5)})`;
    };
    const localizar = () => {
      if (!buscando) buscando = posicaoAtual().then(p => { if (p) posicao = p; buscando = null; desenharLocal(); return posicao; });
      desenharLocal();
      return buscando;
    };
    const escolher = async arquivo => {
      if (!arquivo) return;
      previa.replaceChildren(h('p', { class: 'cac-nota' }, 'Preparando a foto…'));
      if (!posicao) await Promise.race([localizar(), new Promise(pronto => setTimeout(pronto, 8000))]);
      const agora = new Date();
      const ponto = posicao || { lat: casa.y, lng: casa.x };
      foto = await carimbarFoto(arquivo, [
        `${agora.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo' })} ${horaBr(agora.toISOString())} · ${casa.rua}, ${casa.n}${casa.cp ? ' · ' + casa.cp : ''}`,
        `${ponto.lat.toFixed(6)}, ${ponto.lng.toFixed(6)}${posicao && posicao.precisao ? ' (± ' + Math.round(posicao.precisao) + ' m)' : ' (posição do mapa)'} · Orlândia-SP`]);
      if (endereco) URL.revokeObjectURL(endereco);
      endereco = URL.createObjectURL(foto);
      mostrarFoto(endereco, true);
    };
    camera.addEventListener('change', () => { escolher(camera.files[0]); camera.value = ''; });
    galeria.addEventListener('change', () => { escolher(galeria.files[0]); galeria.value = ''; });
    // Solicitações deste imóvel: as do servidor e as que ainda estão no aparelho; cada uma pode ser corrigida ou excluída.
    const conta = h('span', { class: 'cac-historico-conta' }, 'Foto e local');
    const lista = h('ul', { class: 'cac-solicitacoes-lista' });
    const titulo = h('p', { class: 'cac-solicitacao-titulo' }, 'Nova solicitação');
    const cancelar = h('button', { type: 'button', class: 'cac-botao', hidden: true, onclick: () => limpar() }, 'Cancelar correção');
    const botaoGuardar = h('button', { type: 'button', class: 'cac-botao forte', onclick: () => guardar() }, 'Guardar solicitação');
    // A lista do servidor fica no mapa compartilhado: o envio em segundo plano a atualiza e redesenha esta ficha.
    if (!S.solicitacoesDoImovel.has(casa.id)) S.solicitacoesDoImovel.set(casa.id, []);
    const doServidor = () => S.solicitacoesDoImovel.get(casa.id) || [];
    let editando = null;
    const nomeDoTipo = chave => (listaDeCategorias().find(c => c.chave === chave) || {}).nome;
    const podeExcluir = s => s.pendente || cfg.admin || (eu() && s.agente_id === eu().id);
    const desenharLista = () => {
      const daFila = S.solicitacoes.filter(r => r.imovel === casa.id).map(r => Object.assign({}, r, {
        pendente: true, categoria_nome: nomeDoTipo(r.categoria) || r.categoria_nome || r.categoria,
        quando: new Date(r.horario).toLocaleString('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }),
      }));
      const itens = daFila.concat(doServidor().filter(s => !s.excluida && !daFila.some(r => r.uuid === s.u)));
      conta.textContent = itens.length ? plural(itens.length, 'registrada', 'registradas') : 'Foto e local';
      lista.replaceChildren(...itens.map(s => h('li', { class: editando && editando.chave === (s.id || s.uuid) ? 'editando' : null },
        s.foto && !s.pendente ? h('img', { src: s.foto, alt: '', loading: 'lazy' }) : null,
        h('div', {},
          h('strong', {}, s.categoria_nome),
          h('small', {}, [s.pendente ? 'ainda não enviada' : s.status_nome, s.quando, s.pendente ? '' : s.agente].filter(Boolean).join(' · ')),
          h('span', {}, s.descricao),
          s.prefeitura ? h('small', {}, `🏛️ Prefeitura integrada nº ${s.prefeitura.numero} · ${s.prefeitura.status_nome}`) : null,
          s.historico && s.historico.length ? h('small', {}, `${s.historico[0].acao} por ${s.historico[0].por} em ${s.historico[0].quando}`) : null),
        h('div', { class: 'cac-solicitacao-botoes' },
          h('button', { type: 'button', class: 'cac-botao', onclick: () => corrigir(s) }, '✏️ Corrigir'),
          podeExcluir(s) ? h('button', { type: 'button', class: 'cac-botao perigo', onclick: () => excluir(s) }, '🗑️ Excluir') : null))));
      lista.hidden = !itens.length;
    };
    const mostrarFoto = (src, removivel) => {
      previa.replaceChildren(h('img', { src, alt: 'Foto da solicitação' }),
        removivel ? h('button', { type: 'button', class: 'cac-tipo-tirar', 'aria-label': 'Tirar a foto', onclick: () => { foto = null; fotoRemovida = true; previa.replaceChildren(); } }, '×') : null);
    };
    const limpar = () => {
      editando = null; foto = null; fotoRemovida = false;
      desenharCategorias(''); destino.value = ''; descricao.value = ''; previa.replaceChildren();
      titulo.textContent = 'Nova solicitação'; botaoGuardar.textContent = 'Guardar solicitação'; cancelar.hidden = true;
      desenharLista();
    };
    const corrigir = async s => {
      editando = { chave: s.id || s.uuid, origem: s.pendente ? 'fila' : 'servidor', item: s };
      foto = null; fotoRemovida = false;
      desenharCategorias(s.categoria);
      if (categoria.value !== s.categoria) {
        // Tipo fora da lista (tirado depois): continua escolhido nesta correção.
        categoria.append(h('option', { value: s.categoria }, s.categoria_nome));
        categoria.value = s.categoria;
      }
      destino.value = s.destino || ''; descricao.value = s.descricao || '';
      previa.replaceChildren();
      if (s.pendente && s.foto) { const blob = await lerFoto(s.uuid); if (blob) mostrarFoto(URL.createObjectURL(blob), true); }
      else if (s.foto) mostrarFoto(s.foto, false);
      titulo.textContent = `Corrigindo: ${s.categoria_nome} (${s.quando})`;
      botaoGuardar.textContent = 'Salvar correção'; cancelar.hidden = false;
      desenharLista();
      titulo.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    };
    const excluir = async s => {
      if (!window.confirm(`Excluir a solicitação “${s.categoria_nome}”?${s.pendente ? '' : ' Ela sai da lista, mas fica guardada no escritório e pode ser restaurada.'}`)) return;
      if (s.pendente) {
        S.solicitacoes = mudarGuardado(SOLICITACOES, lista => lista.filter(r => r.uuid !== s.uuid)) || S.solicitacoes.filter(r => r.uuid !== s.uuid);
        apagarFoto(s.uuid);
      } else {
        try { await pedir(`${cfg.urls.solicitacao}/${s.id}/excluir`, {}); }
        catch (erro) { avisar(navigator.onLine ? (erro.message || 'Não foi possível excluir.') : 'Para excluir uma solicitação já enviada é preciso internet.', 'ruim'); return; }
        S.solicitacoesDoImovel.set(casa.id, doServidor().filter(x => x.id !== s.id));
      }
      if (editando && editando.chave === (s.id || s.uuid)) limpar();
      desenharLista(); desenharConexao();
      avisar('Solicitação excluída.', 'bom');
    };
    const guardar = async () => {
      if (!categoria.value || categoria.value === '__novo') { avisar('Escolha o tipo do problema.', 'ruim'); categoria.focus(); return; }
      if (descricao.value.trim().length < 3) { avisar('Descreva o problema encontrado.', 'ruim'); descricao.focus(); return; }
      const campos = { categoria: categoria.value, categoria_nome: nomeDoTipo(categoria.value) || (editando && editando.item.categoria_nome) || '',
        destino: destino.value.trim(), descricao: descricao.value.trim() };
      if (editando && editando.origem === 'fila' && !S.solicitacoes.some(r => r.uuid === editando.item.uuid)) {
        // Foi enviada enquanto era corrigida: a correção segue para o servidor.
        const enviada = doServidor().find(x => x.u === editando.item.uuid);
        if (!enviada) { avisar('Esta solicitação acabou de ser enviada. Abra a ficha de novo para corrigi-la.', 'ruim'); limpar(); return; }
        editando = { chave: enviada.id, origem: 'servidor', item: enviada };
      }
      if (editando && editando.origem === 'servidor') {
        const resultado = await postarComFoto(`${cfg.urls.solicitacao}/${editando.item.id}`, campos, foto).catch(erro => ({ motivo: erro.sessao ? 'Entre de novo para corrigir.' : '' }));
        if (!resultado.ok) { avisar(resultado.motivo || 'Para corrigir uma solicitação já enviada é preciso internet.', 'ruim'); return; }
        S.solicitacoesDoImovel.set(casa.id, doServidor().map(x => (x.id === resultado.json.solicitacao.id ? resultado.json.solicitacao : x)));
        avisar('Correção salva ✔ (fica no histórico da solicitação)', 'bom');
        limpar();
        return;
      }
      if (editando) {
        // Ainda no aparelho: corrige o que vai ser enviado.
        S.solicitacoes = lerLocal(SOLICITACOES, []);
        const registro = S.solicitacoes.find(r => r.uuid === editando.item.uuid);
        if (!registro) { avisar('Esta solicitação já foi enviada. Abra a ficha de novo para corrigi-la.', 'ruim'); limpar(); return; }
        Object.assign(registro, campos);
        if (foto) {
          if (!(await guardarFoto(registro.uuid, foto))) avisar('O aparelho está sem espaço para a foto: ela se perde se esta tela fechar antes de enviar.', 'ruim');
          registro.foto = true;
        }
        else if (fotoRemovida) { apagarFoto(registro.uuid); registro.foto = false; }
        S.solicitacoes = mudarGuardado(SOLICITACOES, lista => lista.map(r => (r.uuid === registro.uuid ? registro : r))) || S.solicitacoes;
        avisar('Correção guardada ✔', 'bom');
        limpar();
        return;
      }
      const ponto = posicao || { lat: casa.y, lng: casa.x, precisao: null };
      const registro = Object.assign({
        uuid: M.uuid(), bloco: casa.bloco.id, imovel: casa.id, logradouro: casa.rua, numero: casa.n, complemento: casa.cp || '',
        lat: ponto.lat, lng: ponto.lng, precisao: ponto.precisao || null, horario: new Date().toISOString(), foto: Boolean(foto),
      }, campos, dono());
      // Sem espaço para guardar a foto, ela fica só na memória: a pessoa precisa saber antes de fechar a tela.
      const fotoSoNaMemoria = foto && !(await guardarFoto(registro.uuid, foto));
      const fila = mudarGuardado(SOLICITACOES, lista => lista.concat(registro));
      if (!fila) { apagarFoto(registro.uuid); avisar('Não foi possível guardar a solicitação: o aparelho está sem espaço.', 'ruim'); return; }
      S.solicitacoes = fila;
      if (fotoSoNaMemoria) avisar('A solicitação foi guardada, mas o aparelho está sem espaço para a foto: ela se perde se esta tela fechar antes de enviar. Libere espaço ou envie com internet.', 'ruim');
      else avisar(foto ? 'Solicitação guardada com a foto. Vai para o escritório e para o mapa da Prefeitura integrada assim que houver internet ✔'
        : 'Solicitação guardada (sem foto). Vai para o escritório e para o mapa da Prefeitura integrada assim que houver internet ✔', 'bom');
      limpar();
      desenharConexao();
      ciclo();
    };
    const caixa = h('details', { class: 'cac-historico cac-solicitacao' },
      h('summary', {}, h('span', {}, '📨 Solicitação para outro setor'), conta),
      lista,
      h('div', { class: 'cac-solicitacao-form' }, titulo, categoria, notaAnimal, editarTipo, destino,
        h('datalist', { id: 'cac-destinos' }, (cfg.destinos_solicitacao || []).map(nome => h('option', { value: nome }))), descricao,
        h('div', { class: 'cac-foto-botoes' },
          h('button', { type: 'button', class: 'cac-botao', onclick: () => camera.click() }, '📷 Tirar foto'),
          h('button', { type: 'button', class: 'cac-botao', onclick: () => galeria.click() }, '🖼️ Da galeria')),
        camera, galeria, previa, local,
        notaPrefeitura,
        h('div', { class: 'cac-foto-botoes' }, cancelar, botaoGuardar)));
    caixa.addEventListener('toggle', () => { if (caixa.open && !posicao) localizar(); });
    desenharLocal();
    desenharLista();
    if (cfg.urls.solicitacoes_do_imovel) {
      const url = cfg.urls.solicitacoes_do_imovel + (cfg.urls.solicitacoes_do_imovel.includes('?') ? '&' : '?') + 'imovel=' + encodeURIComponent(casa.id);
      pedir(url).then(dados => { S.solicitacoesDoImovel.set(casa.id, dados.solicitacoes || []); desenharLista(); }).catch(() => { /* sem internet: fica o que o aparelho já tem */ });
    }
    S.redesenharSolicitacoes = desenharLista;
    return caixa;
  }

  function resumoDaVisita(v) {
    const s = M.POR_ID[v.s];
    const linhas = [`${s.icone} ${s.nome} em ${dataComAno(v.d)}${horaBr(v.h) ? ' às ' + horaBr(v.h) : ''}${v.a ? ' · ' + v.a : ''}${v.pendente ? ' (ainda não enviada)' : ''}`];
    if (M.INSPECIONADO.has(v.s)) {
      linhas.push(`Recipientes: ${v.re} existentes, ${v.ra} com água, ${v.rl} com larva`);
      if (v.rt && v.rt.length) linhas.push('Tipos: ' + v.rt.map(r => `${codigoDoTipo(r.t)} ${(TIPO_RECIPIENTE.get(r.t) || { nome: '' }).nome} ×${r.e}${r.l ? ' (' + r.l + ' com larva)' : ''}${r.c ? ' · ' + nomeDoControle(r) : ''}`).join('; '));
      if (v.l) linhas.push(`🟣 Imóvel com larva${v.t ? ' · ' + plural(v.t, 'tubito', 'tubitos') : ''}`);
      const controles = [v.cm && 'mecânico', v.ca && 'alternativo', v.tf && ('focal' + (v.fp ? ' (' + v.fp.split(',').map(nomeDoProduto).join(' + ') + ')' : ''))].filter(Boolean);
      if (controles.length) linhas.push('Controle: ' + controles.join(', '));
    }
    if (v.at && cfg.atividades && cfg.atividades[v.at]) linhas.push('Atividade: ' + cfg.atividades[v.at]);
    if (v.o) linhas.push('Obs.: ' + v.o);
    return h('div', { class: 'cac-ultima' }, linhas.map(linha => h('p', {}, linha)));
  }

  // ---------------------------------------------------------------- painel
  const ABAS = {
    rua: [['missao', '🎯 Missão'], ['quarteirao', '🏘️ Quarteirão'], ['equipe', '🏆 Equipe']],
    escritorio: [['plano', '🗓️ Agenda'], ['aovivo', '📡 Ao vivo'], ['relatorio', '📊 Relatório'], ['quarteirao', '🏘️ Quarteirão']],
  };

  /* Passa para a aba ao lado (passo -1 ou +1), sem dar a volta na primeira ou na última. Deslizar o dedo no
     painel e as setas do teclado nas abas usam o mesmo caminho do toque na aba. */
  function trocarAba(passo) {
    const abas = ABAS[S.prefs.modo].map(([id]) => id);
    const destino = abas[abas.indexOf(S.aba) + passo];
    if (!destino) return false;
    S.aba = destino;
    abrirPainel(true);
    desenhar();
    const conteudo = $('cac-conteudo');
    conteudo.classList.remove('cac-vem-da-direita', 'cac-vem-da-esquerda');
    void conteudo.offsetWidth;            // reinicia a animação num deslize logo depois do outro
    conteudo.classList.add(passo > 0 ? 'cac-vem-da-direita' : 'cac-vem-da-esquerda');
    return true;
  }

  /* Celular: deslizar o dedo para o lado no conteúdo do painel troca de aba (Missão, Quarteirão e Equipe; no
     Escritório, as abas dele). Só conta o gesto claramente horizontal e rápido: rolar a lista, arrastar a
     gaveta, mexer no mapa, num campo ou numa faixa que rola para o lado continua como antes. Começando na
     borda da tela, o gesto é do celular (voltar), não da aba. */
  function ligarDeslizeDasAbas() {
    const area = $('cac-conteudo');
    let gesto = null;
    const rolaParaOLado = alvo => {
      for (let no = alvo; no && no !== area; no = no.parentElement) {
        if (no.scrollWidth > no.clientWidth + 2 && /(auto|scroll)/.test(getComputedStyle(no).overflowX)) return true;
      }
      return false;
    };
    area.addEventListener('touchstart', evento => {
      gesto = null;
      if (evento.touches.length !== 1 || !$('cac-ficha').hidden) return;
      const toque = evento.touches[0];
      if (toque.clientX < 24 || toque.clientX > window.innerWidth - 24) return;
      const alvo = evento.target;
      if (alvo.closest && alvo.closest('input, textarea, select, [contenteditable="true"], .leaflet-container')) return;
      if (rolaParaOLado(alvo)) return;
      gesto = { x: toque.clientX, y: toque.clientY, inicio: Date.now() };
    }, { passive: true });
    area.addEventListener('touchmove', evento => { if (evento.touches.length > 1) gesto = null; }, { passive: true });
    area.addEventListener('touchcancel', () => { gesto = null; }, { passive: true });
    area.addEventListener('touchend', evento => {
      if (!gesto || !evento.changedTouches.length) return;
      const toque = evento.changedTouches[0];
      const dx = toque.clientX - gesto.x, dy = toque.clientY - gesto.y, tempo = Date.now() - gesto.inicio;
      gesto = null;
      if (tempo > 800 || Math.abs(dx) < Math.max(60, area.clientWidth * 0.18) || Math.abs(dx) < Math.abs(dy) * 1.8) return;
      if (window.getSelection && String(window.getSelection())) return;      // estava selecionando texto
      if (trocarAba(dx < 0 ? 1 : -1) && navigator.vibrate) navigator.vibrate(8);
    }, { passive: true });
    area.addEventListener('animationend', () => area.classList.remove('cac-vem-da-direita', 'cac-vem-da-esquerda'));
    // Teclado: as setas trocam de aba quando o foco está numa delas (padrão de abas acessíveis).
    $('cac-abas').addEventListener('keydown', evento => {
      if (!['ArrowLeft', 'ArrowRight'].includes(evento.key) || !evento.target.closest('[role="tab"]')) return;
      evento.preventDefault();
      if (trocarAba(evento.key === 'ArrowRight' ? 1 : -1)) $('cac-abas').querySelector('[aria-selected="true"]')?.focus();
    });
  }

  function abrirPainel(aberto) {
    S.prefs.painel = aberto;
    salvarLocal(PREFS, S.prefs);
    const painel = $('cac-painel');
    painel.classList.toggle('recolhido', !aberto);
    // Altura escolhida arrastando o puxador: volta a valer sempre que o painel abre.
    const altura = aberto && S.prefs.alturaPainel;
    painel.classList.toggle('arrastado', Boolean(altura));
    if (altura) painel.style.setProperty('--cac-altura-painel', altura + '%');
    $('cac-puxador').setAttribute('aria-expanded', String(aberto));
    setTimeout(() => S.mapa && S.mapa.invalidateSize(), 260);
  }

  function barra(pct, cor) {
    return h('div', { class: 'cac-barra', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('span', { style: `width:${pct}%;${cor ? 'background:' + cor : ''}` }));
  }

  function chipsDeSituacao(porSituacao, larvas) {
    const chips = M.SITUACOES.filter(s => porSituacao[s.id]).map(s => h('span', { class: 'cac-selo', style: `--cor:${s.cor};--clara:${s.clara}` }, `${s.icone} ${s.nome} ${porSituacao[s.id]}`));
    if (larvas) chips.push(h('span', { class: 'cac-selo', style: `--cor:${M.LARVA.cor};--clara:${M.LARVA.clara}` }, `🟣 Com larva ${larvas}`));
    return h('div', { class: 'cac-selos' }, chips);
  }

  function linhaDeBloco(bloco, extra, progresso) {
    const prog = progresso || bloco.estado.prog, cores = M.BLOCOS[bloco.estado.tipo];
    return h('button', { type: 'button', class: 'cac-linha-bloco', onclick: () => { S.blocoAtivo = bloco; S.aba = 'quarteirao'; desenhar(); irParaBloco(bloco); } },
      h('span', { class: 'cac-numero', style: `background:${cores.fundo};border-color:${cores.borda}` }, bloco.n),
      h('span', { class: 'cac-linha-meio' }, h('strong', {}, `SC ${bloco.s}` + (extra ? ' · ' + extra : '')), barra(prog.pct, bloco.estado.tipo === 'concluido' ? '#2f9e44' : null)),
      h('span', { class: 'cac-linha-fim' }, bloco.estado.tipo === 'concluido' ? '🏁' : `${prog.feitas}/${prog.total}`));
  }

  function meuResumo() {
    const meu = eu() ? S.agentes.find(a => a.id === eu().id) : null;
    const minhaFila = S.fila;
    return M.comFila(meu, minhaFila, S.hoje, concluidosLocais().size);
  }

  function painelMissao() {
    const meu = eu() ? eu().id : null;
    const abertos = S.blocos.filter(emAberto);
    const concluidos = S.blocos.filter(b => b.estado.tipo === 'concluido');
    const meus = abertos.filter(b => planosAbertos(b).some(p => p.ri === meu));
    const semDono = abertos.filter(b => b.estado.plano && !b.estado.plano.ri);
    const meusFeitos = concluidos.filter(b => b.estado.plano && (b.estado.plano.ri === meu || b.estado.plano.local));
    const missao = meus.concat(meusFeitos);
    const progDe = b => (meus.includes(b) ? M.progresso(casasDoMeuL(b), S.ultimas, b.estado.inicio) : b.estado.prog);
    const total = missao.reduce((soma, b) => soma + progDe(b).total, 0);
    const feitas = missao.reduce((soma, b) => soma + progDe(b).feitas, 0);
    const pct = total ? Math.round(100 * feitas / total) : 0;
    const resumo = meuResumo(), nivel = M.nivel(M.pontos(resumo));
    const visitasDeHoje = Array.from(S.ultimas.values()).filter(v => v.d === S.hoje && (v.pendente || v.ai === meu));
    const doDia = M.resumoDoDia(visitasDeHoje, S.hoje);
    const anel = h('div', { class: 'cac-anel', style: `--pct:${pct}` }, h('strong', {}, pct + '%'), h('small', {}, 'da missão'));
    return [
      h('section', { class: 'cac-cartao cac-missao' }, anel,
        h('div', {}, h('h2', {}, missao.length ? 'Missão de hoje' : 'Sem missão marcada'),
          h('p', {}, missao.length ? `${feitas} de ${plural(total, 'imóvel', 'imóveis')} · ${meusFeitos.length} de ${plural(missao.length, 'quarteirão', 'quarteirões')}` : 'Toque em um quarteirão no mapa para começar a registrar.'),
          h('p', { class: 'cac-hoje' }, `Hoje você registrou ${plural(resumo.hoje, 'imóvel', 'imóveis')}`))),
      h('section', { class: 'cac-cartao cac-nivel' },
        h('div', { class: 'cac-nivel-topo' }, h('strong', {}, `Nível ${nivel.numero} · ${nivel.titulo}`), h('span', {}, `${nivel.xp} pontos`)),
        barra(nivel.pct, '#f59f00'),
        h('small', {}, nivel.teto ? `Faltam ${nivel.teto - nivel.xp} pontos para o próximo nível` : 'Nível máximo. Lenda!'),
        h('div', { class: 'cac-medalhas' }, M.medalhas(resumo).map(m => h('span', { class: m.ganha ? 'ganha' : '', title: `${m.nome}: ${m.como}` }, m.icone)))),
      doDia.total ? h('section', { class: 'cac-cartao' }, h('h3', {}, 'Seu dia'), chipsDeSituacao(doDia.porSituacao, doDia.larvas)) : null,
      ...[['Para hoje', b => b.estado.plano.d === S.hoje], ['Começou e não terminou', b => b.estado.plano.d < S.hoje && b.estado.tipo === 'andamento'],
        ['Atrasados', b => b.estado.tipo === 'atrasado']].map(([titulo, entra]) => {
        const lista = meus.filter(entra);
        return lista.length ? h('section', { class: 'cac-cartao' }, h('h3', {}, titulo), lista.map(b => {
          const plano = meuPlano(b);
          return linhaDeBloco(b, [plano && plano.d < S.hoje ? 'de ' + dataBr(plano.d) : '', plano && plano.pt ? nomeDaParte(plano.pt) : '', plano && plano.at ? nomeDaAtividade(plano.at) : ''].filter(Boolean).join(' · '), progDe(b));
        })) : null;
      }),
      meusFeitos.length ? h('section', { class: 'cac-cartao' }, h('h3', {}, 'Concluídos hoje'), meusFeitos.map(b => linhaDeBloco(b))) : null,
      planejamento.meusProximos(),
      semDono.length ? h('section', { class: 'cac-cartao' }, h('h3', {}, 'Em aberto, sem responsável'), semDono.map(b => linhaDeBloco(b))) : null,
    ];
  }

  function painelQuarteirao() {
    const bloco = S.blocoAtivo;
    if (!bloco) return [h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Toque em um quarteirão no mapa para ver as casas dele.'))];
    const prog = bloco.estado.prog, cores = M.BLOCOS[bloco.estado.tipo], plano = bloco.estado.plano;
    const abertos = planosAbertos(bloco), meu = meuPlano(bloco);
    const temMeuL = Boolean(meu && meu.pt && eu() && meu.ri === eu().id);
    if (S.filtroCasas === 'meu' && !temMeuL) S.filtroCasas = 'todas';
    if (temMeuL && S.filtroBloco !== bloco.id) S.filtroCasas = 'meu';
    S.filtroBloco = bloco.id;
    const doMeuL = new Set(temMeuL ? casasDoMeuL(bloco).map(c => c.id) : []);
    const casas = casasDe(bloco);
    const lista = h('div', { class: 'cac-casas' });
    let ruaAtual = null;
    for (const casa of casas) {
      const atual = S.ultimas.get(casa.id);
      if (S.filtroCasas === 'faltam' && atual && atual.d >= bloco.estado.inicio) continue;
      if (S.filtroCasas === 'retorno' && (!atual || !M.PENDENCIA.has(atual.s))) continue;
      if (S.filtroCasas === 'meu' && !doMeuL.has(casa.id)) continue;
      if (casa.rua !== ruaAtual) { ruaAtual = casa.rua; lista.append(h('h4', {}, casa.rua)); }
      lista.append(linhaDaCasa(casa, () => { S.mapa.setView([casa.y, casa.x], Math.max(S.mapa.getZoom(), 18.5)); abrirCasa(casa); }));
    }
    const rua = S.prefs.modo === 'rua';
    return [
      h('section', { class: 'cac-cartao' },
        h('div', { class: 'cac-bloco-topo' }, h('span', { class: 'cac-numero grande', style: `background:${cores.fundo};border-color:${cores.borda}` }, bloco.n),
          h('div', {}, h('h2', {}, nomeDoBloco(bloco)), h('p', {}, `SC ${bloco.s}${bloco.d ? ' · ' + bloco.d : ''} · ${plural(prog.total, 'imóvel', 'imóveis')}`))),
        h('p', { class: 'cac-estado', style: `background:${cores.fundo};border-color:${cores.borda}` }, descricaoDoEstado(bloco)),
        prog.total ? [barra(prog.pct), h('p', { class: 'cac-conta' }, `${prog.feitas} de ${prog.total} registrados (${prog.pct}%)`)] : null,
        chipsDeSituacao(prog.porSituacao, prog.larvas),
        cfg.registra ? h('div', { class: 'cac-bloco-acoes' },
          bloco.estado.tipo === 'concluido'
            ? h('button', { type: 'button', class: 'cac-botao', onclick: () => reabrirBloco(bloco) }, 'Reabrir quarteirão')
            : (emAberto(bloco) || prog.feitas
              ? h('button', { type: 'button', class: 'cac-botao forte', onclick: () => concluirBloco(bloco) }, temMeuL ? `Concluir meu ${nomeDaParte(meu.pt)} 🏁` : 'Concluir quarteirão 🏁') : null),
          rua ? h('button', { type: 'button', class: 'cac-botao', onclick: () => abrirCasa({ id: '', rua: '', n: '', cp: '', bloco }, true) }, '＋ Imóvel que não está na lista') : null,
          cfg.urls.excluir_testes ? h('button', { type: 'button', class: 'cac-botao perigo', 'aria-haspopup': 'dialog', 'data-destructive-confirmation': true,
            onclick: evento => abrirExclusaoDeTeste(bloco, null, evento.currentTarget) }, 'Excluir dados de teste') : null) : null,
        abertos.length > 1 || (abertos[0] && abertos[0].pt)
          ? h('div', { class: 'cac-divisao' }, h('strong', {}, 'Quarteirão dividido em L'),
            abertos.map(p => h('p', {}, h('i', { class: 'cac-agente-cor', style: `background:${corDoAgente(p.ri)}` }),
              `${p.r || 'Sem responsável'} · ${nomeDaParte(p.pt)} · ${plural(M.casasDoL(bloco, casas, p.pt).length, 'imóvel', 'imóveis')}`)))
          : (plano && plano.r ? h('p', { class: 'cac-conta' }, 'Responsável: ' + plano.r) : null),
        meu && meu.at ? h('p', { class: 'cac-conta' }, 'Atividade: ' + nomeDaAtividade(meu.at)) : null),
      planejamento.doQuarteirao(bloco),
      h('section', { class: 'cac-cartao' },
        h('div', { class: 'cac-bloco-acoes' },
          rua && cfg.registra && M.proximaCasa(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio) ? h('button', { type: 'button', class: 'cac-botao forte', onclick: () => abrirCasa(M.proximaCasa(casasDoMeuL(bloco), S.ultimas, bloco.estado.inicio)) }, 'Começar pela próxima casa ▶') : null,
          h('button', { type: 'button', class: 'cac-botao', onclick: () => imprimir({ bloco }) }, 'Roteiro A4')),
        h('h3', { class: 'cac-etapa' }, casas.length ? 'Casas, na ordem da volta' : 'Sem casas cadastradas neste quarteirão'),
        h('div', { class: 'cac-filtros-casas', role: 'group', 'aria-label': 'Mostrar imóveis' }, [...(temMeuL ? [['meu', 'Meu ' + nomeDaParte(meu.pt)]] : []), ['todas', 'Todos'], ['faltam', 'Faltam registrar'], ['retorno', 'Retornos']].map(([id, nome]) =>
          h('button', { type: 'button', 'aria-pressed': String(S.filtroCasas === id), onclick: () => { S.filtroCasas = id; desenharPainel(); } }, nome))),
        lista.children.length ? lista : h('p', { class: 'cac-vazio' }, casas.length ? 'Nenhum imóvel neste filtro.' : 'Acrescente os imóveis encontrados em campo.')),
    ];
  }

  function descricaoDoEstado(bloco) {
    const e = bloco.estado;
    if (e.tipo === 'planejado') return 'Para fazer hoje';
    if (e.tipo === 'atrasado') return `Atrasado: era para ${dataBr(e.plano.d)}`;
    if (e.tipo === 'andamento') return e.plano.d < S.hoje ? `Em andamento desde ${dataBr(e.plano.d)}` : 'Em andamento';
    if (e.tipo === 'concluido') return 'Concluído hoje' + (e.plano && e.plano.cp ? ' por ' + primeiroNome(e.plano.cp) : '');
    if (e.tipo === 'agendado') return 'Agendado para ' + dataBr(e.plano.d);
    if (e.ha === null) return 'Sem trabalho registrado nos últimos ' + S.base.janela_dias + ' dias';
    return e.ha === 0 ? 'Trabalhado hoje' : (e.ha === 1 ? 'Trabalhado ontem' : `Trabalhado há ${e.ha} dias`);
  }

  function painelEquipe() {
    const ativos = S.agentes.map(a => (eu() && a.id === eu().id ? meuResumo() : a)).filter(a => a.hoje || a.quarteiroes_hoje);
    if (eu() && !ativos.some(a => a.id === eu().id)) { const meu = Object.assign({ id: eu().id, nome: eu().nome }, meuResumo()); if (meu.hoje) ativos.push(meu); }
    ativos.sort((a, b) => b.hoje - a.hoje);
    const maior = Math.max(1, ...ativos.map(a => a.hoje));
    return [h('section', { class: 'cac-cartao' }, h('h2', {}, 'Equipe hoje'),
      ativos.length ? ativos.map((a, posicao) => h('div', { class: 'cac-placar' + (eu() && a.id === eu().id ? ' eu' : '') },
        h('span', { class: 'cac-posicao' }, ['🥇', '🥈', '🥉'][posicao] || String(posicao + 1)),
        h('div', { class: 'cac-linha-meio' }, h('strong', {}, a.nome || (eu() && eu().nome) || 'Sem nome'), barra(Math.round(100 * a.hoje / maior))),
        h('span', { class: 'cac-linha-fim' }, plural(a.hoje, 'imóvel', 'imóveis'), a.quarteiroes_hoje ? h('small', {}, ` · ${a.quarteiroes_hoje} 🏁`) : null)))
        : h('p', { class: 'cac-vazio' }, 'Ninguém registrou imóvel hoje ainda. A primeira casa abre o placar!'))];
  }

  function painelPlano() { return planejamento.painel(); }

  function painelAoVivo() {
    const visitas = Array.from(S.doDia.values()).concat(S.fila.filter(v => v.data === S.hoje).map(v => M.comoRegistro(v, eu())));
    const doDia = M.resumoDoDia(visitas, S.hoje);
    const abertos = S.blocos.filter(emAberto);
    const concluidos = S.blocos.filter(b => b.estado.tipo === 'concluido');
    const numero = (valor, rotulo, cor) => h('div', { class: 'cac-kpi' }, h('strong', { style: cor ? 'color:' + cor : null }, String(valor)), h('span', {}, rotulo));
    const feed = visitas.sort((a, b) => Date.parse(b.h || '') - Date.parse(a.h || '')).slice(0, 14);
    return [
      h('section', { class: 'cac-cartao' }, h('h2', {}, S.aoVivo ? 'Ao vivo' : 'Última atualização recebida'),
        h('div', { class: 'cac-kpis' }, numero(doDia.total, 'imóveis hoje'), numero(doDia.porSituacao.TRABALHADO || 0, 'trabalhados', '#2f9e44'),
          numero(doDia.pendencias, 'pendências', '#e8590c'), numero(doDia.larvas, 'com larva', M.LARVA.cor),
          numero(concluidos.length, 'quarteirões concluídos', '#2f9e44'), numero(abertos.length, 'em aberto', '#1c7ed6'))),
      abertos.length ? h('section', { class: 'cac-cartao' }, h('h3', {}, 'Em aberto'), abertos.sort((a, b) => b.estado.prog.pct - a.estado.prog.pct).map(b => linhaDeBloco(b, b.estado.plano && b.estado.plano.r ? primeiroNome(b.estado.plano.r) : ''))) : null,
      painelEquipe(),
      h('section', { class: 'cac-cartao' }, h('h3', {}, 'Últimos registros'),
        feed.length ? feed.map(v => { const s = M.POR_ID[v.s], bloco = S.porId.get(v.b); return h('button', { type: 'button', class: 'cac-feed', onclick: () => { if (bloco) { S.blocoAtivo = bloco; S.aba = 'quarteirao'; desenhar(); irParaBloco(bloco); } } },
          h('time', {}, horaBr(v.h)), h('span', {}, `${s.icone} ${v.lg || 'Imóvel'}, ${v.n || 's/n'}${v.l ? ' · 🟣 larva' : ''}`), h('small', {}, `${primeiroNome(v.a)} · Q ${bloco ? bloco.n : '?'}`)); })
          : h('p', { class: 'cac-vazio' }, 'Os registros da equipe aparecem aqui assim que chegarem.')),
    ];
  }

  function desenharPainel() {
    const foco = document.activeElement;
    const rotuloFoco = $('cac-conteudo').contains(foco) && ['INPUT', 'SELECT'].includes(foco.tagName) ? foco.getAttribute('aria-label') : null;
    const cursor = rotuloFoco && foco.type === 'search' ? foco.selectionStart : null;
    const rolagemCatalogo = $('cac-conteudo').querySelector('.cac-catalogo')?.scrollTop || 0;
    const abas = ABAS[S.prefs.modo];
    if (!abas.some(([id]) => id === S.aba)) S.aba = abas[0][0];
    $('cac-abas').replaceChildren(...abas.map(([id, rotulo]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(id === S.aba), onclick: () => { S.aba = id; abrirPainel(true); desenhar(); } }, rotulo)));
    const conteudo = { missao: painelMissao, quarteirao: painelQuarteirao, equipe: painelEquipe, plano: painelPlano, aovivo: painelAoVivo, relatorio: () => relatorio.painel() }[S.aba]();
    const rolagem = $('cac-conteudo').scrollTop;
    $('cac-conteudo').replaceChildren(...[conteudo].flat(3).filter(Boolean));
    $('cac-conteudo').scrollTop = S.abaDesenhada === S.aba + (S.blocoAtivo ? S.blocoAtivo.id : '') ? rolagem : 0;
    S.abaDesenhada = S.aba + (S.blocoAtivo ? S.blocoAtivo.id : '');
    const catalogo = $('cac-conteudo').querySelector('.cac-catalogo');
    if (catalogo) catalogo.scrollTop = rolagemCatalogo;
    if (rotuloFoco) {
      const campo = Array.from($('cac-conteudo').querySelectorAll('input,select')).find(el => el.getAttribute('aria-label') === rotuloFoco);
      if (campo) { campo.focus({ preventScroll: true }); if (cursor !== null) campo.setSelectionRange(cursor, cursor); }
    }
  }

  function desenharConexao() {
    const botao = $('cac-conexao'), pendentes = pendentesMeus();
    let texto, classe;
    if (S.precisaEntrar) { texto = '🔑 Entrar de novo'; classe = 'alerta'; }
    else if (S.enviando) { texto = '⬆️ Enviando…'; classe = 'envio'; }
    else if (!navigator.onLine || !S.aoVivo) { texto = `🟠 Sem internet${pendentes ? ' · ' + pendentes + ' guardada' + (pendentes === 1 ? '' : 's') : ''}`; classe = 'fora'; }
    else if (pendentes) { texto = `⬆️ ${pendentes} a enviar`; classe = 'envio'; }
    else { texto = '🟢 Ao vivo'; classe = 'vivo'; }
    botao.textContent = texto;
    botao.className = 'cac-conexao ' + classe;
    const faixa = $('cac-faixa');
    const avisos = [];
    if (S.precisaEntrar) avisos.push(h('p', {}, `Sua sessão terminou. ${pendentes ? plural(pendentes, 'registro continua guardado', 'registros continuam guardados') + ' neste aparelho. ' : ''}`, cfg.urls.entrar ? h('a', { href: cfg.urls.entrar }, 'Entrar de novo') : null));
    if (S.conferir.length) {
      avisos.push(h('div', { class: 'cac-recusadas cac-conferir' },
        h('p', {}, h('strong', {}, 'Para conferir: '), S.conferir.length === 1 ? 'o registro foi guardado, mas tem um dado a corrigir.' : 'os registros foram guardados, mas têm dados a corrigir.'),
        h('ul', {}, S.conferir.slice(0, 4).map(texto => h('li', {}, texto)), S.conferir.length > 4 ? h('li', {}, `… e mais ${S.conferir.length - 4}`) : null),
        h('p', { class: 'cac-recusadas-botoes' }, h('button', { type: 'button', onclick: () => {
          // Nada se perde ao fechar o aviso: os dados já estão no servidor, marcados na ficha do imóvel.
          const restantes = mudarGuardado(CONFERIR, atuais => atuais.filter(texto => !S.conferir.includes(texto)));
          S.conferir = restantes || [];
          desenharConexao();
        } }, 'Entendi'))));
    }
    if (S.relogioConfere === false) {
      avisos.push(h('div', { class: 'cac-recusadas cac-conferir' }, h('p', {}, h('strong', {}, 'A data ou a hora deste celular está errada. '),
        'Acerte o relógio nas configurações do aparelho: sem internet, as visitas são anotadas com a data dele.')));
    }
    const outros = deOutraConta();
    if (outros.length) {
      const nomes = [...new Set(outros.map(item => primeiroNome(item.por_nome)).filter(nome => nome !== 'Sem nome'))];
      avisos.push(h('p', {}, `${plural(outros.length, 'registro guardado', 'registros guardados')} neste aparelho ${outros.length === 1 ? 'é' : 'são'} de outra conta${nomes.length ? ' (' + nomes.join(', ') + ')' : ''}: ${outros.length === 1 ? 'sobe' : 'sobem'} quando essa pessoa entrar aqui.`));
    }
    if (S.recusadas.length) {
      avisos.push(h('div', { class: 'cac-recusadas' },
        h('p', {}, h('strong', {}, `${plural(S.recusadas.length, 'registro não foi aceito', 'registros não foram aceitos')} pelo servidor. `),
          S.recusadas.length === 1 ? 'Ele continua guardado neste aparelho:' : 'Eles continuam guardados neste aparelho:'),
        h('ul', {}, S.recusadas.slice(0, 4).map(r => h('li', {}, `${descreverRecusada(r)}: ${r.motivo || 'recusado'}`)),
          S.recusadas.length > 4 ? h('li', {}, `… e mais ${S.recusadas.length - 4}`) : null),
        h('p', { class: 'cac-recusadas-botoes' },
          h('button', { type: 'button', onclick: reenviarRecusadas }, 'Tentar de novo'),
          h('button', { type: 'button', onclick: descartarRecusadas }, 'Descartar'))));
    }
    faixa.replaceChildren(...avisos);
    faixa.hidden = !avisos.length;
  }

  function desenharLegenda() {
    const itens = [];
    let quando = '';
    for (const c of Object.values(M.BLOCOS)) {
      if (c.quando !== quando) { quando = c.quando; itens.push(h('h4', {}, quando)); }
      itens.push(h('span', {}, h('i', { style: `background:${c.fundo};border-color:${c.borda};${c.tracejado ? 'border-style:dashed' : ''}` }), c.nome));
    }
    const casas = M.OPCOES.map(s => h('span', {}, h('i', { class: 'redondo', style: `background:${s.cor};border-color:${s.cor}` }), s.nome));
    casas.push(h('span', {}, h('i', { class: 'redondo', style: `background:${M.LARVA.cor};border-color:${M.LARVA.cor}` }), 'Com larva'));
    $('cac-legenda-itens').replaceChildren(...itens, h('h4', {}, 'Casas'), ...casas);
  }

  function desenhar() {
    if (!document.getElementById('cac-print-preview').open) $('cac-impressao').replaceChildren();
    document.body.dataset.modo = S.prefs.modo;
    document.querySelectorAll('.cac-modos button').forEach(botao => botao.setAttribute('aria-pressed', String(botao.dataset.modo === S.prefs.modo)));
    desenharMapa();
    desenharPainel();
    desenharConexao();
    desenharLegenda();
    desenharBarraDaEscolha();
  }

  // ---------------------------------------------------------------- menu, impressão, sem internet
  // Tudo o que a página carrega do próprio site: sem isso guardado, ela não abre sem internet.
  const arquivosDaTela = () => Array.from(document.querySelectorAll('script[src], link[rel="stylesheet"]'))
    .map(no => no.src || no.href).filter(url => url.startsWith(location.origin));

  async function prontoParaOffline() {
    try {
      if (!('caches' in window) || !navigator.serviceWorker) return false;
      const registro = await navigator.serviceWorker.getRegistration();
      if (!registro || !registro.active) return false;
      const cache = await caches.open(CACHE_APP);
      for (const url of arquivosDaTela()) if (!(await cache.match(url))) return false;
      return Boolean(await cache.match(location.pathname, { ignoreSearch: true, ignoreVary: true })) && Boolean(await lerCache('base'));
    } catch (e) { return false; }
  }

  async function prepararOffline(avisarResultado) {
    if (!('caches' in window) || !cfg.registra || location.search.includes('token=')) return false;
    try {
      const cache = await caches.open(CACHE_APP);
      const arquivos = arquivosDaTela();
      await Promise.all(arquivos.map(async url => { if (!(await cache.match(url))) await cache.add(url); }));
      // Versões antigas dos arquivos saem, para o aparelho não acumular a cada atualização do site.
      for (const guardado of await cache.keys()) {
        if (new URL(guardado.url).pathname.startsWith('/static/') && !arquivos.includes(guardado.url)) await cache.delete(guardado);
      }
      const pagina = await fetch(location.pathname, { credentials: 'same-origin' });
      if (pagina.ok && !pagina.redirected) await cache.put(location.pathname, pagina);
      S.pronto = await prontoParaOffline();
      if (avisarResultado) avisar(S.pronto ? 'Pronto: este aparelho abre o Casa a Casa mesmo sem internet ✔' : 'Quase lá: recarregue a página uma vez com internet para terminar.', S.pronto ? 'bom' : null);
      return S.pronto;
    } catch (e) {
      if (avisarResultado) avisar('Não deu para guardar agora. Tente de novo com internet.', 'ruim');
      return false;
    }
  }

  function abrirMenu() {
    const menu = $('cac-menu'), pendentes = pendentesTotal();
    const item = (rotulo, acao, desligado) => h('button', { type: 'button', role: 'menuitem', disabled: desligado, onclick: () => { fecharMenu(); acao(); } }, rotulo);
    const baixar = (url, inicio) => () => { location.href = url + (url.includes('?') ? '&' : '?') + 'inicio=' + inicio + '&fim=' + S.hoje; };
    menu.replaceChildren(
      h('p', { class: 'cac-menu-nota' }, cfg.usuario ? cfg.usuario.nome : 'Somente leitura'),
      h('p', { class: 'cac-menu-nota' }, S.pronto ? '✅ Pronto para funcionar sem internet' : '⚠️ Ainda não preparado para funcionar sem internet'),
      cfg.registra ? item(S.pronto ? '🔄 Atualizar o que fica guardado no aparelho' : '📥 Preparar para usar sem internet', () => prepararOffline(true)) : null,
      cfg.registra ? item(`⬆️ Enviar agora${pendentes ? ' (' + pendentes + ')' : ''}`, () => { if (!navigator.onLine) avisar('Sem internet agora. Os registros continuam guardados.'); ciclo(); }, !pendentes) : null,
      cfg.urls.solicitacoes ? item('📨 Solicitações e ofícios', () => { location.href = cfg.urls.solicitacoes; }) : null,
      cfg.urls.historico_imoveis ? item('🕘 Histórico de endereços acrescentados e ajustados', () => { location.href = cfg.urls.historico_imoveis; }) : null,
      item('🖨️ Imprimir mapa e plano', imprimir),
      item('📄 Boletim de hoje (CSV)', baixar(cfg.urls.boletim_csv, S.hoje)),
      item('📄 Boletim dos últimos 30 dias (CSV)', baixar(cfg.urls.boletim_csv, somarDias(S.hoje, -30))),
      item('📄 Visitas dos últimos 30 dias (CSV)', baixar(cfg.urls.visitas_csv, somarDias(S.hoje, -30))),
      cfg.urls.recipientes_csv ? item('📄 Recipientes por tipo, últimos 30 dias (CSV)', baixar(cfg.urls.recipientes_csv, somarDias(S.hoje, -30))) : null,
      cfg.urls.relatorio_csv ? item('📄 Relatório por quarteirão, últimos 30 dias (CSV)', baixar(cfg.urls.relatorio_csv, somarDias(S.hoje, -30))) : null,
      cfg.urls.relatorio_casas_csv ? item('📄 Relatório casa por casa, últimos 30 dias (CSV)', baixar(cfg.urls.relatorio_casas_csv, somarDias(S.hoje, -30))) : null,
      item('↩ Painel do território', () => { location.href = cfg.urls.painel; }),
      cfg.registra ? item('🧹 Limpar o que está guardado neste aparelho', limparAparelho, pendentes > 0 || S.recusadas.length > 0) : null);
    menu.hidden = false;
    $('cac-menu-abrir').setAttribute('aria-expanded', 'true');
  }
  function fecharMenu() { $('cac-menu').hidden = true; $('cac-menu-abrir').setAttribute('aria-expanded', 'false'); }

  async function limparAparelho() {
    if (!window.confirm('Apagar os dados do Casa a Casa guardados neste aparelho? Nada é apagado do servidor.')) return;
    try { await caches.delete(CACHE_DADOS); await caches.delete(CACHE_APP); } catch (e) { /* sem Cache Storage */ }
    [FILA, ACOES, RECUSADAS, PREFS, SOLICITACOES, CATEGORIAS, CONFERIR, RASCUNHO].forEach(chave => localStorage.removeItem(chave));
    location.reload();
  }

  function imprimir(opcoes = {}) { impressao.abrir(opcoes); }

  /* Gaveta do celular: arrastar o puxador ou as abas para cima e para baixo muda a altura do painel.
     Solto perto do fundo, ele recolhe; um toque sem arrastar continua abrindo e recolhendo. */
  function ligarArraste() {
    const painel = $('cac-painel');
    const area = painel.parentElement;
    const celular = () => window.matchMedia('(max-width: 899px)').matches;
    let gesto = null, fimDoArraste = 0;
    const comecar = evento => {
      if (!celular() || gesto || (evento.pointerType === 'mouse' && evento.button !== 0)) return;
      gesto = { id: evento.pointerId, y: evento.clientY, altura: painel.getBoundingClientRect().height, arrastando: false };
      // O dedo sai do puxador logo no começo: o movimento é acompanhado na janela toda.
      window.addEventListener('pointermove', mover);
      window.addEventListener('pointerup', soltar);
      window.addEventListener('pointercancel', soltar);
    };
    const mover = evento => {
      if (!gesto || evento.pointerId !== gesto.id) return;
      const subiu = gesto.y - evento.clientY;
      if (!gesto.arrastando) {
        if (Math.abs(subiu) < 8) return;
        gesto.arrastando = true;
        painel.classList.add('arrastando', 'arrastado');
        painel.classList.remove('recolhido');
      }
      const altura = Math.max(48, Math.min(area.clientHeight * 0.92, gesto.altura + subiu));
      painel.style.setProperty('--cac-altura-painel', Math.round(altura) + 'px');
    };
    const soltar = evento => {
      if (!gesto || evento.pointerId !== gesto.id) return;
      window.removeEventListener('pointermove', mover);
      window.removeEventListener('pointerup', soltar);
      window.removeEventListener('pointercancel', soltar);
      const arrastou = gesto.arrastando;
      gesto = null;
      if (!arrastou) return;
      fimDoArraste = Date.now();
      painel.classList.remove('arrastando');
      const pct = Math.round(100 * painel.getBoundingClientRect().height / Math.max(1, area.clientHeight));
      if (pct < 20) { abrirPainel(false); return; }
      S.prefs.alturaPainel = Math.min(92, pct);
      abrirPainel(true);
    };
    for (const alvo of [$('cac-puxador'), $('cac-abas')]) alvo.addEventListener('pointerdown', comecar);
    // O toque que termina um arraste não vale como clique no puxador ou numa aba.
    painel.addEventListener('click', evento => {
      if (Date.now() - fimDoArraste < 400) { evento.stopPropagation(); evento.preventDefault(); }
    }, true);
  }

  // ---------------------------------------------------------------- início
  function ligarTela() {
    document.querySelectorAll('.cac-modos button').forEach(botao => botao.addEventListener('click', () => {
      if (botao.dataset.modo === 'rua' && !cfg.registra) { avisar('O modo Rua é para contas da equipe.'); return; }
      S.planejando = false; S.selecionados.clear();
      S.prefs.modo = botao.dataset.modo;
      S.aba = null;
      salvarLocal(PREFS, S.prefs);
      desenhar();
    }));
    $('cac-puxador').addEventListener('click', () => abrirPainel(!S.prefs.painel));
    ligarArraste();
    ligarDeslizeDasAbas();
    $('cac-conexao').addEventListener('click', () => { if (S.precisaEntrar && cfg.urls.entrar) location.href = cfg.urls.entrar; else ciclo(); });
    $('cac-menu-abrir').addEventListener('click', evento => { evento.stopPropagation(); if ($('cac-menu').hidden) abrirMenu(); else fecharMenu(); });
    document.addEventListener('click', evento => { if (!$('cac-menu').hidden && !$('cac-menu').contains(evento.target)) fecharMenu(); });
    $('cac-ficha-fechar').addEventListener('click', fecharFicha);
    // A solicitação é guardada à parte: mexer nela não deixa a visita "por salvar".
    $('cac-ficha-corpo').addEventListener('input', evento => { if (!evento.target.closest('.cac-solicitacao')) S.fichaSuja = true; guardarRascunho(); });
    $('cac-ficha-corpo').addEventListener('change', evento => { if (!evento.target.closest('.cac-solicitacao')) S.fichaSuja = true; guardarRascunho(); });
    $('cac-ficha-corpo').addEventListener('click', evento => { if (evento.target.closest('.cac-situacoes button, .cac-contador button, .cac-tipo-tirar')) S.fichaSuja = true; guardarRascunho(); });
    $('cac-ficha').addEventListener('click', evento => { if (evento.target === $('cac-ficha')) fecharFicha(); });
    document.addEventListener('keydown', evento => {
      if (evento.key === 'Escape' && !$('cac-ficha').hidden) { evento.preventDefault(); fecharFicha(); }
      if (evento.key === 'Escape') fecharMenu();
      if (evento.key === 'Tab' && !$('cac-ficha').hidden) {
        const alvos = Array.from($('cac-ficha').querySelectorAll('button, input, select, textarea')).filter(el => !el.disabled && el.offsetParent !== null);
        const primeiro = alvos[0], ultimo = alvos.at(-1);
        if (evento.shiftKey && document.activeElement === primeiro) { evento.preventDefault(); ultimo?.focus(); }
        else if (!evento.shiftKey && document.activeElement === ultimo) { evento.preventDefault(); primeiro?.focus(); }
      }
    });
    $('cac-onde').addEventListener('click', ondeEstou);
    $('cac-ruas').addEventListener('click', alternarRuas);
    $('cac-cidade').addEventListener('click', verCidade);
    // Primeira abertura sem internet: o sinal voltou, recarrega para baixar o mapa.
    window.addEventListener('online', () => { if (S.semBase) location.reload(); else ciclo(); });
    // Outra aba aberta guardou ou enviou algo: esta passa a mostrar o mesmo (e não regrava por cima).
    window.addEventListener('storage', evento => {
      if (evento.key !== null && ![FILA, ACOES, SOLICITACOES, RECUSADAS, CATEGORIAS, CONFERIR].includes(evento.key)) return;
      S.fila = lerLocal(FILA, []); S.acoes = lerLocal(ACOES, []); S.solicitacoes = lerLocal(SOLICITACOES, []); S.recusadas = lerLocal(RECUSADAS, []);
      S.conferir = lerLocal(CONFERIR, []);
      if (S.base) { recalcular(); desenhar(); }
    });
    // O celular pode descartar a aba quando a pessoa troca de aplicativo: a ficha aberta fica guardada.
    window.addEventListener('pagehide', guardarRascunho);
    window.addEventListener('offline', () => { S.aoVivo = false; desenharConexao(); });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) { guardarRascunho(); pausarGps(); return; }
      ciclo();
      if (S.seguindoGps) ligarGps();
    });
    window.addEventListener('resize', () => S.mapa && S.mapa.invalidateSize());
    window.addEventListener('beforeprint', () => impressao.preparar());
  }

  async function iniciar() {
    limparCategoriasLocais();
    ligarTela();
    iniciarMapa();
    desenharLegenda();
    abrirPainel(S.prefs.painel !== false);
    $('cac-conteudo').replaceChildren(h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Abrindo o mapa…')));
    const [base, guardado] = await Promise.all([carregarBase(), lerCache('estado')]);
    if (!base) {
      $('cac-conteudo').replaceChildren(h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Para abrir pela primeira vez neste aparelho é preciso internet. Conecte e recarregue a página.')));
      desenharConexao();
      S.semBase = true;
      S.recarga = setTimeout(() => location.reload(), 20000);
      return;
    }
    prepararBase(base);
    if (guardado) aplicarEstado(Object.assign({ parcial: false }, guardado, { hoje: guardado.hoje === S.hoje ? guardado.hoje : S.hoje, csrf: null, guardado: true }));
    S.completo = false;      // o que veio do aparelho serve para abrir; a primeira resposta do servidor traz tudo
    montarQuarteiroes();
    recalcular();
    if (S.prefs.vista) S.mapa.setView([S.prefs.vista[0], S.prefs.vista[1]], S.prefs.vista[2]); else verCidade();
    aplicarRuas();
    desenhar();
    recuperarRascunho();
    // Pede ao navegador para não apagar sozinho o que está guardado (fila, fotos) quando faltar espaço.
    if (cfg.registra && navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
    await ciclo();
    if (navigator.serviceWorker && cfg.urls.sw) {
      try { await navigator.serviceWorker.register(cfg.urls.sw); } catch (e) { /* sem service worker: funciona, mas só com internet */ }
    }
    if (navigator.onLine) await prepararOffline(false);
    S.pronto = await prontoParaOffline();
  }

  const planejamento = window.CasaACasaPlanejamento({ S, cfg, h, casasDe, dataBr, somarDias, corDoAgente,
    emAberto, desenhar, desenharPainel, selecionarBloco, comecarEscolha, terminarEscolha, mudarPlano, concluirBloco, removerDoPlano, irParaBloco, imprimir,
    dividirBloco, juntarBloco, incluirTrabalhador, nomeDaParte, nomeDaAtividade, fotografiaPlano, abrirExclusaoDeTeste });
  const impressao = window.CasaACasaImpressao({ S, h, casasDe, dataBr, nomeDaParte, nomeDaAtividade });
  const relatorio = window.CasaACasaRelatorio({ S, cfg, h, dataBr, somarDias, pedir, avisar, desenharPainel, nomeDaParte, nomeDaAtividade,
    abrirBloco: id => { const bloco = S.porId.get(id); if (bloco) { S.blocoAtivo = bloco; S.aba = 'quarteirao'; desenhar(); irParaBloco(bloco); } } });
  window.CasaACasa = { estado: S };
  iniciar();
})();
