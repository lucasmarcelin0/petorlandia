/* Relatório do escritório: tudo o que foi feito, por dia e por quarteirão, pronto para conferir, imprimir e baixar. */
(function (root) {
  'use strict';
  root.CasaACasaRelatorio = function (ui) {
    const { S, cfg, h, dataBr, somarDias, pedir, avisar, desenharPainel, nomeDaParte, nomeDaAtividade, abrirBloco } = ui;
    const qtd = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
    const com = (url, inicio, fim) => url + (url.includes('?') ? '&' : '?') + 'inicio=' + inicio + '&fim=' + fim;
    const dataLonga = iso => new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' })
      .format(new Date(iso + 'T12:00:00Z'));

    const M = root.CasaACasaModel;

    async function carregar(inicio, fim) {
      S.relatorioInicio = inicio; S.relatorioFim = fim; S.relatorioCasas = null;
      if (!navigator.onLine) { S.relatorio = { erro: 'O relatório precisa de internet. Conecte e toque de novo.' }; desenharPainel(); return; }
      S.relatorio = { carregando: true };
      desenharPainel();
      try {
        const dados = await pedir(com(cfg.urls.relatorio, inicio, fim));
        if (S.relatorioInicio === inicio && S.relatorioFim === fim) S.relatorio = dados;
      } catch (erro) {
        S.relatorio = { erro: erro.message || 'Não deu para montar o relatório agora.' };
      }
      if (S.aba === 'relatorio') desenharPainel();
    }

    const responsaveis = q => q.planos.filter(p => p.responsavel)
      .map(p => p.responsavel + (p.parte ? ` (${nomeDaParte(p.parte)})` : '')).join(' + ');
    const atividades = q => q.atividades.map(nomeDaAtividade).filter(Boolean).join(' / ');
    const grupos = q => Object.entries(q.grupos).filter(([, n]) => n).map(([g, n]) => `${g} ${n}`).join(' · ');
    const focal = x => `${x.focal}${x.natular || x.vectobac ? ` (N ${x.natular} · V ${x.vectobac})` : ''}`;

    function numeros(t) {
      const kpi = (valor, rotulo, cor) => h('div', { class: 'cac-kpi' }, h('strong', { style: cor ? 'color:' + cor : null }, String(valor)), h('span', {}, rotulo));
      return h('div', { class: 'cac-kpis' },
        kpi(`${t.concluidos}/${t.quarteiroes}`, 'quarteirões concluídos', '#2f9e44'), kpi(t.imoveis, 'imóveis visitados'),
        kpi(t.trabalhados, 'trabalhados', '#2f9e44'), kpi(t.fechados, 'fechados', '#e8590c'), kpi(t.recusas, 'recusas', '#e03131'),
        kpi(t.desocupados, 'desocupados'), kpi(t.com_larva, 'com larva', '#9c36b5'), kpi(t.tubitos, 'tubitos'),
        kpi(`${t.rec_existentes}/${t.rec_agua}/${t.rec_larva}`, 'recipientes E/A/L'), kpi(t.mecanico, 'controle mecânico'),
        kpi(t.alternativo, 'controle alternativo'), kpi(t.focal, 'tratamento focal'), kpi(t.natular, 'focal com Natular'),
        kpi(t.vectobac, 'focal com Vectobac'), kpi(t.recuperados, 'pendências recuperadas'));
    }

    // Casa por casa: buscado só quando pedido, porque um período pode ter milhares de casas.
    const buscarCasas = async (inicio, fim, bloco) => {
      if (!navigator.onLine) throw new Error('O relatório precisa de internet. Conecte e toque de novo.');
      return pedir(com(cfg.urls.relatorio, inicio, fim) + '&casas=1' + (bloco ? '&bloco=' + encodeURIComponent(bloco) : ''));
    };
    const comSemVisita = () => S.relatorioSemVisita !== false;
    const situacao = c => !c.situacao ? 'Sem visita' : ((M.POR_ID[c.situacao] || {}).nome || c.situacao) + (c.recuperado ? ' (recuperado)' : '');
    const controle = c => [c.mecanico ? 'M' : '', c.alternativo ? 'A' : '', c.focal ? 'F' + (c.produtos ? ` (${c.produtos})` : '') : ''].filter(Boolean).join(' · ') || '—';

    function tabelaCasas(q) {
      // O número da linha é o da volta no quarteirão e não muda quando as sem visita ficam de fora.
      const casas = q.casas.map((casa, i) => [i + 1, casa]).filter(([, casa]) => casa.situacao || comSemVisita());
      return h('table', { class: 'cac-relatorio cac-relatorio-casas' },
        h('caption', { class: 'cac-sr' }, `Casas do quarteirão ${q.quarteirao} em ${dataBr(q.data)}`),
        h('colgroup', {}, Array.from({ length: 11 }, () => h('col', {}))),
        h('thead', {},
          // Na impressão o cabeçalho se repete: toda página diz de qual quarteirão e dia ela é.
          h('tr', { class: 'cac-so-impresso' }, h('th', { colspan: '11' }, `Quarteirão ${q.quarteirao} · SC ${q.setor} · ${q.data.split('-').reverse().join('/')}`)),
          h('tr', {}, ['#', 'Endereço', 'Situação', 'Hora', 'Agente', 'Larva', 'Tub.', 'Rec. E/A/L', 'Controle M/A/F', 'Tipos de recipiente', 'Observação']
          .map(t => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, casas.map(([ordem, c]) => {
          const inspecionada = M.INSPECIONADO.has(c.situacao);
          return h('tr', { class: c.situacao ? null : 'sem-visita' },
            h('td', {}, ordem),
            h('th', { scope: 'row' }, [c.rua, c.numero].filter(Boolean).join(', ') || 'Sem endereço', c.complemento ? h('small', {}, c.complemento) : null),
            h('td', {}, situacao(c)), h('td', {}, c.hora || '—'), h('td', {}, c.agente || '—'),
            h('td', {}, !inspecionada ? '—' : (c.larva ? 'Sim' : 'Não')), h('td', {}, inspecionada ? c.tubitos : '—'),
            h('td', {}, inspecionada ? `${c.rec_existentes}/${c.rec_agua}/${c.rec_larva}` : '—'),
            h('td', {}, inspecionada ? controle(c) : '—'), h('td', {}, c.recipientes || '—'), h('td', {}, c.observacao || '—'));
        }), h('tr', { class: 'total' }, h('td', {}), h('th', { scope: 'row' }, 'Total do quarteirão'),
          h('td', { colspan: '3' }, `${q.imoveis} com visita · ${q.casas.length - q.imoveis} sem visita`),
          h('td', {}, q.com_larva), h('td', {}, q.tubitos), h('td', {}, `${q.rec_existentes}/${q.rec_agua}/${q.rec_larva}`),
          h('td', {}, `${q.mecanico}/${q.alternativo}/${focal(q)}`), h('td', { colspan: '2' }, grupos(q) ? 'Por grupo: ' + grupos(q) : '—'))));
    }

    function folhaDoQuarteirao(q) {
      const dado = (rotulo, valor) => h('p', {}, h('strong', {}, rotulo + ': '), valor);
      return h('article', { class: 'cac-print-folha cac-print-relatorio cac-print-casas' },
        h('header', { class: 'cac-print-cabecalho' }, h('div', {}, h('small', {}, 'ORLÂNDIA · CONTROLE DE VETORES'), h('h1', {}, 'Relatório do quarteirão, casa por casa'), h('p', {}, dataLonga(q.data))),
          h('strong', {}, `Q ${q.quarteirao}`, h('small', {}, `SC ${q.setor}`))),
        h('div', { class: 'cac-print-resumo-casas' },
          dado('Atividade', atividades(q) || '—'), dado('Responsáveis', responsaveis(q) || '—'), dado('Agentes', q.agentes.join(', ') || '—'),
          dado('Quarteirão concluído', q.concluido ? 'sim' : 'não'),
          dado('Imóveis', `${q.imoveis} com visita: ${q.trabalhados} trabalhados · ${q.parciais} parciais · ${q.fechados} fechados · ${q.desocupados} desocupados · ${q.temporada} temporada · ${q.recusas} recusas`)),
        tabelaCasas(q),
        h('footer', { class: 'cac-print-rodape' }, h('small', {}, 'E/A/L existentes, com água e com larva · M/A/F mecânico, alternativo e focal (N Natular, V Vectobac) · Tipos de recipiente: grupo e número da ficha de campo. Vale a última visita de cada imóvel no dia. “Sem visita” é a casa da base atual do quarteirão sem registro neste dia.'
          + (comSemVisita() ? '' : ' As casas sem visita não estão listadas nesta folha.'))));
    }

    async function imprimirCasas(inicio, fim, bloco) {
      if (S.relatorioImprimindo) return;
      S.relatorioImprimindo = true; desenharPainel();
      try {
        const dados = await buscarCasas(inicio, fim, bloco);
        const quarteiroes = dados.dias.flatMap(dia => dia.quarteiroes).filter(q => comSemVisita() ? q.casas.length : q.imoveis);
        if (!quarteiroes.length) avisar('Nenhuma casa para imprimir neste período.');
        else {
          document.getElementById('cac-impressao').replaceChildren(...quarteiroes.map(folhaDoQuarteirao));
          setTimeout(() => window.print(), 60);
        }
      } catch (erro) {
        avisar(erro.message || 'Não deu para montar o relatório agora.');
      } finally {
        S.relatorioImprimindo = false;
        if (S.aba === 'relatorio') desenharPainel();
      }
    }

    const aberto = q => Boolean(S.relatorioCasas && S.relatorioCasas.data === q.data && S.relatorioCasas.bloco === q.bloco);

    async function alternarCasas(q) {
      if (aberto(q)) { S.relatorioCasas = null; desenharPainel(); return; }
      const pedido = S.relatorioCasas = { data: q.data, bloco: q.bloco };
      desenharPainel();
      try {
        const dados = await buscarCasas(q.data, q.data, q.bloco);
        pedido.q = (dados.dias[0] || { quarteiroes: [] }).quarteiroes[0];
        if (!pedido.q) pedido.erro = 'Este quarteirão não tem mais registros neste dia. Toque em Atualizar.';
      } catch (erro) {
        pedido.erro = erro.message || 'Não deu para buscar as casas agora.';
      }
      if (S.relatorioCasas === pedido && S.aba === 'relatorio') desenharPainel();
    }

    function casasAbertas(dia) {
      const pedido = S.relatorioCasas;
      if (!pedido || pedido.data !== dia.data) return null;
      if (pedido.erro) return h('p', { class: 'cac-vazio' }, pedido.erro);
      if (!pedido.q) return h('p', { class: 'cac-vazio' }, 'Buscando as casas…');
      const q = pedido.q;
      return h('div', { class: 'cac-casas-abertas' }, h('h4', {}, `Q ${q.quarteirao} · SC ${q.setor} · casa por casa`),
        h('div', { class: 'cac-bloco-acoes' },
          h('button', { type: 'button', class: 'cac-botao', disabled: Boolean(S.relatorioImprimindo), onclick: () => imprimirCasas(q.data, q.data, q.bloco) }, '🖨️ Imprimir este quarteirão'),
          h('button', { type: 'button', class: 'cac-botao', onclick: () => { location.href = com(cfg.urls.relatorio_casas_csv, q.data, q.data) + '&bloco=' + encodeURIComponent(q.bloco); } }, '📄 Planilha deste quarteirão')),
        q.casas.length ? h('div', { class: 'cac-tabela-rolagem' }, tabelaCasas(q)) : h('p', { class: 'cac-vazio' }, 'Sem casas cadastradas neste quarteirão.'));
    }

    function tabela(dia, naTela = false) {
      return h('div', { class: 'cac-tabela-rolagem' }, h('table', { class: 'cac-relatorio' },
        h('caption', { class: 'cac-sr' }, `Quarteirões de ${dataBr(dia.data)}`),
        h('thead', {}, h('tr', {}, ['Quarteirão', 'Atividade', 'Responsáveis', 'Visitados', 'T', 'F', 'D', 'R', 'Larva', 'Tub.', 'Rec. E/A/L', 'Controle M/A/F', 'Recipientes por grupo', 'Concluído']
          .map(t => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, dia.quarteiroes.map(q => h('tr', {},
          h('th', { scope: 'row' }, h('button', { type: 'button', class: 'cac-link-botao', onclick: () => abrirBloco(q.bloco) }, `Q ${q.quarteirao}`), h('small', {}, ` SC ${q.setor}`),
            naTela ? h('button', { type: 'button', class: 'cac-link-botao cac-ver-casas', 'aria-expanded': String(aberto(q)), 'aria-label': `Casas do quarteirão ${q.quarteirao}`, onclick: () => alternarCasas(q) }, aberto(q) ? '▾ Casas' : '▸ Casas') : null),
          h('td', {}, atividades(q) || '—'), h('td', {}, responsaveis(q) || (q.agentes.join(', ') || '—')),
          h('td', {}, `${q.imoveis}/${q.previstos}`), h('td', {}, q.trabalhados + q.parciais), h('td', {}, q.fechados), h('td', {}, q.desocupados),
          h('td', {}, q.recusas), h('td', {}, q.com_larva), h('td', {}, q.tubitos), h('td', {}, `${q.rec_existentes}/${q.rec_agua}/${q.rec_larva}`),
          h('td', {}, `${q.mecanico}/${q.alternativo}/${focal(q)}`), h('td', {}, grupos(q) || '—'), h('td', {}, q.concluido ? '✓' : ''))))));
    }

    function folhaImpressa(dados) {
      return h('article', { class: 'cac-print-folha cac-print-relatorio cac-print-totais' },
        h('header', { class: 'cac-print-cabecalho' }, h('div', {}, h('small', {}, 'ORLÂNDIA · CONTROLE DE VETORES'), h('h1', {}, 'Relatório casa a casa')),
          h('strong', {}, dados.inicio === dados.fim ? dataBr(dados.inicio) : `${dataBr(dados.inicio)} a ${dataBr(dados.fim)}`)),
        dados.dias.map(dia => h('section', {}, h('h2', {}, dataLonga(dia.data)), numeros(dia.totais), tabela(dia),
          dia.totais.agentes.length ? h('p', {}, h('strong', {}, 'Agentes: '), dia.totais.agentes.join(', ')) : null)),
        h('footer', { class: 'cac-print-rodape' }, h('small', {}, 'T trabalhado (inclui parcial) · F fechado · D desocupado · R recusa · E/A/L existentes, com água e com larva · M/A/F mecânico, alternativo e focal (N Natular, V Vectobac). Vale a última visita de cada imóvel no dia.')));
    }

    function imprimir() {
      if (!S.relatorio || !S.relatorio.dias) return;
      document.getElementById('cac-impressao').replaceChildren(folhaImpressa(S.relatorio));
      setTimeout(() => window.print(), 60);
    }

    function painel() {
      const hoje = S.hoje, ontem = somarDias(hoje, -1), semana = somarDias(hoje, -6);
      if (!S.relatorioInicio) {
        // Primeira abertura da aba: o dia de hoje, buscado fora do desenho do painel.
        S.relatorioInicio = S.relatorioFim = hoje; S.relatorio = { carregando: true };
        setTimeout(() => carregar(hoje, hoje), 0);
      }
      const inicio = S.relatorioInicio || hoje, fim = S.relatorioFim || hoje;
      const escolha = (rotulo, de, ate) => h('button', { type: 'button', 'aria-pressed': String(inicio === de && fim === ate), onclick: () => carregar(de, ate) }, rotulo);
      const campo = h('input', { type: 'date', max: hoje, value: inicio === fim ? inicio : '', 'aria-label': 'Escolher um dia' });
      campo.addEventListener('change', () => { if (campo.value && campo.value <= hoje) carregar(campo.value, campo.value); });
      const dados = S.relatorio || {}, vazio = !dados.dias || !dados.dias.length;
      const semVisita = h('input', { type: 'checkbox' });
      semVisita.checked = comSemVisita();
      semVisita.addEventListener('change', () => { S.relatorioSemVisita = semVisita.checked; desenharPainel(); });
      const topo = h('section', { class: 'cac-cartao' }, h('h2', {}, 'Relatório por dia e quarteirão'),
        h('div', { class: 'cac-escolhas' }, escolha('Hoje', hoje, hoje), escolha('Ontem', ontem, ontem), escolha('Últimos 7 dias', semana, hoje), campo),
        h('div', { class: 'cac-bloco-acoes' },
          h('button', { type: 'button', class: 'cac-botao', disabled: vazio, onclick: imprimir }, '🖨️ Imprimir relatório'),
          h('button', { type: 'button', class: 'cac-botao', onclick: () => { location.href = com(cfg.urls.relatorio_csv, inicio, fim); } }, '📄 Baixar planilha (CSV)'),
          h('button', { type: 'button', class: 'cac-botao', onclick: () => carregar(inicio, fim) }, '🔄 Atualizar')),
        h('h3', { class: 'cac-etapa' }, 'Casa por casa'),
        h('p', { class: 'cac-conta' }, 'Uma linha para cada casa. Na impressão, cada quarteirão começa em folha nova. Para um só quarteirão, toque em “▸ Casas” ao lado dele.'),
        h('div', { class: 'cac-bloco-acoes' },
          h('button', { type: 'button', class: 'cac-botao', disabled: vazio || Boolean(S.relatorioImprimindo), onclick: () => imprimirCasas(inicio, fim) }, S.relatorioImprimindo ? 'Montando…' : '🖨️ Imprimir casa por casa'),
          h('button', { type: 'button', class: 'cac-botao', disabled: vazio, onclick: () => { location.href = com(cfg.urls.relatorio_casas_csv, inicio, fim); } }, '📄 Planilha casa por casa (CSV)')),
        h('label', { class: 'cac-sem-visita' }, semVisita, 'Mostrar na tela e na impressão as casas sem visita no dia'));
      if (dados.carregando) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Montando o relatório…'))];
      if (dados.erro) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, dados.erro))];
      if (!dados.dias) return [topo];
      if (!dados.dias.length) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Nenhum quarteirão planejado ou trabalhado neste período.'))];
      return [topo, ...dados.dias.map(dia => h('section', { class: 'cac-cartao' },
        h('h3', {}, `${dataLonga(dia.data)} · ${qtd(dia.totais.quarteiroes, 'quarteirão', 'quarteirões')}`),
        numeros(dia.totais), tabela(dia, true), casasAbertas(dia),
        dia.totais.agentes.length ? h('p', { class: 'cac-nota' }, 'Agentes: ' + dia.totais.agentes.join(', ')) : null))];
    }

    return { painel, carregar };
  };
})(window);
