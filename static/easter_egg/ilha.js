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
    "infoText", "allocRow", "allocLabel", "allocMinus", "allocNum", "allocPlus", "allocMax", "meBox", "medalSlots",
    "medalText", "vikingBox", "vikingList", "seaBtns", "myRes", "orderBox", "armyLine", "buyGrid", "buyTotal", "mural", "spreadBtn",
    "confirmBtn", "lockedText", "spyBox", "spyButtons", "spyList", "reportBox", "reportTitle", "reportList",
    "players", "kickBtn", "leaveBtn", "replayBtn",
    "mapPanel", "hud", "mapStage", "infoClose", "infoMore", "allocHint", "actBar", "actFree", "actWarn",
    "mapError", "cfgRow", "cfgMinus", "cfgNum", "cfgPlus", "cfgPresets", "spyIntro",
  ].forEach((id) => { el[id] = $(id); });

  el.inviteLink.textContent = linkConvite;
  el.nameInput.value = nomeSalvo;
  const show = (node, visible) => node.classList.toggle("hidden", !visible);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const ICONES = { ouro: "🪙", saber: "📜", soldados: "⚔️" };
  // "saber" é o pergaminho do espião: há um só na ilha.
  const NOMES_REC = { ouro: "ouro", saber: "pergaminho", soldados: "guerreiros" };
  // Neutros em tom de pergaminho: a cor forte fica só para os reinos.
  const COR_NEUTRA = "#e7dcc0";
  const COR_COROA_NEUTRA = "#f5e3a3";
  const PRECOS = { soldados: 2 };
  const COMPRAS = [["soldados", "⚔️"]];
  const MULT = (m) => (m >= 3 ? 3 : m >= 2 ? 2 : 1);

  if (typeof window.io !== "function") {
    el.status.textContent = "Não foi possível carregar a conexão em tempo real. Recarregue a página.";
    return;
  }
  const socket = window.io("/ilha", { query: { sala, jogador: token, nome: nomeSalvo } });

  let mapa = null;
  let estado = null;
  let selecionado = null;
  let rascunho = null;
  let turnoDoRascunho = null;
  let ultimoRelatorioAnimado = null;
  let animando = false;

  const novoRascunho = () => ({ compras: { soldados: 0 }, defesa: {}, ataques: {} });
  // Mostra o erro em cima (lobby) e embaixo do mapa (durante a partida).
  const setErro = (msg) => { el.error.textContent = msg || ""; el.mapError.textContent = msg || ""; };

  // ------------------------------------------------------------------ util
  const jogadorPorId = (id) => (estado ? estado.jogadores.find((j) => j.id === id) : null);
  const eu = () => (estado ? jogadorPorId(estado.meu_id) : null);
  const dinDe = (tid) => (estado && estado.mapa ? estado.mapa.find((m) => m.id === tid) || null : null);
  const terr = (tid) => (mapa ? mapa.find((m) => m.id === tid) : null);
  const meuTerritorio = (tid) => { const d = dinDe(tid); return !!(d && estado && d.dono === estado.meu_id); };
  // Território de guerreiros rende o número do turno; no lobby ainda não há turno.
  const producaoSoldados = () => (estado && estado.producao_soldados ? estado.producao_soldados : null);
  const producaoTexto = (p) => Object.entries(p).map(([k, v]) => {
    if (k !== "soldados") return `${ICONES[k]} +${v}`;
    const n = producaoSoldados();
    return n ? `${ICONES[k]} +${n}` : `${ICONES[k]} + nº do turno`;
  }).join(" ") || "nada";
  const baseDe = (id) => { const j = jogadorPorId(id); return j ? j.base : null; };
  const minhaBase = () => (estado && estado.no_jogo ? baseDe(estado.meu_id) : null);
  const vikingsEm = (tid) => (estado && estado.vikings ? estado.vikings.find((v) => v.alvo === tid) : null);
  const custoCompras = () => Object.entries(rascunho.compras).reduce((s, [k, v]) => s + v * PRECOS[k], 0);
  const exercito = () => { const me = eu(); return me && me.recursos ? me.recursos.soldados + rascunho.compras.soldados : 0; };
  const usados = () => Object.values(rascunho.defesa).reduce((a, b) => a + b, 0)
    + Object.values(rascunho.ataques).reduce((a, b) => a + b, 0);
  const sobra = () => exercito() - usados();
  const defesaDoAlvo = (tid) => {
    const d = dinDe(tid);
    if (!d) return 0;
    return d.dono ? (d.guarnicao || 0) : d.defesa;
  };
  const rotulo = (tid) => { const t = terr(tid); return t ? `${tid} · ${t.nome}` : tid; };

  // ----------------------------------------------------------------- mapa
  const SVGNS = "http://www.w3.org/2000/svg";
  const S = 44;
  const W = 250, H = 232;
  const MAR_FORMA = {
    20: [[-W, -H], [W, -H], [0, 0]], 21: [[W, -H], [W, H], [0, 0]],
    22: [[W, H], [-W, H], [0, 0]], 23: [[-W, H], [-W, -H], [0, 0]],
  };
  // Cada mar tem um navio grande e fácil de tocar.
  const MAR_ROTULO = { 20: [0, -204], 21: [221, -6], 22: [0, 204], 23: [-221, -6] };
  const centroDe = (tid) => {
    const t = terr(tid);
    if (!t) return [0, 0];
    if (t.tipo === "mar") return MAR_ROTULO[tid];
    return [S * Math.sqrt(3) * (t.q + t.r / 2), S * 1.5 * t.r];
  };
  const hexPontos = (cx, cy, s) => {
    const pts = [];
    for (let i = 0; i < 6; i += 1) {
      const a = (Math.PI / 180) * (60 * i - 30);
      pts.push(`${(cx + s * Math.cos(a)).toFixed(1)},${(cy + s * Math.sin(a)).toFixed(1)}`);
    }
    return pts.join(" ");
  };
  const no = (tag, attrs, pai) => {
    const n = document.createElementNS(SVGNS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    if (pai) pai.appendChild(n);
    return n;
  };
  let camadaAnimacao = null;

  const emOrdens = () => estado && estado.fase === "ordens" && estado.no_jogo && !estado.minha_ordem;

  const desenharMapa = () => {
    if (!mapa) return;
    const svg = el.mapa;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const alvos = new Set(estado && estado.meus_alvos ? estado.meus_alvos : []);
    const grupoMar = no("g", {}, svg);
    const grupoAreia = no("g", {}, svg);
    const grupoTerra = no("g", {}, svg);
    const grupoNavios = no("g", {}, svg);
    const grupoVikings = no("g", {}, svg);
    const rascunhoAtivo = emOrdens() && rascunho;

    mapa.forEach((t) => {
      const din = dinDe(t.id);
      const dono = din && din.dono ? jogadorPorId(din.dono) : null;
      const meu = dono && dono.id === estado.meu_id;
      const classes = ["terr"];
      if (din && din.base && din.base === estado.meu_id) classes.push("base-minha");
      if (alvos.has(t.id)) classes.push("alvo");
      if (selecionado === t.id) classes.push("selecionado");
      if (rascunhoAtivo && rascunho.ataques[t.id]) classes.push("atacado");
      // Guerreiros a mostrar: no seu reino, o que você está alocando agora.
      let guarda = null;
      if (dono) guarda = meu && rascunhoAtivo ? (rascunho.defesa[t.id] || 0) : din.guarnicao;
      const ataque = rascunhoAtivo ? rascunho.ataques[t.id] : null;

      if (t.tipo === "mar") {
        // O destaque (alvo, ataque, seleção) fica no navio; o mar só pinta a cor do dono.
        const g = no("g", { class: "terr", "data-id": t.id }, grupoMar);
        no("polygon", {
          class: "sea",
          points: MAR_FORMA[t.id].map((p) => p.join(",")).join(" "),
          fill: dono ? dono.cor : "#0e5f7a",
          "fill-opacity": dono ? 0.45 : 0.55,
        }, g);
        const [x, y] = MAR_ROTULO[t.id];
        const navio = no("g", { class: classes.join(" ") + " ship", "data-id": t.id }, grupoNavios);
        no("circle", { class: "ship-hit", cx: x, cy: y, r: 24, fill: dono ? dono.cor : "#0b4f66" }, navio);
        no("text", { class: "t-ship", x, y: y - 3 }, navio).textContent = "⛵";
        no("text", { class: "t-ship-n", x, y: y + 13 }, navio).textContent = t.id;
        let info = "";
        if (din && din.defesa != null) info = `🛡${din.defesa}`;
        if (guarda != null) info = `💂${guarda}`;
        if (info) no("text", { class: "t-sea", x, y: y + (y < 0 ? 36 : -34) }, navio).textContent = info;
        if (ataque) {
          no("circle", { cx: x + 22, cy: y - 20, r: 13, class: "atk-badge" }, navio);
          no("text", { class: "t-atk-n", x: x + 22, y: y - 20 }, navio).textContent = `⚔${ataque}`;
        }
        navio.addEventListener("click", () => selecionar(t.id));
        g.addEventListener("click", () => selecionar(t.id));
        return;
      }
      const [cx, cy] = centroDe(t.id);
      no("polygon", { points: hexPontos(cx, cy, S + 7), fill: "#d6c08a" }, grupoAreia);
      const g = no("g", { class: classes.join(" "), "data-id": t.id }, grupoTerra);
      const chaves = Object.keys(t.producao);
      const principal = chaves.length === 1 ? chaves[0] : null;
      const coroa = chaves.length > 1;
      const fill = dono ? dono.cor : (coroa ? COR_COROA_NEUTRA : COR_NEUTRA);
      no("polygon", { class: "hex", points: hexPontos(cx, cy, S - 1), fill }, g);
      no("text", { class: "t-num", x: cx, y: cy - 25 }, g).textContent = t.id;
      no("text", { class: "t-icon", x: cx, y: cy - 5 }, g).textContent = coroa ? "👑" : (principal ? ICONES[principal] : "🏅");
      if (coroa) no("text", { class: "t-medal", x: cx + 22, y: cy - 4 }, g).textContent = "🏅";
      if (din && din.defesa != null) {
        no("text", { class: "t-def", x: cx, y: cy + 18 }, g).textContent = `🛡${din.defesa}`;
      } else if (guarda != null) {
        no("text", { class: "t-def t-guard", x: cx, y: cy + 18 }, g).textContent = `💂${guarda}`;
      }
      if (din && din.base) no("text", { class: "t-base", x: cx + 25, y: cy + 13 }, g).textContent = "🏰";
      if (din && din.pergaminho) no("text", { class: "t-scroll", x: cx - 25, y: cy + 13 }, g).textContent = "📜";
      if (ataque) {
        no("circle", { cx: cx + 26, cy: cy - 22, r: 13, class: "atk-badge" }, g);
        no("text", { class: "t-atk-n", x: cx + 26, y: cy - 22 }, g).textContent = `⚔${ataque}`;
      }
      g.addEventListener("click", () => selecionar(t.id));
    });
    // Vikings anunciados: machado com o número sobre o alvo.
    ((estado && estado.vikings) || []).forEach((v) => {
      const [x, y] = centroDe(v.alvo);
      const dx = terr(v.alvo).tipo === "mar" ? -24 : -26;
      no("circle", { cx: x + dx, cy: y - 20, r: 16, class: "viking-badge" }, grupoVikings);
      no("text", { class: "t-viking", x: x + dx, y: y - 20 }, grupoVikings).textContent = `🪓${v.vikings}`;
    });
    camadaAnimacao = no("g", { class: "anim" }, svg);
  };

  // Tocar de novo no mesmo território fecha o pop-up.
  const selecionar = (tid) => {
    selecionado = selecionado === tid ? null : tid;
    renderInfo();
    renderMares();
    if (!animando) desenharMapa();
  };
  const fecharPopup = () => { if (selecionado) selecionar(selecionado); };

  // O pop-up fica na metade do mapa oposta ao território tocado, para não cobri-lo.
  const posicionarPopup = () => {
    if (!selecionado || el.infoBox.classList.contains("hidden")) return;
    const palco = el.mapStage.getBoundingClientRect();
    const tela = el.mapa.getBoundingClientRect();
    if (!palco.height || !tela.height) return;
    const escala = tela.height / 464;
    const [, cy] = centroDe(selecionado);
    const ty = tela.top - palco.top + (cy + 232) * escala;
    const raio = ((terr(selecionado) || {}).tipo === "mar" ? 30 : 46) * escala + 4;
    const acima = ty - raio;
    const abaixo = palco.height - ty - raio;
    const emCima = acima > abaixo;
    el.infoBox.classList.toggle("pop--top", emCima);
    el.infoBox.classList.toggle("pop--bottom", !emCima);
    el.infoBox.style.maxHeight = `${Math.max(150, Math.floor(emCima ? acima : abaixo) - 8)}px`;
  };

  // ---------------------------------------------------- painel do território
  let modoAloc = null; // "defesa" ou "ataque"

  const renderInfo = () => {
    if (!mapa || !selecionado) { show(el.infoBox, false); return; }
    const t = terr(selecionado);
    const din = dinDe(t.id);
    const dono = din && din.dono ? jogadorPorId(din.dono) : null;
    const meu = !!(dono && estado && dono.id === estado.meu_id);
    el.infoTitle.textContent = `${t.tipo === "mar" ? "🌊 " : ""}${t.id} · ${t.nome}`;
    // Linha principal: de quem é e quantos guerreiros tem agora.
    let html = "";
    if (dono) {
      const guarda = meu && emOrdens() && rascunho ? (rascunho.defesa[t.id] || 0) : din.guarnicao;
      html += meu
        ? `<b>Seu</b> · 💂 <b>${guarda}</b> defendendo${emOrdens() && guarda !== din.guarnicao ? ` (estava ${din.guarnicao})` : ""}`
        : `<b style="color:${dono.cor}">${esc(dono.nome)}</b> · 💂 <b>${din.guarnicao}</b> guardando agora`;
    } else if (estado && estado.fase !== "lobby") {
      html += `Neutro · 🛡 defesa <b>${din ? din.defesa : t.defesa}</b>`;
    } else {
      html += `Defesa inicial 🛡 <b>${t.defesa}</b>`;
    }
    html += ` · rende <b>${producaoTexto(t.producao)}</b>`;
    const extras = [];
    if (din && din.base) {
      const donoBase = jogadorPorId(din.base);
      if (din.base === (estado && estado.meu_id)) extras.push(`<b style="color:#fde68a">🏰 Sua base: se ela cair, você está fora da partida.</b>`);
      else if (donoBase) extras.push(`🏰 Base de <b style="color:${donoBase.cor}">${esc(donoBase.nome)}</b>: tomando, ${esc(donoBase.nome)} está fora.`);
    }
    if (din && din.pergaminho) extras.push("📜 Aqui está o único pergaminho do espião: quem conquistar pode espiar um reino uma vez.");
    if (t.medalha) extras.push("🏅 Medalha: com 2 seus recrutas dobram, com 3 ou mais triplicam.");
    if (t.tipo === "mar") {
      const costas = t.vizinhos.filter((v) => terr(v) && terr(v).tipo === "terra");
      extras.push(`⛵ Quem domina este mar ataca qualquer costa dele: ${costas.join(", ")}.`);
    }
    const vk = vikingsEm(t.id);
    if (vk) {
      const alvoDono = jogadorPorId(vk.dono);
      html += `<br><b style="color:#fca5a5">🪓 ${vk.vikings} vikings atacam aqui no fim do turno</b> (vêm do ${esc(rotulo(vk.origem))}): deixe ${vk.vikings} ou mais defendendo.${alvoDono && alvoDono.id !== estado.meu_id ? ` Alvo de ${esc(alvoDono.nome)}.` : ""}`;
    }

    modoAloc = null;
    if (emOrdens()) {
      if (meuTerritorio(t.id)) modoAloc = "defesa";
      else if (estado.meus_alvos.includes(t.id)) modoAloc = "ataque";
      else if (!meu) extras.unshift(`<span style="color:var(--muted)">Não faz fronteira com você: ainda não dá para atacar.</span>`);
    }
    if (t.medalha === false && t.producao.soldados && estado && estado.fase === "ordens") {
      extras.push(`⚔️ Território de guerreiros: rende o número do turno (${producaoSoldados()} agora, ${producaoSoldados() + 1} no próximo).`);
    }
    if (modoAloc === "ataque" && dono) extras.unshift("O dono também está posicionando a defesa neste turno.");
    el.infoText.innerHTML = html;
    el.infoMore.innerHTML = extras.join("<br>");
    show(el.infoMore, extras.length > 0);
    show(el.allocRow, !!modoAloc);
    show(el.allocHint, !!modoAloc);
    if (modoAloc) {
      const atual = modoAloc === "defesa" ? (rascunho.defesa[t.id] || 0) : (rascunho.ataques[t.id] || 0);
      el.allocLabel.textContent = modoAloc === "defesa" ? "💂 Defender" : "⚔️ Atacar";
      el.allocNum.textContent = atual;
      el.allocMinus.disabled = atual <= 0;
      el.allocPlus.disabled = sobra() <= 0;
      el.allocMax.textContent = modoAloc === "defesa" ? "+ livres" : `Com ${defesaDoAlvo(t.id) + 1}`;
      el.allocMax.disabled = sobra() <= 0;
      el.allocHint.innerHTML = modoAloc === "ataque"
        ? `Para tomar: <b>${defesaDoAlvo(t.id) + 1}</b> ou mais (empate fica com quem defende) · livres ${sobra()} de ${exercito()}`
        : `Livres: ${sobra()} de ${exercito()} guerreiros.`;
    }
    show(el.infoBox, true);
    posicionarPopup();
  };

  const mudarAloc = (delta) => {
    if (!modoAloc || !selecionado) return;
    const tabela = modoAloc === "defesa" ? rascunho.defesa : rascunho.ataques;
    const atual = tabela[selecionado] || 0;
    let novo = Math.max(0, atual + delta);
    if (delta > 0) novo = Math.min(novo, atual + sobra());
    if (novo) tabela[selecionado] = novo; else delete tabela[selecionado];
    setErro("");
    render();
  };
  el.allocMinus.addEventListener("click", () => mudarAloc(-1));
  el.allocPlus.addEventListener("click", () => mudarAloc(1));
  el.allocMax.addEventListener("click", () => {
    if (!modoAloc || !selecionado) return;
    if (modoAloc === "defesa") { mudarAloc(sobra()); return; }
    const alvo = defesaDoAlvo(selecionado) + 1;
    const atual = rascunho.ataques[selecionado] || 0;
    const novo = Math.min(alvo, atual + sobra());
    if (novo < alvo) setErro(`Faltam guerreiros: para vencer são ${alvo} e você só tem ${novo} livres aqui.`);
    rascunho.ataques[selecionado] = novo;
    render();
  });

  // ---------------------------------------------------------------- ordens
  const renderCompras = () => {
    const me = eu();
    el.buyGrid.innerHTML = "";
    COMPRAS.forEach(([item, nomeItem]) => {
      const nome = document.createElement("span");
      nome.innerHTML = `🛒 ${nomeItem} <span class="price">${PRECOS[item]}🪙</span>`;
      const menos = document.createElement("button");
      menos.type = "button"; menos.className = "btn-small"; menos.textContent = "−";
      const qtd = document.createElement("span");
      qtd.className = "qty"; qtd.textContent = rascunho.compras[item];
      const mais = document.createElement("button");
      mais.type = "button"; mais.className = "btn-small"; mais.textContent = "+";
      const restaOuro = (me && me.recursos ? me.recursos.ouro : 0) - custoCompras();
      // Tirar um guerreiro comprado que já está alocado deixaria a conta negativa.
      menos.disabled = rascunho.compras[item] <= 0 || (item === "soldados" && sobra() <= 0);
      mais.disabled = restaOuro < PRECOS[item];
      menos.addEventListener("click", () => { rascunho.compras[item] -= 1; render(); });
      mais.addEventListener("click", () => { rascunho.compras[item] += 1; render(); });
      el.buyGrid.append(nome, menos, qtd, mais);
    });
    const ouro = me && me.recursos ? me.recursos.ouro : 0;
    el.buyTotal.innerHTML = `🪙 sobra <b>${ouro - custoCompras()}</b> de ${ouro}`;
  };

  const linhaMural = (icone, texto, tipo, tid) =>
    `<li><span>${icone} ${texto}</span>${tipo ? `<button type="button" class="btn-small mural-x" data-tipo="${tipo}" data-id="${tid}" aria-label="Tirar">✕</button>` : ""}</li>`;

  const renderMural = () => {
    const linhas = [];
    Object.keys(rascunho.defesa).sort((a, b) => a - b).forEach((tid) => {
      linhas.push(linhaMural("💂", `<b>${rascunho.defesa[tid]}</b> defendendo o <b>${esc(rotulo(tid))}</b>`, "defesa", tid));
    });
    Object.keys(rascunho.ataques).sort((a, b) => a - b).forEach((tid) => {
      const n = rascunho.ataques[tid];
      const def = defesaDoAlvo(tid);
      const aviso = n > def ? "" : ` <span class="warn-inline">(defesa atual ${def}: assim perde)</span>`;
      linhas.push(linhaMural("⚔️", `<b>${n}</b> atacando o <b>${esc(rotulo(tid))}</b>${aviso}`, "ataque", tid));
    });
    Object.entries(rascunho.compras).forEach(([k, v]) => {
      if (v) linhas.push(linhaMural("🛒", `compra de ${v} ${NOMES_REC[k]}`, null, null));
    });
    (estado.vikings || []).filter((v) => v.dono === estado.meu_id).forEach((v) => {
      const def = rascunho.defesa[v.alvo] || 0;
      linhas.push(def >= v.vikings
        ? `<li><span>🪓 ${v.vikings} vikings no <b>${esc(rotulo(v.alvo))}</b>: ${def} defendendo, segura ✅</span></li>`
        : `<li class="mural-free"><span>🪓 ${v.vikings} vikings vêm no <b>${esc(rotulo(v.alvo))}</b> e só ${def} defendem: ponha ${v.vikings} ou mais.</span></li>`);
    });
    const base = minhaBase();
    if (base && meuTerritorio(base) && !(rascunho.defesa[base] > 0)) {
      linhas.push(`<li class="mural-free"><span>🏰 Sua base, o <b>${esc(rotulo(base))}</b>, está sem ninguém: se cair, você está fora.</span></li>`);
    }
    const s = sobra();
    if (s > 0) linhas.push(`<li class="mural-free"><span>⚠️ <b>${s}</b> guerreiro${s > 1 ? "s" : ""} sem lugar: não defende${s > 1 ? "m" : ""} nada. Toque num território seu para posicionar.</span></li>`);
    if (!linhas.length) linhas.push(`<li class="mural-free"><span>Nada marcado ainda.</span></li>`);
    el.mural.innerHTML = linhas.join("");
    el.mural.querySelectorAll(".mural-x").forEach((b) => b.addEventListener("click", () => {
      const tabela = b.dataset.tipo === "defesa" ? rascunho.defesa : rascunho.ataques;
      delete tabela[b.dataset.id];
      render();
    }));
    el.armyLine.innerHTML = `Exército: <b>${exercito()}</b> guerreiros · posicionados <b>${usados()}</b> · livres <b>${s}</b>`;
    el.spreadBtn.disabled = s <= 0;
  };

  // Aviso mais importante do turno, na barra embaixo do mapa.
  const avisoDoTurno = () => {
    const base = minhaBase();
    if (base && meuTerritorio(base) && !(rascunho.defesa[base] > 0)) return `🏰 Sua base (${base}) está sem defesa: se cair, você está fora.`;
    const vk = (estado.vikings || []).find((v) => v.dono === estado.meu_id && (rascunho.defesa[v.alvo] || 0) < v.vikings);
    if (vk) return `🪓 ${vk.vikings} vikings vêm no ${vk.alvo} e só ${rascunho.defesa[vk.alvo] || 0} defendem.`;
    const s = sobra();
    if (s > 0) return `⚠️ ${s} guerreiro${s > 1 ? "s" : ""} sem lugar: toque num território seu para posicionar.`;
    return "";
  };

  const renderOrdens = () => {
    const ativo = estado && estado.fase === "ordens" && estado.no_jogo;
    show(el.orderBox, ativo);
    show(el.actBar, ativo);
    if (!ativo) return;
    const travada = !!estado.minha_ordem;
    [el.buyGrid, el.buyTotal, el.confirmBtn, el.spreadBtn, el.armyLine, el.actFree].forEach((n) => show(n, !travada));
    show(el.lockedText, travada);
    if (travada) {
      el.mural.innerHTML = descreverOrdem(estado.minha_ordem, true);
      el.lockedText.innerHTML = `✅ Ordem confirmada. Esperando os outros reinos…`;
      show(el.actWarn, false);
      return;
    }
    renderCompras();
    renderMural();
    el.actFree.innerHTML = `⚔️ livres <b>${sobra()}</b>/${exercito()}`;
    const aviso = avisoDoTurno();
    el.actWarn.textContent = aviso;
    show(el.actWarn, !!aviso);
  };

  const descreverOrdem = (ordem, comoLista) => {
    if (!ordem) return "ainda decidindo…";
    const itens = [];
    Object.keys(ordem.defesa || {}).sort((a, b) => a - b).forEach((tid) => itens.push(`💂 ${ordem.defesa[tid]} defendendo o ${esc(rotulo(tid))}`));
    (ordem.ataques || []).forEach((a) => itens.push(`⚔️ ${a.soldados} atacando o ${esc(rotulo(a.alvo))}`));
    Object.entries(ordem.compras || {}).forEach(([k, v]) => itens.push(`🛒 ${v} ${NOMES_REC[k] || k}`));
    if (!itens.length) itens.push("não fez nada");
    return comoLista ? itens.map((i) => `<li>${i}</li>`).join("") : itens.join(" · ");
  };

  // ------------------------------------------------------------------ placar
  const renderHud = () => {
    const ativo = estado && estado.fase === "ordens";
    show(el.hud, !!ativo);
    if (!ativo) return;
    const me = eu();
    const chips = [`<span class="chip">Turno <b>${estado.turno}</b>/${estado.turnos_maximos}</span>`];
    if (estado.no_jogo && me && me.recursos) {
      const travada = !!estado.minha_ordem;
      const ouro = me.recursos.ouro - (travada ? 0 : custoCompras());
      chips.push(`<span class="chip">🪙 <b>${ouro}</b></span>`);
      chips.push(`<span class="chip">⚔️ <b>${travada ? me.recursos.soldados : exercito()}</b>${travada ? "" : ` · livres <b>${sobra()}</b>`}</span>`);
      const m = me.medalhas || 0;
      chips.push(`<span class="chip">🏅 <b>${m}</b>${MULT(m) > 1 ? ` ×${MULT(m)}` : ""}</span>`);
      const base = minhaBase();
      if (base) {
        const def = travada || !rascunho ? (dinDe(base) || {}).guarnicao || 0 : (rascunho.defesa[base] || 0);
        chips.push(`<button type="button" class="chip${def ? "" : " chip-warn"}" data-sel="${base}">🏰 base ${base} · 💂${def}</button>`);
      }
      (estado.vikings || []).filter((v) => v.dono === estado.meu_id).forEach((v) => {
        chips.push(`<button type="button" class="chip chip-warn" data-sel="${v.alvo}">🪓 ${v.vikings} no ${v.alvo}</button>`);
      });
    }
    const dono = estado.jogadores.find((j) => j.na_partida && j.vivo && j.recursos && j.recursos.saber > 0);
    if (estado.pergaminho) chips.push(`<button type="button" class="chip chip-gold" data-sel="${estado.pergaminho}">📜 no ${estado.pergaminho}</button>`);
    else if (dono) chips.push(`<span class="chip chip-gold">📜 ${dono.id === estado.meu_id ? "é seu!" : `com ${esc(dono.nome)}`}</span>`);
    el.hud.innerHTML = chips.join("");
    el.hud.querySelectorAll("[data-sel]").forEach((b) => b.addEventListener("click", () => {
      if (selecionado !== b.dataset.sel) selecionar(b.dataset.sel);
    }));
  };

  // ---------------------------------------------------------------- render
  const medalhasTexto = (j) => (j.medalhas ? `🏅 ${j.medalhas}${j.multiplicador > 1 ? ` (×${j.multiplicador})` : ""}` : "🏅 0");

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
      const meusVikings = (estado.vikings || []).filter((v) => v.dono === estado.meu_id);
      if (meusVikings.length) titulo += ` · 🪓 ${meusVikings[0].vikings} vikings vêm no ${meusVikings[0].alvo}!`;
      else if (estado.turno === estado.vikings_a_partir_do_turno - 1) titulo += " · 🪓 vikings a partir do próximo turno";
      if (!estado.no_jogo) sub = me && me.na_partida ? "Seu reino caiu. Você está assistindo." : "Você entra na próxima partida.";
      else if (estado.minha_ordem) sub = "Ordem confirmada. Esperando os outros.";
      else sub = "Toque nos seus territórios para posicionar a defesa e nos tracejados para atacar. Pode atacar vários de uma vez.";
    } else {
      const v = estado.vencedor ? jogadorPorId(estado.vencedor) : null;
      titulo = "Fim da partida";
      sub = estado.sou_anfitriao ? "Você pode começar outra." : "Esperando o anfitrião começar outra.";
      el.winnerText.textContent = v ? `${v.nome} governa a ilha!` : "A ilha ficou sem rei.";
      el.placarRows.innerHTML = (estado.placar || []).map((p) =>
        `<tr><td>${esc(p.nome)}${p.vivo ? "" : " ☠️"}</td><td>${p.pontos}</td><td>${p.territorios}</td><td>${p.medalhas}</td></tr>`).join("");
    }
    el.status.innerHTML = `${esc(titulo)}<small>${esc(sub)}</small>`;
    show(el.notice, !!estado.aviso);
    el.notice.textContent = estado.aviso || "";
    show(el.lobbyBox, fase !== "ordens");
    show(el.winnerBox, fase === "fim");
    const podeMexer = estado.sou_anfitriao && fase !== "ordens";
    show(el.startBtn, podeMexer); show(el.addBotBtn, podeMexer); show(el.delBotBtn, podeMexer);
    el.delBotBtn.disabled = !estado.jogadores.some((j) => j.bot);
    renderConfig(podeMexer);
    document.body.classList.toggle("em-jogo", fase === "ordens");
  };

  // Guerreiros iniciais: o anfitrião escolhe; os outros só veem.
  let cfgPendente = null;
  const cfgAtual = () => (cfgPendente != null ? cfgPendente : ((estado && estado.config && estado.config.soldados_iniciais) || 3));
  const cfgLimites = () => [(estado && estado.soldados_iniciais_min) || 1, (estado && estado.soldados_iniciais_max) || 30];
  const renderConfig = (podeMexer) => {
    if (estado && estado.config && cfgPendente === estado.config.soldados_iniciais) cfgPendente = null;
    const n = cfgAtual();
    const [min, max] = cfgLimites();
    el.cfgNum.textContent = n;
    show(el.cfgMinus, podeMexer); show(el.cfgPlus, podeMexer); show(el.cfgPresets, podeMexer);
    el.cfgMinus.disabled = n <= min;
    el.cfgPlus.disabled = n >= max;
    el.cfgPresets.querySelectorAll("button").forEach((b) => b.classList.toggle("sea-btn--on", Number(b.dataset.n) === n));
  };
  const mudarConfig = (n) => {
    const [min, max] = cfgLimites();
    const novo = Math.max(min, Math.min(max, n));
    cfgPendente = novo;
    el.cfgNum.textContent = novo;
    socket.emit("config", { soldados_iniciais: novo });
    renderConfig(true);
  };
  [3, 5, 10, 20].forEach((n) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn-small"; b.textContent = n; b.dataset.n = n;
    b.addEventListener("click", () => mudarConfig(n));
    el.cfgPresets.appendChild(b);
  });
  el.cfgMinus.addEventListener("click", () => mudarConfig(cfgAtual() - 1));
  el.cfgPlus.addEventListener("click", () => mudarConfig(cfgAtual() + 1));

  const renderEu = () => {
    const me = eu();
    const ativo = me && me.na_partida && me.recursos;
    show(el.meBox, !!ativo);
    if (!ativo) return;
    const m = me.medalhas || 0;
    el.medalSlots.innerHTML = [0, 1, 2].map((i) => `<span class="medal${i < m ? " on" : ""}">🏅</span>`).join("")
      + (m > 3 ? `<span class="medal on">+${m - 3}</span>` : "");
    const mult = MULT(m);
    el.medalText.textContent = mult > 1
      ? `${m} medalhas: seus recrutas valem ×${mult} por turno.`
      : (m === 1 ? "1 medalha. Com 2, seus recrutas dobram; com 3, triplicam." : "Nenhuma medalha. Domine territórios 🏅: com 2 os recrutas dobram, com 3 triplicam.");
    const itens = Object.keys(ICONES).map((k) => [ICONES[k], NOMES_REC[k], me.recursos[k]]);
    el.myRes.innerHTML = itens.map(([i, n, v]) => `<div>${i} ${n}<b>${v}</b></div>`).join("");
  };

  const renderEspionagem = () => {
    const me = eu();
    const temPergaminho = !!(me && me.recursos && me.recursos.saber > 0);
    // Só aparece para quem tem o pergaminho (ou já espiou neste turno).
    const ativo = estado.fase === "ordens" && estado.no_jogo
      && ((temPergaminho && !estado.minha_ordem) || estado.espionados.length > 0);
    show(el.spyBox, ativo);
    if (!ativo) return;
    show(el.spyIntro, temPergaminho);
    el.spyButtons.innerHTML = "";
    const espiados = new Set(estado.espionados.map((e) => e.id));
    estado.jogadores.filter((j) => j.na_partida && j.vivo && j.id !== estado.meu_id).forEach((j) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn-small";
      b.textContent = espiados.has(j.id) ? `👁 ${j.nome}` : `👁 Espiar ${j.nome}`;
      b.disabled = espiados.has(j.id) || !!estado.minha_ordem || !temPergaminho;
      show(b, temPergaminho || espiados.has(j.id));
      b.addEventListener("click", () => socket.emit("espiar", { alvo: j.id }));
      el.spyButtons.appendChild(b);
    });
    el.spyList.innerHTML = estado.espionados.map((e) =>
      `<div class="spy-item">👁 <b>${esc(e.nome)}</b>: ${e.ordem ? descreverOrdem(e.ordem) : "ainda decidindo…"}</div>`).join("");
  };

  const renderVikings = () => {
    const lista = (estado && estado.fase === "ordens" && estado.vikings) || [];
    show(el.vikingBox, lista.length > 0);
    el.vikingList.innerHTML = lista.map((v) => {
      const dono = jogadorPorId(v.dono);
      const meu = v.dono === estado.meu_id;
      return `<li class="${meu ? "mine" : ""}">🪓 <b>${v.vikings}</b> vikings saem do ${esc(rotulo(v.origem))} e atacam o <b>${esc(rotulo(v.alvo))}</b>${dono ? ` de ${esc(meu ? "você" : dono.nome)}` : ""}.</li>`;
    }).join("");
  };

  const renderMares = () => {
    if (!mapa) return;
    el.seaBtns.innerHTML = "";
    mapa.filter((t) => t.tipo === "mar").forEach((t) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn-small sea-btn";
      const d = dinDe(t.id);
      const dono = d && d.dono ? jogadorPorId(d.dono) : null;
      const alvo = estado && (estado.meus_alvos || []).includes(t.id);
      b.textContent = `⛵ ${t.id} ${t.nome.replace("Mar do ", "")}${alvo ? " ⚔" : ""}`;
      if (dono) b.style.boxShadow = `inset 0 0 0 2px ${dono.cor}`;
      if (selecionado === t.id) b.classList.add("sea-btn--on");
      b.addEventListener("click", () => selecionar(t.id));
      el.seaBtns.appendChild(b);
    });
  };

  const renderRelatorio = () => {
    const r = estado.relatorio;
    show(el.reportBox, !!r && estado.fase !== "lobby");
    if (!r) return;
    el.reportTitle.textContent = `O que aconteceu no turno ${r.turno}`;
    const eventos = r.eventos.length ? r.eventos : ["Turno tranquilo: ninguém lutou."];
    // Os ataques do próprio jogador vêm primeiro e destacados.
    const me = eu();
    const meus = me ? eventos.filter((e) => e.includes(me.nome)) : [];
    const outros = eventos.filter((e) => !meus.includes(e));
    el.reportList.innerHTML = meus.map((e) => `<li class="mine">${esc(e)}</li>`).join("")
      + outros.map((e) => `<li>${esc(e)}</li>`).join("");
    show(el.replayBtn, (r.batalhas || []).length > 0);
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
          ? `${medalhasTexto(j)} · 🗺 ${j.territorios} · ⚔️ ${j.recursos.soldados} · 🪙 ${j.recursos.ouro}${j.base ? ` · 🏰 ${j.base}` : ""}${j.recursos.saber ? " · 📜 pergaminho" : ""}`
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

  const prepararRascunho = () => {
    if (estado.fase === "ordens" && turnoDoRascunho !== estado.turno) {
      rascunho = novoRascunho();
      turnoDoRascunho = estado.turno;
      // Começa com os guerreiros onde estavam; o que sobrou fica livre.
      (estado.mapa || []).forEach((m) => {
        if (m.dono === estado.meu_id && m.guarnicao) rascunho.defesa[m.id] = m.guarnicao;
      });
      while (usados() > exercito()) {
        const maior = Object.keys(rascunho.defesa).sort((a, b) => rascunho.defesa[b] - rascunho.defesa[a])[0];
        if (!maior) break;
        rascunho.defesa[maior] -= 1;
        if (!rascunho.defesa[maior]) delete rascunho.defesa[maior];
      }
    }
    if (!rascunho) rascunho = novoRascunho();
    // Território perdido ou alvo que deixou de ser vizinho saem do rascunho, com aviso.
    const perdidos = [];
    Object.keys(rascunho.defesa).forEach((tid) => { if (!meuTerritorio(tid)) { delete rascunho.defesa[tid]; } });
    Object.keys(rascunho.ataques).forEach((tid) => {
      if (!(estado.meus_alvos || []).includes(tid)) { perdidos.push(tid); delete rascunho.ataques[tid]; }
    });
    if (perdidos.length && emOrdens()) setErro(`Ataque desmarcado: ${perdidos.map(rotulo).join(", ")} não faz mais fronteira com você.`);
  };

  const render = () => {
    if (!estado) return;
    prepararRascunho();
    renderStatus();
    renderEu();
    renderOrdens();
    renderHud();
    renderEspionagem();
    renderRelatorio();
    renderVikings();
    renderJogadores();
    renderInfo();
    renderMares();
    if (!animando) desenharMapa();
  };

  // -------------------------------------------------------------- animação
  const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
  const animarBatalhas = async (relatorio, relatorioAnterior) => {
    const batalhas = (relatorio && relatorio.batalhas) || [];
    if (!batalhas.length || !camadaAnimacao || !mapa) return;
    animando = true;
    show(el.replayBtn, false);
    // Desenha o tabuleiro como estava antes das batalhas não é possível sem o
    // estado anterior; a luta acontece por cima do mapa já atualizado.
    for (const b of batalhas.slice(0, 12)) {
      const camada = camadaAnimacao;
      if (!camada) break;
      if (b.resultado === "sumiu") continue;
      const atacante = b.viking ? null : jogadorPorId(b.atacante);
      const cor = b.viking ? "#334155" : (atacante ? atacante.cor : "#fff");
      const naval = (terr(b.alvo) || {}).tipo === "mar" || (b.origem && (terr(b.origem) || {}).tipo === "mar");
      const iconeAtaque = b.viking ? "🪓" : (naval ? "⛵" : "🗡");
      const [tx, ty] = centroDe(b.alvo);
      const [ox, oy] = b.origem ? centroDe(b.origem) : [tx * 1.35, ty * 1.35 + 40];
      const grupo = no("g", {}, camada);
      const qtd = Math.min(6, b.enviados);
      const figuras = [];
      for (let i = 0; i < qtd; i += 1) {
        const dx = (i % 3 - 1) * 15;
        const dy = Math.floor(i / 3) * 15 - 6;
        const f = no("g", { transform: `translate(${ox + dx},${oy + dy})` }, grupo);
        no("circle", { r: 10, fill: cor, stroke: "#0f172a", "stroke-width": 2 }, f);
        no("text", { class: naval ? "t-fig t-fig-boat" : "t-fig", y: 1 }, f).textContent = iconeAtaque;
        figuras.push({ f, dx, dy });
      }
      const defs = [];
      const qtdDef = Math.min(6, b.defesa);
      const corDef = b.defensor ? (jogadorPorId(b.defensor) || {}).cor || "#94a3b8" : "#94a3b8";
      for (let i = 0; i < qtdDef; i += 1) {
        const dx = (i % 3 - 1) * 15;
        const dy = Math.floor(i / 3) * 15 + 10;
        const f = no("g", { transform: `translate(${tx + dx},${ty + dy})` }, grupo);
        no("circle", { r: 10, fill: corDef, stroke: "#0f172a", "stroke-width": 2 }, f);
        no("text", { class: "t-fig", y: 1 }, f).textContent = "🛡";
        defs.push(f);
      }
      const rotuloLuta = no("text", { class: "t-fight", x: tx, y: ty - 34 }, grupo);
      rotuloLuta.textContent = `${b.enviados} ⚔ ${b.defesa}`;
      // Marcha até o alvo.
      const passos = 18;
      for (let p = 1; p <= passos; p += 1) {
        const k = p / passos;
        figuras.forEach(({ f, dx, dy }) => {
          const x = ox + (tx - ox) * k + dx;
          const y = oy + (ty - 14 - oy) * k + dy;
          f.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)})`);
        });
        await esperar(30);
      }
      // Luta: tremem e soltam faíscas.
      const boom = no("text", { class: "t-boom", x: tx, y: ty }, grupo);
      boom.textContent = "💥";
      for (let p = 0; p < 10; p += 1) {
        const sx = (p % 2 ? 4 : -4);
        figuras.forEach(({ f, dx, dy }) => f.setAttribute("transform", `translate(${tx + dx + sx},${ty - 14 + dy})`));
        defs.forEach((f, i) => f.setAttribute("transform", `translate(${tx + (i % 3 - 1) * 15 - sx},${ty + Math.floor(i / 3) * 15 + 10})`));
        await esperar(55);
      }
      boom.remove();
      // Resultado: quem perdeu some.
      const venceu = b.resultado === "conquistou";
      (venceu ? defs : figuras.map((x) => x.f)).forEach((f) => f.setAttribute("opacity", "0.15"));
      if (b.viking) rotuloLuta.textContent = venceu ? "🪓 vikings saquearam" : "🛡 vikings expulsos";
      else rotuloLuta.textContent = venceu ? `🏳 ${atacante ? atacante.nome : ""} venceu` : "🛡 defesa venceu";
      await esperar(650);
      grupo.remove();
    }
    animando = false;
    desenharMapa();
    renderRelatorio();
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
  el.startBtn.addEventListener("click", () => socket.emit("iniciar", { soldados_iniciais: cfgAtual() }));
  el.infoClose.addEventListener("click", fecharPopup);
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") fecharPopup(); });
  window.addEventListener("resize", posicionarPopup);
  el.addBotBtn.addEventListener("click", () => socket.emit("robo", { acao: "por" }));
  el.delBotBtn.addEventListener("click", () => socket.emit("robo", { acao: "tirar" }));
  el.kickBtn.addEventListener("click", () => socket.emit("remover_ausentes"));
  el.replayBtn.addEventListener("click", () => { if (!animando && estado) animarBatalhas(estado.relatorio); });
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
  el.spreadBtn.addEventListener("click", () => {
    const meus = (estado.mapa || []).filter((m) => m.dono === estado.meu_id).map((m) => m.id);
    let s = sobra();
    let i = 0;
    while (s > 0 && meus.length) {
      const tid = meus[i % meus.length];
      rascunho.defesa[tid] = (rascunho.defesa[tid] || 0) + 1;
      s -= 1; i += 1;
    }
    render();
  });
  el.confirmBtn.addEventListener("click", () => {
    const compras = {};
    Object.entries(rascunho.compras).forEach(([k, v]) => { if (v) compras[k] = v; });
    const ataques = Object.entries(rascunho.ataques).map(([alvo, soldados]) => ({ alvo, soldados }));
    setErro("");
    socket.emit("ordem", { compras, defesa: rascunho.defesa, ataques });
  });

  socket.on("mapa", (dados) => { mapa = dados.territorios; render(); });
  socket.on("estado", (novo) => {
    const anterior = estado;
    estado = novo;
    setErro("");
    render();
    // Começou a partida: traz o mapa para a tela, que é onde se joga.
    if (anterior && anterior.fase !== "ordens" && estado.fase === "ordens" && el.mapPanel.scrollIntoView) {
      el.mapPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    const r = estado.relatorio;
    const chave = r ? `${estado.sala}-${r.turno}-${estado.fase}` : null;
    if (r && anterior && chave !== ultimoRelatorioAnimado && (!anterior.relatorio || anterior.relatorio.turno !== r.turno)) {
      ultimoRelatorioAnimado = chave;
      animarBatalhas(r);
    }
  });
  socket.on("erro", (dados) => { cfgPendente = null; setErro((dados && dados.mensagem) || "Algo deu errado."); if (estado) render(); });
  socket.on("connect_error", () => { el.status.textContent = "Sem conexão com o servidor. Tentando de novo…"; });
  socket.on("disconnect", () => { el.status.textContent = "Conexão perdida. Reconectando…"; });
})();
