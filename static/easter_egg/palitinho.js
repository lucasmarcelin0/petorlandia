(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const sanitize = (value, max) =>
    (value || "").toString().replace(/[^a-z0-9_-]/gi, "").slice(0, max);

  const lerLocal = (chave) => {
    try { return window.localStorage.getItem(chave); } catch (e) { return null; }
  };
  const gravarLocal = (chave, valor) => {
    try { window.localStorage.setItem(chave, valor); } catch (e) { /* modo privado */ }
  };

  // Sala: vem do link; sem sala, cria uma nova e coloca na URL para convidar.
  const url = new URL(window.location.href);
  let sala = sanitize(url.searchParams.get("sala"), 32).toUpperCase();
  if (!sala) {
    sala = Math.random().toString(36).slice(2, 8).toUpperCase();
    url.searchParams.set("sala", sala);
    window.history.replaceState(null, "", url.toString());
  }
  const linkConvite = `${window.location.origin}${window.location.pathname}?sala=${sala}`;

  // Identificador deste aparelho: quem cai e volta reocupa o mesmo lugar.
  let token = sanitize(lerLocal("palitinho_jogador"), 64);
  if (!token) {
    const bytes = new Uint8Array(12);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    token = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    gravarLocal("palitinho_jogador", token);
  }
  const nomeSalvo = (lerLocal("palitinho_nome") || "").slice(0, 24);

  const el = {
    invite: $("inviteLink"), copy: $("copyBtn"), nameInput: $("nameInput"), nameBtn: $("nameBtn"),
    status: $("status"), notice: $("notice"), error: $("error"),
    lobbyBox: $("lobbyBox"), winnerBox: $("winnerBox"), winnerText: $("winnerText"), startBtn: $("startBtn"),
    hideBox: $("hideBox"), choices: $("choices"), hideBtn: $("hideBtn"),
    guessBox: $("guessBox"), guesses: $("guesses"),
    myHand: $("myHand"), myHandNum: $("myHandNum"), myHandSticks: $("myHandSticks"),
    revealBox: $("revealBox"), revealTitle: $("revealTitle"), revealSum: $("revealSum"),
    revealHit: $("revealHit"), revealRows: $("revealRows"),
    players: $("players"), kickBtn: $("kickBtn"), leaveBtn: $("leaveBtn"),
  };

  el.invite.textContent = linkConvite;
  el.nameInput.value = nomeSalvo;

  const show = (node, visible) => node.classList.toggle("hidden", !visible);

  const desenharPalitos = (quantidade, total, pequeno) => {
    const box = document.createElement("span");
    box.className = pequeno ? "sticks sticks--sm" : "sticks";
    const limite = Math.max(total || 0, quantidade);
    if (!limite) {
      const zero = document.createElement("span");
      zero.className = "zero";
      zero.textContent = "mão vazia";
      box.appendChild(zero);
      return box;
    }
    for (let i = 0; i < limite; i += 1) {
      const s = document.createElement("span");
      s.className = i < quantidade ? "stick" : "stick stick--lost";
      box.appendChild(s);
    }
    return box;
  };

  if (typeof window.io !== "function") {
    el.status.textContent = "Não foi possível carregar a conexão em tempo real. Recarregue a página.";
    return;
  }

  const socket = window.io("/palitinho", {
    // Transportes padrão (polling e depois upgrade), como no primeiro
    // Desafio: o servidor de produção nem sempre aceita WebSocket direto.
    query: { sala, jogador: token, nome: nomeSalvo },
  });

  let estado = null;
  let escolha = null;
  let rodadaDaEscolha = null;

  const enviarNome = () => {
    const nome = el.nameInput.value.replace(/\s+/g, " ").trim().slice(0, 24);
    if (!nome) return;
    gravarLocal("palitinho_nome", nome);
    socket.emit("nome", { nome });
  };
  el.nameBtn.addEventListener("click", enviarNome);
  el.nameInput.addEventListener("keydown", (ev) => { if (ev.key === "Enter") enviarNome(); });

  el.copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(linkConvite);
      el.copy.textContent = "Copiado!";
    } catch (e) {
      window.prompt("Copie o convite:", linkConvite);
    }
    setTimeout(() => { el.copy.textContent = "Copiar convite"; }, 1800);
  });

  el.startBtn.addEventListener("click", () => socket.emit("iniciar"));
  el.hideBtn.addEventListener("click", () => {
    if (escolha === null) return;
    socket.emit("esconder", { quantidade: escolha });
  });
  el.kickBtn.addEventListener("click", () => {
    if (window.confirm("Tirar da partida quem está desconectado?")) socket.emit("remover_ausentes");
  });
  el.leaveBtn.addEventListener("click", () => {
    if (window.confirm("Desistir desta partida? Você continua assistindo e joga a próxima.")) socket.emit("sair");
  });

  socket.on("connect", () => { el.error.textContent = ""; });
  socket.on("disconnect", () => {
    el.status.innerHTML = "";
    el.status.textContent = "Conexão perdida. Tentando voltar…";
  });
  socket.on("erro", (payload) => {
    el.error.textContent = (payload && payload.mensagem) || "Não foi possível fazer isso agora.";
  });
  socket.on("estado", (novo) => {
    estado = novo;
    el.error.textContent = "";
    render();
  });

  const nomeDe = (id) => {
    const j = (estado.jogadores || []).find((p) => p.id === id);
    return j ? j.nome : "?";
  };

  const setStatus = (titulo, detalhe) => {
    el.status.textContent = titulo;
    if (detalhe) {
      const s = document.createElement("small");
      s.textContent = detalhe;
      el.status.appendChild(s);
    }
  };

  function render() {
    const e = estado;
    const emPartida = e.fase === "esconder" || e.fase === "palpites";

    show(el.notice, Boolean(e.aviso));
    el.notice.textContent = e.aviso || "";

    // ── Lobby e fim de partida
    const noLobby = e.fase === "lobby" || e.fase === "fim";
    show(el.lobbyBox, noLobby);
    if (noLobby) {
      const online = e.jogadores.filter((p) => p.online).length;
      show(el.winnerBox, e.fase === "fim" && e.vencedor !== null);
      if (e.fase === "fim") {
        const ganhei = e.vencedor === e.meu_id;
        el.winnerText.textContent = ganhei
          ? "Você ficou sem palitos e venceu!"
          : `${nomeDe(e.vencedor)} ficou sem palitos e venceu!`;
      }
      el.startBtn.textContent = e.fase === "fim" ? "Nova partida" : "Começar partida";
      show(el.startBtn, e.sou_anfitriao);
      el.startBtn.disabled = online < 2;
      if (online < 2) {
        setStatus("Esperando mais jogadores…", "Envie o convite. São necessários pelo menos 2 jogadores.");
      } else if (e.sou_anfitriao) {
        setStatus(`${online} jogadores na sala.`, "Você é o anfitrião: comece quando todos tiverem entrado.");
      } else {
        const anf = e.jogadores.find((p) => p.anfitriao);
        setStatus(`${online} jogadores na sala.`, `Aguardando ${anf ? anf.nome : "o anfitrião"} começar a partida.`);
      }
    }

    // ── Esconder
    const possoEsconder = e.fase === "esconder" && e.na_partida && e.minha_mao === null;
    show(el.hideBox, possoEsconder);
    if (rodadaDaEscolha !== e.rodada) { escolha = null; rodadaDaEscolha = e.rodada; }
    if (e.fase === "esconder") {
      const faltam = e.jogadores.filter((p) => p.na_partida && !p.escondeu).length;
      if (!e.na_partida) {
        setStatus(`Rodada ${e.rodada}: escondendo palitos…`, "Você está assistindo; entra na próxima partida.");
      } else if (possoEsconder) {
        setStatus(`Rodada ${e.rodada}: quantos palitos vai esconder?`, `Escolha de 0 a ${e.maximo_na_mao}. Você tem ${e.meus_palitos}.`);
        el.choices.innerHTML = "";
        for (let n = 0; n <= e.maximo_na_mao; n += 1) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "choice" + (escolha === n ? " selected" : "");
          b.setAttribute("aria-label", `${n} palito${n === 1 ? "" : "s"}`);
          b.appendChild(desenharPalitos(n, 0, false));
          const num = document.createElement("span");
          num.className = "num";
          num.textContent = String(n);
          b.appendChild(num);
          b.addEventListener("click", () => { escolha = n; render(); });
          el.choices.appendChild(b);
        }
        el.hideBtn.disabled = escolha === null;
      } else {
        setStatus(`Você escondeu ${e.minha_mao} palito${e.minha_mao === 1 ? "" : "s"}.`,
          `Aguardando ${faltam} jogador${faltam === 1 ? "" : "es"} esconder.`);
      }
    }

    // ── Sua mão: visível depois de esconder e durante todos os palpites
    const mostrarMao = e.na_partida && e.minha_mao !== null && e.minha_mao !== undefined
      && (e.fase === "esconder" || e.fase === "palpites");
    show(el.myHand, mostrarMao);
    if (mostrarMao) {
      el.myHandNum.textContent = `${e.minha_mao} palito${e.minha_mao === 1 ? "" : "s"}`;
      el.myHandSticks.innerHTML = "";
      el.myHandSticks.appendChild(desenharPalitos(e.minha_mao, 0, false));
    }

    // ── Palpites
    const minhaVez = e.fase === "palpites" && e.da_vez === e.meu_id;
    show(el.guessBox, minhaVez);
    if (e.fase === "palpites") {
      const mao = e.na_partida ? ` Sua mão: ${e.minha_mao}.` : "";
      if (minhaVez) {
        setStatus("Sua vez! Qual é a soma de todas as mãos?", `Vale de 0 a ${e.total_em_jogo}.${mao} Números riscados já foram ditos.`);
        const ditos = new Set(e.jogadores.filter((p) => p.palpite !== null).map((p) => p.palpite));
        el.guesses.innerHTML = "";
        for (let n = 0; n <= e.total_em_jogo; n += 1) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "guess" + (ditos.has(n) ? " taken" : "");
          b.textContent = String(n);
          b.disabled = ditos.has(n);
          b.addEventListener("click", () => socket.emit("palpite", { palpite: n }));
          el.guesses.appendChild(b);
        }
      } else {
        setStatus(`Vez de ${nomeDe(e.da_vez)} dar o palpite.`, `A soma vai de 0 a ${e.total_em_jogo}.${mao}`);
      }
    }

    // ── Revelação da rodada anterior
    const ult = e.ultima_rodada;
    show(el.revealBox, Boolean(ult));
    if (ult) {
      el.revealTitle.textContent = `Rodada ${ult.rodada} revelada`;
      el.revealSum.textContent = String(ult.soma);
      el.revealHit.textContent = ult.acertou === null
        ? "Ninguém acertou."
        : (ult.acertou === e.meu_id ? "Você acertou e perdeu um palito! 🎯" : `${nomeDe(ult.acertou)} acertou e perdeu um palito 🎯`);
      el.revealRows.innerHTML = "";
      ult.jogadas.forEach((j) => {
        const tr = document.createElement("tr");
        if (j.id === ult.acertou) tr.className = "hit";
        const tdN = document.createElement("td");
        tdN.textContent = j.nome + (j.id === e.meu_id ? " (você)" : "");
        const tdM = document.createElement("td");
        tdM.appendChild(desenharPalitos(j.mao, 0, true));
        const tdP = document.createElement("td");
        tdP.textContent = j.palpite === null ? "—" : String(j.palpite);
        tr.append(tdN, tdM, tdP);
        el.revealRows.appendChild(tr);
      });
    }

    // ── Jogadores
    el.players.innerHTML = "";
    const ordem = e.ordem_palpites && e.ordem_palpites.length ? e.ordem_palpites : [];
    const lista = [...e.jogadores].sort((a, b) => {
      const ia = ordem.indexOf(a.id), ib = ordem.indexOf(b.id);
      if (ia === -1 && ib === -1) return a.id - b.id;
      if (ia === -1) return 1;
      if (ib === -1) return -1;
      return ia - ib;
    });
    lista.forEach((p) => {
      const li = document.createElement("li");
      li.className = "player" + (p.id === e.meu_id ? " me" : "") + (e.fase === "palpites" && p.id === e.da_vez ? " turn" : "");
      const dot = document.createElement("span");
      dot.className = p.online ? "dot" : "dot off";
      dot.title = p.online ? "Conectado" : "Desconectado";
      const nome = document.createElement("span");
      nome.className = "pname";
      nome.textContent = p.nome;
      const tags = [];
      if (p.id === e.meu_id) tags.push("você");
      if (p.anfitriao) tags.push("anfitrião");
      if (tags.length) {
        const t = document.createElement("span");
        t.className = "tag";
        t.textContent = `(${tags.join(", ")})`;
        nome.appendChild(t);
      }
      const palitos = p.palitos === null
        ? document.createElement("span")
        : desenharPalitos(p.palitos, e.palitos_iniciais, true);
      const st = document.createElement("span");
      st.className = "pstatus";
      if (!p.online) st.textContent = "desconectado";
      else if (!p.na_partida && emPartida) st.textContent = "assistindo · joga a próxima";
      else if (e.fase === "esconder") st.textContent = p.escondeu ? "✓ escondeu" : "escondendo…";
      else if (e.fase === "palpites") {
        if (p.palpite !== null) { st.textContent = "palpite: "; const b = document.createElement("b"); b.textContent = String(p.palpite); st.appendChild(b); }
        else st.textContent = p.id === e.da_vez ? "pensando no palpite…" : "aguardando a vez";
      } else if (e.fase === "fim" && p.id === e.vencedor) st.textContent = "🏆 venceu";
      else st.textContent = "na sala";
      li.append(dot, nome, palitos, st);
      el.players.appendChild(li);
    });

    const ausentes = emPartida && e.jogadores.some((p) => p.na_partida && !p.online);
    show(el.kickBtn, Boolean(e.sou_anfitriao && ausentes));
    show(el.leaveBtn, Boolean(emPartida && e.na_partida));
  }
})();
