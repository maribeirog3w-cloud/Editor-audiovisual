"use strict";
const $ = (sel, root = document) => root.querySelector(sel);
const view = $("#view");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtSize = (b) => (b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB");
const STATE = { queued: "Na fila", running: "Editando", done: "Pronto", error: "Erro" };
let pollTimer = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401 && path !== "/api/login") { renderLogin(); throw new Error("login"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? (typeof data.detail === "string" ? data.detail : "Dados inválidos") : "Erro " + res.status);
  return data;
}

/* ---------------- upload direto para o armazenamento, em partes ---------------- */
function putPart(url, blob, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.getResponseHeader("ETag"));
      else reject(new Error("Falha no envio (" + xhr.status + ")"));
    };
    xhr.onerror = () => reject(new Error("Conexão caiu"));
    xhr.send(blob);
  });
}

async function uploadFile(file, meta, onProgress) {
  const start = await api("/api/uploads/start", {
    method: "POST",
    body: { filename: file.name, size: file.size, content_type: file.type || "application/octet-stream", ...meta },
  });
  const loaded = new Array(start.urls.length).fill(0);
  const report = () => onProgress(loaded.reduce((a, b) => a + b, 0) / file.size);
  const parts = [];
  let next = 0;
  async function worker() {
    while (next < start.urls.length) {
      const i = next++;
      const blob = file.slice(i * start.part_size, Math.min(file.size, (i + 1) * start.part_size));
      let etag, tries = 0;
      for (;;) {
        try { etag = await putPart(start.urls[i], blob, (b) => { loaded[i] = b; report(); }); break; }
        catch (e) { if (++tries >= 4) throw e; loaded[i] = 0; await new Promise((r) => setTimeout(r, 1500 * tries)); }
      }
      if (!etag) throw new Error("O armazenamento não devolveu o ETag (confira o CORS do bucket).");
      parts.push({ PartNumber: i + 1, ETag: etag });
    }
  }
  await Promise.all(Array.from({ length: Math.min(4, start.urls.length) }, worker));
  await api("/api/uploads/complete", { method: "POST", body: { key: start.key, upload_id: start.upload_id, parts } });
  return start.key;
}

/* ---------------- telas ---------------- */
function setNav(hash) {
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === hash));
}

function renderLogin() {
  clearInterval(pollTimer);
  $("#nav").hidden = true;
  view.innerHTML = `
    <form class="card login" id="loginForm">
      <h1>Entrar</h1>
      <label class="field"><span>Senha</span><input type="password" id="pw" autocomplete="current-password" required></label>
      <p class="err" id="loginErr"></p>
      <button class="primary big">Entrar</button>
    </form>`;
  $("#pw").focus();
  $("#loginForm").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/login", { method: "POST", body: { password: $("#pw").value } }); $("#nav").hidden = false; route(); }
    catch (err) { $("#loginErr").textContent = err.message; }
  };
}

async function renderHome() {
  view.innerHTML = `<h1>Suas edições</h1><div class="grid" id="jobs"><p class="muted">Carregando…</p></div>`;
  const { jobs } = await api("/api/jobs");
  const box = $("#jobs");
  if (!jobs.length) {
    box.innerHTML = `<div class="card" style="grid-column:1/-1"><h2>Nenhuma edição ainda</h2>
      <p class="muted">Suba os takes, descreva o vídeo e receba pronto.</p>
      <a class="btn primary" href="#/novo">+ Nova edição</a></div>`;
    return;
  }
  box.innerHTML = jobs.map((j) => `
    <a class="card jobcard" href="#/edicao/${esc(j.id)}">
      <div class="thumb" style="${j.poster ? `background-image:url('${esc(j.poster)}')` : ""}"></div>
      <div class="meta">
        <div class="title">${esc(j.title)}${j.version > 1 ? ` <span class="muted">v${j.version}</span>` : ""}</div>
        <div class="row small muted" style="gap:8px;margin-top:4px">
          <span class="badge ${esc(j.state)}">${STATE[j.state] || esc(j.state)}</span>
          <span>${new Date((j.created || 0) * 1000).toLocaleDateString("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
        </div>
      </div>
    </a>`).join("");
}

const IDEAS = [
  "Abrir com o momento mais impactante nos 2 primeiros segundos",
  "Reels de 30 segundos",
  "Câmera lenta na chegada",
  "Cortes rápidos no ritmo da música",
  "Texto de gancho no início",
  "Legendas nas falas",
  "Terminar com a vinheta da marca",
  "Sem música, só o som ambiente",
];

async function renderNew() {
  const { brands, formats } = await api("/api/brands");
  const state = { brand: brands[0].id, files: [], formats: ["9:16"] };
  view.innerHTML = `
    <h1>Nova edição</h1>
    <section class="card">
      <h2><span class="step">1</span>Marca</h2>
      <div class="pills" id="brands">${brands.map((b) => `<span class="pill" data-id="${b.id}">${esc(b.name)}</span>`).join("")}</div>
    </section>
    <section class="card">
      <h2><span class="step">2</span>Takes brutos</h2>
      <label class="drop" id="drop">
        <input type="file" id="fileInput" accept="video/*" multiple hidden>
        <strong>Toque para escolher os vídeos</strong><br><span class="muted small">ou arraste aqui. Pode mandar vários, inclusive 4K.</span>
      </label>
      <ul class="files" id="files"></ul>
    </section>
    <section class="card">
      <h2><span class="step">3</span>Como você quer o vídeo?</h2>
      <label class="field"><span>Nome (opcional)</span><input type="text" id="title" placeholder="Ex.: Xterra Ilhabela – largada"></label>
      <label class="field"><span>Descreva a edição</span>
        <textarea id="instruction" placeholder="Ex.: Reels de 30s da prova. Começa com a largada na água, corta tudo que está parado, câmera lenta na chegada, legenda amarela, logo no canto e vinheta no fim."></textarea></label>
      <div class="pills" id="ideas">${IDEAS.map((i) => `<button type="button" class="chip">+ ${esc(i)}</button>`).join("")}</div>
    </section>
    <section class="card">
      <h2><span class="step">4</span>Opções</h2>
      <label class="field"><span>Formatos</span>
        <div class="pills" id="formats">${formats.map((f) => `<span class="pill" data-f="${f}">${f}${{ "9:16": " Reels/Shorts", "16:9": " YouTube", "1:1": " Feed", "4:5": " Feed vertical" }[f] || ""}</span>`).join("")}</div></label>
      <div class="grid">
        <label class="field"><span>Duração de cada vídeo</span><select id="duration">
          <option value="">Padrão da marca</option><option>15</option><option>30</option><option>45</option><option>60</option><option>90</option><option>180</option>
        </select></label>
        <label class="field"><span>Quantos vídeos</span><select id="count">${[1, 2, 3, 4, 5, 6, 8, 10].map((n) => `<option>${n}</option>`).join("")}</select></label>
        <label class="field"><span>Enquadramento</span><select id="fill">
          <option value="crop">Preencher a tela (corta as bordas)</option><option value="blur">Mostrar tudo, com fundo desfocado</option></select></label>
        <label class="field"><span>Trilha</span><select id="music"></select></label>
      </div>
      <label class="row small"><input type="checkbox" id="outro" checked> Colocar a vinheta da marca no final (se houver)</label>
    </section>
    <p class="err" id="formErr"></p>
    <button class="primary big" id="go" disabled>Editar vídeo</button>`;

  const brandsEl = $("#brands");
  const paintBrands = () => {
    brandsEl.querySelectorAll(".pill").forEach((p) => p.classList.toggle("on", p.dataset.id === state.brand));
    const b = brands.find((x) => x.id === state.brand);
    $("#music").innerHTML = `<option value="auto">Automática (primeira da marca)</option><option value="none">Sem trilha</option>` +
      b.music.map((m) => `<option value="${esc(m.key)}">${esc(m.name)}</option>`).join("");
    if (!b.music.length) $("#music").innerHTML = `<option value="none">Nenhuma trilha cadastrada (adicione em Marcas)</option>`;
  };
  brandsEl.onclick = (e) => { const p = e.target.closest(".pill"); if (p) { state.brand = p.dataset.id; paintBrands(); } };
  paintBrands();

  const fEl = $("#formats");
  const paintFormats = () => fEl.querySelectorAll(".pill").forEach((p) => p.classList.toggle("on", state.formats.includes(p.dataset.f)));
  fEl.onclick = (e) => {
    const p = e.target.closest(".pill"); if (!p) return;
    const f = p.dataset.f;
    state.formats = state.formats.includes(f) ? state.formats.filter((x) => x !== f) : [...state.formats, f];
    if (!state.formats.length) state.formats = [f];
    paintFormats();
  };
  paintFormats();

  $("#ideas").onclick = (e) => {
    const c = e.target.closest(".chip"); if (!c) return;
    const t = $("#instruction");
    t.value = (t.value.trim() ? t.value.trim().replace(/[.]?$/, ". ") : "") + c.textContent.replace(/^\+ /, "") + ".";
  };

  const refreshGo = () => {
    const pending = state.files.some((f) => !f.key && !f.error);
    const ok = state.files.filter((f) => f.key).length;
    $("#go").disabled = pending || !ok;
    $("#go").textContent = pending ? "Aguardando o envio dos takes…" : "Editar vídeo";
  };

  const addFiles = (list) => {
    for (const file of list) {
      if (!file.type.startsWith("video/") && !/\.(mp4|mov|m4v|mkv|avi|mts)$/i.test(file.name)) continue;
      const item = { file, key: null, error: null };
      state.files.push(item);
      const li = document.createElement("li");
      li.innerHTML = `<span class="name">${esc(file.name)}</span><span class="muted st">${fmtSize(file.size)}</span><div class="bar"><i></i></div>`;
      $("#files").appendChild(li);
      const bar = li.querySelector(".bar"), st = li.querySelector(".st");
      uploadFile(file, { kind: "take" }, (p) => { bar.firstElementChild.style.width = (p * 100).toFixed(1) + "%"; st.textContent = Math.round(p * 100) + "%"; })
        .then((key) => { item.key = key; bar.classList.add("ok"); st.textContent = "Enviado"; })
        .catch((err) => { item.error = err.message; bar.classList.add("err"); st.textContent = err.message; })
        .finally(refreshGo);
    }
    refreshGo();
  };
  $("#fileInput").onchange = (e) => addFiles(e.target.files);
  const drop = $("#drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); addFiles(e.dataTransfer.files); };

  $("#go").onclick = async () => {
    $("#go").disabled = true;
    try {
      const body = {
        brand: state.brand, title: $("#title").value.trim(), instruction: $("#instruction").value.trim(),
        inputs: state.files.filter((f) => f.key).map((f) => f.key), formats: state.formats,
        duration: $("#duration").value ? Number($("#duration").value) : null, count: Number($("#count").value),
        fill: $("#fill").value, music: $("#music").value, outro: $("#outro").checked,
      };
      const { id } = await api("/api/jobs", { method: "POST", body });
      location.hash = "#/edicao/" + id;
    } catch (err) { $("#formErr").textContent = err.message; $("#go").disabled = false; }
  };
}

async function renderJob(id) {
  const data = await api("/api/jobs/" + encodeURIComponent(id));
  const { job, status, plan, outputs } = data;
  const title = job.title || job.instruction?.slice(0, 60) || "Edição";
  const running = status.state === "queued" || status.state === "running";
  view.innerHTML = `
    <p class="small"><a href="#/" class="muted">← Edições</a>${job.parent ? ` · <a class="muted" href="#/edicao/${esc(job.parent)}">versão anterior</a>` : ""}</p>
    <h1>${esc(title)} ${job.version > 1 ? `<span class="muted">v${job.version}</span>` : ""}</h1>
    <section class="card">
      <div class="row" style="justify-content:space-between"><span class="badge ${esc(status.state)}">${STATE[status.state] || esc(status.state)}</span>
      <span class="small muted">${esc(job.formats.join(" · "))}</span></div>
      ${running ? `<div class="progress"><i style="width:${Math.round((status.progress || 0) * 100)}%"></i></div>
        <p class="muted small">${esc(status.message || "")}. Pode fechar a página; a edição continua.</p>` : ""}
      ${status.state === "error" ? `<p class="err">${esc(status.message)}</p>` : ""}
      ${job.feedback ? `<p class="small"><strong>Ajuste pedido:</strong> ${esc(job.feedback)}</p>` : `<p class="small muted">${esc(job.instruction)}</p>`}
    </section>
    ${plan ? `<section class="card"><h2>O que foi feito</h2><p>${esc(plan.summary)}</p>
      ${plan.suggestions?.length ? `<h2 style="margin-top:14px">Ideias para as próximas</h2><ul class="suggest">${plan.suggestions.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}</section>` : ""}
    ${outputs.length ? `<section class="videos">${outputs.map((o) => `
      <div class="card"><video src="${esc(o.url)}" poster="${esc(o.poster_url)}" controls playsinline preload="metadata"></video>
        <div class="row" style="justify-content:space-between;margin-top:10px">
          <span><strong>${esc(o.title)}</strong><br><span class="small muted">${esc(o.format)} · ${o.duration}s</span></span>
          <a class="btn primary" href="${esc(o.download)}">Baixar</a></div></div>`).join("")}</section>` : ""}
    ${status.state === "done" ? `<section class="card" style="margin-top:14px"><h2>Quer ajustar?</h2>
      <textarea id="feedback" placeholder="Ex.: gancho mais rápido, tira o terceiro corte, legenda maior, troca a música."></textarea>
      <p class="err" id="revErr"></p><button class="primary" id="revise">Gerar nova versão</button></section>` : ""}`;

  clearInterval(pollTimer);
  if (running) pollTimer = setInterval(async () => {
    if (!location.hash.endsWith(id)) return clearInterval(pollTimer);
    const s = (await api("/api/jobs/" + encodeURIComponent(id))).status;
    if (s.state !== status.state || s.state !== "running" || s.message !== status.message) renderJob(id);
  }, 3000);
  const rev = $("#revise");
  if (rev) rev.onclick = async () => {
    rev.disabled = true;
    try {
      const { id: newId } = await api(`/api/jobs/${encodeURIComponent(id)}/revise`, { method: "POST", body: { feedback: $("#feedback").value } });
      location.hash = "#/edicao/" + newId;
    } catch (err) { $("#revErr").textContent = err.message; rev.disabled = false; }
  };
}

async function renderBrands() {
  const { brands } = await api("/api/brands");
  view.innerHTML = `<h1>Marcas</h1><p class="muted">Logo (PNG com fundo transparente), vinheta de abertura/fim e trilhas que você tem direito de usar.</p>` +
    brands.map((b) => `
    <section class="card" data-brand="${b.id}">
      <h2>${esc(b.name)}</h2>
      <div class="asset"><strong style="width:80px">Logo</strong>
        ${b.logo ? `<img src="${esc(b.logo)}" alt="Logo">` : `<span class="muted small grow">Nenhuma</span>`}
        <span class="grow"></span><label class="btn">Enviar<input type="file" accept="image/png,image/jpeg,image/webp" data-slot="logo" hidden></label></div>
      <div class="asset"><strong style="width:80px">Vinheta</strong>
        ${b.outro ? `<a class="small" href="${esc(b.outro)}" target="_blank">ver vídeo</a>` : `<span class="muted small">Nenhuma</span>`}
        <span class="grow"></span><label class="btn">Enviar<input type="file" accept="video/*" data-slot="vinheta" hidden></label></div>
      <div class="asset" style="align-items:flex-start"><strong style="width:80px">Trilhas</strong>
        <div class="grow">${b.music.length ? b.music.map((m) => `<div class="row small" style="justify-content:space-between;padding:4px 0">
          <span>${esc(m.name)}</span><button class="small" data-del="${esc(m.key)}">Remover</button></div>`).join("") : `<span class="muted small">Nenhuma</span>`}</div>
        <label class="btn">Adicionar<input type="file" accept="audio/*" data-slot="musica" multiple hidden></label></div>
      <p class="small muted st"></p>
    </section>`).join("");

  view.onchange = async (e) => {
    const input = e.target.closest("input[type=file]"); if (!input) return;
    const sec = input.closest("[data-brand]"), st = sec.querySelector(".st");
    try {
      for (const file of input.files) {
        await uploadFile(file, { kind: "brand", brand: sec.dataset.brand, slot: input.dataset.slot },
          (p) => (st.textContent = `Enviando ${file.name}: ${Math.round(p * 100)}%`));
      }
      renderBrands();
    } catch (err) { st.textContent = err.message; st.classList.add("err"); }
  };
  view.onclick = async (e) => {
    const del = e.target.closest("[data-del]"); if (!del) return;
    del.disabled = true;
    await api("/api/brands/delete", { method: "POST", body: { key: del.dataset.del } });
    renderBrands();
  };
}

async function route() {
  clearInterval(pollTimer);
  view.onchange = view.onclick = null;
  const hash = location.hash || "#/";
  setNav(hash.startsWith("#/edicao") ? "#/" : hash);
  try {
    if (hash.startsWith("#/edicao/")) await renderJob(decodeURIComponent(hash.slice(9)));
    else if (hash === "#/novo") await renderNew();
    else if (hash === "#/marcas") await renderBrands();
    else await renderHome();
  } catch (err) {
    if (err.message !== "login") view.innerHTML = `<div class="card"><p class="err">${esc(err.message)}</p></div>`;
  }
}
window.addEventListener("hashchange", route);
route();
