/* Módulo 2: composición del conjunto de imágenes, preprocesamiento y reflectancia en PostgreSQL.
   Selección de escenas, vista previa de conjuntos, lanzamiento y seguimiento de trabajos (polling de
   /reflectancia/status mientras haya activos), Tabla 1, conjuntos (Figura 3) y exportación CSV. */
const PageReflectancia = (function () {
  "use strict";

  const ACTIVE = ["pending", "running"];
  const SAT_LABEL = { landsat7: "Landsat 7", modis: "MODIS", sentinel2: "Sentinel-2" };
  const T1 = [["imagenes", "Imágenes procesadas"], ["datos_totales", "Datos totales"], ["nubes_calientes", "Nubes calientes"],
    ["nubes_frias", "Nubes frías"], ["ambiguos", "Datos ambiguos"], ["nulos", "Datos nulos"], ["validos", "Datos válidos de reflectancia"]];
  const PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"];
  let pollTimer = null;
  let last = null;
  let jobsPage = 1;
  let setsPage = 1;
  const view = { satellite: "", page: 1 };
  let lastSets = "";
  let pgState = {};
  const selected = new Set();

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/reflectancia"; }
  function num(v) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO"); }

  function el(tag, attrs, children) {
    const n = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (k === "text") n.textContent = v;
      else if (k === "class") n.className = v;
      else n.setAttribute(k, v);
    });
    (children || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }
  function table(headers, rows, cls) {
    return el("table", { class: cls || "table table-sm mb-0" }, [
      el("thead", {}, [el("tr", {}, headers.map(function (h) { return el("th", { text: h }); }))]),
      el("tbody", {}, rows)]);
  }

  // ------------------------------------------------------------------ PostgreSQL + Tabla 1
  function renderPg(pg) {
    pgState = pg;
    const host = $("rf-pg");
    host.innerHTML = "";
    if (!pg.configured) {
      host.appendChild(el("div", { class: "alert alert-warning py-2 mb-0", text:
        "PostgreSQL no está configurado. Defina en .env: " + pg.missing.join(", ") +
        " (además PG_PASSWORD, PG_PORT, PG_DB_LANDSAT y PG_DB_MODIS si difieren de los valores por defecto) y reinicie la aplicación." }));
      return;
    }
    host.appendChild(el("div", { class: "mb-2", text: "Servidor: " + pg.host }));
    const sats = Object.entries(pg.satellites);
    const rows = sats.map(function ([sat, s]) {
      let estado;
      if (s.error) estado = el("span", { class: "text-danger", text: s.error });
      else if (s.exists === false) estado = el("span", { class: "text-muted", text: "La base no existe: use «Crear bases y tablas»" });
      else if (!s.ready) estado = el("span", { class: "text-muted", text: "Sin tablas: use «Crear bases y tablas»" });
      else estado = el("span", { class: "text-success", text: "Lista" });
      return el("tr", {}, [
        el("td", { text: SAT_LABEL[sat] || sat }), el("td", {}, [el("code", { text: s.database || "" })]), el("td", {}, [estado]),
        el("td", { text: s.ready ? num(s.sets) : "—" }), el("td", { text: s.ready ? num(s.rows) : "—" }),
        el("td", { text: s.ready && s.first ? s.first + " → " + s.last : "—" }),
      ]);
    });
    host.appendChild(table(["Satélite", "Base de datos", "Estado", "Conjuntos", "Filas de reflectancia", "Periodo"], rows));
    if (sats.some(function ([, s]) { return s.ready && s.sets; })) {
      host.appendChild(el("div", { class: "fw-semibold mt-3 mb-1", text: "Tabla 1. Datos procesados por fuente" }));
      const t1 = T1.map(function ([k, label]) {
        return el("tr", { "data-t1": k }, [el("td", { text: label })].concat(sats.map(function ([, s]) {
          return el("td", { class: "text-end", text: s.tabla1 ? num(s.tabla1[k]) : "—" });
        })));
      });
      host.appendChild(table([""].concat(sats.map(function ([sat]) { return SAT_LABEL[sat]; })), t1, "table table-sm mb-0 w-auto rf-t1"));
    }
  }

  function initDb() {
    $("rf-init").disabled = true;
    apiFetch(base() + "/init-db", { json: {} }).then(function (r) {
      const creadas = Object.values(r.databases).filter(function (d) { return d.created; }).map(function (d) { return d.database; });
      toast(creadas.length ? "Creadas: " + creadas.join(", ") : "Las bases ya existían; tablas y vistas verificadas");
      renderPg(r.pg);
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { $("rf-init").disabled = false; });
  }

  // ------------------------------------------------------------------ escenas
  function updateCount() { $("rf-count").textContent = String(selected.size); $("rf-run").disabled = selected.size === 0; }

  /* Página de escenas del satélite elegido. La selección se conserva al cambiar de página o de satélite. */
  function renderScenes(r) {
    last = r;
    view.satellite = r.satellite;
    view.page = r.meta.page;
    const all = r.groups.reduce(function (n, g) { return n + g.n; }, 0);
    const tabs = $("rf-scene-tabs");
    tabs.replaceChildren();
    if (all) {
      [{ key: "", label: "Todos", n: all }].concat(r.groups).forEach(function (g) {
        const b = el("button", { type: "button", class: "nav-link py-1" + (g.key === r.satellite ? " active" : ""), "data-sat": g.key, text: g.label + " (" + g.n + ")" });
        b.addEventListener("click", function () { loadScenes(g.key, 1); });
        tabs.appendChild(el("li", { class: "nav-item" }, [b]));
      });
    }
    const tbody = $("rf-scenes");
    tbody.innerHTML = "";
    if (!r.scenes.length) {
      tbody.appendChild(el("tr", {}, [el("td", { colspan: "8", class: "text-muted small", text: "No hay escenas: descárguelas primero en la página Satélite (módulo 1)." })]));
    }
    r.scenes.forEach(function (s) {
      const cb = el("input", { type: "checkbox", class: "form-check-input", "data-scene": String(s.id), title: AppHelp.text("rf-scene"), "aria-label": "Elegir " + s.item_id });
      cb.checked = selected.has(s.id);
      cb.disabled = !s.ready;
      cb.addEventListener("change", function () { if (cb.checked) selected.add(s.id); else selected.delete(s.id); updateCount(); });
      tbody.appendChild(el("tr", { class: s.ready ? "" : "text-muted" }, [
        el("td", {}, [cb]), el("td", { class: "text-nowrap", text: s.acquired }),
        el("td", { class: "text-nowrap", text: SAT_LABEL[s.satellite] || s.satellite }),
        el("td", { class: "small", text: s.product }), el("td", { class: "small", text: s.item_id }),
        el("td", { text: s.cloud_cover === null ? "—" : fmt(s.cloud_cover, 1) + " %" }),
        el("td", {}, [s.set ? el("span", { class: "badge bg-success", text: s.set }) : el("span", { class: "text-muted", text: "—" })]),
        el("td", { class: "small", text: s.note || "" }),
      ]));
    });
    renderPager($("rf-scenes-pager"), r.meta, function (n) { loadScenes(view.satellite, n); });
    updateCount();
  }

  function loadScenes(satellite, page) {
    view.satellite = satellite;
    view.page = page;
    return apiFetch(base() + "/escenas?satellite=" + encodeURIComponent(satellite) + "&page=" + page, { method: "GET" })
      .then(function (r) { if (view.satellite === satellite && view.page === page) renderScenes(r); })
      .catch(function (e) { toast(e.message, "error"); });
  }

  /* Elige todas las escenas del satélite visible, también las de otras páginas. */
  function selectAll(pending) {
    const q = "?satellite=" + encodeURIComponent(view.satellite) + (pending ? "&pending=1" : "");
    apiFetch(base() + "/escenas/ids" + q, { method: "GET" }).then(function (r) {
      selected.clear();
      r.ids.forEach(function (id) { selected.add(id); });
      renderScenes(last);
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function body() { return { period: $("rf-period").value, scene_ids: Array.from(selected) }; }

  function plan() {
    const out = $("rf-plan-out");
    out.textContent = "Agrupando…";
    apiFetch(base() + "/plan", { json: body() }).then(function (r) {
      out.innerHTML = "";
      out.appendChild(el("div", { class: "alert alert-info py-2 mb-2", text: r.sets.length + " conjunto(s). En cada uno, las escenas se aplican en este orden: cada píxel toma el primer valor válido." }));
      const rows = r.sets.map(function (s) {
        return el("tr", {}, [el("td", { class: "fw-semibold", text: s.nombre }),
          el("td", { class: "small", text: s.escenas.map(function (e, i) { return (i + 1) + ". " + e.item_id + " (" + e.fecha + ", nubes " + (e.nubes === null ? "—" : fmt(e.nubes, 1) + " %") + ")"; }).join("  ·  ") })]);
      });
      out.appendChild(table(["Conjunto", "Escenas en orden de prioridad"], rows));
    }).catch(function (e) { out.innerHTML = ""; out.appendChild(el("div", { class: "alert alert-danger py-2", text: e.message })); });
  }

  function submit(ev) {
    ev.preventDefault();
    apiFetch(base() + "/run", { json: body() }).then(function (r) {
      toast("Preprocesamiento #" + r.job_id + " en segundo plano");
      refresh();
    }).catch(function (e) { toast(e.message, "error"); });
  }

  // ------------------------------------------------------------------ conjuntos (Figura 3)
  function renderSets(r) {
    const sets = r.sets;
    setsPage = r.sets_meta.page;
    renderPager($("rf-sets-pager"), r.sets_meta, function (n) { setsPage = n; refresh(); });
    const key = JSON.stringify(sets.map(function (s) { return s.nombre + s.creado; }));
    if (key === lastSets) return;               // evita recargar las imágenes en cada consulta
    lastSets = key;
    const host = $("rf-sets");
    host.innerHTML = "";
    if (!sets.length) { host.appendChild(el("div", { class: "text-muted small", text: "Aún no hay conjuntos procesados." })); return; }
    sets.forEach(function (s) {
      const img = function (f, alt) {
        return el("img", { src: base() + "/conjuntos/" + encodeURIComponent(s.nombre) + "/" + f + "?t=" + encodeURIComponent(s.creado), alt: alt, loading: "lazy" });
      };
      const escenas = el("ol", { class: "small mb-2 ps-3" }, (s.escenas || []).map(function (e) {
        return el("li", {}, [el("span", { class: "d-inline-block me-1", style: "width:.8rem;height:.8rem;background:" + PALETTE[e.color % PALETTE.length] }),
          document.createTextNode(e.item_id + " (" + e.fecha + ")")]);
      }));
      const counts = table(["Datos", "N.º"], T1.map(function ([k, label]) {
        return el("tr", {}, [el("td", { text: label }), el("td", { class: "text-end", text: num(s[k]) })]);
      }), "table table-sm small mb-0");
      host.appendChild(el("div", { class: "col-12 rf-set", "data-set": s.nombre }, [el("div", { class: "border rounded p-3" }, [
        el("div", { class: "d-flex flex-wrap align-items-baseline gap-2 mb-2" }, [
          el("strong", { text: s.nombre }), el("span", { class: "badge bg-secondary", text: SAT_LABEL[s.satellite] || s.satellite }),
          el("span", { class: "small text-muted", text: s.producto + " · " + s.fecha_inicio + " → " + s.fecha_fin + " · malla " + num(s.resolucion_m) + " m" }),
          el("span", { class: "small ms-auto", text: "Puntos válidos: " + num(s.puntos_validos) + " de " + num(s.puntos_malla) + " (" + fmt(s.validos_pct, 1) + " %) · cobertura " + fmt(s.cobertura_pct, 1) + " %" }),
        ]),
        el("div", { class: "row g-3" }, [
          el("div", { class: "col-md-4" }, [el("div", { class: "small fw-semibold mb-1", text: "(a) Conjunto de imágenes" }), img("escenas.png", "Conjunto de escenas " + s.nombre), escenas]),
          el("div", { class: "col-md-4" }, [el("div", { class: "small fw-semibold mb-1", text: "(b) Recortada y filtrada" }), img("compuesto.png", "Compuesto " + s.nombre),
            el("a", { class: "small", href: base() + "/conjuntos/" + encodeURIComponent(s.nombre) + "/compuesto.tif", text: "GeoTIFF (7 bandas + clase)" })]),
          el("div", { class: "col-md-4" }, [el("div", { class: "small fw-semibold mb-1", text: "Datos del conjunto (suma de sus escenas)" }), counts]),
        ]),
      ])]));
    });
  }

  // ------------------------------------------------------------------ trabajos
  function badge(status) {
    const cls = { done: "bg-success", error: "bg-danger", cancelled: "bg-secondary", running: "bg-primary", pending: "bg-warning text-dark" }[status] || "bg-light text-dark";
    return el("span", { class: "badge " + cls, text: esEstado(status) });
  }

  function jobRow(j) {
    const p = j.params || {};
    const pct = Math.round(j.progress || 0);
    const bar = el("div", { class: "progress-bar bg-unir", role: "progressbar", style: "width:" + pct + "%", text: pct + "%" });
    const actions = el("td", { class: "text-nowrap" });
    if (ACTIVE.indexOf(j.status) >= 0) {
      const b = el("button", { class: "btn btn-sm btn-outline-danger", title: "Cancelar", type: "button" }, [el("i", { class: "fa-solid fa-ban" })]);
      b.disabled = j.cancel_requested;
      b.addEventListener("click", function () {
        apiFetch("/api/jobs/" + j.id + "/cancel").then(function () { toast("Cancelación solicitada"); refresh(); })
          .catch(function (e) { toast(e.message, "error"); });
      });
      actions.appendChild(b);
    }
    const log = el("details", { class: "small" }, [el("summary", { text: j.message || "" }), el("pre", { class: "job-log mt-1 mb-0", text: (j.log_tail || []).join("\n") })]);
    return el("tr", { "data-job": String(j.id) }, [
      el("td", { text: String(j.id) }), el("td", { text: p.period || "" }),
      el("td", { text: String((p.scene_ids || []).length) }), el("td", {}, [badge(j.status)]),
      el("td", {}, [el("div", { class: "progress" }, [bar]), el("div", { class: "small text-muted", text: (j.done_units || 0) + " / " + (j.total_units || 0) + " escenas" })]),
      el("td", {}, [log]), actions,
    ]);
  }

  function renderJobs(r) {
    const jobs = r.jobs;
    jobsPage = r.jobs_meta.page;
    renderPager($("rf-jobs-pager"), r.jobs_meta, function (n) { jobsPage = n; refresh(); });
    const tbody = $("rf-jobs");
    const open = new Set(Array.from(tbody.querySelectorAll("tr[data-job] details[open]")).map(function (d) { return d.closest("tr").dataset.job; }));
    tbody.innerHTML = "";
    if (!jobs.length) { tbody.appendChild(el("tr", {}, [el("td", { colspan: "7", class: "text-muted small", text: "Aún no hay preprocesamientos." })])); return; }
    jobs.forEach(function (j) {
      const row = jobRow(j);
      if (open.has(String(j.id))) row.querySelector("details").open = true;
      tbody.appendChild(row);
    });
  }

  function refresh() {
    clearTimeout(pollTimer);
    const sat = view.satellite, page = view.page, ssat = $("rf-sets-sat").value;
    const q = new URLSearchParams({ satellite: sat, page: page, jobs_page: jobsPage, sets_page: setsPage, sets_satellite: ssat });
    return apiFetch(base() + "/status?" + q.toString(), { method: "GET" }).then(function (r) {
      renderJobs(r); renderPg(r.pg); exportDates();
      if (ssat === $("rf-sets-sat").value) renderSets(r);
      if (view.satellite === sat && view.page === page) renderScenes(r.scenes);
      pollTimer = setTimeout(refresh, r.running ? 2000 : 15000);
    }).catch(function (e) { toast(e.message, "error"); pollTimer = setTimeout(refresh, 10000); });
  }

  // ------------------------------------------------------------------ exportar
  /* Fechas por defecto: la primera y la última con reflectancia del satélite. No pisa lo que escriba el usuario. */
  function exportDates() {
    const sat = $("rf-ex-sat").value;
    const s = (pgState.satellites || {})[sat] || {};
    [["rf-ex-from", s.first], ["rf-ex-to", s.last]].forEach(function ([id, value]) {
      const input = $(id);
      if (input.dataset.edited) return;
      input.value = value || "";
    });
    $("rf-ex-note").textContent = s.first ? "Datos disponibles: " + s.first + " a " + s.last + "." : "Este satélite aún no tiene reflectancia procesada.";
  }

  function exportCsv(ev) {
    ev.preventDefault();
    const q = new URLSearchParams({ satellite: $("rf-ex-sat").value, date_from: $("rf-ex-from").value, date_to: $("rf-ex-to").value });
    fetch(base() + "/export.csv?" + q.toString(), { credentials: "same-origin" }).then(function (resp) {
      if (!resp.ok) return resp.json().then(function (j) { throw new Error(j.error || j.message || "Error " + resp.status); });
      return resp.blob().then(function (blob) {
        const cd = resp.headers.get("Content-Disposition") || "";
        const m = /filename="([^"]+)"/.exec(cd);
        const a = el("a", { href: URL.createObjectURL(blob), download: m ? m[1] : "reflectancia.csv" });
        document.body.appendChild(a); a.click(); a.remove();
      });
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function init() {
    $("rf-init").addEventListener("click", initDb);
    $("rf-all").addEventListener("click", function () { selectAll(false); });
    $("rf-pending").addEventListener("click", function () { selectAll(true); });
    $("rf-none").addEventListener("click", function () { selected.clear(); renderScenes(last); });
    $("rf-sets-sat").addEventListener("change", function () { setsPage = 1; refresh(); });
    $("rf-ex-sat").addEventListener("change", function () {
      ["rf-ex-from", "rf-ex-to"].forEach(function (id) { delete $(id).dataset.edited; });
      exportDates();
    });
    ["rf-ex-from", "rf-ex-to"].forEach(function (id) { $(id).addEventListener("input", function () { $(id).dataset.edited = "1"; }); });
    $("rf-plan").addEventListener("click", plan);
    $("form-rf").addEventListener("submit", submit);
    $("form-rf-export").addEventListener("submit", exportCsv);
    renderPg(window.RF.pg);
    renderScenes(window.RF.scenes);
    renderJobs(window.RF);
    renderSets(window.RF);
    exportDates();
    refresh();
  }

  return { init: init };
})();
