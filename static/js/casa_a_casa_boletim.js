/* Boletim de Atividades de Vigilância e Controle (SES-SP): a folha oficial de papel, preenchida casa por casa.
 *
 * A equipe arquiva a folha impressa no mesmo formato da ficha de campo: A4 deitado, 27 linhas por folha,
 * as mesmas colunas e a tabela "Tipo de recipiente" ao lado. O TOTAL é acumulado: a primeira folha traz o
 * dela e cada folha seguinte soma as anteriores, de modo que a última fecha o quarteirão (quem preenche olha
 * só a última conta). Cada tipo de recipiente anotado na casa ocupa uma linha (coluna TIPO), como no papel.
 * Depois das folhas do boletim vem a Folha de Assinatura da Prefeitura (A4 em pé, 30 linhas), com os
 * endereços inspecionados, o nome dos moradores cadastrados (``casa.moradores``, quando a equipe está
 * logada) e a assinatura em branco.
 */
(function (root) {
  'use strict';

  const LINHAS_POR_FOLHA = 27;
  const LINHAS_ASSINATURA = 30;
  // Largura de cada coluna, medida na folha oficial (proporções; a tabela ocupa a largura toda).
  const COLUNAS = [['ordem', 42], ['rua', 324], ['numero', 81], ['trab', 33], ['F', 30], ['D', 26], ['T', 28], ['P', 28], ['R', 27],
    ['mec', 55], ['alt', 36], ['focal', 31], ['peri', 51], ['nebu', 46], ['tipo', 36], ['exist', 40], ['agua', 34], ['larva', 50],
    ['amostra', 68], ['exam', 34], ['aeg', 46], ['alb', 32], ['outros', 102], ['prog', 30]];
  const LARGURA = COLUNAS.reduce((soma, [, px]) => soma + px, 0);
  const CONTADAS = ['trab', 'F', 'D', 'T', 'P', 'R', 'mec', 'alt', 'focal'];
  const SOMADAS = ['exist', 'agua', 'larva'];
  const SITUACAO = { TRABALHADO: 'trab', FECHADO: 'F', DESOCUPADO: 'D', TEMPORADA: 'T', PARCIAL: 'P', RECUSA: 'R' };
  const INSPECIONADA = new Set(['TRABALHADO', 'PARCIAL']);
  const SIGLA = { NATULAR: 'N', VECTOBAC: 'V' };
  const NOME_PRODUTO = { NATULAR: 'Natular', VECTOBAC: 'Vectobac' };

  const TIPOS_RECIPIENTE = [
    ['A - DEPÓSITO ELEVADO', ['1 - LIGADO À REDE', '2 - NÃO LIGADO À REDE']],
    ['B - DEPÓSITO NÃO ELEVADO', ['3 - LIGADO À REDE', '4 - NÃO LIGADO À REDE']],
    ['C - MÓVEIS', ['5 - VASO DE PLANTA NA ÁGUA', '6 - VASOS DE PLANTA (DIVERSOS)', '7 - PRATO / PINGADEIRA', '8 - CONSUMO ANIMAL',
      '9 - DEPÓSITO P/ CONSTRUÇÃO', '10 - DEPÓSITO P/ HORTICULTURA', '11 - PISCINA DESMONTÁVEL', '12 - LATA, FRASCO, PLÁSTICO UTILIZÁVEIS',
      '13 - GARRAFAS RETORNÁVEIS', '14 - BALDE / REGADOR', '15 - BANDEJA GELADEIRA / AR COND', '16 - MATERIAL DE CONSTRUÇÃO', '17 - OUTROS']],
    ['D - FIXOS', ['18 - RALO INTERNO', '19 - RALO EXTERNO', '20 - LAJE', '21 - CALHA', '22 - VASO SANITÁRIO / CX. DESCARGA', '23 - PISCINA',
      '24 - DEPÓSITO P/ CONSTRUÇÃO', '25 - DEPÓSITO P/ HORTICULTURA', '26 - CONSUMO ANIMAL', '27 - OUTROS']],
    ['E - PNEUS', ['28 - PNEU', '29 - OUTROS CORRELATOS']],
    ['F - PASSÍVEIS REMOÇÃO / ALTERAÇÃO', ['30 - LATA, FRASCO, PLÁSTICO', '31 - GARRAFA DESCARTÁVEL', '32 - LONA, ENCERADO, PLÁSTICO',
      '33 - ENTULHO DE CONSTRUÇÃO', '34 - PEÇAS / SUCATAS', '35 - MASSEIRA', '36 - BARCO', '37 - OUTROS']],
    ['G - NATURAIS', ['38 - OCO DE ÁRVORE E BAMBU', '39 - BROMÉLIAS', '40 - OUTROS']],
  ];

  const produtosDe = valor => String(valor || '').split(',').filter(Boolean);
  const siglaFocal = codigos => codigos.map(p => SIGLA[p] || p).join('+') || 'X';

  /** As linhas de uma casa: a primeira com endereço e situação; um tipo de recipiente por linha. */
  function linhasDaCasa(casa, ordem) {
    const primeira = { ordem, rua: casa.rua || '', numero: [casa.numero, casa.complemento].filter(Boolean).join(' '), produtos: [] };
    if (!casa.situacao) return [primeira];
    primeira[SITUACAO[casa.situacao] || 'trab'] = 'X';
    if (casa.tubitos) primeira.amostra = casa.tubitos;
    if (!INSPECIONADA.has(casa.situacao)) return [primeira];

    const tipos = (casa.tipos || []).filter(t => t && t.t);
    const linhas = tipos.length ? tipos.map((tipo, i) => {
      const linha = i ? { produtos: [] } : primeira;
      linha.tipo = tipo.t;
      if (tipo.e) linha.exist = tipo.e;
      if (tipo.a) linha.agua = tipo.a;
      if (tipo.l) linha.larva = tipo.l;
      if (tipo.c === 'M') linha.mec = 'X';
      if (tipo.c === 'A') linha.alt = 'X';
      if (tipo.c === 'F') { linha.produtos = produtosDe(tipo.p); linha.focal = siglaFocal(linha.produtos); }
      return linha;
    }) : [primeira];
    if (!tipos.length) {
      if (casa.rec_existentes) primeira.exist = casa.rec_existentes;
      if (casa.rec_agua) primeira.agua = casa.rec_agua;
      if (casa.rec_larva) primeira.larva = casa.rec_larva;
    }
    // Controle marcado na visita sem tipo de recipiente correspondente: vai na linha da casa.
    if (casa.mecanico && !linhas.some(l => l.mec)) primeira.mec = 'X';
    if (casa.alternativo && !linhas.some(l => l.alt)) primeira.alt = 'X';
    if (casa.focal && !linhas.some(l => l.focal)) {
      const nomes = String(casa.produtos || '').split('+').map(n => n.trim().toUpperCase()).filter(Boolean);
      primeira.produtos = nomes;
      primeira.focal = siglaFocal(nomes);
    }
    return linhas;
  }

  /** Divide as linhas em folhas de 27, sem separar as linhas de uma mesma casa entre duas folhas. */
  function paginar(grupos) {
    const folhas = [[]];
    for (const grupo of grupos) {
      let atual = folhas[folhas.length - 1];
      if (atual.length && atual.length + grupo.length > LINHAS_POR_FOLHA) folhas.push(atual = []);
      for (const linha of grupo) {
        if (atual.length === LINHAS_POR_FOLHA) folhas.push(atual = []);
        atual.push(linha);
      }
    }
    return folhas;
  }

  /** As folhas do boletim do quarteirão e, no fim, a Folha de Assinatura. */
  function folhas(q, opcoes, h) {
    opcoes = opcoes || {};
    const semVisita = opcoes.semVisita !== false;
    const grupos = q.casas.map((casa, i) => [i + 1, casa]).filter(([, casa]) => casa.situacao || semVisita)
      .map(([ordem, casa]) => linhasDaCasa(casa, ordem));
    const paginas = paginar(grupos);
    // O total de cada folha soma as anteriores: a última traz o total do quarteirão.
    const boletins = paginas.map((linhas, i) => folha(q, linhas, paginas.slice(0, i + 1).flat(), i + 1, paginas.length, opcoes, h));
    return [...boletins, ...folhasDeAssinatura(q, opcoes, h)];
  }

  /** Totais da linha TOTAL: situações e controles contados, recipientes somados. */
  function totais(linhas) {
    const soma = chave => linhas.reduce((n, l) => n + (Number(l[chave]) || 0), 0);
    const conta = chave => linhas.filter(l => l[chave]).length;
    return Object.fromEntries([...CONTADAS.map(c => [c, conta(c)]), ...SOMADAS.map(c => [c, soma(c)])]);
  }

  function folha(q, linhas, acumuladas, numero, total, opcoes, h) {
    const caixa = (marcada, rotulo, classe) => h('span', { class: 'bol-opcao' + (classe ? ' ' + classe : '') },
      h('i', { class: 'bol-caixa' }, marcada ? 'X' : ''), rotulo);
    const linha = (valor, classe) => h('span', { class: 'bol-linha' + (classe ? ' ' + classe : '') }, valor == null ? '' : String(valor));
    const atividades = q.atividades || [];
    const tem = prefixo => atividades.some(a => String(a).startsWith(prefixo));
    const rotina = atividades.some(a => /_ROTINA$/.test(a)), pendencia = atividades.some(a => /_PENDENCIA$/.test(a));
    const [ano, mes, dia] = q.data.split('-');

    const cabecalho = h('header', { class: 'bol-topo' },
      h('div', { class: 'bol-secretaria' },
        opcoes.brasao ? h('img', { class: 'bol-brasao', src: opcoes.brasao, alt: '' }) : h('span', { class: 'bol-brasao' }),
        h('div', {}, h('p', { class: 'bol-ses' }, 'SECRETARIA DE ESTADO DA SAÚDE'), h('div', { class: 'bol-faixa' }, Array.from({ length: 6 }, () => h('i'))))),
      h('div', { class: 'bol-titulo' }, h('h1', {}, 'BOLETIM DE ATIVIDADES DE VIGILANCIA E CONTROLE'),
        h('p', { class: 'bol-folha-n' }, 'FOLHA:', linha(numero, 'curta'), '/', linha(total, 'curta'))),
      h('div', { class: 'bol-campos' },
        h('div', { class: 'bol-atividades' },
          h('div', {}, caixa(false, '1 - PONTO ESTRATÉGICO'), caixa(false, '2 - IMÓVEL ESPECIAL'), caixa(false, '3 - LARVITRAMPA'),
            caixa(false, '4 - OVITRAMPA'), caixa(false, '12 - OBRAS')),
          h('div', {}, caixa(tem('VI_'), '5 - VISITA A IMÓVEIS'), caixa(tem('CC_'), '6 - CONTROLE DE CRIADOUROS'),
            caixa(false, '7 - NEBULIZAÇÃO EQ. PORTATIL'), caixa(tem('ADL'), '8 - AVAL. DENSIDADE LARVÁRIA'))),
        h('div', { class: 'bol-dados' },
          h('p', {}, h('span', { class: 'bol-rotulo' }, 'DATA'), linha(dia, 'data'), '/', linha(mes, 'data'), '/', linha(ano, 'data'),
            h('span', { class: 'bol-rotulo' }, 'MUNICÍPIO'), linha('ORLÂNDIA', 'longa')),
          h('p', {}, h('span', { class: 'bol-rotulo' }, 'AREA (*):'), linha('', 'area'),
            h('span', { class: 'bol-rotulo' }, 'SETOR CENSITÁRIO :'), linha(q.setor, 'setor'),
            h('span', { class: 'bol-rotulo' }, 'QUART:'), linha(q.quarteirao, 'quart')),
          h('p', { class: 'bol-execucao' }, h('span', { class: 'bol-rotulo' }, 'EXECUÇÃO:'), caixa(false, 'SUCEN'), caixa(true, 'MUNICÍPIO'),
            caixa(false, 'ACS'), h('span', { class: 'bol-rotulo bol-tipo' }, 'TIPO TRABALHO:'), caixa(rotina, 'ROTINA', 'separada'),
            caixa(pendencia, 'PENDÊNCIA'), caixa(false, 'DEMANDA')))));

    const th = (texto, atributos) => h('th', atributos || {}, texto);
    const vertical = texto => h('span', { class: 'bol-vertical' }, texto);
    const cabecalhoTabela = h('thead', {},
      h('tr', { class: 'bol-l1' }, th(['CAD', h('br'), 'OU', h('br'), 'Nº'], { rowspan: '2' }), th('ENDEREÇO', { rowspan: '2', class: 'bol-serifa grande' }),
        th(h('span', { class: 'bol-numero' }, h('span', {}, 'NUMERO'), h('span', {}, 'COMPLEM')), { rowspan: '3' }),
        th(['SITUAÇÃO DO', h('br'), 'IMÓVEL'], { colspan: '6', class: 'bol-serifa' }), th('MEDIDAS DE CONTROLE', { colspan: '5', class: 'bol-serifa' }),
        th('RECIPIENTES', { colspan: '4' }), th(vertical('AMOSTRA'), { rowspan: '3' }), th('LARVAS', { colspan: '4' }),
        th(h('span', { class: 'bol-prog' }, vertical('PROG.'), vertical('RETORNO')), { rowspan: '3' })),
      h('tr', { class: 'bol-l2' }, th('TRAB.', { rowspan: '2' }), th('PEND.**', { colspan: '5' }),
        ...['MECÂNICO', ['PROD', h('br'), 'ALTER'], 'FOCAL', 'PERIFOCAL', ['NEBULIZA', h('br'), 'ÇÃO'], 'TIPO', 'EXIST', ['COM', h('br'), 'ÁGUA'], ['COM', h('br'), 'LARVA']]
          .map(t => th(t, { rowspan: '2' })),
        th('Exam', { rowspan: '2' }), th('Ae. aeg', { rowspan: '2', class: 'bol-italico' }), th('Ae. alb.', { rowspan: '2', class: 'bol-italico' }),
        th('outros', { rowspan: '2', class: 'bol-italico' })),
      h('tr', { class: 'bol-l3' }, th('ORDEM'), th('RUA, AVENIDA', { class: 'bol-serifa grande' }), ...['F', 'D', 'T', 'P', 'R'].map(t => th(t))));

    const celula = (l, chave) => h('td', { class: 'bol-c-' + chave }, l[chave] == null ? '' : String(l[chave]));
    const corpo = h('tbody', {}, Array.from({ length: LINHAS_POR_FOLHA }, (_, i) => {
      const l = linhas[i] || {};
      return h('tr', { class: linhas[i] ? null : 'bol-vazia' }, COLUNAS.map(([chave]) => celula(l, chave)));
    }));
    const somados = totais(acumuladas);
    const totalLinha = h('tr', { class: 'bol-total' }, h('th', { colspan: '3', class: 'bol-escuro bol-serifa' }, 'TOTAL'),
      COLUNAS.slice(3).map(([chave]) => h('td', { class: chave === 'amostra' || chave === 'prog' ? 'bol-escuro' : 'bol-c-' + chave },
        chave in somados ? String(somados[chave]) : '')));

    const produtos = [...new Set(linhas.flatMap(l => l.produtos || []))].map(p => NOME_PRODUTO[p] || p);
    const tabela = h('table', { class: 'bol-tabela' },
      h('colgroup', {}, COLUNAS.map(([, px]) => h('col', { style: `width:${(px / LARGURA * 100).toFixed(3)}%` }))),
      cabecalhoTabela, corpo, h('tfoot', {}, totalLinha));

    const rodape = h('footer', { class: 'bol-rodape' },
      h('div', { class: 'bol-notas' }, h('p', {}, '* - Atividades 6 e 7, informar a área de nebulização'),
        h('p', { class: 'bol-situacoes' }, h('span', {}, '** - F - Fechado'), h('span', {}, 'D - Desocupado'), h('span', {}, 'T - Temporada')),
        h('p', { class: 'bol-situacoes segunda' }, h('span', {}, 'P - Parcial'), h('span', {}, 'R - Recusa'))),
      h('div', { class: 'bol-inseticidas' },
        h('p', { class: 'bol-ins-topo' }, h('strong', {}, 'INSETICIDAS:'), h('span', {}, 'Produto:'), h('span', {}, 'Consumo:')),
        h('p', {}, h('span', {}, 'FOCAL:'), linha(produtos.join(' / ')), linha('')),
        h('p', {}, h('span', {}, 'PERIFOCAL:'), linha(''), linha('')),
        h('p', {}, h('span', {}, 'NEBULIZ.:'), linha(''), linha(''))),
      h('div', { class: 'bol-assinaturas' },
        h('div', {}, linha((q.agentes || []).join(' / ')), h('span', {}, 'AGENTE')),
        h('div', {}, linha(''), h('span', {}, 'SUPERVISOR')),
        h('div', { class: 'larga' }, linha(''), h('span', {}, 'LABORATÓRIO'))));

    const legenda = h('aside', { class: 'bol-legenda' }, h('h2', {}, 'TIPO DE RECIPIENTE'),
      TIPOS_RECIPIENTE.map(([grupo, tipos]) => [h('p', { class: 'bol-grupo' }, grupo), tipos.map(t => h('p', {}, t))]));

    return h('article', { class: 'cac-print-folha cac-print-boletim', dataset: { quarteirao: q.quarteirao, folha: `${numero}/${total}` } },
      h('div', { class: 'bol-principal' }, cabecalho, tabela, rodape), legenda);
  }

  /** Folha de Assinatura (Prefeitura de Orlândia): os imóveis inspecionados, 30 por folha; nome e assinatura em branco. */
  function folhasDeAssinatura(q, opcoes, h) {
    const casas = q.casas.filter(casa => INSPECIONADA.has(casa.situacao));
    const paginas = [];
    for (let i = 0; i < casas.length; i += LINHAS_ASSINATURA) paginas.push(casas.slice(i, i + LINHAS_ASSINATURA));
    if (!paginas.length) paginas.push([]);
    return paginas.map((casas, i) => folhaDeAssinatura(q, casas, i + 1, paginas.length, opcoes, h));
  }

  function folhaDeAssinatura(q, casas, numero, total, opcoes, h) {
    const [ano, mes, dia] = q.data.split('-');
    const agentes = (q.agentes || []).join(' / ');
    const valor = (texto, classe) => h('span', { class: 'ass-valor' + (classe ? ' ' + classe : '') }, texto == null ? '' : String(texto));
    const partes = (...valores) => valores.flatMap((v, i) => i ? [h('i', {}, '/'), valor(v)] : [valor(v)]);
    const campo = (rotulo, classe, ...conteudo) => h('span', { class: 'ass-campo ' + classe }, h('span', { class: 'ass-rotulo' }, rotulo),
      h('span', { class: 'ass-linha' }, conteudo));

    const cabecalho = h('header', { class: 'ass-topo' },
      opcoes.brasaoMunicipio ? h('img', { class: 'ass-brasao', src: opcoes.brasaoMunicipio, alt: '' }) : h('span', { class: 'ass-brasao' }),
      h('div', { class: 'ass-titulos' }, h('h1', {}, 'PREFEITURA MUNICIPAL DE ORLÂNDIA'),
        h('p', { class: 'ass-estado' }, h('span', {}, 'ESTADO DE SÃO PAULO')),
        h('h2', {}, 'SECRETARIA MUNICIPAL DE SAÚDE - CONTROLE DE VETORES'), h('h3', {}, 'FOLHA DE ASSINATURA')));
    const dados = h('div', { class: 'ass-dados' },
      h('p', { class: 'ass-l1' }, campo('Data:', 'data', partes(dia, mes, ano)), campo('Folha:', 'folha', partes(numero, total))),
      h('p', { class: 'ass-l2' }, campo('Área:', 'area', valor('')), campo('Setor:', 'setor', valor(q.setor)),
        campo('Quarteirão:', 'quart', valor(q.quarteirao))));
    const tabela = h('table', { class: 'ass-tabela' },
      h('colgroup', {}, [51.6, 26.3, 53.6, 52.9].map(mm => h('col', { style: `width:${(mm / 184.4 * 100).toFixed(3)}%` }))),
      h('thead', {},
        h('tr', {}, h('th', { colspan: '2' }, 'ENDEREÇO'), h('th', { rowspan: '2' }, ['NOME DO', h('br'), 'ACOMPANHANTE']),
          h('th', { rowspan: '2' }, ['ASSINATURA DO', h('br'), 'ACOMPANHANTE'])),
        h('tr', { class: 'ass-sub' }, h('th', {}, 'RUA / AVENIDA'), h('th', {}, 'Nº / COMP.'))),
      h('tbody', {}, Array.from({ length: LINHAS_ASSINATURA }, (_, i) => {
        const casa = casas[i];
        const nome = casa ? (casa.moradores || []).join(' / ') : '';
        return h('tr', { class: casa ? null : 'ass-vazia' }, h('td', { class: 'ass-rua' }, casa ? casa.rua || '' : ''),
          h('td', {}, casa ? [casa.numero, casa.complemento].filter(Boolean).join(' ') : ''),
          h('td', { class: 'ass-nome' + (nome.length > 26 ? ' longo' : '') }, nome), h('td'));
      })));
    const rodape = h('footer', { class: 'ass-rodape' },
      campo('AGENTE:', 'agente', valor(agentes, agentes.length > 16 ? 'longo' : '')), campo('Nº', 'numero', valor('')),
      campo('DATA', 'data', partes(dia, mes, ano)), campo('V. SUPERVISOR:', 'supervisor', valor('')));

    return h('article', { class: 'cac-print-folha cac-print-assinatura', dataset: { quarteirao: q.quarteirao, folha: `${numero}/${total}` } },
      h('div', { class: 'ass-moldura' }, cabecalho, dados, tabela, rodape));
  }

  root.CasaACasaBoletim = { folhas, linhasDaCasa, paginar, totais, LINHAS_POR_FOLHA, LINHAS_ASSINATURA };
})(window);
