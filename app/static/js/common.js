window.ES_ESTADOS = {"done": "terminado", "error": "error", "running": "en ejecución", "queued": "en cola", "pending": "pendiente", "cancelled": "cancelado", "ok": "correcto", "predicted": "predicho", "original": "original"};
window.esEstado = function (v) { return window.ES_ESTADOS[v] || v; };
/* Utilidades comunes: fetch con CSRF, avisos, polling de trabajos y formato. */
(function () {
  "use strict";

  function apiFetch(url, opts) {
    opts = opts || {};
    const headers = { "X-CSRF-Token": (window.APP && window.APP.csrf) || "" };
    const init = { method: opts.method || "POST", headers: headers, credentials: "same-origin" };
    if (opts.formData) {
      init.body = opts.formData;
    } else if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.json);
    }
    return fetch(url, init).then(async function (res) {
      let data = null;
      try { data = await res.json(); } catch (e) { data = null; }
      if (!res.ok || (data && data.ok === false)) {
        const msg = (data && data.error) || ("Error " + res.status + " al comunicarse con el servidor");
        const e = new Error(msg);
        e.status = res.status;
        e.data = data;
        throw e;
      }
      return data || {};
    });
  }

  function toast(msg, type) {
    let host = document.querySelector(".toast-host");
    if (!host) {
      host = document.createElement("div");
      host.className = "toast-host";
      document.body.appendChild(host);
    }
    const el = document.createElement("div");
    el.className = "toast-msg" + (type === "error" ? " error" : "");
    el.textContent = msg;
    host.appendChild(el);
    setTimeout(function () { el.remove(); }, 4500);
  }

  function fmt(n, d) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "–";
    return Number(n).toLocaleString("es-CO", { maximumFractionDigits: d === undefined ? 3 : d });
  }

  function showPanel(panel, jobId) {
    if (!panel) return;
    panel.dataset.jobId = String(jobId);
    panel.hidden = false;
    const bar = panel.querySelector("[data-job-bar]");
    if (bar) { bar.style.width = "0%"; bar.textContent = "0%"; }
    const log = panel.querySelector("[data-job-log]");
    if (log) log.textContent = "";
  }

  function updatePanel(panel, job) {
    if (!panel) return;
    const bar = panel.querySelector("[data-job-bar]");
    if (bar) {
      const p = Math.round(job.progress || 0);
      bar.style.width = p + "%";
      bar.textContent = p + "%";
    }
    const msg = panel.querySelector("[data-job-msg]");
    if (msg) msg.textContent = job.message || esEstado(job.status);
    const log = panel.querySelector("[data-job-log]");
    if (log) log.textContent = (job.log_tail || []).join("\n");
  }

  /* Consulta /api/jobs/<id> hasta un estado final. Resuelve con el trabajo. onTick(job) se llama en cada consulta. */
  function pollJob(jobId, panel, intervalMs, onTick) {
    const every = intervalMs || 1500;
    return new Promise(function (resolve, reject) {
      function tick() {
        apiFetch("/api/jobs/" + jobId, { method: "GET" }).then(function (job) {
          updatePanel(panel, job);
          if (onTick) onTick(job);
          if (["done", "error", "cancelled"].indexOf(job.status) >= 0) {
            resolve(job);
          } else {
            setTimeout(tick, every);
          }
        }).catch(reject);
      }
      tick();
    });
  }

  /* Enlaza el botón Cancelar de un panel de trabajo. */
  function bindCancel(panel) {
    const btn = panel && panel.querySelector("[data-job-cancel]");
    if (!btn) return;
    btn.addEventListener("click", function () {
      const jid = panel.dataset.jobId;
      if (!jid || jid === "0") return;
      apiFetch("/api/jobs/" + jid + "/cancel").then(function () {
        toast("Cancelación solicitada");
      }).catch(function (e) { toast(e.message, "error"); });
    });
  }

  /* Lanza un trabajo y sigue su progreso en el panel indicado. */
  function runJob(panel, startPromise) {
    return startPromise.then(function (res) {
      showPanel(panel, res.job_id);
      bindCancel(panel);
      return pollJob(res.job_id, panel);
    });
  }

  /* Pantalla completa (sprint 5, §3): el contenedor ocupa la ventana con .is-fullscreen. Si la API del navegador
     no existe o se rechaza, queda solo la clase (modo de respaldo). Esc o el botón salen. */
  const FS_CLASS = "is-fullscreen";
  const FS_BODY = "has-fullscreen";
  let fsActive = null;

  function fsButtons(el, on) {
    document.querySelectorAll('[data-fullscreen-target="' + el.id + '"]').forEach(function (b) {
      const txt = on ? "Salir de pantalla completa" : "Pantalla completa";
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.setAttribute("title", txt);
      b.setAttribute("aria-label", txt);
      const i = b.querySelector("i");
      if (i) { i.classList.toggle("fa-expand", !on); i.classList.toggle("fa-compress", on); }
    });
  }

  function fsNotify() {
    window.dispatchEvent(new Event("appfullscreenchange"));
    window.dispatchEvent(new Event("resize"));
  }

  function fsClear() {
    if (!fsActive) return;
    const el = fsActive;
    fsActive = null;
    el.classList.remove(FS_CLASS);
    document.body.classList.remove(FS_BODY);
    fsButtons(el, false);
    fsNotify();
  }

  function fsEnter(el) {
    if (fsActive && fsActive !== el) fsClear();
    fsActive = el;
    el.classList.add(FS_CLASS);
    document.body.classList.add(FS_BODY);
    fsButtons(el, true);
    if (document.documentElement.requestFullscreen && !document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(function () { /* solo CSS */ });
    }
    fsNotify();
  }

  function fsExit() {
    if (document.fullscreenElement && document.exitFullscreen) {
      document.exitFullscreen().catch(function () { /* ya salió */ });
    }
    fsClear();
  }

  const AppFullscreen = {
    toggle: function (el) {
      if (!el) return;
      if (fsActive === el) fsExit(); else fsEnter(el);
    },
    isActive: function (el) { return !!el && fsActive === el; },
    exit: fsExit,
  };
  window.AppFullscreen = AppFullscreen;

  document.addEventListener("fullscreenchange", function () {
    if (!document.fullscreenElement && fsActive) fsClear();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && fsActive && !document.fullscreenElement) fsClear();
  });
  document.addEventListener("click", function (e) {
    const b = e.target && e.target.closest ? e.target.closest("[data-fullscreen-target]") : null;
    if (!b) return;
    AppFullscreen.toggle(document.getElementById(b.getAttribute("data-fullscreen-target")));
  });

  /* Paginador de listas servidas por páginas. meta: {page, pages, total, first, last}; onPage(n) pide otra página. */
  function renderPager(host, meta, onPage) {
    if (!host || !meta) return;
    host.replaceChildren();
    host.dataset.page = String(meta.page);
    if (!meta.total) return;
    const info = document.createElement("span");
    info.className = "small text-muted";
    info.textContent = "Mostrando " + fmt(meta.first, 0) + "–" + fmt(meta.last, 0) + " de " + fmt(meta.total, 0);
    host.append(info);
    if (meta.pages <= 1) return;
    const group = document.createElement("div");
    group.className = "btn-group btn-group-sm ms-auto";
    [["first", "«", "Primera página", 1], ["prev", "Anterior", "Página anterior", meta.page - 1],
      ["now", meta.page + " / " + meta.pages, "Página actual", 0],
      ["next", "Siguiente", "Página siguiente", meta.page + 1], ["last", "»", "Última página", meta.pages]].forEach(function (d) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn btn-outline-secondary";
      b.dataset.pager = d[0];
      b.textContent = d[1];
      b.setAttribute("aria-label", d[2]);
      b.disabled = d[0] === "now" || d[3] < 1 || d[3] > meta.pages || d[3] === meta.page;
      b.addEventListener("click", function () { onPage(d[3]); });
      group.append(b);
    });
    host.append(group);
  }

  window.renderPager = renderPager;
  window.apiFetch = apiFetch;
  window.toast = toast;
  window.fmt = fmt;
  window.pollJob = pollJob;
  window.bindCancel = bindCancel;
  window.runJob = runJob;
  window.showPanel = showPanel;
})();
