/* Agenda do campo: o que já aconteceu, o que é de agora e o que está por vir. Criar e mudar usam a mesma
   janela, que mostra como está e como vai ficar; nada muda antes de salvar. */
(function (root) {
  'use strict';
  root.CasaACasaPlanejamento = function (ui) {
    const { S, cfg, h, casasDe, dataBr, somarDias, corDoAgente, emAberto, desenhar, desenharPainel,
      selecionarBloco, comecarEscolha, terminarEscolha, mudarPlano, concluirBloco, removerDoPlano, irParaBloco, imprimir,
      dividirBloco, juntarBloco, incluirTrabalhador, nomeDaParte, nomeDaAtividade, fotografiaPlano, abrirExclusaoDeTeste } = ui;
    const M = root.CasaACasaModel;
    const nomeDia = dia => new Intl.DateTimeFormat('pt-BR', { weekday: 'short', timeZone: 'UTC' }).format(new Date(dia + 'T12:00:00Z'));
    const pessoas = () => (cfg.equipe || []).concat([{ id: null, nome: 'Sem responsável' }]);
    const total = blocos => blocos.reduce((n, b) => n + casasDe(b).length, 0);
    const qtd = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
    const ver = bloco => { S.blocoAtivo = bloco; S.aba = 'quarteirao'; desenhar(); irParaBloco(bloco); };

    // Uma única janela de conferência, independente das atualizações ao vivo do painel.
    function abrirDivisao(b, dia, plano, origem) {
      if (S.salvandoPlano || document.getElementById('cac-divisao-dialogo')) return;
      const membros = cfg.equipe || [];
      const planos = M.planosDoDia(b, dia);
      const inicial = planos.some(p => p.pt === 'NO') ? 'NO' : 'NE';
      const atualA = planos.find(p => p.pt === inicial) || plano;
      const atualB = planos.find(p => p.pt === M.PARTES[inicial]);
      const outro = (membros.find(p => p.id === S.responsavelPlano && p.id !== atualA.ri) || membros.find(p => p.id !== atualA.ri) || {}).id || null;
      const escolhaPessoa = (rotulo, valor) => h('select', { 'aria-label': rotulo }, h('option', { value: '' }, 'Sem responsável'),
        membros.map(p => h('option', { value: String(p.id), selected: p.id === valor }, p.nome)));
      const esperado = fotografiaPlano([b], dia);
      const atividade = plano.at || S.atividadePlano;
      let sentido = inicial, enviando = false;
      const primeira = escolhaPessoa('Trabalhador da parte A', atualA.ri || null), segunda = escolhaPessoa('Trabalhador da parte B', atualB ? atualB.ri : outro);
      const rotulos = [h('strong', {}), h('strong', {})], listas = [h('div', {}), h('div', {})];
      const mapa = h('div', { class: 'cac-divisao-mapa' });
      const resumo = h('p', { class: 'cac-divisao-resumo', 'aria-live': 'polite' });
      const erro = h('p', { class: 'cac-alerta-texto', role: 'alert' });
      const numero = valor => (valor ? Number(valor) : null);
      const fechar = () => { if (!enviando) dialogo.close(); };
      const salvar = h('button', { type: 'button', class: 'cac-botao forte', onclick: async () => {
        if (enviando || salvar.disabled) return;
        enviando = true; atualizar();
        const ok = await dividirBloco(b, dia, [{ parte: sentido, responsavel_id: numero(primeira.value) },
          { parte: M.PARTES[sentido], responsavel_id: numero(segunda.value) }], esperado, atividade);
        enviando = false;
        if (ok) { S.selecionados.delete(b.id); dialogo.close(); desenhar(); }
        else { atualizar(); erro.textContent = 'A divisão não foi salva. Confira a conexão. Se a agenda mudou, cancele e abra a divisão novamente.'; }
      } }, 'Salvar divisão');
      const cancelar = h('button', { type: 'button', class: 'cac-botao', onclick: fechar }, 'Cancelar');
      const fecharTopo = h('button', { type: 'button', class: 'cac-icone', 'aria-label': 'Fechar divisão', onclick: fechar }, '×');
      const opcoes = ['NE', 'NO'].map(parte => h('button', { type: 'button', class: 'cac-divisao-opcao', 'aria-pressed': String(sentido === parte),
        onclick: () => { sentido = parte; atualizar(); } },
      h('span', { class: 'cac-divisao-mini ' + parte, 'aria-hidden': 'true' }, h('b', {}, 'A'), h('b', {}, 'B')),
      h('span', {}, parte === 'NE' ? 'Nordeste + Sudoeste' : 'Noroeste + Sudeste', h('small', {}, parte === 'NE' ? 'Cantos superior direito e inferior esquerdo' : 'Cantos superior esquerdo e inferior direito'))));
      const corpo = h('div', { class: 'cac-divisao-corpo' },
        h('section', {}, h('h3', {}, '1. Escolha os cantos'), h('p', { class: 'cac-nota' }, 'Cada parte é um L: dois lados em torno de um canto.'),
          h('div', { class: 'cac-divisao-opcoes', role: 'group', 'aria-label': 'Como dividir o quarteirão' }, opcoes), mapa,
          h('p', { class: 'cac-nota' }, 'Prévia dos imóveis cadastrados. A linha tracejada separa as partes A e B.')),
        h('section', {}, h('h3', {}, '2. Defina quem faz cada parte'),
          [primeira, segunda].map((select, i) => h('div', { class: 'cac-divisao-parte ' + (i ? 'parte-b' : 'parte-a') },
            h('label', { class: 'cac-campo' }, h('span', {}, h('b', { class: 'cac-divisao-letra' }, i ? 'B' : 'A'), rotulos[i]), select),
            h('details', {}, h('summary', {}, 'Conferir endereços desta parte'), listas[i]))),
          h('button', { type: 'button', class: 'cac-botao cac-divisao-trocar', onclick: () => {
            const valor = primeira.value; primeira.value = segunda.value; segunda.value = valor; atualizar();
          } }, '⇄ Trocar trabalhadores'),
          h('div', { class: 'cac-divisao-conferencia' }, h('h3', {}, '3. Confira e salve'), resumo, erro)));
      const dialogo = h('dialog', { id: 'cac-divisao-dialogo', class: 'cac-divisao-dialogo', 'aria-labelledby': 'cac-divisao-titulo' },
        h('header', { class: 'cac-divisao-topo' }, h('div', {}, h('p', { class: 'cac-nota' }, `QUARTEIRÃO ${b.n} · SC ${b.s} · ${dataBr(dia)}/${dia.slice(0, 4)}`),
          h('h2', { id: 'cac-divisao-titulo' }, 'Dividir entre trabalhadores'),
          h('p', {}, `${casasDe(b).length} imóveis · ${nomeDaAtividade(atividade) || 'Atividade do planejamento'}`)), fecharTopo), corpo,
        h('footer', { class: 'cac-divisao-rodape' }, h('span', { class: 'cac-nota' }, 'A agenda só muda ao salvar a divisão.'), cancelar, salvar));
      function atualizar() {
        const partes = [sentido, M.PARTES[sentido]], seletores = [primeira, segunda];
        const casas = partes.map(parte => M.casasDoL(b, casasDe(b), parte));
        const nomes = seletores.map(s => s.options[s.selectedIndex].textContent);
        opcoes.forEach((botao, i) => { botao.setAttribute('aria-pressed', String(sentido === ['NE', 'NO'][i])); botao.disabled = enviando; });
        seletores.forEach((select, i) => {
          select.disabled = enviando;
          rotulos[i].textContent = `${nomeDaParte(partes[i])} · ${qtd(casas[i].length, 'imóvel', 'imóveis')}`;
          const ruas = new Map();
          casas[i].forEach(c => { if (!ruas.has(c.rua)) ruas.set(c.rua, []); ruas.get(c.rua).push([c.n, c.cp].filter(Boolean).join(' ')); });
          listas[i].replaceChildren(...Array.from(ruas, ([rua, numeros]) => h('p', {}, h('strong', {}, rua + ': '), numeros.join(', '))));
          if (!casas[i].length) listas[i].append(h('p', {}, 'Nenhum imóvel cadastrado nesta parte.'));
        });
        mapa.replaceChildren(previaDivisao(b, partes, casas));
        resumo.textContent = `A: ${nomes[0]} · ${casas[0].length} imóveis. B: ${nomes[1]} · ${casas[1].length} imóveis. Total: ${casas[0].length + casas[1].length}.`;
        const iguais = primeira.value && primeira.value === segunda.value;
        erro.textContent = iguais ? 'Escolha trabalhadores diferentes para as partes A e B.' : !navigator.onLine ? 'Conecte à internet para salvar a divisão.'
          : !primeira.value || !segunda.value ? 'Há uma parte sem responsável. Ela ficará pendente de atribuição na agenda.' : '';
        salvar.disabled = enviando || S.salvandoPlano || !navigator.onLine || Boolean(iguais);
        salvar.textContent = enviando ? 'Salvando…' : 'Salvar divisão';
        cancelar.disabled = fecharTopo.disabled = enviando;
        corpo.querySelector('.cac-divisao-trocar').disabled = enviando;
      }
      primeira.addEventListener('change', atualizar); segunda.addEventListener('change', atualizar);
      dialogo.addEventListener('cancel', evento => { if (enviando) evento.preventDefault(); });
      dialogo.addEventListener('close', () => {
        window.removeEventListener('online', atualizar); window.removeEventListener('offline', atualizar);
        dialogo.remove(); if (origem && origem.isConnected) origem.focus();
      });
      window.addEventListener('online', atualizar); window.addEventListener('offline', atualizar);
      atualizar(); document.body.append(dialogo); dialogo.showModal();
    }

    // Usa a mesma geometria e a mesma lista de imóveis da divisão salva e dos roteiros A4.
    function previaDivisao(b, partes, casas) {
      const svg = (tag, attrs, texto) => {
        const no = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.entries(attrs).forEach(([k, v]) => no.setAttribute(k, v));
        if (texto) no.textContent = texto;
        return no;
      };
      const geo = M.geometriaDoBloco(b), cantos = Object.values(geo.cantos).map(c => c.ponto);
      const pontos = cantos.concat(...casas.map(lista => lista.map(c => [c.x, c.y])));
      const k = Math.cos(b.c[1] * Math.PI / 180), xs = pontos.map(p => p[0] * k), ys = pontos.map(p => p[1]);
      const x0 = Math.min(...xs), y0 = Math.min(...ys), largura = Math.max(...xs) - x0, altura = Math.max(...ys) - y0;
      const escala = Math.min(280 / Math.max(largura, 1e-9), 210 / Math.max(altura, 1e-9));
      const projetar = p => [180 + (p[0] * k - x0 - largura / 2) * escala, 145 - (p[1] - y0 - altura / 2) * escala];
      const par = p => projetar(p).join(',');
      const raiz = svg('svg', { viewBox: '0 0 360 290', role: 'img', 'aria-label': `Prévia do quarteirão ${b.n}: parte A ${nomeDaParte(partes[0])}, parte B ${nomeDaParte(partes[1])}` });
      const linha = M.linhaDaDivisao(b, partes[0]);
      const forma = (b.g || []).map(pol => pol.map(anel => 'M' + anel.map(par).join('L') + 'Z').join('')).join('');
      const clip = svg('clipPath', { id: 'cac-divisao-recorte' });
      clip.append(svg('path', { d: forma, 'clip-rule': 'evenodd' }));
      const defs = svg('defs', {}); defs.append(clip); raiz.append(defs);
      partes.forEach((parte, i) => {
        const cor = i ? '#a34b0a' : '#075f93', fundo = i ? '#fff0d6' : '#dceffc';
        raiz.append(svg('polygon', { points: [geo.cantos[parte].ponto, ...linha].map(par).join(' '), fill: fundo, 'clip-path': 'url(#cac-divisao-recorte)' }));
        casas[i].forEach(c => { const [cx, cy] = projetar([c.x, c.y]); raiz.append(svg('circle', { cx, cy, r: 3.5, fill: cor, stroke: '#fff', 'stroke-width': 1 })); });
        const [x, y] = projetar(geo.cantos[parte].ponto);
        raiz.append(svg('circle', { cx: x, cy: y, r: 13, fill: cor }));
        raiz.append(svg('text', { x, y: y + 5, 'text-anchor': 'middle', fill: '#fff', 'font-size': 14, 'font-weight': 700 }, i ? 'B' : 'A'));
      });
      raiz.append(svg('path', { d: forma, fill: 'none', stroke: '#496469', 'stroke-width': 1.5 }));
      const [a, z] = linha.map(projetar);
      raiz.append(svg('line', { x1: a[0], y1: a[1], x2: z[0], y2: z[1], stroke: '#12343b', 'stroke-width': 2, 'stroke-dasharray': '6 5' }));
      raiz.append(svg('text', { x: 335, y: 23, 'text-anchor': 'middle', fill: '#496469', 'font-size': 12 }, '↑ N'));
      return raiz;
    }

    function semana() {
      const dias = M.diasDeTrabalho(S.hoje);
      const agendas = dias.map(d => M.agendaDoDia(S.blocos, d));
      return h('details', { class: 'cac-semana', open: S.semanaAberta, ontoggle: evento => { S.semanaAberta = evento.target.open; } }, h('summary', {}, 'Carga da equipe · próximos 5 dias úteis'),
        h('div', { class: 'cac-tabela-rolagem' }, h('table', {},
          h('caption', { class: 'cac-sr' }, 'Quarteirões e imóveis previstos por trabalhador e dia'),
          h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Trabalhador'), dias.map(d => h('th', { scope: 'col' }, nomeDia(d), h('small', {}, dataBr(d)))))),
          h('tbody', {}, pessoas().map(p => h('tr', {}, h('th', { scope: 'row' }, p.nome), dias.map((d, i) => {
            const grupo = agendas[i].find(g => g.id === p.id);
            return h('td', {}, h('button', { type: 'button', disabled: S.salvandoPlano, 'aria-label': `${p.nome}, ${dataBr(d)}: ${grupo ? grupo.blocos.length : 0} quarteirões, ${grupo ? grupo.imoveis : 0} imóveis`,
              onclick: () => { S.agendaPessoa = String(p.id); S.agendaMomento = d === S.hoje ? 'hoje' : 'porvir'; desenharPainel(); } }, grupo ? grupo.blocos.length + ' q' : '—', h('small', {}, grupo ? grupo.imoveis + ' im.' : 'Livre')));
          })))))));
    }

    // ---------------------------------------------------------------- agenda
    const MOMENTOS = [['feitos', '✓', 'Feitos'], ['atrasados', '⚠', 'Atrasados'], ['hoje', '●', 'Hoje'], ['porvir', '📅', 'Por vir']];
    const COR_DO_MOMENTO = { feitos: 'concluido', atrasados: 'atrasado', hoje: 'planejado', porvir: 'agendado' };
    const chave = item => item.bloco.id + '|' + item.dia;
    const diaCurto = d => (d === S.hoje ? 'hoje' : d === somarDias(S.hoje, 1) ? 'amanhã' : `${nomeDia(d)} ${dataBr(d)}`);
    const diaLongo = d => `${nomeDia(d)} ${dataBr(d)}${d.slice(0, 4) !== S.hoje.slice(0, 4) ? '/' + d.slice(0, 4) : ''}${d === S.hoje ? ' (hoje)' : d === somarDias(S.hoje, 1) ? ' (amanhã)' : ''}`;
    const quemDe = item => item.planos.map(p => (p.r || 'Sem responsável') + (p.pt ? ` (${nomeDaParte(p.pt)})` : '')).join(' e ');
    const atividadeDe = item => (item.planos[0].at ? nomeDaAtividade(item.planos[0].at) : '');
    const daPessoa = item => S.agendaPessoa === 'todos' || item.planos.some(p => String(p.ri || null) === S.agendaPessoa);
    const imoveisDe = item => {
      const casas = casasDe(item.bloco);
      if (!item.dividido || S.agendaPessoa === 'todos') return casas.length;
      return item.planos.filter(p => String(p.ri || null) === S.agendaPessoa).reduce((n, p) => n + M.casasDoL(item.bloco, casas, p.pt).length, 0);
    };
    const todos = () => S.blocos.filter(b => b.planos.length).flatMap(b => M.agendamentos(b, S.hoje));

    function situacaoEscrita(item) {
      const dias = M.diasEntre(item.dia, S.hoje);
      if (item.concluido) return `Concluído em ${dataBr(item.quando)}`;
      if (item.parcial) return 'Uma parte concluída, falta a outra';
      if (item.situacao === 'atrasado') return dias === 1 ? 'Atrasado desde ontem' : `Atrasado há ${dias} dias`;
      if (item.situacao === 'andamento') return item.dia < S.hoje ? 'Começou e não terminou' : 'Em andamento';
      if (item.situacao === 'planejado') return 'Para fazer hoje';
      return dias === -1 ? 'É amanhã' : `Faltam ${-dias} dias`;
    }

    function imprimirDia(dia, opcoes) { S.diaPlano = dia; imprimir(opcoes); }

    // Um agendamento, igual na agenda e no quarteirão: o que é, de quem, em que pé está e o que dá para fazer.
    function cartao(item, noQuarteirao) {
      const b = item.bloco, cores = M.BLOCOS[item.situacao], p = item.planos[0];
      const fechado = item.concluido || item.parcial;
      const ocupado = S.salvandoPlano || !navigator.onLine;
      const acao = (rotulo, onclick, classe, extra) => h('button', { type: 'button', class: classe || null, disabled: ocupado, onclick, ...extra }, rotulo);
      const atual = emAberto(b) && b.estado.plano && b.estado.plano.d === item.dia;
      const texto = [
        h('strong', {}, noQuarteirao ? diaLongo(item.dia) : `Quarteirão ${b.n}`, noQuarteirao ? null : h('small', {}, ` · SC ${b.s}`)),
        h('span', { class: 'cac-ag-selo' }, situacaoEscrita(item)),
        h('span', { class: 'cac-ag-quem' }, item.planos.map(x => h('i', { class: 'cac-agente-cor', style: `background:${corDoAgente(x.ri)}`, 'aria-hidden': 'true' })), quemDe(item)),
        h('small', {}, [item.concluido && item.quando !== item.dia && !noQuarteirao ? 'estava para ' + dataBr(item.dia) : '',
          qtd(imoveisDe(item), 'imóvel', 'imóveis'), atividadeDe(item)].filter(Boolean).join(' · ')),
      ];
      const marcavel = !noQuarteirao && cfg.registra && !fechado && !item.comecou;
      const marca = marcavel ? h('input', { type: 'checkbox', checked: S.marcados.has(chave(item)), disabled: S.salvandoPlano, 'aria-label': `Marcar quarteirão ${b.n} de ${dataBr(item.dia)}` }) : null;
      if (marca) marca.addEventListener('change', () => { if (marca.checked) S.marcados.add(chave(item)); else S.marcados.delete(chave(item)); desenharPainel(); });
      return h('article', { class: 'cac-ag', dataset: { chave: chave(item), situacao: item.situacao }, style: `--cor:${cores.borda};--fundo:${cores.fundo}` },
        h('div', { class: 'cac-ag-topo' }, marca ? h('label', { class: 'cac-ag-marca' }, marca) : null,
          noQuarteirao ? h('div', { class: 'cac-ag-texto' }, texto)
            : h('button', { type: 'button', class: 'cac-ag-texto', onclick: () => ver(b) }, texto)),
        item.emCampo && !fechado ? h('p', { class: 'cac-alerta-texto' }, item.comecou ? 'Ninguém agendou: foi aberto por um registro em campo.'
          : 'Ninguém agendou: foi aberto por um registro cujo endereço foi excluído depois. Se não há trabalho a fazer, toque em ⋯ e em Retirar.') : null,
        h('div', { class: 'cac-item-acoes' },
          cfg.registra && !item.concluido ? [
            acao(item.comecou ? '✏️ Trocar trabalhador' : '✏️ Mudar', evento => abrirAgendamento([{ id: b.id, de: item.dia }], evento.currentTarget), 'cac-ag-mudar', { 'aria-haspopup': 'dialog' }),
            item.dia >= S.hoje && !item.parcial ? acao(item.dividido ? 'Ajustar divisão' : 'Dividir', evento => abrirDivisao(b, item.dia, p, evento.currentTarget), null, { 'aria-haspopup': 'dialog' }) : null,
            item.dividido && !item.parcial ? acao('Reunir', () => {
              if (window.confirm(`Reunir as duas partes do quarteirão ${b.n} em ${dataBr(item.dia)}? Todos os imóveis ficarão com ${p.r || 'Sem responsável'}.`)) juntarBloco(b, item.dia, p.ri || null);
            }) : null] : null,
          cfg.registra && !item.concluido && item.comecou && atual && !noQuarteirao ? h('button', { type: 'button', onclick: () => concluirBloco(b) }, '🏁 Concluir') : null,
          h('button', { type: 'button', onclick: () => imprimirDia(item.dia, { bloco: b }) }, 'Roteiro A4'),
          cfg.urls.excluir_testes ? acao('Excluir dados de teste',
            evento => abrirExclusaoDeTeste(b, item.dia, evento.currentTarget), 'cac-ag-retirar',
            { 'aria-haspopup': 'dialog', 'data-destructive-confirmation': true }) : null,
          cfg.registra && !fechado && !item.comecou ? acao('Retirar', () => removerDoPlano(b, item.dia), 'cac-ag-retirar') : null),
        cfg.registra && item.comecou && !item.concluido ? h('p', { class: 'cac-nota' }, 'Já começou: a data não muda, para não perder o que foi feito. Conclua para encerrar.') : null);
    }

    // ---------------------------------------------------------------- agendar ou mudar (uma janela só)
    const agendarEscolhidos = origem => abrirAgendamento(S.blocos.filter(b => S.selecionados.has(b.id)).map(b => ({ id: b.id })), origem);

    function abrirAgendamento(alvos, origem) {
      if (!alvos.length || S.salvandoPlano || document.getElementById('cac-agendar')) return;
      const mudando = Boolean(alvos[0].de), varios = alvos.length > 1;
      const primeiro = S.porId.get(alvos[0].id);
      const unico = mudando && !varios && primeiro ? M.agendamentos(primeiro, S.hoje).find(i => i.dia === alvos[0].de) : null;
      if (!primeiro || (mudando && !varios && !unico)) return;
      // Com uma parte concluída, a janela trata só da parte que falta.
      const falta = unico && unico.parcial ? unico.planos.find(p => !p.c) : null;
      const travada = Boolean(unico && unico.comecou), dividido = Boolean(unico && unico.dividido && !falta);
      const p0 = falta || (unico && unico.planos[0]);
      let dia = unico ? (travada || unico.dia >= S.hoje ? unico.dia : S.hoje) : (S.diaAgenda && S.diaAgenda >= S.hoje ? S.diaAgenda : S.hoje);
      // No novo, o trabalhador é sempre uma escolha: antes vinha marcado quem estava usando o aparelho.
      let quem = unico ? (p0.ri || null) : mudando ? 'manter' : S.responsavelPlano;
      let atividade = unico ? (p0.at || '') : mudando ? '' : S.atividadePlano;
      let mover = true, enviando = false, erroSalvo = '', proposta = null;

      const corpo = h('div', { class: 'cac-agendar-corpo' });
      const resumo = h('div', { class: 'cac-agendar-resumo', 'aria-live': 'polite' });
      const erro = h('p', { class: 'cac-alerta-texto', role: 'alert' });
      const salvar = h('button', { type: 'button', class: 'cac-botao forte', onclick: enviar }, 'Salvar');
      const fechar = () => { if (!enviando) dialogo.close(); };
      const voltar = h('button', { type: 'button', class: 'cac-botao', onclick: fechar }, 'Voltar sem salvar');
      const fecharTopo = h('button', { type: 'button', class: 'cac-icone', 'aria-label': 'Fechar sem salvar', onclick: fechar }, '×');
      const titulo = varios ? (mudando ? `Mudar ${alvos.length} agendamentos` : `Agendar ${alvos.length} quarteirões`)
        : `${mudando ? 'Mudar agendamento' : 'Agendar'} · Quarteirão ${primeiro.n}`;
      const subtitulo = varios ? alvos.slice(0, 12).map(a => 'Q ' + ((S.porId.get(a.id) || {}).n || '?')).join(', ') + (alvos.length > 12 ? ` e mais ${alvos.length - 12}` : '')
        : `SC ${primeiro.s} · ${qtd(casasDe(primeiro).length, 'imóvel', 'imóveis')}`;
      const dialogo = h('dialog', { id: 'cac-agendar', class: 'cac-divisao-dialogo cac-agendar', 'aria-labelledby': 'cac-agendar-titulo' },
        h('header', { class: 'cac-divisao-topo' }, h('div', {}, h('h2', { id: 'cac-agendar-titulo' }, titulo), h('p', {}, subtitulo)), fecharTopo),
        corpo, h('footer', { class: 'cac-agendar-rodape' }, resumo, erro, h('div', {}, voltar, salvar)));

      const opcao = (marcada, escolher, conteudo, foco, estilo) => h('button', { type: 'button', role: 'radio', 'aria-checked': String(marcada), disabled: enviando,
        style: estilo || null, dataset: { foco }, onclick: () => { escolher(); erroSalvo = ''; atualizar(); } }, conteudo);
      const quadro = (nome, ...filhos) => h('section', {}, h('h3', {}, nome), ...filhos);

      function quadroDoDia() {
        if (travada) {
          return quadro('1. Dia', h('p', { class: 'cac-nota' }, `Continua em ${diaLongo(dia)}. Este quarteirão já começou, e mudar a data faria a contagem recomeçar. Para voltar outro dia, conclua e agende de novo.`));
        }
        const dias = Array.from(new Set([S.hoje, somarDias(S.hoje, 1), ...M.diasDeTrabalho(S.hoje, 6)])).sort();
        const limite = somarDias(S.hoje, 60);
        const campo = h('input', { type: 'date', min: S.hoje, max: limite, value: dia >= S.hoje ? dia : '', disabled: enviando, 'aria-label': 'Outra data', dataset: { foco: 'data' } });
        campo.addEventListener('change', () => { if (campo.value >= S.hoje && campo.value <= limite) { dia = campo.value; erroSalvo = ''; atualizar(); } });
        return quadro('1. Dia', h('div', { class: 'cac-dias', role: 'radiogroup', 'aria-label': 'Dia do trabalho' }, dias.map(d => {
          const n = new Set(M.agendaDoDia(S.blocos, d).flatMap(g => g.blocos)).size;
          return opcao(d === dia, () => { dia = d; }, [h('strong', {}, d === S.hoje ? 'Hoje' : d === somarDias(S.hoje, 1) ? 'Amanhã' : nomeDia(d)),
            h('span', {}, dataBr(d)), h('small', {}, n ? qtd(n, 'quarteirão', 'quarteirões') : 'Livre')], 'dia' + d);
        })), h('label', { class: 'cac-campo' }, 'Outra data (até 60 dias, inclui fim de semana)', campo));
      }

      function quadroDeQuem() {
        if (dividido) return quadro('2. Trabalhador', h('p', { class: 'cac-nota' }, `Dividido: ${quemDe(unico)}. Para trocar quem faz cada parte, use “Ajustar divisão”.`));
        const carga = M.agendaDoDia(S.blocos, dia);
        const lista = (mudando && varios ? [{ id: 'manter', nome: 'Manter o de cada um' }] : []).concat(pessoas());
        return quadro(falta ? `2. Trabalhador da parte que falta (${nomeDaParte(falta.pt)})` : '2. Trabalhador', h('div', { class: 'cac-agentes', role: 'radiogroup', 'aria-label': 'Trabalhador' }, lista.map(p => {
          const grupo = carga.find(g => g.id === p.id);
          const legenda = p.id === 'manter' ? 'Não troca ninguém' : grupo ? `${qtd(grupo.imoveis, 'imóvel', 'imóveis')} ${diaCurto(dia)}` : `Livre ${diaCurto(dia)}`;
          return opcao(quem === p.id, () => { quem = p.id; }, [h('i', { 'aria-hidden': 'true' }), h('span', {}, p.nome, h('small', {}, legenda))],
            'quem' + p.id, `--agente:${p.id === 'manter' ? '#0b6568' : corDoAgente(p.id)}`);
        })));
      }

      function quadroDaAtividade() {
        const vazia = mudando && (varios || !p0.at) ? [['', varios ? 'Manter a de cada um' : 'Sem atividade definida']] : [];
        return quadro('3. Atividade', h('div', { class: 'cac-atividades', role: 'radiogroup', 'aria-label': 'Atividade' },
          vazia.concat(Object.entries(cfg.atividades || {})).map(([id, nome]) => opcao(atividade === id, () => { atividade = id; }, nome, 'at' + id))));
      }

      // Novo agendamento em quem já tem data: a pessoa decide se troca ou se acrescenta.
      function quadroDeRepetidos(r) {
        const repetidos = r.comData.filter(c => c.itens.length === 1);
        if (!repetidos.length) return null;
        return h('section', { class: 'cac-agendar-aviso' },
          h('h3', {}, varios ? `${qtd(repetidos.length, 'quarteirão já tem', 'quarteirões já têm')} outra data` : 'Este quarteirão já tem outra data'),
          h('p', {}, repetidos.slice(0, 8).map(c => `Q ${c.bloco.n}: ${diaLongo(c.itens[0].dia)}, ${quemDe(c.itens[0])}`).join(' · ') + (repetidos.length > 8 ? ` e mais ${repetidos.length - 8}` : '')),
          h('div', { class: 'cac-atividades', role: 'radiogroup', 'aria-label': 'O que fazer com a data que já existe' },
            opcao(mover, () => { mover = true; }, `Trocar por ${diaCurto(dia)}`, 'mover'),
            opcao(!mover, () => { mover = false; }, 'Manter e acrescentar esta', 'somar')));
      }

      function atualizar() {
        const ativo = document.activeElement;
        const foco = ativo && corpo.contains(ativo) ? ativo.dataset.foco : '';
        const rolagem = corpo.scrollTop;
        const lista = alvos.map(a => ({ bloco: S.porId.get(a.id), de: a.de })).filter(a => a.bloco);
        const r = M.prepararAgendamento(lista, dia, S.hoje, mover);
        // A conferência leva o que está na tela agora: se a agenda mudar no meio, o servidor recusa e avisa.
        const porDia = new Map();
        const incluir = (d, b) => { if (!porDia.has(d)) porDia.set(d, new Set()); porDia.get(d).add(b); };
        for (const { bloco, de } of r.prontos) { incluir(dia, bloco); if (de && de !== dia) incluir(de, bloco); }
        proposta = { prontos: r.prontos, conferencia: Array.from(porDia, ([d, blocos]) => ({ dia: d, linhas: fotografiaPlano(Array.from(blocos), d) })) };

        corpo.replaceChildren(...[quadroDeRepetidos(r), quadroDoDia(), quadroDeQuem(), quadroDaAtividade()].filter(Boolean));
        corpo.scrollTop = rolagem;
        if (foco) Array.from(corpo.querySelectorAll('[data-foco]')).find(no => no.dataset.foco === foco)?.focus({ preventScroll: true });

        const pessoa = pessoas().find(p => p.id === quem);
        const nome = quem === 'manter' ? 'mesmos trabalhadores' : quem === undefined ? 'falta escolher o trabalhador' : pessoa ? pessoa.nome : (p0 && p0.r) || 'Sem responsável';
        const depois = [diaLongo(dia), dividido ? quemDe(unico) : nome + (falta ? ` (${nomeDaParte(falta.pt)})` : ''), atividade ? nomeDaAtividade(atividade) : ''].filter(Boolean).join(' · ');
        const igual = Boolean(unico) && dia === unico.dia && (dividido || quem === (p0.ri || null)) && atividade === (p0.at || '');
        const numeros = blocos => blocos.map(b => 'Q ' + b.n).join(', ');
        const avisos = [
          r.jaNoDia.length ? `${numeros(r.jaNoDia)}: já ${r.jaNoDia.length === 1 ? 'está' : 'estão'} nesse dia. Muda só o trabalhador e a atividade.` : '',
          r.emCurso.length ? `${numeros(r.emCurso)}: em andamento. Na nova data, a contagem recomeça.` : '',
          r.variasDatas.length ? `${numeros(r.variasDatas)}: já tem mais de uma data, e elas continuam. Retire da agenda a que não valer mais.` : '',
          r.divididos.length && !dividido ? `${numeros(r.divididos)}: dividido entre duas pessoas, que continuam as mesmas.` : '',
          ...r.fora.map(x => `Q ${x.bloco.n} fica de fora: ${x.motivo}.`),
        ].filter(Boolean);
        resumo.replaceChildren(...[
          unico ? h('p', { class: 'cac-agendar-antes' }, h('b', {}, 'Está: '), [diaLongo(unico.dia), falta ? `${falta.r || 'Sem responsável'} (${nomeDaParte(falta.pt)})` : quemDe(unico), p0.at ? nomeDaAtividade(p0.at) : ''].filter(Boolean).join(' · ')) : null,
          h('p', { class: 'cac-agendar-depois' }, unico ? 'Vai ficar: ' : '',
            varios ? `${qtd(r.prontos.length, 'quarteirão', 'quarteirões')}, ${qtd(total(r.prontos.map(x => x.bloco)), 'imóvel', 'imóveis')} → ` : '', depois),
          ...avisos.map(texto => h('p', { class: 'cac-alerta-texto' }, texto)),
        ].filter(Boolean));
        erro.textContent = erroSalvo || (!navigator.onLine ? 'Conecte à internet para salvar.' : '');
        salvar.disabled = enviando || S.salvandoPlano || !navigator.onLine || !r.prontos.length || quem === undefined || igual;
        salvar.textContent = enviando ? 'Salvando…' : quem === undefined ? 'Escolha o trabalhador' : igual ? 'Nada mudou' : mudando ? 'Salvar mudança' : `Agendar para ${diaCurto(dia)}`;
        voltar.disabled = fecharTopo.disabled = enviando;
      }

      async function enviar() {
        if (enviando || salvar.disabled) return;
        const { prontos, conferencia } = proposta;
        enviando = true; erroSalvo = ''; atualizar();
        const ok = await mudarPlano({ acao: 'agendar', data: dia, itens: prontos.map(x => ({ b: x.bloco.id, de: x.de })),
          responsavel_id: quem === 'manter' ? null : quem, manter_responsavel: quem === 'manter', atividade, conferencia },
        dados => (travada ? `Quarteirão ${prontos[0].bloco.n}: mudança salva ✔`
          : `${varios ? qtd(dados.feitos, 'quarteirão', 'quarteirões') : 'Quarteirão ' + prontos[0].bloco.n}: ${mudando ? 'agora' : 'agendado'} para ${diaCurto(dia)} ✔`));
        enviando = false;
        if (!ok) { erroSalvo = S.erroPlano || 'Não deu para salvar. Confira a conexão e tente de novo.'; atualizar(); return; }
        if (dia >= S.hoje) S.diaAgenda = dia;
        if (!mudando) { S.responsavelPlano = quem; S.atividadePlano = atividade; }
        // Mostra onde o agendamento ficou, mesmo que a lista estivesse filtrada por outra pessoa.
        S.agendaMomento = dia < S.hoje ? 'atrasados' : dia === S.hoje ? 'hoje' : 'porvir';
        if (S.agendaPessoa !== String(quem)) S.agendaPessoa = 'todos';
        S.marcados.clear();
        dialogo.close();
        if (S.planejando) terminarEscolha(); else desenhar();
      }

      dialogo.addEventListener('cancel', evento => { if (enviando) evento.preventDefault(); });
      dialogo.addEventListener('close', () => {
        window.removeEventListener('online', atualizar); window.removeEventListener('offline', atualizar);
        dialogo.remove(); if (origem && origem.isConnected) origem.focus();
      });
      window.addEventListener('online', atualizar); window.addEventListener('offline', atualizar);
      atualizar(); document.body.append(dialogo); dialogo.showModal();
      corpo.querySelector('[aria-checked="true"]')?.focus({ preventScroll: true });
    }

    // Dentro do quarteirão: a linha do tempo dele, do que já aconteceu ao que está por vir.
    function doQuarteirao(b) {
      const itens = M.agendamentos(b, S.hoje), ultimo = b.estado.ultimaData;
      const feitos = itens.filter(i => i.concluido), abertos = itens.filter(i => !i.concluido);
      const semConclusao = !feitos.length && ultimo ? h('p', { class: 'cac-nota' }, `Último trabalho registrado: ${dataBr(ultimo)}.`) : null;
      const grupo = (nome, lista, nota) => (lista.length || nota ? [h('h4', { class: 'cac-ag-grupo' }, nome), nota || null, lista.map(i => cartao(i, true))] : null);
      const conteudo = [
        grupo('Já aconteceu', feitos, semConclusao),
        grupo('Agora', abertos.filter(i => i.dia <= S.hoje)),
        grupo('Por vir', abertos.filter(i => i.dia > S.hoje)),
        !itens.length && !semConclusao ? h('p', { class: 'cac-vazio' }, 'Nenhum trabalho recente e nada agendado.') : null,
        cfg.registra ? h('button', { type: 'button', class: 'cac-botao cac-mais', disabled: S.salvandoPlano || !navigator.onLine, 'aria-haspopup': 'dialog',
          onclick: evento => abrirAgendamento([{ id: b.id }], evento.currentTarget) }, abertos.length ? '＋ Agendar outra data' : '＋ Agendar este quarteirão') : null,
      ].flat(2);
      // Na rua o foco são as casas: a linha do tempo fica recolhida, a um toque.
      if (S.prefs.modo === 'rua') {
        return h('details', { class: 'cac-cartao cac-ag-rua', open: S.agendaRua, ontoggle: evento => { S.agendaRua = evento.target.open; } },
          h('summary', {}, `🗓️ Agendamentos${itens.length ? ` (${itens.length})` : ''}`), conteudo);
      }
      return h('section', { class: 'cac-cartao cac-ag-bloco' }, h('h3', {}, 'Agendamentos'), conteudo);
    }

    // Na missão de quem está na rua: o que vem nos próximos dias.
    function meusProximos() {
      const meu = cfg.usuario ? cfg.usuario.id : null;
      const itens = meu ? todos().filter(i => i.momento === 'porvir' && i.planos.some(p => p.ri === meu)).sort((a, b) => a.dia.localeCompare(b.dia)).slice(0, 12) : [];
      if (!itens.length) return null;
      return h('section', { class: 'cac-cartao cac-ag-proximos' }, h('h3', {}, 'Por vir'), itens.map(i =>
        h('button', { type: 'button', class: 'cac-selecionar', onclick: () => ver(i.bloco) }, h('span', {}, h('strong', {}, `${diaLongo(i.dia)} · Quarteirão ${i.bloco.n}`),
          h('small', {}, [`SC ${i.bloco.s}`, qtd(casasDe(i.bloco).length, 'imóvel', 'imóveis'), atividadeDe(i)].filter(Boolean).join(' · '))))));
    }

    function painelDaEscolha() {
      const escolhidos = S.blocos.filter(b => S.selecionados.has(b.id));
      const listar = h('div', { class: 'cac-catalogo', 'aria-label': 'Quarteirões' });
      const busca = h('input', { type: 'search', value: S.buscaPlano, placeholder: 'Ex.: 216, Rua 12 ou Centro', 'aria-label': 'Buscar quarteirão, rua ou bairro' });
      const setor = h('select', { 'aria-label': 'Filtrar setor' }, h('option', { value: '' }, 'Todos os setores'),
        Array.from(new Set(S.blocos.map(b => b.s))).sort((a, b) => a.localeCompare(b, 'pt-BR', { numeric: true })).map(s => h('option', { value: s, selected: S.setorPlano === s }, 'SC ' + s)));
      function resultados() {
        const termo = S.buscaPlano.trim().toLocaleLowerCase('pt-BR');
        const achados = S.blocos.filter(b => (!S.setorPlano || b.s === S.setorPlano) && (!termo || [b.n, b.s, b.d || '', ...b.casas.map(c => c.rua)].join(' ').toLocaleLowerCase('pt-BR').includes(termo)))
          .sort((a, b) => (String(b.n) === termo) - (String(a.n) === termo));
        listar.replaceChildren(h('p', { class: 'cac-nota' }, `${qtd(achados.length, 'encontrado', 'encontrados')}${achados.length > 60 ? ' · mostrando os primeiros 60; refine a busca' : ''}`), ...achados.slice(0, 60).map(b => {
          const abertos = M.agendamentos(b, S.hoje).filter(i => !i.concluido);
          return h('button', { type: 'button', class: 'cac-selecionar', disabled: S.salvandoPlano, 'aria-pressed': String(S.selecionados.has(b.id)), onclick: () => selecionarBloco(b) },
            h('span', { class: 'cac-selecao-marca', 'aria-hidden': 'true' }, S.selecionados.has(b.id) ? '✓' : '+'),
            h('span', {}, h('strong', {}, `Q ${b.n} · SC ${b.s}`), h('small', {}, `${qtd(casasDe(b).length, 'imóvel', 'imóveis')}${abertos.length ? '' : ' · sem agendamento'}`),
              abertos.map(i => h('small', { class: 'cac-alerta-texto' }, `${diaLongo(i.dia)} · ${situacaoEscrita(i)} · ${quemDe(i)}`))));
        }));
      }
      busca.addEventListener('input', () => { S.buscaPlano = busca.value; resultados(); });
      setor.addEventListener('change', () => { S.setorPlano = setor.value; resultados(); });
      resultados();
      return [h('section', { class: 'cac-cartao cac-revisao', 'aria-label': 'Novo agendamento' }, h('h2', {}, 'Novo agendamento'),
        h('p', {}, escolhidos.length ? `${qtd(escolhidos.length, 'quarteirão', 'quarteirões')} · ${qtd(total(escolhidos), 'imóvel', 'imóveis')}` : 'Toque nos quarteirões no mapa ou busque abaixo. Nada é salvo ainda.'),
        escolhidos.length ? h('div', { class: 'cac-ag-escolhidos' }, escolhidos.slice(0, 40).map(b => h('button', { type: 'button', 'aria-label': `Tirar o quarteirão ${b.n} da escolha`, onclick: () => selecionarBloco(b) }, `Q ${b.n} ×`))) : null,
        h('div', { class: 'cac-bloco-acoes' }, h('button', { type: 'button', class: 'cac-botao', onclick: terminarEscolha }, 'Cancelar'),
          h('button', { type: 'button', class: 'cac-botao forte', disabled: !escolhidos.length, 'aria-haspopup': 'dialog', onclick: evento => agendarEscolhidos(evento.currentTarget) }, 'Continuar'))),
      h('section', { class: 'cac-cartao' }, h('h3', {}, 'Buscar quarteirões'), h('div', { class: 'cac-filtros' }, busca, setor), listar)];
    }

    function painel() {
      if (S.planejando && cfg.registra) return painelDaEscolha();
      const itens = todos(), visiveis = itens.filter(daPessoa);
      const conta = Object.fromEntries(MOMENTOS.map(([id]) => [id, visiveis.filter(i => i.momento === id).length]));
      const momento = S.agendaMomento || ['hoje', 'atrasados', 'porvir'].find(id => conta[id]) || 'hoje';
      // A marca some junto com o agendamento, quando outra pessoa o muda ou retira.
      const existentes = new Map(itens.filter(i => !i.comecou).map(i => [chave(i), i]));
      for (const c of Array.from(S.marcados)) if (!existentes.has(c)) S.marcados.delete(c);
      const marcados = Array.from(S.marcados, c => existentes.get(c));
      const doMomento = visiveis.filter(i => i.momento === momento);
      const diaDe = i => (momento === 'feitos' ? i.quando : i.dia);
      const dias = Array.from(new Set(doMomento.map(diaDe))).sort();
      if (momento === 'feitos') dias.reverse();
      const pessoa = h('select', { 'aria-label': 'Ver agenda de' }, h('option', { value: 'todos', selected: S.agendaPessoa === 'todos' }, 'Toda a equipe'),
        pessoas().map(p => h('option', { value: String(p.id), selected: S.agendaPessoa === String(p.id) }, p.nome)));
      pessoa.addEventListener('change', () => { S.agendaPessoa = pessoa.value; S.marcados.clear(); desenharPainel(); });
      const marcaveis = doMomento.filter(i => existentes.has(chave(i)));
      const vazio = { feitos: 'Nada concluído nos últimos 7 dias. Os dias anteriores ficam na aba Relatório.', atrasados: 'Nada atrasado. 👏',
        hoje: 'Nada agendado para hoje.', porvir: 'Nada agendado para os próximos dias.' }[momento];
      const dela = S.agendaPessoa === 'todos' ? {} : { responsavel: S.agendaPessoa === 'null' ? null : Number(S.agendaPessoa) };
      return [
        h('section', { class: 'cac-cartao' }, h('h2', {}, 'Agenda'),
          cfg.registra ? h('button', { type: 'button', class: 'cac-botao forte cac-ag-novo', disabled: S.salvandoPlano, onclick: comecarEscolha }, '＋ Novo agendamento')
            : h('p', {}, 'Somente leitura: entre com uma conta da equipe para agendar.'),
          h('div', { class: 'cac-ag-momentos', role: 'group', 'aria-label': 'Quando' }, MOMENTOS.map(([id, icone, nome]) => {
            const cores = M.BLOCOS[COR_DO_MOMENTO[id]];
            return h('button', { type: 'button', 'aria-pressed': String(momento === id), dataset: { momento: id }, style: `--cor:${cores.borda};--fundo:${cores.fundo}`,
              onclick: () => { S.agendaMomento = id; S.marcados.clear(); desenharPainel(); } },
            h('strong', {}, String(conta[id])), h('span', {}, h('span', { 'aria-hidden': 'true' }, icone + ' '), nome));
          })),
          h('label', { class: 'cac-ag-filtro' }, 'De quem', pessoa)),
        marcados.length ? h('section', { class: 'cac-cartao cac-revisao', 'aria-label': 'Agendamentos marcados' },
          h('p', {}, h('strong', {}, qtd(marcados.length, 'agendamento marcado', 'agendamentos marcados')), ` · ${qtd(total(marcados.map(i => i.bloco)), 'imóvel', 'imóveis')}`),
          h('div', { class: 'cac-bloco-acoes' }, h('button', { type: 'button', class: 'cac-botao', onclick: () => { S.marcados.clear(); desenharPainel(); } }, 'Desmarcar'),
            h('button', { type: 'button', class: 'cac-botao forte', disabled: S.salvandoPlano || !navigator.onLine, 'aria-haspopup': 'dialog',
              onclick: evento => abrirAgendamento(marcados.map(i => ({ id: i.bloco.id, de: i.dia })), evento.currentTarget) }, 'Mudar marcados'))) : null,
        h('section', { class: 'cac-cartao cac-ag-lista' },
          cfg.registra && marcaveis.length > 1 ? h('button', { type: 'button', class: 'cac-link-botao', onclick: () => { marcaveis.forEach(i => S.marcados.add(chave(i))); desenharPainel(); } }, `Marcar todos (${marcaveis.length}) para mudar juntos`) : null,
          !dias.length ? h('p', { class: 'cac-vazio' }, vazio) : dias.map(d => {
            const doDia = doMomento.filter(i => diaDe(i) === d)
              .sort((a, b) => quemDe(a).localeCompare(quemDe(b), 'pt-BR') || String(a.bloco.n).localeCompare(String(b.bloco.n), 'pt-BR', { numeric: true }));
            return h('div', { class: 'cac-ag-dia' },
              h('h3', {}, diaLongo(d), h('small', {}, `${qtd(doDia.length, 'quarteirão', 'quarteirões')} · ${qtd(doDia.reduce((n, i) => n + imoveisDe(i), 0), 'imóvel', 'imóveis')}`)),
              momento !== 'hoje' && momento !== 'porvir' ? null : h('button', { type: 'button', class: 'cac-link-botao', onclick: () => imprimirDia(d, dela) }, 'Imprimir roteiros deste dia'),
              doDia.map(i => cartao(i, false)));
          })),
        h('section', { class: 'cac-cartao' }, semana(),
          cfg.admin ? h('button', { type: 'button', class: 'cac-botao cac-mais', onclick: incluirTrabalhador, 'aria-label': 'Incluir novo trabalhador' }, '＋ Novo trabalhador') : null),
      ];
    }
    return { painel, doQuarteirao, meusProximos, agendarEscolhidos };
  };
})(window);
