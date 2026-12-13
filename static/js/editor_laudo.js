(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const raiz = el('editor-laudo');
  const {dados, modelos, revisao: inicial} = JSON.parse(el('laudo-inicial').textContent);
  const campos = ['titulo', 'descricao', 'impressao_diagnostica'];
  const estruturas = {
    us: 'Fígado\nVesícula biliar\nBaço\nRim direito (cm)\nRim esquerdo (cm)\nBexiga\nOutras estruturas\n',
    eco: 'Técnica\nMedidas (mm)\nCâmaras cardíacas\nValvas\nDoppler\n',
    rx: 'Região\nProjeções\nLateralidade\nAchados\n'
  };
  let revisao = inicial, alteracoes = 0, salvo = 0, timer, fila = Promise.resolve();
  const autorizado = !el('conferido').disabled;
  function atualizarAprovacao() {
    el('conferido').disabled = !autorizado || carregando || conflito || salvo !== alteracoes;
    if (el('conferido').disabled) permitirFinalizar(false);
  }
  let conflito = false, alvo = el('descricao'), carregando = false;
  const estado = (texto, erro=false) => {
    el('estado').textContent = texto;
    el('estado').classList.toggle('text-danger', erro);
  };
  function visualizar() {
    campos.forEach(k => { el('prev-'+k).textContent = el(k).value; });
  }
  function permitirFinalizar(permitir) {
    el('finalizar').disabled = !permitir;
    if (el('entregar')) el('entregar').disabled = !permitir;
  }
  function alterar() {
    visualizar();
    el('conferido').checked = false;
    permitirFinalizar(false);
    alteracoes++;
    atualizarAprovacao();
    if (conflito) return;
    estado('Alterações pendentes');
    clearTimeout(timer);
    timer = setTimeout(() => executar('salvar'), 1200);
  }
  function conteudo() {
    campos.forEach(k => { dados[k] = el(k).value; });
    dados.modelo = Number(el('modelo').value) || null;
    dados.marca = el('marca').value;
    return dados;
  }
  async function enviar(acao, form, destino) {
    const headers = {'X-CSRFToken':document.querySelector('meta[name=csrf-token]').content};
    if (!form) headers['Content-Type']='application/json';
    const res = await fetch(location.pathname+'?acao='+acao, {
      method:'POST', headers, body:form || JSON.stringify({revisao,dados:conteudo(),conferido:el('conferido').checked,entregar_clinica_id:destino})
    });
    if (res.redirected) throw new Error('Sessão expirada. Copie seu texto antes de entrar novamente.');
    if (!res.ok) {
      if (res.status === 409) { conflito = true; atualizarAprovacao(); }
      const info = await res.json().catch(()=>({}));
      throw new Error(info.erro || 'Não foi possível concluir. Tente novamente.');
    }
    return res;
  }
  async function salvar(acao) {
    if (conflito) throw new Error('Outra sessão editou o laudo. Copie seu texto e recarregue.');
    const versaoLocal = alteracoes;
    estado('Salvando…');
    const result = await (await enviar(acao)).json();
    revisao = result.revisao;
    salvo = versaoLocal;
    atualizarAprovacao();
    el('etapa').textContent = result.etapa;
    estado(salvo === alteracoes ? 'Salvo · revisão '+revisao : 'Alterações pendentes');
  }
  const falha = e => estado(e.message || 'Falha na conexão. Tente salvar novamente.', true);
  function executar(acao, destino) {
    clearTimeout(timer);
    fila = fila.then(async () => {
      if (acao !== 'finalizar') return salvar(acao);
      if (conflito) throw new Error('Conflito de revisão. Copie seu texto e recarregue.');
      if (carregando || !el('conferido').checked) throw new Error('Aguarde as imagens e confira o conteúdo.');
      raiz.inert = true;
      try {
        if (salvo !== alteracoes) await salvar('salvar');
        if (salvo !== alteracoes || !el('conferido').checked) throw new Error('Confira novamente as alterações.');
        const result = await (await enviar('finalizar', null, destino)).json();
        location.assign(result.url);
      } catch (e) {
        raiz.inert = false;
        throw e;
      }
    }).catch(falha);
  }
  for (const acao of ['salvar','revisar','finalizar']) el(acao).onclick=()=>executar(acao);
  for (const aba of ['ver','editar']) el(aba).onclick=()=>{raiz.dataset.aba=aba;};
  el('conferido').onchange=()=>permitirFinalizar(el('conferido').checked && !conflito && !carregando);
  if (el('entregar')) el('entregar').onclick=()=>executar('finalizar', Number(el('entregar').dataset.clinica));
  const protocolo = Number(el('copiar-mcp').dataset.protocolo);
  async function copiarInstrucao(texto) {
    try {
      await navigator.clipboard.writeText(texto);
      estado('Instrução copiada. Cole no assistente.');
    } catch { window.prompt('Copie a instrução', texto); }
  }
  el('copiar-mcp').onclick=()=>{
    if (carregando || conflito || salvo !== alteracoes) {
      estado('Aguarde o salvamento antes de continuar no chat.', true);
      return;
    }
    copiarInstrucao('Consulte o protocolo '+protocolo+' com consultar_rascunho_laudo do PetOrlândia. Confira comigo paciente e clínica. Use o modelo sugerido para organizar meu ditado. Não converta suspeitas em achados. Aponte lacunas e inconsistências em pendencias. Após minha confirmação, use salvar_rascunho_laudo e retorne revisão e link do editor. Não publique sem uma nova aprovação explícita da revisão e do destino.');
  };
  el('copiar-formato').onclick=()=>copiarInstrucao(
    'Organize apenas os achados e a conclusão que confirmei. Não invente informações. Retorne apenas JSON neste formato, sem Markdown. '+JSON.stringify({exame_id:protocolo,descricao:'',impressao_diagnostica:''})
  );
  el('importar-ia').onclick=()=>{
    const aviso=el('resultado-importacao');
    let r;
    try { r=JSON.parse(el('resposta-ia').value); } catch { r=null; }
    const camposTexto=['descricao','impressao_diagnostica'];
    if (!r || r.exame_id !== protocolo || Object.keys(r).length !== 3 ||
        camposTexto.some(k=>typeof r[k]!=='string' || r[k].length > el(k).maxLength) || !r.descricao.trim()) {
      aviso.textContent='Confira o formato, o protocolo #'+protocolo+' e os achados. O rascunho foi preservado.';
      return;
    }
    if (carregando || conflito || salvo !== alteracoes) {
      aviso.textContent='Aguarde a gravação ou resolva o conflito antes de importar.';
      return;
    }
    if (camposTexto.some(k=>el(k).value.trim()) && !confirm('Substituir os achados e a conclusão do rascunho #'+protocolo+' pelo texto importado?')) return;
    camposTexto.forEach(k=>{el(k).value=r[k];});
    el('resposta-ia').value='';
    alterar();
    aviso.textContent='Texto inserido para revisão. Confira o salvamento antes de sair.';
    el('descricao').focus();
  };
  window.addEventListener('beforeunload', e => {
    if (salvo !== alteracoes || carregando) { e.preventDefault(); e.returnValue=''; }
  });
  for (const acao of ['word','pdf']) el(acao).onclick=async () => {
    const aba = acao === 'pdf' && window.open('about:blank','_blank');
    try {
      const res = await enviar(acao);
      const url = URL.createObjectURL(await res.blob());
      if (aba) { aba.opener=null; aba.location.replace(url); }
      else {
        const a = document.createElement('a');
        a.href=url;
        a.download='rascunho-'+location.pathname.split('/').at(-2)+(acao==='pdf'?'.pdf':'.docx');
        a.click();
      }
      setTimeout(()=>URL.revokeObjectURL(url),300000);
    } catch(e) { if (aba) aba.close(); falha(e); }
  };
  function inserir(texto) {
    alvo.setRangeText(texto,alvo.selectionStart,alvo.selectionEnd,'end');
    alvo.focus();
    alterar();
  }
  function modelo() { return modelos.find(m=>m.id===Number(el('modelo').value)); }
  function frases() {
    el('frases').replaceChildren(new Option('Inserir frase…',''));
    for (const linha of (modelo()?.frases || '').split('\n').filter(Boolean)) {
      const i=linha.indexOf('=');
      el('frases').add(new Option(i<0?linha:linha.slice(0,i),linha.slice(i+1)));
    }
  }
  for (const m of modelos) el('modelo').add(new Option(m.nome+(m.local?' · clínica':''),m.id));
  if (dados.modelo) el('modelo').value=dados.modelo;
  else if (modelos.find(m=>m.local) && !dados.descricao && !dados.impressao_diagnostica) {
    el('modelo').value = modelos.find(m=>m.local).id;
    alterar();
  }
  el('modelo').onchange=()=>{frases(); alterar();};
  el('marca').onchange=alterar;
  el('aplicar').onclick=()=>inserir(estruturas[el('modelo').value] || modelo()?.estrutura || '');
  el('frases').onchange=e=>{inserir(e.target.value); e.target.selectedIndex=0;};
  el('novo-modelo').onsubmit=async e=>{
    e.preventDefault();
    try {
      const m=await (await enviar('modelo',new FormData(e.target))).json();
      modelos.push(m);
      el('modelo').add(new Option(m.nome,m.id,true,true));
      if (e.target.elements.logo.files.length) el('marca').value='Personalizada';
      e.target.reset();
      frases(); alterar();
    } catch(e) {falha(e);}
  };
  for (const k of campos) {
    el(k).oninput=alterar;
    if (k==='titulo') continue;
    el(k).onfocus=()=>{alvo=el(k);};
    el(k).onkeydown=e=>{
      if (e.key!=='Tab' || e.shiftKey) return;
      const palavra=alvo.value.slice(0,alvo.selectionStart).split(/\s/).pop();
      const opcao=Array.from(el('frases').options).find(o=>o.text===palavra && palavra.startsWith('/'));
      if (opcao) { e.preventDefault(); alvo.selectionStart-=palavra.length; inserir(opcao.value); }
    };
  }
  const Reconhecimento=window.SpeechRecognition || window.webkitSpeechRecognition;
  if (Reconhecimento) {
    const ditar=el('ditar'), voz=new Reconhecimento();
    ditar.hidden=false;
    voz.lang='pt-BR';
    voz.onresult=e=>inserir(e.results[0][0].transcript+' ');
    voz.onerror=()=>estado('Ditado indisponível. Confira o microfone.',true);
    voz.onend=()=>{ditar.disabled=false; ditar.textContent='Iniciar ditado';};
    ditar.onclick=()=>{
      if (!confirm('O navegador pode enviar áudio ao serviço de voz. Tem autorização para ditar sem dados pessoais?')) return;
      voz.start(); ditar.disabled=true; ditar.textContent='Ouvindo…';
    };
  }
  function fotos() {
    el('fotos').replaceChildren();
    dados.fotos.forEach((foto,i)=>{
      const linha=document.createElement('div');
      linha.className='foto';
      const img=new Image();
      img.src=raiz.dataset.foto.replace('REF',foto.ref);
      img.alt='Imagem '+(i+1);
      const legenda=document.createElement('input');
      legenda.className='form-control'; legenda.maxLength=70;
      legenda.placeholder='Legenda'; legenda.value=foto.legenda;
      legenda.oninput=()=>{foto.legenda=legenda.value; alterar();};
      const tamanho=document.createElement('select');
      tamanho.setAttribute('aria-label','Tamanho');
      for(const n of [50,75,100]) tamanho.add(new Option(n+'%',n,false,n===foto.tamanho));
      tamanho.onchange=()=>{foto.tamanho=Number(tamanho.value); alterar();};
      linha.append(img,legenda,tamanho);
      for(const [nome,delta] of [['Subir',-1],['Descer',1],['Remover',0]]) {
        const btn=document.createElement('button');
        btn.className='btn btn-sm btn-outline-secondary'; btn.textContent=nome;
        btn.disabled=i+delta<0 || i+delta>=dados.fotos.length;
        btn.onclick=()=>{
          dados.fotos.splice(i,1);
          if(delta) dados.fotos.splice(i+delta,0,foto);
          fotos(); alterar();
        };
        linha.append(btn);
      }
      el('fotos').append(linha);
    });
  }
  el('imagens').onchange=async e=>{
    const form=new FormData();
    for(const f of e.target.files) form.append('fotos',f);
    carregando=true; e.target.disabled=true; el('conferido').disabled=true; permitirFinalizar(false);
    try {
      const result=await (await enviar('fotos',form)).json();
      dados.fotos.push(...result.fotos);
      fotos(); alterar();
    } catch(e) { falha(e); }
    finally { carregando=false; e.target.disabled=false; e.target.value=''; atualizarAprovacao(); el('conferido').checked=false; }
  };
  visualizar(); fotos(); frases();
  el('campos-laudo').disabled = false;
  el('abrindo-editor').hidden = true;
  if (campos.some(k => el(k).value !== (dados[k] || '').replace(/\r\n/g,'\n'))) alterar();
  if (location.hash === '#ditado') {
    el('descricao').focus();
    if (Reconhecimento) el('ditar').scrollIntoView({block:'center'});
    else estado('Use o microfone do teclado para ditar os achados.');
  }
})();
