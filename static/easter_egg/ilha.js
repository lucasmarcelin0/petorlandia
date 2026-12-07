(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const sanitize = (value, max) =>
    (value || "").toString().replace(/[^a-z0-9_-]/gi, "").slice(0, max);
  const lerLocal = (k) => { try { return window.localStorage.getItem(k); } catch (e) { return null; } };
  const gravarLocal = (k, v) => { try { window.localStorage.setItem(k, v); } catch (e) { /* modo privado */ } };

  const url = new URL(window.location.href);
  let sala = sanitize(url.searchParams.get("sala"), 32).toUpperCase();
  if (!sala) {
    sala = Math.random().toString(36).slice(2, 8).toUpperCase();
    url.searchParams.set("sala", sala);
    window.history.replaceState(null, "", url.toString());
  }
  const linkConvite = `${window.location.origin}${window.location.pathname}?sala=${sala}`;

  let token = sanitize(lerLocal("ilha_jogador"), 64);
  if (!token) {
    const bytes = new Uint8Array(12);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    token = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    gravarLocal("ilha_jogador", token);
  }
  const nomeSalvo = (lerLocal("ilha_nome") || "").slice(0, 24);

  const el = {};
  [
    "inviteLink", "copyBtn", "nameInput", "nameBtn", "status", "notice", "error", "lobbyBox", "winnerBox",
    "winnerText", "placarRows", "startBtn", "addBotBtn", "delBotBtn", "mapa", "infoBox", "infoTitle",
    "infoText", "attackRow", "attackN", "attackBtn", "meBox", "myRes", "orderBox", "buyGrid", "buyTotal",
    "attackSummary", "confirmBtn", "clearAttackBtn", "lockedText", "spyBox", "spyButtons", "spyList",
    "reportBox", "reportTitle", "reportList", "players", "kickBtn", "leaveBtn",
  ].forEach((id) => { el[id] = $(id); });

  el.inviteLink.textContent = linkConvite;
  el.nameInput.value = nomeSalvo;
  const show = (node, visible) => node.classList.toggle("hidden", !visible);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const ICONES = { ouro: "🪙", saber: "📜", saude: "🌿", soldados: "⚔️" };
  const NOMES_REC = { ouro: "ouro", saber: "saber", saude: "saúde", soldados: "soldados" };
  // Neutros em tom de pergaminho: a cor forte fica só para os reinos.
  const COR_NEUTRA = "#e7dcc0";
  const COR_COROA_NEUTRA = "#f5e3a3";
  const PRECOS = { soldados: 2, saude: 2, saber: 3, hospital: 6 };
  const COMPRAS = [
    ["soldados", "⚔️ Soldado"], ["saude", "🌿 Saúde"], ["saber", "📜 Saber"], ["hospital", "🏥 Hospital"],
  ];

  if (typeof window.io !== "function") {
    el.status.textContent = "Não foi possível carregar a conexão em tempo real. Recarregue a página.";
    return;
  }
  const socket = window.io("/ilha", { query: { sala, jogador: token, nome: nomeSalvo } });

  let mapa = null;          // dados fixos dos territórios
  let estado = null;
  let selecionado = null;
  let rascunho = null;      // compras e ataque do turno atual, antes de confirmar
  let turnoDoRascunho = null;

  const novoRascunho = () => ({ compras: { soldados: 0, saude: 0, saber: 0, hospital: 0 }, ataque: null });

  // ------------------------------------------------------------------ util
  const jogadorPorId = (id) => (estado ? estado.jogadores.find((j) => j.id === id) : null);
  const eu = () => (estado ? jogadorPorId(estado.meu_id) : null);
  const donoDe = (tid) => {
    if (!estado || !estado.mapa) return null;
    const t = estado.mapa.find((m) => m.id === tid);
    return t || null;
  };
  const producaoTexto = (p) => Object.entries(p).map(([k, v]) => `${ICONES[k]} +${v}`).join(" ");
  const custoCompras = () => Object.entries(rascunho.compras).reduce((s, [k, v]) => s + v * PRECOS[k], 0);

  // ----------------------------------------------------------------- mapa
  const SVGNS = "http://www.w3.org/2000/svg";
  const S = 44;
  const W = 250, H = 215;
  const centro = (t) => [S * Math.sqrt(3) * (t.q + t.r / 2), S * 1.5 * t.r];
  const hexPontos = (cx, cy, s) => {
    const pts = [];
    for (let i = 0; i < 6; i += 1) {
      const a = (Math.PI / 180) * (60 * i - 30);
      pts.push(`${(cx + s * Math.cos(a)).toFixed(1)},${(cy + s * Math.sin(a)).toFixed(1)}`);
    }
    return pts.join(" ");
  };
  const MAR_FORMA = {
    N: [[-W, -H], [W, -H], [0, 0]], L: [[W, -H], [W, H], [0, 0]],
    S: [[W, H], [-W, H], [0, 0]], O: [[-W, H], [-W, -H], [0, 0]],
  };
  const MAR_ROTULO = { N: [0, -196], L: [222, -12], S: [0, 196], O: [-222, -12] };
  const no = (tag, attrs, pai) => {
    const n = document.createElementNS(SVGNS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    if (pai) pai.appendChild(n);
    return n;
  };

  const desenharMapa = () => {
    if (!mapa) return;
    const svg = el.mapa;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const alvos = new Set(estado && estado.meus_alvos ? estado.meus_alvos : []);
    const ataqueAlvo = rascunho && rascunho.ataque ? rascunho.ataque.alvo : null;
    const grupoMar = no("g", {}, svg);
    const grupoAreia = no("g", {}, svg);
    const grupoTerra = no("g", {}, svg);

    mapa.forEach((t) => {
      const din = donoDe(t.id);
      const dono = din && din.dono ? jogadorPorId(din.dono) : null;
      const classes = ["terr"];
      if (alvos.has(t.id)) classes.push("alvo");
      if (selecionado === t.id || ataqueAlvo === t.id) classes.push("selecionado");
      if (t.tipo === "mar") {
        const g = no("g", { class: classes.join(" "), "data-id": t.id }, grupoMar);
        no("polygon", {
          class: "sea",
          points: MAR_FORMA[t.id].map((p) => p.join(",")).join(" "),
          fill: dono ? dono.cor : "#0e5f7a",
          "fill-opacity": dono ? 0.45 : 0.55,
        }, g);
        const [x, y] = MAR_ROTULO[t.id];
        const txt = no("text", { class: "t-sea", x, y }, g);
        const def = din && din.defesa != null ? ` 🛡${din.defesa}` : "";
        txt.textContent = `🌊 ${t.id}${def}`;
        g.addEventListener("click", () => selecionar(t.id));
        return;
      }
      const [cx, cy] = centro(t);
      no("polygon", { points: hexPontos(cx, cy, S + 7), fill: "#d6c08a" }, grupoAreia);
      const g = no("g", { class: classes.join(" "), "data-id": t.id }, grupoTerra);
      const principal = Object.keys(t.producao).length > 1 ? null : Object.keys(t.producao)[0];
      const fill = dono ? dono.cor : (principal ? COR_NEUTRA : COR_COROA_NEUTRA);
      no("polygon", { class: "hex", points: hexPontos(cx, cy, S - 1), fill }, g);
      no("text", { class: "t-icon", x: cx, y: cy - 4 }, g).textContent = principal ? ICONES[principal] : "👑";
      no("text", { class: "t-num", x: cx, y: cy - 27 }, g).textContent = t.id;
      if (din && din.defesa != null) {
        no("text", { class: "t-def", x: cx, y: cy + 20 }, g).textContent = `🛡${din.defesa}`;
      } else if (dono) {
        no("text", { class: "t-def", x: cx, y: cy + 20 }, g).textContent = dono.nome.slice(0, 8);
      }
      g.addEventListener("click", () => selecionar(t.id));
    });
  };

  const selecionar = (tid) => {
    selecionado = tid;
    renderInfo();
    desenharMapa();
  };

  const renderInfo = () => {
    if (!mapa || !selecionado) { show(el.infoBox, false); return; }
    const t = mapa.find((m) => m.id === selecionado);
    const din = donoDe(t.id);
    const dono = din && din.dono ? jogadorPorId(din.dono) : null;
    el.infoTitle.textContent = `${t.tipo === "mar" ? "🌊" : `#${t.id}`} ${t.nome}`;
    let html = `Produz <b>${producaoTexto(t.producao)}</b> por turno.<br>`;
    if (dono) {
      html += `Dono: <b style="color:${dono.cor}">${esc(dono.nome)}</b> (defende com ${dono.recursos ? dono.recursos.soldados : "?"} ⚔️ + 1 de muralha).`;
    } else if (estado && estado.fase !== "lobby") {
      html += `Neutro, defesa 🛡 <b>${din ? din.defesa : t.defesa}</b>.`;
    } else {
      html += `Defesa inicial 🛡 <b>${t.defesa}</b>.`;
    }
    if (t.tipo === "mar") html += "<br>Quem domina este mar pode desembarcar em qualquer costa dele.";
    el.infoText.innerHTML = html;
    const podeAtacar = estado && estado.no_jogo && !estado.minha_ordem && estado.meus_alvos.includes(t.id);
    show(el.attackRow, podeAtacar);
    if (podeAtacar) {
      const max = soldadosDisponiveis();
      el.attackN.max = String(Math.max(1, max));
      const sugestao = dono ? (dono.recursos ? dono.recursos.soldados + 2 : 1) : (din ? din.defesa + 1 : 1);
      el.attackN.value = String(Math.max(1, Math.min(max, sugestao)));
      el.attackBtn.disabled = max < 1;
    }
    show(el.infoBox, true);
  };

  const soldadosDisponiveis = () => {
    const me = eu();
    if (!me || !me.recursos) return 0;
    return me.recursos.soldados + (rascunho ? rascunho.compras.soldados : 0);
  };

  // ---------------------------------------------------------------- ordens
  const renderCompras = () => {
    const me = eu();
    el.buyGrid.innerHTML = "";
    COMPRAS.forEach(([item, rotulo]) => {
      const nome = document.createElement("span");
      nome.innerHTML = `${rotulo} <span class="price">${PRECOS[item]} 🪙</span>`;
      const menos = document.createElement("button");
      menos.type = "button"; menos.className = "btn-small"; menos.textContent = "−";
      const qtd = document.createElement("span");
      qtd.className = "qty"; qtd.textContent = rascunho.compras[item];
      const mais = document.createElement("button");
      mais.type = "button"; mais.className = "btn-small"; mais.textContent = "+";
      menos.disabled = rascunho.compras[item] <= 0;
      const sobra = (me && me.recursos ? me.recursos.ouro : 0) - custoCompras();
      mais.disabled = sobra < PRECOS[item] || (item === "hospital" && (rascunho.compras.hospital >= 1 || (me && me.hospital)));
      menos.addEventListener("click", () => { rascunho.compras[item] -= 1; ajustarAtaque(); renderOrdens(); });
      mais.addEventListener("click", () => { rascunho.compras[item] += 1; renderOrdens(); });
      el.buyGrid.append(nome, menos, qtd, mais);
    });
    const ouro = me && me.recursos ? me.recursos.ouro : 0;
    el.buyTotal.innerHTML = `Gasto: <b>${custoCompras()} 🪙</b> de ${ouro} · sobra ${ouro - custoCompras()}`;
  };

  const ajustarAtaque = () => {
    if (rascunho.ataque) rascunho.ataque.soldados = Math.min(rascunho.ataque.soldados, soldadosDisponiveis());
    if (rascunho.ataque && rascunho.ataque.soldados < 1) rascunho.ataque = null;
  };

  const renderOrdens = () => {
    const ativo = estado && estado.fase === "ordens" && estado.no_jogo;
    show(el.orderBox, ativo);
    if (!ativo) return;
    const travada = !!estado.minha_ordem;
    show(el.buyGrid, !travada); show(el.buyTotal, !travada); show(el.attackSummary, !travada);
    show(el.confirmBtn, !travada); show(el.lockedText, travada);
    show(el.clearAttackBtn, !travada && !!rascunho.ataque);
    if (travada) {
      el.lockedText.innerHTML = `✅ Ordem confirmada: ${descreverOrdem(estado.minha_ordem)}<br><span style="color:var(--muted)">Esperando os outros reinos…</span>`;
      return;
    }
    renderCompras();
    if (rascunho.ataque) {
      const t = mapa.find((m) => m.id === rascunho.ataque.alvo);
      el.attackSummary.innerHTML = `⚔️ Atacar <b>${esc(t.nome)}</b> com <b>${rascunho.ataque.soldados}</b> soldados.`;
    } else {
      el.attackSummary.innerHTML = `<span style="color:var(--muted)">Sem ataque. Toque num território tracejado do mapa para atacar.</span>`;
    }
  };

  const descreverOrdem = (ordem) => {
    if (!ordem) return "ainda decidindo…";
    const compras = Object.entries(ordem.compras || {}).map(([k, v]) => (k === "hospital" ? "🏥 hospital" : `${v} ${ICONES[k]}`));
    const partes = [];
    partes.push(compras.length ? `compra ${compras.join(", ")}` : "não compra nada");
    partes.push(ordem.ataque ? `ataca <b>${esc(ordem.ataque.nome_alvo)}</b> com ${ordem.ataque.soldados} ⚔️` : "não ataca");
    return partes.join(" e ");
  };

  // ---------------------------------------------------------------- render
  const renderStatus = () => {
    const me = eu();
    const fase = estado.fase;
    let titulo = "";
    let sub = "";
    if (fase === "lobby") {
      const n = estado.jogadores.length;
      titulo = estado.sou_anfitriao ? "Você é o anfitrião. Chame a turma ou ponha robôs e comece." : "Esperando o anfitrião começar a partida…";
      sub = `${n} reino${n === 1 ? "" : "s"} na sala (máximo ${estado.maximo_jogadores}).`;
    } else if (fase === "ordens") {
      titulo = `Turno ${estado.turno} de ${estado.turnos_maximos}`;
      if (estado.peste_neste_turno) titulo += " · 🦠 peste neste turno!";
      if (!estado.no_jogo) sub = me && me.na_partida ? "Seu reino caiu. Você está assistindo." : "Você entra na próxima partida.";
      else if (estado.minha_ordem) sub = "Ordem confirmada. Esperando os outros.";
      else sub = "Dê suas ordens: compras e, se quiser, um ataque. Ninguém vê sua ordem (a não ser quem espiar).";
    } else {
      const v = estado.vencedor ? jogadorPorId(estado.vencedor) : null;
      titulo = "Fim da partida";
      sub = estado.sou_anfitriao ? "Você pode começar outra." : "Esperando o anfitrião começar outra.";
      el.winnerText.textContent = v ? `${v.nome} governa a ilha!` : "A ilha ficou sem rei.";
      el.placarRows.innerHTML = (estado.placar || []).map((p) =>
        `<tr><td>${esc(p.nome)}${p.vivo ? "" : " ☠️"}</td><td>${p.pontos}</td><td>${p.territorios}</td><td>${p.vida}</td></tr>`).join("");
    }
    el.status.innerHTML = `${esc(titulo)}<small>${esc(sub)}</small>`;
    show(el.notice, !!estado.aviso);
    el.notice.textContent = estado.aviso || "";
    show(el.lobbyBox, fase !== "ordens");
    show(el.winnerBox, fase === "fim");
    const podeMexer = estado.sou_anfitriao && fase !== "ordens";
    show(el.startBtn, podeMexer); show(el.addBotBtn, podeMexer); show(el.delBotBtn, podeMexer);
    el.delBotBtn.disabled = !estado.jogadores.some((j) => j.bot);
  };

  const renderEu = () => {
    const me = eu();
    const ativo = me && me.na_partida && me.recursos;
    show(el.meBox, !!ativo);
    if (!ativo) return;
    const itens = [["❤️", "vida", me.vida], ...Object.keys(ICONES).map((k) => [ICONES[k], NOMES_REC[k], me.recursos[k]])];
    el.myRes.innerHTML = itens.map(([i, n, v]) => `<div>${i} ${n}<b>${v}</b></div>`).join("")
      + (me.hospital ? `<div style="grid-column:1/-1">🏥 Hospital construído: a peste tira 2 a menos</div>` : "");
  };

  const renderEspionagem = () => {
    const me = eu();
    const ativo = estado.fase === "ordens" && estado.no_jogo;
    show(el.spyBox, ativo);
    if (!ativo) return;
    el.spyButtons.innerHTML = "";
    const espiados = new Set(estado.espionados.map((e) => e.id));
    estado.jogadores.filter((j) => j.na_partida && j.vivo && j.id !== estado.meu_id).forEach((j) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn-small";
      b.textContent = espiados.has(j.id) ? `👁 ${j.nome}` : `Espiar ${j.nome} (1 📜)`;
      b.disabled = espiados.has(j.id) || !!estado.minha_ordem || !me || me.recursos.saber < 1;
      b.addEventListener("click", () => socket.emit("espiar", { alvo: j.id }));
      el.spyButtons.appendChild(b);
    });
    el.spyList.innerHTML = estado.espionados.map((e) =>
      `<div class="spy-item">👁 <b>${esc(e.nome)}</b>: ${e.ordem ? descreverOrdem(e.ordem) : "ainda decidindo…"}</div>`).join("");
  };

  const renderRelatorio = () => {
    const r = estado.relatorio;
    show(el.reportBox, !!r && estado.fase !== "lobby");
    if (!r) return;
    el.reportTitle.textContent = `O que aconteceu no turno ${r.turno}`;
    const eventos = r.eventos.length ? r.eventos : ["Turno tranquilo: ninguém lutou."];
    el.reportList.innerHTML = eventos.map((e) => `<li>${esc(e)}</li>`).join("");
  };

  const renderJogadores = () => {
    el.players.innerHTML = "";
    estado.jogadores.forEach((j) => {
      const li = document.createElement("li");
      li.className = "player" + (j.id === estado.meu_id ? " me" : "") + (j.na_partida && !j.vivo ? " dead" : "");
      const tags = [];
      if (j.anfitriao) tags.push("anfitrião");
      if (j.bot) tags.push("robô");
      if (!j.online) tags.push("ausente");
      if (estado.fase === "ordens" && j.na_partida && j.vivo) tags.push(j.pronto ? "✅ pronto" : "⏳ decidindo");
      let linha = "";
      if (j.na_partida && j.recursos) {
        linha = j.vivo
          ? `❤️ ${j.vida} · 🗺 ${j.territorios} · 🪙 ${j.recursos.ouro} · 📜 ${j.recursos.saber} · 🌿 ${j.recursos.saude} · ⚔️ ${j.recursos.soldados}${j.hospital ? " · 🏥" : ""}`
          : "☠️ fora do jogo";
      }
      li.innerHTML = `<div class="top"><span class="swatch" style="background:${j.cor || "#64748b"}"></span>`
        + `<span class="pname">${esc(j.nome)}</span><span class="tag">${esc(tags.join(" · "))}</span></div>`
        + (linha ? `<div class="pline">${linha}</div>` : "");
      el.players.appendChild(li);
    });
    const ausentes = estado.jogadores.some((j) => j.na_partida && j.vivo && !j.online);
    show(el.kickBtn, estado.sou_anfitriao && estado.fase === "ordens" && ausentes);
    show(el.leaveBtn, estado.fase === "ordens" && estado.no_jogo);
  };

  const render = () => {
    if (!estado) return;
    if (estado.fase === "ordens" && turnoDoRascunho !== estado.turno) {
      rascunho = novoRascunho();
      turnoDoRascunho = estado.turno;
    }
    if (!rascunho) rascunho = novoRascunho();
    if (rascunho.ataque && !(estado.meus_alvos || []).includes(rascunho.ataque.alvo)) rascunho.ataque = null;
    renderStatus();
    renderEu();
    renderOrdens();
    renderEspionagem();
    renderRelatorio();
    renderJogadores();
    renderInfo();
    desenharMapa();
  };

  // --------------------------------------------------------------- eventos
  const enviarNome = () => {
    const nome = el.nameInput.value.replace(/\s+/g, " ").trim().slice(0, 24);
    if (!nome) return;
    gravarLocal("ilha_nome", nome);
    socket.emit("nome", { nome });
  };
  el.nameBtn.addEventListener("click", enviarNome);
  el.nameInput.addEventListener("keydown", (ev) => { if (ev.key === "Enter") enviarNome(); });
  el.copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(linkConvite);
      el.copyBtn.textContent = "Copiado!";
    } catch (e) {
      el.copyBtn.textContent = "Copie o link ao lado";
    }
    setTimeout(() => { el.copyBtn.textContent = "Copiar convite"; }, 1800);
  });
  el.startBtn.addEventListener("click", () => socket.emit("iniciar"));
  el.addBotBtn.addEventListener("click", () => socket.emit("robo", { acao: "por" }));
  el.delBotBtn.addEventListener("click", () => socket.emit("robo", { acao: "tirar" }));
  el.kickBtn.addEventListener("click", () => socket.emit("remover_ausentes"));
  let confirmaSaida = 0;
  el.leaveBtn.addEventListener("click", () => {
    const agora = Date.now();
    if (agora - confirmaSaida < 3000) {
      socket.emit("sair");
      el.leaveBtn.textContent = "Desistir";
      return;
    }
    confirmaSaida = agora;
    el.leaveBtn.textContent = "Toque de novo para desistir";
    setTimeout(() => { el.leaveBtn.textContent = "Desistir"; }, 3000);
  });
  el.attackBtn.addEventListener("click", () => {
    const n = parseInt(el.attackN.value, 10);
    const max = soldadosDisponiveis();
    if (!Number.isFinite(n) || n < 1 || n > max) {
      el.error.textContent = `Envie de 1 a ${max} soldados (compre mais com ouro, se precisar).`;
      return;
    }
    el.error.textContent = "";
    rascunho.ataque = { alvo: selecionado, soldados: n };
    render();
  });
  el.clearAttackBtn.addEventListener("click", () => { rascunho.ataque = null; render(); });
  el.confirmBtn.addEventListener("click", () => {
    const compras = {};
    Object.entries(rascunho.compras).forEach(([k, v]) => { if (v) compras[k] = v; });
    el.error.textContent = "";
    socket.emit("ordem", { compras, ataque: rascunho.ataque });
  });

  socket.on("mapa", (dados) => { mapa = dados.territorios; render(); desenharMapa(); });
  socket.on("estado", (novo) => {
    estado = novo;
    el.error.textContent = "";
    render();
  });
  socket.on("erro", (dados) => { el.error.textContent = (dados && dados.mensagem) || "Algo deu errado."; });
  socket.on("connect_error", () => { el.status.textContent = "Sem conexão com o servidor. Tentando de novo…"; });
  socket.on("disconnect", () => { el.status.textContent = "Conexão perdida. Reconectando…"; });
})();
