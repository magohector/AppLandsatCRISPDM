/* Módulo 1: descarga de imágenes satelitales. Formulario, vista previa, lanzamiento y seguimiento
   de varias descargas en segundo plano (polling de /satelital/status mientras haya trabajos activos). */
const PageSatelital = (function () {
  "use strict";

  const ACTIVE = ["pending", "running"];
  let pollTimer = null;
  let jobsPage = 1;
  const view = { satellite: "", page: 1 };

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/satelital"; }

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

  function providers() { return window.SAT.catalog.providers; }
  function find(list, key) { return (list || []).find(function (x) { return x.key === key; }); }
  function provider() { return find(providers(), $("sat-provider").value); }
  function product() { const p = provider(); return p ? find(p.products, $("sat-product").value) : undefined; }

  // ------------------------------------------------------------------ listas dependientes: proveedor → producto → satélite
  function options(sel, items, keep) {
    sel.replaceChildren();
    items.forEach(function (o) {
      const opt = el("option", { value: o.value, text: o.text });
      opt.disabled = !!o.disabled;
      sel.appendChild(opt);
    });
    const usable = Array.from(sel.options).filter(function (o) { return !o.disabled; });
    const same = usable.find(function (o) { return o.value === keep; }) || usable[0];
    sel.value = same ? same.value : "";
    sel.disabled = !usable.length;
  }

  function fillProviders(keep) {
    options($("sat-provider"), providers().map(function (p) {
      return { value: p.key, text: p.label + (p.missing.length ? " · falta " + p.missing.join(", ") : ""), disabled: p.missing.length > 0 };
    }), keep.provider);
    $("sat-provider-note").textContent = providers().some(function (p) { return p.missing.length; })
      ? "Los proveedores deshabilitados necesitan credenciales en .env." : "";
    fillProducts(keep);
  }

  function fillProducts(keep) {
    const p = provider();
    options($("sat-product"), (p ? p.products : []).map(function (x) { return { value: x.key, text: x.label }; }), (keep || {}).product);
    onProduct(keep);
  }

  function onProduct(keep) {
    const p = product();
    options($("sat-satellite"), (p ? p.satellites : []).map(function (x) { return { value: x.key, text: x.label }; }), (keep || {}).satellite);
    $("sat-cloud-note").textContent = !p || p.cloud_filter ? "" : "Este producto no siempre informa nubosidad: se filtra solo cuando el dato existe.";
    $("sat-from").disabled = $("sat-to").disabled = !!(p && p.ignore_dates);
    renderBands(p, p ? p.default_bands : []);
  }

  /* El catálogo cambió en «Gestionar listas»: rehace las listas y conserva lo elegido si sigue existiendo. */
  function setCatalog(cat) {
    const keep = { provider: $("sat-provider").value, product: $("sat-product").value, satellite: $("sat-satellite").value };
    window.SAT.catalog = { providers: cat.providers, auth: cat.auth };
    fillProviders(keep);
  }

  function renderBands(p, checked) {
    const host = $("sat-bands");
    host.innerHTML = "";
    (p ? p.bands : []).forEach(function ([key, label]) {
      const input = el("input", { type: "checkbox", name: "bands", value: key });
      input.checked = checked.indexOf(key) >= 0;
      host.appendChild(el("label", { class: "chip", title: key }, [input, document.createTextNode(" " + label)]));
    });
  }

  function body() {
    const bbox = ["w", "s", "e", "n"].map(function (k) { return $("sat-bbox-" + k).value; });
    return {
      satellite: $("sat-satellite").value,
      product: $("sat-product").value,
      provider: $("sat-provider").value,
      date_from: $("sat-from").value,
      date_to: $("sat-to").value,
      max_cloud: $("sat-cloud").value,
      max_scenes: Number($("sat-max").value),
      bands: Array.from(document.querySelectorAll("#sat-bands input:checked")).map(function (c) { return c.value; }),
      bbox: bbox.every(function (v) { return v !== ""; }) ? bbox.map(Number) : null,
    };
  }

  function preview() {
    const out = $("sat-preview-out");
    out.textContent = "Buscando…";
    apiFetch(base() + "/search", { json: body() }).then(function (r) {
      out.innerHTML = "";
      const head = r.total + " escena(s) · " + r.files + " archivo(s) a descargar" +
        (r.total > r.scenes.length ? " (se muestran las primeras " + r.scenes.length + ")" : "");
      out.appendChild(el("div", { class: "alert alert-info py-2 mb-2", text: head }));
      if (!r.scenes.length) return;
      const tbody = el("tbody");
      r.scenes.forEach(function (s) {
        tbody.appendChild(el("tr", {}, [
          el("td", { text: (s.acquired || "").slice(0, 10) }),
          el("td", { class: "small", text: s.item_id }),
          el("td", { text: s.platform || "" }),
          el("td", { text: s.cloud_cover === null ? "—" : fmt(s.cloud_cover, 1) + " %" }),
          el("td", { class: "small", text: Object.keys(s.assets).join(", ") }),
        ]));
      });
      out.appendChild(el("div", { class: "table-responsive" }, [el("table", { class: "table table-sm mb-0" }, [
        el("thead", {}, [el("tr", {}, ["Fecha", "Escena", "Plataforma", "Nubes", "Bandas"].map(function (h) { return el("th", { text: h }); }))]),
        tbody])]));
    }).catch(function (e) { out.innerHTML = ""; out.appendChild(el("div", { class: "alert alert-danger py-2", text: e.message })); });
  }

  function submit(ev) {
    ev.preventDefault();
    apiFetch(base() + "/download", { json: body() }).then(function (r) {
      toast("Descarga #" + r.job_id + " en segundo plano");
      refresh();
    }).catch(function (e) { toast(e.message, "error"); });
  }

  // ------------------------------------------------------------------ trabajos y escenas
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
    } else {
      const b = el("button", { class: "btn btn-sm btn-outline-dark", title: "Relanzar / reanudar (salta lo ya descargado)", type: "button" }, [el("i", { class: "fa-solid fa-rotate-right" })]);
      b.addEventListener("click", function () {
        apiFetch(base() + "/jobs/" + j.id + "/retry", { json: {} }).then(function (r) { toast("Descarga #" + r.job_id + " lanzada"); refresh(); })
          .catch(function (e) { toast(e.message, "error"); });
      });
      actions.appendChild(b);
    }
    const log = el("details", { class: "small" }, [el("summary", { text: j.message || "" }), el("pre", { class: "job-log mt-1 mb-0", text: (j.log_tail || []).join("\n") })]);
    return el("tr", { "data-job": String(j.id) }, [
      el("td", { text: String(j.id) }),
      el("td", { class: "small", text: (p.satellite || "") + " · " + (p.product || "") }),
      el("td", { class: "small text-nowrap", text: (p.date_from || "") + " → " + (p.date_to || "") }),
      el("td", {}, [badge(j.status)]),
      el("td", {}, [el("div", { class: "progress" }, [bar]), el("div", { class: "small text-muted", text: (j.done_units || 0) + " / " + (j.total_units || 0) + " archivos" })]),
      el("td", {}, [log]),
      actions,
    ]);
  }

  function renderJobs(r) {
    const jobs = r.jobs;
    jobsPage = r.jobs_meta.page;
    renderPager($("sat-jobs-pager"), r.jobs_meta, function (n) { jobsPage = n; refresh(); });
    const tbody = $("sat-jobs");
    tbody.innerHTML = "";
    if (!jobs.length) { tbody.appendChild(el("tr", {}, [el("td", { colspan: "7", class: "text-muted small", text: "Aún no hay descargas." })])); return; }
    jobs.forEach(function (j) { tbody.appendChild(jobRow(j)); });
  }

  /* Escenas por satélite: el servidor entrega una página del satélite elegido en las pestañas. */
  function renderScenes(r) {
    view.satellite = r.satellite;
    view.page = r.meta.page;
    const all = r.groups.reduce(function (n, g) { return n + g.n; }, 0);
    $("sat-n-scenes").textContent = String(all);
    const tabs = $("sat-scene-tabs");
    tabs.replaceChildren();
    if (all) {
      [{ key: "", label: "Todos", n: all }].concat(r.groups).forEach(function (g) {
        const b = el("button", { type: "button", class: "nav-link py-1" + (g.key === r.satellite ? " active" : ""), "data-sat": g.key, text: g.label + " (" + g.n + ")" });
        b.addEventListener("click", function () { loadScenes(g.key, 1); });
        tabs.appendChild(el("li", { class: "nav-item" }, [b]));
      });
    }
    const tbody = $("sat-scenes");
    tbody.innerHTML = "";
    if (!r.scenes.length) tbody.appendChild(el("tr", {}, [el("td", { colspan: "8", class: "text-muted small", text: "Aún no hay escenas descargadas." })]));
    r.scenes.forEach(function (s) {
      tbody.appendChild(el("tr", { title: s.folder || "" }, [
        el("td", { text: s.acquired }), el("td", { text: s.satellite_label }), el("td", { class: "small", text: s.product }),
        el("td", { class: "small", text: s.item_id }),
        el("td", { text: s.cloud_cover === null ? "—" : fmt(s.cloud_cover, 1) + " %" }),
        el("td", { class: "small", text: s.bands.join(", ") }), el("td", { text: fmt(s.mb, 1) }),
        el("td", {}, [el("span", { class: "badge " + (s.status === "done" ? "bg-success" : s.status === "partial" ? "bg-warning text-dark" : "bg-danger"),
          text: { done: "completa", partial: "parcial", error: "error" }[s.status] || s.status })]),
      ]));
    });
    renderPager($("sat-scenes-pager"), r.meta, function (n) { loadScenes(view.satellite, n); });
  }

  function loadScenes(satellite, page) {
    view.satellite = satellite;
    view.page = page;
    return apiFetch(base() + "/escenas?satellite=" + encodeURIComponent(satellite) + "&page=" + page, { method: "GET" })
      .then(function (r) { if (view.satellite === satellite && view.page === page) renderScenes(r); })
      .catch(function (e) { toast(e.message, "error"); });
  }

  // ------------------------------------------------------------------ área de trabajo
  function uploadShape(ev) {
    ev.preventDefault();
    const files = Array.from($("sat-shape-files").files);
    if (!files.length) { toast("Seleccione el shapefile (.zip, o .shp, .shx, .dbf y .prj)", "error"); return; }
    const fd = new FormData();
    files.forEach(function (f) { fd.append("files", f); });
    fd.append("epsg", $("sat-shape-epsg").value);
    $("sat-shape-send").disabled = true;
    apiFetch("/projects/" + window.APP.pid + "/datos/shape", { formData: fd }).then(function (r) {
      ["w", "s", "e", "n"].forEach(function (k, i) { $("sat-bbox-" + k).value = Number(r.bbox_4326[i]).toFixed(6); });
      $("sat-area-note").textContent = "· tomada del shape activo del proyecto (" + fmt(r.area_km2, 0) + " km²)";
      $("sat-shape-card").remove();
      toast("Área de trabajo cargada");
    }).catch(function (e) { toast(e.message, "error"); $("sat-shape-send").disabled = false; });
  }

  function setRes(key, value) {
    const n = document.querySelector('[data-res="' + key + '"]');
    if (n && value !== undefined && value !== null) n.textContent = String(value);
  }

  function refresh() {
    clearTimeout(pollTimer);
    return apiFetch(base() + "/status?jobs_page=" + jobsPage, { method: "GET" }).then(function (r) {
      renderJobs(r);
      loadScenes(view.satellite, view.page);
      setRes("running", r.running); setRes("queued", r.queued); setRes("workers", r.workers.workers);
      setRes("ram", r.resources.ram_free_gb); setRes("disk", r.resources.disk_free_gb);
      pollTimer = setTimeout(refresh, r.running + r.queued ? 2000 : 15000);
    }).catch(function (e) { toast(e.message, "error"); pollTimer = setTimeout(refresh, 10000); });
  }

  function init() {
    const today = new Date();
    const past = new Date(today.getFullYear(), today.getMonth() - 1, today.getDate());
    $("sat-to").value = today.toISOString().slice(0, 10);
    $("sat-from").value = past.toISOString().slice(0, 10);
    $("sat-provider").addEventListener("change", function () { fillProducts(); });
    $("sat-product").addEventListener("change", function () { onProduct(); });
    $("sat-bands-default").addEventListener("click", function () { const p = product(); renderBands(p, p ? p.default_bands : []); });
    $("sat-bands-none").addEventListener("click", function () { renderBands(product(), []); });
    $("sat-preview").addEventListener("click", preview);
    $("form-sat").addEventListener("submit", submit);
    if ($("sat-shape-form")) $("sat-shape-form").addEventListener("submit", uploadShape);
    fillProviders({});
    SatelliteCatalog.init(setCatalog);
    renderJobs(window.SAT.jobs);
    renderScenes(window.SAT.scenes);
    refresh();
  }

  return { init: init };
})();
