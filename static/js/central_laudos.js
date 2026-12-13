(() => {
  'use strict';
  const raiz = document.querySelector('#central-laudos');
  raiz.querySelectorAll('[data-copiar]').forEach(btn => btn.addEventListener('click', async () => {
    const campo = document.getElementById(btn.dataset.copiar);
    const aviso = document.getElementById('status-copia');
    try {
      await navigator.clipboard.writeText(campo.value);
      aviso.textContent = btn.dataset.copiar === 'url-laudos' ? 'Endereço copiado.' : 'Mensagem de teste copiada.';
    } catch {
      campo.select();
      aviso.textContent = 'Copie o texto selecionado.';
    }
  }));
  const botoes = raiz.querySelectorAll('[data-filtro]');
  botoes.forEach(btn => btn.addEventListener('click', () => {
    let qtd = 0;
    botoes.forEach(b => {
      b.classList.toggle('active', b === btn);
      b.setAttribute('aria-pressed', String(b === btn));
    });
    raiz.querySelectorAll('[data-fila]').forEach(linha => {
      linha.hidden = !linha.dataset.fila.split(' ').includes(btn.dataset.filtro);
      if (!linha.hidden) qtd++;
    });
    raiz.querySelector('#sem-itens').hidden = Boolean(qtd);
  }));
  const destino = raiz.querySelector('select[name=destino]');
  if (destino) {
    const modelo = destino.form.elements.modelo;
    function filtrarModelos() {
      for (const opt of modelo.options) {
        opt.disabled = Boolean(opt.dataset.clinica && opt.dataset.clinica !== destino.value);
        opt.hidden = opt.disabled;
        if (opt.disabled && opt.selected) modelo.value = '';
      }
    }
    destino.addEventListener('change', filtrarModelos);
    filtrarModelos();
    raiz.querySelectorAll('[data-regra]').forEach(btn => btn.addEventListener('click', () => {
      destino.value = btn.dataset.destino;
      filtrarModelos();
      for (const [campo, valor] of Object.entries(JSON.parse(btn.dataset.regra))) {
        destino.form.elements[campo].value = valor ?? '';
      }
      destino.form.elements.tipo.focus();
    }));
  }
  raiz.querySelectorAll('input[name=recebido]').forEach(campo => {
    campo.form.addEventListener('submit', e => {
      const valor = Number(campo.value);
      if (valor === Number(campo.defaultValue)) return;
      const total = valor.toLocaleString('pt-BR', {style:'currency',currency:'BRL'});
      if (!confirm('Confirmar o total já recebido de '+total+' no exame #'+campo.form.elements.id.value+'?')) {
        e.preventDefault();
      }
    });
  });
  const form = raiz.querySelector('#pedir-laudo');
  if (!form) return;
  const regras = JSON.parse(document.getElementById('prazos').textContent);
  const {vet, tipo, data, prazo} = form.elements;
  function prever() {
    const acordos = regras[vet.value] || [];
    const regra = acordos.find(r => r.tipo.toLocaleLowerCase() === tipo.value.trim().toLocaleLowerCase());
    const dias = regra ? regra.prazo : 1;
    if (!data.value) return;
    const dia = new Date(data.value+'T12:00:00');
    dia.setDate(dia.getDate() + dias);
    document.getElementById('prazo-previsto').textContent = prazo.value ?
      'Prazo manual selecionado' : 'Prazo sugerido se deixar em branco · '+dia.toLocaleDateString('pt-BR');
  }
  function sugerir() {
    const acordos = regras[vet.value] || [];
    document.getElementById('tipos-laudo').replaceChildren(...acordos.map(r=>new Option(r.tipo,r.tipo)));
    if (!tipo.value && acordos.length === 1) tipo.value = acordos[0].tipo;
    prever();
  }
  vet.addEventListener('change',sugerir);
  tipo.addEventListener('input',prever);
  for (const campo of [data,prazo]) campo.addEventListener('change',prever);
  sugerir();
  form.addEventListener('submit', () => {form.querySelector('button').disabled = true;});
})();
