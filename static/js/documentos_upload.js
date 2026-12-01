/* Aba Documentos (ficha do animal e consulta).
 *
 * - Miniatura das imagens já enviadas (volta ao ícone se a imagem falhar).
 * - Prévia dos arquivos escolhidos antes de enviar.
 * - Envio com barra de progresso e botão bloqueado, para não haver envios
 *   repetidos enquanto as fotos sobem pela rede do celular.
 * - Fotos JPEG grandes são reduzidas no aparelho antes de subir (o servidor já
 *   reduz para 1280 px; aqui só se evita mandar 5 MB por foto). Qualquer falha
 *   nessa etapa envia o arquivo original.
 *
 * - Envio e exclusão trocam só a lista de documentos (HTML vindo do servidor),
 *   sem recarregar a página.
 *
 * Sem JavaScript, os formulários continuam funcionando do jeito tradicional.
 */
(() => {
  'use strict';
  // O parcial pode ser incluído mais de uma vez: registrar só uma vez evita
  // exclusões/envios em dobro.
  if (window.__petorlandiaDocsUpload) return;
  window.__petorlandiaDocsUpload = true;

  const HIGHLIGHT_KEY = 'petorlandia:docsEnviados';
  const IMAGE_PREVIEW = /^image\/(jpeg|png|gif|webp)$/i;
  const RESIZE_MIN_BYTES = 1.5 * 1024 * 1024;
  const RESIZE_MAX_SIDE = 2048;

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes)) return '';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
  }

  function iconFor(file) {
    const name = (file.name || '').toLowerCase();
    if (/\.pdf$/.test(name)) return 'fa-file-pdf';
    if ((file.type || '').startsWith('image/') || /\.(heic|heif)$/.test(name)) return 'fa-file-image';
    if (/\.(docx?|odt|txt)$/.test(name)) return 'fa-file-word';
    if (/\.(xlsx?|csv)$/.test(name)) return 'fa-file-excel';
    return 'fa-file-lines';
  }

  /* ---------- Miniaturas da lista ---------- */
  function markBroken(img) {
    const holder = img.closest('.doc-card__thumb');
    if (holder) holder.classList.add('is-broken');
  }

  function bindThumbs(root) {
    root.querySelectorAll('img[data-doc-thumb]').forEach(img => {
      if (img.dataset.thumbBound) return;
      img.dataset.thumbBound = '1';
      img.addEventListener('error', () => markBroken(img), {once: true});
      if (img.complete && img.naturalWidth === 0) markBroken(img);
    });
  }

  /* ---------- Troca só da lista ---------- */
  function notify(message, category) {
    if (!message) return;
    if (typeof window.showToast === 'function') {
      try { window.showToast(message, category || 'info'); return; } catch (err) { /* segue */ }
    }
    window.alert(message);
  }

  function updateCounters(container, count) {
    if (!container || !Number.isFinite(count)) return;
    container.dataset.docCount = String(count);
    // Contador da aba "Docs" na ficha do animal.
    const pane = container.closest('.tab-pane');
    const trigger = pane && pane.id ? document.querySelector(`[data-bs-target="#${CSS.escape(pane.id)}"]`) : null;
    if (!trigger) return;
    let badge = trigger.querySelector('.ficha-abas__contador');
    if (!badge && count > 0 && trigger.closest('.ficha-page, .ficha-abas')) {
      badge = document.createElement('span');
      badge.className = 'ficha-abas__contador';
      trigger.append(badge);
    }
    if (!badge) return;
    if (count > 0) badge.textContent = String(count);
    else badge.remove();
  }

  /* Contêiner da lista para um elemento da aba (cartão, formulário ou o próprio
     contêiner). Capturado antes das requisições: depois de uma troca de HTML,
     cartões antigos ficam desconectados e já não acham o contêiner. */
  function findContainer(el) {
    if (!el) return null;
    if (el.matches && el.matches('[data-doc-list-container]')) return el;
    return el.closest('[data-doc-list-container]') ||
      el.closest('.tab-pane, .card-body, .ficha-card, body')?.querySelector('[data-doc-list-container]') ||
      null;
  }

  /* Estado por lista: exclusões em andamento e ids já excluídos nesta tela. */
  function listState(container) {
    if (!container.__docState) container.__docState = {pending: 0, deleted: new Set()};
    return container.__docState;
  }

  /* Tira da lista atual os documentos já excluídos (respostas fora de ordem
     podem trazer um HTML anterior a outra exclusão). */
  function dropDeleted(container) {
    const state = listState(container);
    state.deleted.forEach(id => {
      container.querySelector(`.doc-card[data-doc-id="${CSS.escape(id)}"]`)?.remove();
    });
  }

  /* Troca o conteúdo da lista. Devolve false se não houver HTML para trocar. */
  function replaceList(target, payload) {
    const container = findContainer(target);
    if (!container || !payload || typeof payload.html !== 'string') return false;
    container.innerHTML = payload.html;
    dropDeleted(container);
    bindThumbs(container);
    const count = listState(container).deleted.size
      ? container.querySelectorAll('.doc-card').length
      : payload.count;
    if (Number.isFinite(count)) updateCounters(container, count);
    return container;
  }

  function highlightCards(container, ids) {
    if (!container || !Array.isArray(ids) || !ids.length) return;
    const cards = ids
      .map(id => container.querySelector(`.doc-card[data-doc-id="${CSS.escape(String(id))}"]`))
      .filter(Boolean);
    if (!cards.length) return;
    cards.forEach(card => card.classList.add('doc-card--novo'));
    setTimeout(() => cards[0].scrollIntoView({behavior: 'smooth', block: 'center'}), 150);
    setTimeout(() => cards.forEach(card => card.classList.remove('doc-card--novo')), 6000);
  }

  /* ---------- Exclusão sem recarregar ---------- */
  async function handleDelete(event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.matches('form[data-doc-delete]')) return;
    if (event.defaultPrevented || typeof fetch !== 'function') return; // envio tradicional
    event.preventDefault();
    if (form.dataset.deleting === 'true') return;
    form.dataset.deleting = 'true';

    const card = form.closest('.doc-card');
    const docId = card ? card.dataset.docId : null;
    const container = findContainer(card || form);
    const state = container ? listState(container) : null;
    const button = form.querySelector('button, [type="submit"]');
    if (button) button.disabled = true;
    if (card) card.classList.add('doc-card--saindo');
    if (state) state.pending += 1;

    let response = null;
    let payload = null;
    try {
      response = await fetch(form.action, {
        method: 'POST',
        body: new FormData(form),
        credentials: 'same-origin',
        headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
      });
      try { payload = await response.json(); } catch (err) { payload = null; }
    } catch (err) {
      payload = null;
    }
    if (state) state.pending -= 1;

    // Cartão como está agora na tela (outra exclusão pode ter trocado a lista).
    const currentCard = () => (container && docId
      ? container.querySelector(`.doc-card[data-doc-id="${CSS.escape(docId)}"]`)
      : null) || (card && card.isConnected ? card : null);

    if (response && response.ok && payload && payload.ok) {
      if (state && docId) state.deleted.add(docId);
      const done = () => {
        // Só troca o HTML quando nenhuma outra exclusão está em andamento;
        // antes disso, tira apenas este cartão da lista atual.
        const replaced = (!state || state.pending === 0) && replaceList(container || card || form, payload);
        if (!replaced) {
          currentCard()?.remove();
          if (container) updateCounters(container, container.querySelectorAll('.doc-card').length);
        }
        notify(payload.message || 'Documento excluído.', 'success');
      };
      if (card) setTimeout(done, 180); else done();
      return;
    }

    // Falhou: devolve o cartão ao normal (ou mostra a lista atual do servidor).
    form.dataset.deleting = '';
    if (button) button.disabled = false;
    [card, currentCard()].forEach(el => el && el.classList.remove('doc-card--saindo'));
    const live = currentCard();
    if (live) {
      live.querySelectorAll('form[data-doc-delete]').forEach(f => { f.dataset.deleting = ''; });
      live.querySelectorAll('form[data-doc-delete] button').forEach(b => { b.disabled = false; });
    }
    if (payload && typeof payload.html === 'string' && (!state || state.pending === 0)) {
      replaceList(container || card || form, payload);
    }
    notify(
      (payload && payload.message) ||
        'Não foi possível excluir agora. Verifique a conexão e tente de novo.',
      (payload && payload.category) || 'danger',
    );
  }

  /* ---------- Redução de fotos grandes ---------- */
  async function shrinkIfLarge(file) {
    try {
      if (!/^image\/jpe?g$/i.test(file.type || '') || file.size < RESIZE_MIN_BYTES) return file;
      if (typeof createImageBitmap !== 'function') return file;
      // 'from-image' aplica a orientação EXIF: a foto não fica deitada.
      const bitmap = await createImageBitmap(file, {imageOrientation: 'from-image'});
      const scale = Math.min(1, RESIZE_MAX_SIDE / Math.max(bitmap.width, bitmap.height));
      if (scale >= 1) { bitmap.close?.(); return file; }
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close?.();
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.88));
      if (!blob || blob.size >= file.size) return file;
      return new File([blob], file.name, {type: 'image/jpeg', lastModified: file.lastModified});
    } catch (err) {
      return file;
    }
  }

  /* ---------- Formulário ---------- */
  function setupForm(form) {
    if (form.dataset.docUploadBound) return;
    form.dataset.docUploadBound = '1';

    const input = form.querySelector('[data-doc-upload-input]');
    const preview = form.querySelector('[data-doc-upload-preview]');
    const statusBox = form.querySelector('[data-doc-upload-status]');
    const statusText = form.querySelector('[data-doc-upload-status-text]');
    const percentText = form.querySelector('[data-doc-upload-percent]');
    const progress = form.querySelector('[data-doc-upload-progress]');
    const bar = progress ? progress.querySelector('.progress-bar') : null;
    const errorBox = form.querySelector('[data-doc-upload-error]');
    const submit = form.querySelector('[data-doc-upload-submit]');
    const submitLabel = form.querySelector('[data-doc-upload-label]');
    const maxFiles = parseInt(form.dataset.maxFiles || '5', 10);
    let objectUrls = [];
    let sending = false;

    function showError(message) {
      if (!errorBox) { window.alert(message); return; }
      errorBox.textContent = message;
      errorBox.classList.toggle('d-none', !message);
    }

    function setProgress(pct) {
      const value = Math.max(0, Math.min(100, Math.round(pct)));
      if (bar) bar.style.width = `${value}%`;
      if (progress) progress.setAttribute('aria-valuenow', String(value));
      if (percentText) percentText.textContent = `${value}%`;
    }

    function setSending(on, label) {
      sending = on;
      if (submit) submit.disabled = on;
      if (input) input.disabled = on;
      if (submitLabel) submitLabel.textContent = label || (on ? 'Enviando…' : 'Enviar');
      if (statusBox) statusBox.classList.toggle('d-none', !on);
    }

    function renderPreview() {
      objectUrls.forEach(url => URL.revokeObjectURL(url));
      objectUrls = [];
      if (!preview || !input) return;
      const files = Array.from(input.files || []);
      preview.replaceChildren();
      showError('');
      if (submit && !sending) submit.disabled = false;
      if (!files.length) { preview.classList.add('d-none'); return; }

      files.forEach(file => {
        const item = document.createElement('div');
        item.className = 'doc-upload__item';
        if (IMAGE_PREVIEW.test(file.type || '')) {
          const img = document.createElement('img');
          const url = URL.createObjectURL(file);
          objectUrls.push(url);
          img.src = url;
          img.alt = `Prévia de ${file.name}`;
          img.className = 'doc-upload__thumb';
          img.addEventListener('error', () => {
            const icon = document.createElement('span');
            icon.className = 'doc-upload__thumb doc-upload__thumb--icon';
            icon.innerHTML = '<i class="fa-solid fa-file-image" aria-hidden="true"></i>';
            img.replaceWith(icon);
          }, {once: true});
          item.append(img);
        } else {
          const icon = document.createElement('span');
          icon.className = 'doc-upload__thumb doc-upload__thumb--icon';
          icon.innerHTML = `<i class="fa-solid ${iconFor(file)}" aria-hidden="true"></i>`;
          item.append(icon);
        }
        const caption = document.createElement('div');
        caption.className = 'doc-upload__caption';
        const name = document.createElement('span');
        name.className = 'doc-upload__name';
        name.textContent = file.name;
        name.title = file.name;
        const size = document.createElement('span');
        size.className = 'doc-upload__size';
        size.textContent = formatBytes(file.size);
        caption.append(name, size);
        item.append(caption);
        preview.append(item);
      });
      preview.classList.remove('d-none');

      if (files.length > maxFiles) {
        showError(`Você selecionou ${files.length} arquivos. Envie no máximo ${maxFiles} por vez.`);
        if (submit) submit.disabled = true;
      } else if (submitLabel) {
        submitLabel.textContent = files.length > 1 ? `Enviar ${files.length} arquivos` : 'Enviar';
      }
    }

    function warnBeforeLeave(event) {
      if (!sending) return;
      event.preventDefault();
      event.returnValue = '';
    }

    if (input) input.addEventListener('change', renderPreview);
    window.addEventListener('beforeunload', warnBeforeLeave);

    form.addEventListener('submit', async event => {
      if (typeof FormData === 'undefined' || typeof XMLHttpRequest === 'undefined') return; // envio tradicional
      event.preventDefault();
      if (sending) return;
      const files = Array.from((input && input.files) || []);
      if (!files.length) { showError('Selecione pelo menos um arquivo.'); return; }
      if (files.length > maxFiles) { showError(`Envie no máximo ${maxFiles} arquivos por vez.`); return; }
      showError('');

      // FormData antes de desabilitar o input (campos desabilitados não entram).
      const data = new FormData(form);
      setSending(true, 'Preparando…');
      setProgress(0);
      if (statusText) statusText.textContent = files.length > 1 ? `Preparando ${files.length} arquivos…` : 'Preparando arquivo…';

      const prepared = [];
      for (const file of files) prepared.push(await shrinkIfLarge(file));
      data.delete('documento');
      prepared.forEach(file => data.append('documento', file, file.name));
      const total = prepared.reduce((sum, file) => sum + file.size, 0);
      const label = prepared.length > 1 ? `${prepared.length} arquivos` : '1 arquivo';
      if (statusText) statusText.textContent = `Enviando ${label} (${formatBytes(total)})…`;
      if (submitLabel) submitLabel.textContent = 'Enviando…';

      const xhr = new XMLHttpRequest();
      xhr.open('POST', form.action);
      xhr.setRequestHeader('Accept', 'application/json');
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      xhr.upload.addEventListener('progress', ev => {
        if (!ev.lengthComputable) return;
        // Os últimos 5% ficam para o servidor gravar os arquivos.
        setProgress((ev.loaded / ev.total) * 95);
        if (ev.loaded >= ev.total && statusText) statusText.textContent = 'Salvando no prontuário…';
      });
      xhr.addEventListener('load', () => {
        let payload = null;
        try { payload = JSON.parse(xhr.responseText); } catch (err) { payload = null; }
        if (xhr.status >= 200 && xhr.status < 300 && payload && payload.ok) {
          setProgress(100);
          sending = false;
          const container = replaceList(form, payload);
          if (!container) {
            // Sem HTML da lista (não deveria acontecer): recarrega como antes.
            if (statusText) statusText.textContent = payload.message || 'Enviado com sucesso! Atualizando…';
            try {
              sessionStorage.setItem(HIGHLIGHT_KEY, JSON.stringify(payload.doc_ids || []));
            } catch (err) { /* armazenamento indisponível: só não destaca */ }
            window.location.reload();
            return;
          }
          form.reset();
          setSending(false);
          renderPreview();
          notify(payload.message || 'Documento enviado com sucesso!', 'success');
          highlightCards(container, payload.doc_ids || []);
          return;
        }
        setSending(false);
        renderPreview();
        if (payload && payload.message) {
          showError(payload.message);
        } else if (xhr.status === 413) {
          showError('Os arquivos são grandes demais para um único envio. Tente enviar menos arquivos por vez.');
        } else {
          showError('Não foi possível confirmar o envio. Atualize a página e confira a lista antes de enviar de novo.');
        }
      });
      xhr.addEventListener('error', () => {
        setSending(false);
        renderPreview();
        showError('A conexão caiu durante o envio. Atualize a página e confira a lista antes de enviar de novo.');
      });
      xhr.send(data);
    });
  }

  /* ---------- Destaque dos recém-enviados após recarregar ---------- */
  function highlightRecent() {
    let ids = null;
    try {
      ids = JSON.parse(sessionStorage.getItem(HIGHLIGHT_KEY) || 'null');
      sessionStorage.removeItem(HIGHLIGHT_KEY);
    } catch (err) { return; }
    if (!Array.isArray(ids) || !ids.length) return;
    const cards = ids
      .map(id => document.querySelector(`.doc-card[data-doc-id="${CSS.escape(String(id))}"]`))
      .filter(Boolean);
    if (!cards.length) return;

    // Abre a aba Documentos (a ficha do animal não lembra a aba ativa).
    const pane = cards[0].closest('.tab-pane');
    if (pane && pane.id && !pane.classList.contains('active') && window.bootstrap?.Tab) {
      const trigger = document.querySelector(`[data-bs-target="#${CSS.escape(pane.id)}"]`);
      if (trigger) window.bootstrap.Tab.getOrCreateInstance(trigger).show();
    }
    cards.forEach(card => card.classList.add('doc-card--novo'));
    setTimeout(() => cards[0].scrollIntoView({behavior: 'smooth', block: 'center'}), 250);
    setTimeout(() => cards.forEach(card => card.classList.remove('doc-card--novo')), 6000);
  }

  let deleteBound = false;

  function init() {
    if (!deleteBound) {
      deleteBound = true;
      document.addEventListener('submit', handleDelete);
    }
    bindThumbs(document);
    document.querySelectorAll('form[data-doc-upload]').forEach(setupForm);
    highlightRecent();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, {once: true});
  else init();
})();
