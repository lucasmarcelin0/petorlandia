/* Relatório do escritório: tudo o que foi feito, por dia e por quarteirão, pronto para conferir, imprimir e baixar. */
(function (root) {
  'use strict';
  root.CasaACasaRelatorio = function (ui) {
    const { S, cfg, h, dataBr, somarDias, pedir, avisar, desenharPainel, nomeDaParte, nomeDaAtividade, abrirBloco } = ui;
    const qtd = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
    const com = (url, inicio, fim) => url + (url.includes('?') ? '&' : '?') + 'inicio=' + inicio + '&fim=' + fim;
    const dataLonga = iso => new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' })
      .format(new Date(iso + 'T12:00:00Z'));

    const maiuscula = texto => texto.charAt(0).toUpperCase() + texto.slice(1);
    const formatar = (iso, opcoes) => new Intl.DateTimeFormat('pt-BR', { timeZone: 'UTC', ...opcoes }).format(new Date(iso + 'T12:00:00Z'));
    const semana = iso => formatar(iso, { weekday: 'long' });
    const apelido = iso => iso === S.hoje ? 'Hoje' : (iso === somarDias(S.hoje, -1) ? 'Ontem' : '');

    const M = root.CasaACasaModel;
    const conteudo = () => document.getElementById('cac-conteudo');

    // ---------------------------------------------------------------- histórico de dias
    // S.relatorioInicio vazio = a lista de dias; preenchido = o relatório aberto.
    async function carregarDias() {
      const anterior = S.relatorioDias && S.relatorioDias.dias;
      const pedido = S.relatorioDias = { dias: anterior, carregando: true };
      try {
        if (!navigator.onLine) throw new Error('O histórico precisa de internet. Conecte e toque em Atualizar.');
        pedido.dias = (await pedir(cfg.urls.relatorio_dias)).dias;
      } catch (erro) {
        pedido.erro = erro.message || 'Não deu para buscar o histórico agora.';
      }
      pedido.carregando = false;
      if (S.relatorioDias === pedido && S.aba === 'relatorio') desenharPainel();
    }

    // Hoje aparece sempre, mesmo sem registro: a lista nunca começa sem o dia atual.
    function diasDoHistorico() {
      const dias = (S.relatorioDias && S.relatorioDias.dias) || [];
      return dias.length && dias[0].data >= S.hoje ? dias
        : [{ data: S.hoje, quarteiroes: 0, concluidos: 0, imoveis: 0, com_larva: 0, agentes: [] }, ...dias];
    }

    function abrirRelatorio(inicio, fim) {
      if (!S.relatorioInicio) S.relatorioRolagem = conteudo().scrollTop;
      carregar(inicio, fim);
      conteudo().scrollTop = 0;
      const voltar = conteudo().querySelector('.cac-voltar-dias');
      if (voltar) voltar.focus({ preventScroll: true });
    }

    function voltarAosDias() {
      const dia = S.relatorioInicio;
      S.relatorioInicio = S.relatorioFim = S.relatorio = S.relatorioCasas = null;
      carregarDias();
      desenharPainel();
      conteudo().scrollTop = S.relatorioRolagem || 0;
      const linha = conteudo().querySelector(`[data-dia="${dia}"]`);
      if (linha) linha.focus({ preventScroll: true });
    }

    function resumoDoDia(d) {
      if (!d.quarteiroes) return 'Nada planejado nem visitado até agora';
      if (!d.imoveis) return `${qtd(d.quarteiroes, 'quarteirão planejado', 'quarteirões planejados')}, ${d.data === S.hoje ? 'ainda sem visitas' : 'sem visitas'}`;
      return [qtd(d.quarteiroes, 'quarteirão', 'quarteirões') + (d.concluidos ? ` (${qtd(d.concluidos, 'concluído', 'concluídos')})` : ''),
        qtd(d.imoveis, 'imóvel visitado', 'imóveis visitados')].join(' · ');
    }

    function linhaDoDia(d) {
      const nome = apelido(d.data);
      return h('button', { type: 'button', class: 'cac-linha-bloco cac-dia' + (d.imoveis ? '' : ' sem-visitas'), dataset: { dia: d.data }, onclick: () => abrirRelatorio(d.data, d.data) },
        h('span', { class: 'cac-dia-data' }, h('strong', {}, dataBr(d.data))),
        h('span', { class: 'cac-linha-meio' }, h('strong', {}, nome ? `${nome} · ${semana(d.data)}` : maiuscula(semana(d.data))),
          h('small', {}, resumoDoDia(d)),
          d.com_larva ? h('small', { class: 'cac-dia-larva' }, `${qtd(d.com_larva, 'imóvel', 'imóveis')} com larva`) : null,
          d.agentes.length ? h('small', {}, d.agentes.join(', ')) : null),
        h('span', { class: 'cac-linha-fim', 'aria-hidden': 'true' }, '›'));
    }

    function listaDeDias() {
      const estado = S.relatorioDias || {}, hoje = S.hoje;
      const topo = h('section', { class: 'cac-cartao' }, h('h2', {}, 'Relatórios'),
        h('p', {}, 'Toque no dia para ver, imprimir ou baixar o relatório. A lista mostra hoje e os dias com quarteirão planejado ou visitado.'),
        h('div', { class: 'cac-bloco-acoes' },
          h('button', { type: 'button', class: 'cac-botao', onclick: () => abrirRelatorio(somarDias(hoje, -6), hoje) }, '🗓️ Últimos 7 dias juntos'),
          h('button', { type: 'button', class: 'cac-botao', disabled: Boolean(estado.carregando), onclick: () => { carregarDias(); desenharPainel(); } }, estado.carregando ? 'Atualizando…' : '🔄 Atualizar')),
        estado.erro ? h('p', { class: 'cac-nota', role: 'alert' }, estado.erro) : null);
      if (!estado.dias) return [topo, estado.erro ? null : h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Buscando o histórico…'))];
      const meses = new Map();
      for (const d of diasDoHistorico()) meses.set(d.data.slice(0, 7), [...(meses.get(d.data.slice(0, 7)) || []), d]);
      S.relatorioMeses = S.relatorioMeses || {};
      return [topo, ...[...meses].map(([mes, dias], i) => {
        // Os dois meses mais novos vêm abertos: no começo do mês, ontem costuma estar no mês anterior.
        const abertoMes = S.relatorioMeses[mes] ?? i < 2;
        const registrados = dias.filter(d => d.quarteiroes).length, imoveis = dias.reduce((soma, d) => soma + d.imoveis, 0);
        return h('section', { class: 'cac-cartao cac-mes' },
          h('h3', {}, h('button', { type: 'button', 'aria-expanded': String(abertoMes), onclick: () => { S.relatorioMeses[mes] = !abertoMes; desenharPainel(); } },
            h('span', {}, `${abertoMes ? '▾' : '▸'} ${maiuscula(formatar(mes + '-01', { month: 'long', year: 'numeric' }))}`),
            h('small', {}, `${qtd(registrados, 'dia', 'dias')} · ${qtd(imoveis, 'imóvel', 'imóveis')}`))),
          abertoMes ? dias.map(linhaDoDia) : null);
      })];
    }

    // Anterior e próximo pulam os dias sem relatório (fim de semana, feriado).
    function vizinhos(dia) {
      const dias = diasDoHistorico().map(d => d.data);
      const botao = (data, rotulo) => data ? h('button', { type: 'button', 'aria-label': `${rotulo}: ${dataLonga(data)}`, onclick: () => abrirRelatorio(data, data) },
        rotulo === 'Dia anterior' ? `‹ ${apelido(data) || dataBr(data)}` : `${apelido(data) || dataBr(data)} ›`) : h('span', {});
      return h('div', { class: 'cac-escolhas cac-vizinhos' }, botao(dias.find(d => d < dia), 'Dia anterior'),
        botao(dias.filter(d => d > dia).pop(), 'Dia seguinte'));
    }

    async function carregar(inicio, fim) {
      S.relatorioInicio = inicio; S.relatorioFim = fim; S.relatorioCasas = null; S.relatorioEscolha = null;
      if (!navigator.onLine) { S.relatorio = { erro: 'O relatório precisa de internet. Conecte e toque de novo.' }; desenharPainel(); return; }
      const pedido = S.relatorio = { carregando: true };
      desenharPainel();
      let dados;
      try {
        dados = await pedir(com(cfg.urls.relatorio, inicio, fim));
      } catch (erro) {
        dados = { erro: erro.message || 'Não deu para montar o relatório agora.' };
      }
      // Outro dia foi aberto (ou a lista) enquanto este carregava: a resposta atrasada não entra.
      if (S.relatorio !== pedido) return;
      S.relatorio = dados;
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
      const dados = await pedir(com(cfg.urls.relatorio, inicio, fim) + '&casas=1' + (bloco ? '&bloco=' + encodeURIComponent(bloco) : ''));
      // O nome dos moradores (dado pessoal, só para a equipe logada) vai em cada casa visitada: aparece no
      // relatório e na Folha de Assinatura.
      const quarteiroes = (dados.dias || []).flatMap(dia => dia.quarteiroes || []);
      const nomes = await nomesDosMoradores(quarteiroes);
      for (const q of quarteiroes) for (const casa of q.casas || []) casa.moradores = nomes[casa.imovel] || [];
      return dados;
    };

    async function nomesDosMoradores(quarteiroes) {
      if (!cfg.urls.moradores_nomes) return {};
      const imoveis = [...new Set(quarteiroes.flatMap(q => (q.casas || []).filter(c => c.situacao).map(c => c.imovel)))];
      if (!imoveis.length) return {};
      try {
        return (await pedir(cfg.urls.moradores_nomes, { imoveis })).nomes || {};
      } catch (erro) {
        avisar('Sem os nomes dos moradores agora: o relatório sai sem eles.');
        return {};
      }
    }
    // Padrão: só as casas visitadas no dia; a caixa acrescenta as sem visita na tela e na impressão.
    const comSemVisita = () => S.relatorioSemVisita === true;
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
            h('th', { scope: 'row' }, [c.rua, c.numero].filter(Boolean).join(', ') || 'Sem endereço', c.complemento ? h('small', {}, c.complemento) : null,
              (c.moradores || []).length ? h('small', { class: 'cac-morador' }, '👤 ' + c.moradores.join(' / ')) : null),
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

    // Folha oficial do boletim (padrão) ou o relatório detalhado, com hora, agente e observação.
    const boletim = q => root.CasaACasaBoletim.folhas(q, { semVisita: comSemVisita(), brasao: cfg.urls.brasao_boletim, brasaoMunicipio: cfg.urls.brasao_orlandia }, h);

    // Quarteirão de um dia: a mesma quadra em dias diferentes são boletins diferentes.
    const chave = q => q.data + '|' + q.bloco;

    // ``escolhidos``: as chaves dos quarteirões marcados; sem ela, todos do período (cada um nas suas folhas).
    async function imprimirCasas(inicio, fim, bloco, detalhado = false, escolhidos = null) {
      if (S.relatorioImprimindo) return;
      S.relatorioImprimindo = true; desenharPainel();
      try {
        const dados = await buscarCasas(inicio, fim, bloco);
        const quarteiroes = dados.dias.flatMap(dia => dia.quarteiroes)
          .filter(q => (comSemVisita() ? q.casas.length : q.imoveis) && (!escolhidos || escolhidos.has(chave(q))));
        if (!quarteiroes.length) avisar('Nenhuma casa para imprimir neste período.');
        else {
          document.getElementById('cac-impressao').replaceChildren(...quarteiroes.flatMap(q => detalhado ? [folhaDoQuarteirao(q)] : boletim(q)));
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
          h('button', { type: 'button', class: 'cac-botao', disabled: Boolean(S.relatorioImprimindo), onclick: () => imprimirCasas(q.data, q.data, q.bloco) }, '🖨️ Boletim deste quarteirão'),
          h('button', { type: 'button', class: 'cac-botao', disabled: Boolean(S.relatorioImprimindo), onclick: () => imprimirCasas(q.data, q.data, q.bloco, true) }, '🖨️ Detalhado deste quarteirão'),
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
            naTela ? h('span', { class: 'cac-q-acoes' },
            h('button', { type: 'button', class: 'cac-link-botao cac-ver-casas', 'aria-expanded': String(aberto(q)), 'aria-label': `Casas do quarteirão ${q.quarteirao}`, onclick: () => alternarCasas(q) }, aberto(q) ? '▾ Casas' : '▸ Casas'),
            h('button', { type: 'button', class: 'cac-link-botao cac-imprimir-q', disabled: Boolean(S.relatorioImprimindo), title: `Imprimir o boletim oficial do quarteirão ${q.quarteirao}`, 'aria-label': `Imprimir o boletim do quarteirão ${q.quarteirao}`, onclick: () => imprimirCasas(q.data, q.data, q.bloco) }, '🖨️ Boletim')) : null),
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

    /* Impressão do boletim oficial: todos os quarteirões de uma vez ou só os escolhidos. Cada quarteirão sai
       sempre nas suas próprias folhas (com a Folha de Assinatura no fim); a escolha só diz quais entram. */
    function cartaoDeImpressao(dados, inicio, fim, umDia) {
      const lista = (dados.dias || []).flatMap(dia => dia.quarteiroes);
      const escolha = S.relatorioEscolha;  // null: todos; Set de chaves: escolhidos
      const marcados = escolha ? lista.filter(q => escolha.has(chave(q))) : lista;
      const ocupado = Boolean(S.relatorioImprimindo), nenhum = !marcados.length;
      const mudar = conjunto => { S.relatorioEscolha = conjunto; desenharPainel(); };
      const modo = (todos, titulo, sub) => h('button', { type: 'button', role: 'radio', class: 'cac-imp-modo',
        'aria-checked': String(todos === !escolha), onclick: () => mudar(todos ? null : new Set(escolha || [])) },
        h('strong', {}, titulo), h('small', {}, sub));
      const cartao = q => {
        const marcado = !escolha || escolha.has(chave(q));
        const caixa = h('input', { type: 'checkbox', 'aria-label': `Quarteirão ${q.quarteirao}` });
        caixa.checked = marcado;
        caixa.addEventListener('change', () => {
          const novo = new Set(escolha || lista.map(chave));
          if (caixa.checked) novo.add(chave(q)); else novo.delete(chave(q));
          mudar(novo);
        });
        return h('label', { class: 'cac-imp-q' + (marcado ? ' marcado' : '') }, caixa,
          h('span', { class: 'cac-imp-q-topo' }, h('strong', {}, `Q ${q.quarteirao}`), h('small', {}, `SC ${q.setor}${umDia ? '' : ' · ' + dataBr(q.data)}`),
            q.concluido ? h('em', { class: 'cac-imp-ok' }, '✓ concluído') : null),
          h('span', { class: 'cac-imp-q-dados' }, `${qtd(q.imoveis, 'visitado', 'visitados')} · ${q.trabalhados + q.parciais} trab.`,
            q.com_larva ? h('b', {}, ` · 🟣 ${q.com_larva} com larva`) : null));
      };
      const qtdTexto = n => qtd(n, 'quarteirão', 'quarteirões');
      return h('section', { class: 'cac-imp' },
        h('div', { class: 'cac-imp-cabeca' }, h('h3', { class: 'cac-etapa' }, '🖨️ Boletim oficial, casa por casa'),
          h('p', { class: 'cac-conta' }, 'Folha oficial (A4 deitado, 27 linhas). Cada quarteirão sai nas suas próprias folhas, com a Folha de Assinatura no fim.')),
        h('div', { class: 'cac-imp-modos', role: 'radiogroup', 'aria-label': 'O que imprimir' },
          modo(true, 'Todos juntos', lista.length ? `${qtdTexto(lista.length)} de uma vez` : 'nenhum quarteirão'),
          modo(false, 'Escolher quarteirões', 'um ou alguns, separados')),
        escolha ? h('div', { class: 'cac-imp-escolha' },
          h('div', { class: 'cac-imp-atalhos' }, h('span', {}, `${marcados.length} de ${lista.length} marcados`),
            h('button', { type: 'button', class: 'cac-link-botao', onclick: () => mudar(new Set(lista.map(chave))) }, 'Marcar todos'),
            h('button', { type: 'button', class: 'cac-link-botao', onclick: () => mudar(new Set()) }, 'Limpar')),
          h('div', { class: 'cac-imp-lista' }, lista.map(cartao))) : null,
        h('div', { class: 'cac-imp-acoes' },
          h('button', { type: 'button', class: 'cac-botao forte cac-imp-principal', disabled: nenhum || ocupado,
            onclick: () => imprimirCasas(inicio, fim, null, false, escolha ? new Set(escolha) : null) },
            ocupado ? 'Montando…' : nenhum ? 'Marque ao menos um quarteirão' : `🖨️ Imprimir boletim · ${qtdTexto(marcados.length)}`),
          h('button', { type: 'button', class: 'cac-botao', disabled: nenhum || ocupado,
            onclick: () => imprimirCasas(inicio, fim, null, true, escolha ? new Set(escolha) : null) }, '🖨️ Casa por casa detalhado'),
          h('button', { type: 'button', class: 'cac-botao', disabled: !lista.length, onclick: () => { location.href = com(cfg.urls.relatorio_casas_csv, inicio, fim); } }, '📄 Planilha casa por casa (CSV)')));
    }

    function painel() {
      const entrou = !String(S.abaDesenhada || '').startsWith('relatorio');
      if (!S.relatorioDias || (entrou && !S.relatorioDias.carregando)) {
        // Cada vez que a aba é aberta o histórico se atualiza, fora do desenho do painel.
        S.relatorioDias = { dias: S.relatorioDias && S.relatorioDias.dias, carregando: true };
        setTimeout(carregarDias, 0);
      }
      if (!S.relatorioInicio) return listaDeDias();
      const inicio = S.relatorioInicio, fim = S.relatorioFim, umDia = inicio === fim;
      const dados = S.relatorio || {}, vazio = !dados.dias || !dados.dias.length;
      const semVisita = h('input', { type: 'checkbox' });
      semVisita.checked = comSemVisita();
      semVisita.addEventListener('change', () => { S.relatorioSemVisita = semVisita.checked; desenharPainel(); });
      const topo = h('section', { class: 'cac-cartao' },
        h('button', { type: 'button', class: 'cac-link-botao cac-voltar-dias', onclick: voltarAosDias }, '← Todos os dias'),
        h('h2', {}, umDia ? (apelido(inicio) ? `${apelido(inicio)} · ${dataLonga(inicio)}` : maiuscula(dataLonga(inicio)))
          : `Últimos 7 dias · ${dataBr(inicio)} a ${dataBr(fim)}`),
        umDia ? vizinhos(inicio) : null,
        h('h3', { class: 'cac-etapa' }, 'Resumo por quarteirão'),
        h('div', { class: 'cac-bloco-acoes' },
          h('button', { type: 'button', class: 'cac-botao', disabled: vazio, onclick: imprimir }, '🖨️ Imprimir relatório'),
          h('button', { type: 'button', class: 'cac-botao', disabled: vazio, onclick: () => { location.href = com(cfg.urls.relatorio_csv, inicio, fim); } }, '📄 Baixar planilha (CSV)'),
          h('button', { type: 'button', class: 'cac-botao', onclick: () => carregar(inicio, fim) }, '🔄 Atualizar')),
        dados.dias && dados.dias.length ? cartaoDeImpressao(dados, inicio, fim, umDia) : null,
        h('label', { class: 'cac-sem-visita' }, semVisita, 'Mostrar na tela e na impressão as casas sem visita no dia'));
      if (dados.carregando) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, 'Montando o relatório…'))];
      if (dados.erro) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, dados.erro))];
      if (!dados.dias) return [topo];
      if (!dados.dias.length) return [topo, h('section', { class: 'cac-cartao cac-vazio' }, h('p', {}, umDia ? 'Nenhum quarteirão planejado ou trabalhado neste dia.' : 'Nenhum quarteirão planejado ou trabalhado neste período.'))];
      return [topo, ...dados.dias.map(dia => h('section', { class: 'cac-cartao' },
        h('h3', {}, `${umDia ? '' : dataLonga(dia.data) + ' · '}${qtd(dia.totais.quarteiroes, 'quarteirão', 'quarteirões')}`),
        numeros(dia.totais), tabela(dia, true), casasAbertas(dia),
        dia.totais.agentes.length ? h('p', { class: 'cac-nota' }, 'Agentes: ' + dia.totais.agentes.join(', ')) : null))];
    }

    return { painel, carregar };
  };
})(window);
