# Casa a casa

App de campo em `/sfa/entomologia/casa-a-casa`, aberto pela aba "Casa a Casa" do
painel do território, pelo cartão "Combate à dengue" da página inicial e pela
barra lateral do SFA. Tela própria, leve, pensada primeiro para o celular.

## O que faz

- **Mapa em branco**: só os quarteirões da malha de campo (`territory.json`),
  com o número de cada um. Ao aproximar aparecem as casas (endereços numerados
  do atlas, CNEFE com as correções da equipe) e, bem perto, o número de cada casa.
  A partir de uma aproximação média, o **nome de cada rua** é escrito ao longo do
  eixo dela (eixos do OpenStreetMap que já fazem parte do atlas, com o nome no
  mesmo formato da lista de casas: "Rua 26"). Vai junto na base guardada no
  aparelho, então aparece também sem internet.
  Não depende de imagem de fundo; "ruas ao fundo" é opcional e precisa de internet.
- **Cores do mapa**: dizem a situação, nos dois modos, na ordem do tempo. Por vir: roxo
  tracejado (📅 data). Agora: amarelo (hoje), azul (em andamento) e vermelho (⚠, a data
  passou e não começou). Já aconteceu: verde (✓) e cinza. Quem vai fazer aparece no nome
  dentro do quarteirão. O em andamento de uma data passada leva ⚠ na contagem.
- **Agenda** (escritório): separa Feitos (7 dias), Atrasados, Hoje e Por vir, com filtro por
  pessoa. "Novo agendamento" escolhe quarteirões no mapa ou pela busca; tocar em um
  quarteirão mostra a linha do tempo dele. Criar e mudar usam a **mesma janela** (dia,
  trabalhador e atividade), que mostra "Está" e "Vai ficar". Nada muda antes de salvar, e o
  trabalhador do novo precisa ser escolhido. Quem já tem outra data: a pessoa decide se
  troca ou acrescenta. Vários agendamentos podem ser marcados e mudados juntos, mantendo
  o trabalhador de cada um. As datas vão de hoje até 60 dias à frente.
  O servidor grava o lote inteiro ou nada (ação `agendar`), depois de conferir a versão
  mostrada do dia de origem e do de destino; se a agenda mudou, responde 409.
  **Quem já começou** troca de trabalhador, mas não de data nem sai da agenda: a contagem
  recomeçaria. Cada visita conta só para o agendamento da época dela, e a visita em
  endereço acrescentado e depois excluído não conta como começo (`nv` no estado).
  Dividido com uma parte concluída: dá para trocar o trabalhador só da que falta. A parte
  concluída vai no estado junto com a aberta, por mais antiga que seja.
  O plano aberto por um registro em campo, sem ninguém agendar, é identificado (`au`).
  O atrasado concluído aparece em Feitos pelo dia em que foi concluído. Uma data em aberto
  anterior a outra já concluída deixa de aparecer, mas continua no banco e nos relatórios.
  Ao agendar escolhe também a **atividade**: avaliação de densidade larvária (ADL),
  visita a imóveis ou controle de criadouro, estas duas de rotina ou pendência. A
  atividade vai para o roteiro A4, para cada visita registrada no quarteirão e para o relatório.
  O administrador vê **＋ Novo trabalhador**: informa o e-mail de uma conta do site e
  ela entra na equipe "Combate à dengue" (revogável no painel da equipe).
- **Quarteirão dividido em L**: na agenda, "Dividir" reparte o quarteirão do dia
  entre duas pessoas. Cada uma fica com um L, os dois lados em torno de um canto
  (L Nordeste + L Sudoeste, ou L Noroeste + L Sudeste). O quarteirão é girado para
  ficar alinhado ao seu lado mais comprido; a diagonal entre os outros dois cantos
  separa os Ls, e nenhuma casa fica de fora ou nas duas metades. No mapa aparece a
  linha tracejada e o nome de cada pessoa no seu canto; na rua, a lista abre em
  "Meu L", a missão e "Salvar e próxima" contam só o seu L, e "Concluir meu L" fecha só
  a sua parte (o quarteirão conclui quando as duas metades concluem). Cada pessoa
  imprime o roteiro do seu L. "Reunir" desfaz a divisão enquanto nenhuma parte foi concluída.
- **Relatório** (aba do escritório): abre no histórico, com uma linha por dia que tem
  quarteirão planejado ou visitado (hoje sempre aparece), separado por mês e com o resumo
  de cada dia (`…/relatorio-dias.json`). Tocar no dia abre o relatório; "← Todos os dias"
  volta à lista e os botões ao lado da data vão ao dia anterior ou seguinte com relatório.
  "Últimos 7 dias juntos" reúne a semana.
  Para cada dia, os totais (quarteirões concluídos, imóveis por situação, larva,
  tubitos, recipientes, controles, focal com Natular e com Vectobac, pendências
  recuperadas) e uma linha por quarteirão com atividade, responsáveis (com o L),
  visitados/previstos, recipientes por grupo A–G e se foi concluído. Imprime em A4
  e baixa em planilha (`…/relatorio.csv`).
  **Casa por casa**: cada quarteirão do relatório abre ("▸ Casas") uma linha por casa,
  na ordem da volta, com situação, hora, agente, larva, tubitos, recipientes, controles,
  tipos de recipiente e observação, inclusive as casas sem visita no dia. Imprime em A4
  deitado, separado por quarteirão e dia (um quarteirão ou o período inteiro), e baixa em
  planilha (`…/relatorio-casas.csv`, com `bloco` opcional). O cadastro de moradores não entra.
- **Impressão A4**: prévia por dia, trabalhador ou quarteirão. Cada quarteirão
  tem cabeçalho, mapa vetorial, todos os endereços numerados da base, complementos,
  campos do boletim, linhas para imóveis adicionais, legenda e assinatura. Folhas
  seguintes repetem a identificação; endereços longos reduzem as linhas por folha.
  O mapa repete os nomes das vias de cada lateral, inclusive nas folhas sem casas
  daquela rua, usando os eixos do atlas. Os números da tabela ficam espaçados ao
  redor do desenho e ligados à posição do imóvel, sem sobrepor os círculos.
  Uma lateral sem nome disponível é indicada como não identificada na base.
  A ficha independe do zoom do mapa e funciona em preto e branco. O cadastro é a
  fonte dos imóveis previstos; imóveis ainda ausentes precisam ser acrescentados em campo.
- **Rua**: toca no número da casa e marca o resultado. A lista do quarteirão
  segue a ordem da volta (ângulo em torno do centro) e "Salvar e próxima" abre a
  casa seguinte ainda sem registro. Mostra a posição na rota, oferece filtros de imóveis
  sem registro e retornos, e exige escolher uma situação antes de mostrar os botões de salvar.
  Impede fechar alterações sem aviso, avisa sobre outra visita recebida com a ficha aberta,
  e mantém a ficha aberta se não consegue guardar a visita no aparelho. Dá para acrescentar imóvel que não está na lista:
  ele fica gravado em `entomologia_imovel_campo` e passa a fazer parte do mapa (base,
  roteiros, contagens e relatório) para toda a equipe daí em diante. Ao salvar, o número
  aparece no mapa para arrastar até o lugar certo ("Salvar local" ou "Deixar aqui"), e a
  visita só é enviada depois disso. Ele começa na posição do aparelho se o 📍 estiver
  ligado, recente (2 min), preciso (50 m) e a até 40 m do quarteirão; senão, no centro.
  O servidor leva para o centro o imóvel novo que chegar fora do quarteirão e a mais
  de 400 m do centro. "Outra casa neste nº" fica no ponto da casa de origem, sem essa
  etapa.
- **Ao vivo**: cada aparelho pergunta ao servidor a cada 8 s o que chegou depois
  do último registro que já tem; mapa, painel e placar se atualizam sozinhos.
- **Jogo**: missão do dia, pontos (10 por imóvel, 15 por pendência recuperada,
  50 por quarteirão concluído), níveis, medalhas e placar. Nenhum ponto depende
  de achar larva.

## Campos da visita

Os mesmos do arquivo oficial "Visita a Imóvel" que o painel já importa
(`scripts/import_entomologia.METRICS`):

| Campo | No boletim |
|---|---|
| Situação: trabalhado, fechado, desocupado, recusa (temporada e parcial seguem aceitas em registros antigos, mas não aparecem como opção) | IM TRAB, IM FECH, IM DESOC, IM TEMP, IM PARC, IM RECUSA |
| Recipientes existentes, com água, com larva | REC. EXIST., REC. AGUA, REC. LARVA |
| Imóvel com larva, tubitos coletados | IM. LARVA |
| Controle mecânico, alternativo, focal; larvicida do focal (Natular, Vectobac) | IM MECANICO, IM ALTERNATIVO, IM FOCAL |
| Recipientes por tipo (1 a 40, grupos A a G) | ficha de campo do SISAWEB |

**Tipos de recipiente**: na ficha do imóvel, "Anotar tipo de recipiente" abre a
lista da ficha do SISAWEB (A depósito elevado, B não elevado, C móveis, D fixos,
E pneus, F passíveis de remoção, G naturais). Cada tipo anotado tem existentes,
com água e com larva; com ao menos um tipo anotado, os totais do boletim passam
a ser a soma dos tipos. Sem tipo anotado, valem os totais digitados, como antes.
Cada linha de recipiente tem também o **controle feito nela**, um por linha:
mecânico, alternativo ou focal, e no focal o larvicida (Natular ou Vectobac). O mesmo
tipo pode ter várias linhas, cada uma com o seu controle. O controle anotado numa
linha marca o mesmo controle no imóvel. Marcar focal no imóvel também pede o larvicida.
`…/recipientes.csv` soma por dia, quarteirão e tipo, com os recipientes por controle
(mecânico, alternativo, focal Natular, focal Vectobac); `…/visitas.csv` traz larvicida,
atividade e os tipos de cada visita nas últimas colunas.

Recipientes e controles só valem para imóvel trabalhado ou parcial; o servidor
zera o resto e mantém existentes ≥ com água ≥ com larva. Espécie (aegypti,
albopictus) é resultado de laboratório e não é registrada aqui.

`…/boletim.csv` soma por dia e quarteirão nessas colunas (vale a última visita
de cada imóvel no dia); `…/visitas.csv` traz uma linha por visita.

## Cores

| Quarteirão | Quando |
|---|---|
| Amarelo claro | No plano, a fazer |
| Azul claro | Em andamento (plano em aberto com visita) |
| Verde claro | Concluído hoje |
| Pêssego tracejado | Planejado para outro dia |
| Lilás claro | Trabalhado nos últimos 7 dias |
| Cinza claro | Trabalhado há mais tempo (até 60 dias) |
| Branco | Sem trabalho recente |

A casa leva a cor do resultado da última visita; roxo quando há larva. Visita
anterior ao passe atual aparece só com o contorno. Depois de 60 dias
(`JANELA_DIAS`) a visita deixa de colorir: é hora de passar de novo.

**Passe**: começa no dia do plano em aberto do quarteirão e vai até alguém
concluir. O progresso conta as casas visitadas desde então. Visita em quarteirão
sem plano cria a linha do plano sozinha; uma linha por quarteirão e dia.

## Dividir entre trabalhadores

No modo Escritório, selecione um quarteirão e use **Dividir entre trabalhadores**
na conferência da seleção ou na agenda. A janela mostra as partes A e B sobre a
geometria do quarteirão, os imóveis de cada parte e seus endereços. Escolha os
cantos opostos e um trabalhador por parte; **Trocar trabalhadores** inverte a
atribuição. A divisão só é gravada em **Salvar divisão**; cancelar não altera a agenda.

Uma parte pode ficar explicitamente sem responsável. O mesmo trabalhador não
pode ocupar as duas partes pela janela. **Ajustar divisão** reabre as escolhas
salvas; **Reunir quarteirão** confirma quem ficará com todos os imóveis. Partes
concluídas continuam protegidas. O total da agenda conta cada quarteirão uma vez
e soma somente os imóveis de cada parte na carga de cada trabalhador.

A janela guarda a fotografia da agenda ao abrir: se outra pessoa a alterar,
o servidor recusa o salvamento para que a divisão seja conferida novamente.
A divisão direta de um quarteirão livre inclui a atividade escolhida; ao ajustar
uma divisão, a atividade já registrada é preservada.

## Sem internet

- O service worker guarda a página e os arquivos dela; o aparelho guarda
  quarteirões, casas e o último estado (Cache Storage) e a fila de visitas
  (localStorage). Basta abrir uma vez com internet; o menu mostra "Pronto para
  funcionar sem internet".
- Sem sinal, as visitas ficam na fila e já colorem o mapa do próprio aparelho.
  Quando o sinal volta, vão sozinhas. Cada visita tem um identificador gerado no
  aparelho, então reenviar não duplica.
- O plano do escritório é feito com internet. Concluir quarteirão pode ser
  feito sem sinal e segue com a fila.
- Se a sessão terminar, o app avisa e pede para entrar de novo; a fila continua
  guardada.

## Acesso e dados

- Ler: administrador, equipe "Combate à dengue" ou token interno do SFA.
  Os primeiros agentes (lukemarki3 e cvorlandia, no Gmail) entram na equipe pela
  migration `e3b8f5a1c7d9`, se a conta existir; os demais são concedidos no
  painel da equipe, que também revoga.
  Planejar e registrar: só conta logada (administrador ou equipe), para cada
  marcação ter autor. O agente é sempre a conta que enviou.
- Tabelas `entomologia_quarteirao_trabalho` (plano por quarteirão, dia e parte:
  inteiro ou um L), `entomologia_visita_domiciliar` (visitas, imutáveis; corrigir é
  registrar outra) e `entomologia_imovel_campo` (imóveis acrescentados em campo).
  Migrations `d9a4c1e7b352`, `e3b8f5a1c7d9` (recipientes por tipo em `recipientes_json`)
  e `f4c9a2d6b8e1` (parte do L, atividade, larvicida do focal e imóveis de campo). Nenhum dado de morador é guardado: só
  endereço, resultado e agente.
- Código: `services/entomologia_casa_a_casa.py`,
  `blueprints/entomologia_fieldwork_routes.py`, `static/js/casa_a_casa.js`
  (tela), `static/js/casa_a_casa_planejamento.js` (escritório),
  `static/js/casa_a_casa_relatorio.js` (relatório), `static/js/casa_a_casa_impressao.js`
  (A4) e `static/js/casa_a_casa_model.js` (regras, inclusive a geometria do L, testadas em Node).
