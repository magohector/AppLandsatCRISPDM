/* Sprint 10: armonización de dos satélites. Lanza el trabajo, lo sigue y muestra el ajuste por banda, el error y el
   sesgo antes y después en las celdas de validación, la dispersión y el mapa de procedencia. */
const PageArmonizacion = (function () {
  "use strict";

  const ACTIVE = ["pending", "running"];
  const BEFORE = "#d62728", AFTER = "#1f77b4";
  const ORIGIN = { ambos: ["Ambos satélites", "#2ca02c"], referencia: ["Solo referencia", "#1f77b4"], otro: ["Solo el otro", "#d62728"] };
  const REGION = { azul: "Azul", verde: "Verde", rojo: "Rojo", nir: "NIR", swir1: "SWIR 1", swir2: "SWIR 2" };
  let pollTimer = null;
  let jobsPage = 1;
  let lastDone = null;       // último terminado ya mostrado
  let current = null;        // {id, res}
  let last = { images: [], datasets: [], has_shape: false }, knownImages = "", sending = false;
  let known = "";            // ids de datasets ya pintados en los selectores

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/armonizacion"; }
  function n(v, d) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function el(tag, attrs, children) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (k === "text") e.textContent = v; else if (k === "class") e.className = v; else e.setAttribute(k, v);
    });
    (children || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }

  // ------------------------------------------------------------------ formulario
  function source() { return $("hz-src-ds").checked ? "datasets" : "imagenes"; }
  function options(sel, items, pick) {                // conserva lo elegido si sigue disponible
    const keep = sel.value;
    sel.innerHTML = "";
    items.forEach(function (i) { sel.appendChild(el("option", { value: i[0], text: i[1] })); });
    sel.value = items.some(function (i) { return i[0] === keep; }) ? keep : pick;
  }
  function renderSources(st) {
    last = st;
    const key = JSON.stringify([st.images, st.datasets.map(function (d) { return d.id; })]);
    if (key !== knownImages) {
      knownImages = key;
      const sats = st.images.map(function (i) { return [i.satellite, i.label + " · " + i.n + (i.n === 1 ? " escena" : " escenas") + " (" + i.from + (i.from === i.to ? "" : " a " + i.to) + ")"]; });
      const ls = sats.find(function (i) { return /^landsat/.test(i[0]); }) || sats[0];
      const ot = sats.find(function (i) { return ls && i[0] !== ls[0]; }) || sats[0];
      options($("hz-iref"), sats, ls ? ls[0] : "");
      options($("hz-iother"), sats, ot ? ot[0] : "");
      options($("hz-target"), [["", "Sin objetivo: solo características"]].concat(st.datasets.filter(function (d) { return d.target; }).map(function (d) {
        return [String(d.id), d.target + " de " + d.filename + " (" + d.n_rows + " filas)" + (d.sintetico ? " · sintético" : "")]; })), "");
    }
    renderDatasets(st.datasets);
    toggleSource();
  }
  function toggleSource() {
    const img = source() === "imagenes";
    document.querySelectorAll(".hz-img").forEach(function (e) { e.classList.toggle("d-none", !img); });
    document.querySelectorAll(".hz-ds").forEach(function (e) { e.classList.toggle("d-none", img); });
    let need = "";
    if (img && last.images.length < 2) need = "Se necesitan escenas completas de dos satélites (Landsat 7 C2 L2 y MODIS MOD09A1, con sus bandas y la de calidad). Descárguelas en Satélite.";
    else if (img && !last.has_shape) need = "Suba el shape del área en Datos: delimita la malla común.";
    else if (!img && last.datasets.length < 2) need = "Se necesitan dos datasets con mapeo confirmado. Súbalos en Datos o genérelos en Distribuido.";
    $("hz-need").textContent = need;
    $("hz-need").classList.toggle("d-none", !need);
    $("hz-run").disabled = !!need || sending;
  }
  function renderDatasets(ds) {
    const key = ds.map(function (d) { return d.id; }).join(",");
    if (key === known) return;                       // no pisa lo que el usuario está eligiendo
    known = key;
    const ref = $("hz-ref"), other = $("hz-other"), keep = [ref.value, other.value];
    [ref, other].forEach(function (sel) {
      sel.innerHTML = "";
      ds.forEach(function (d) {
        const o = el("option", { value: String(d.id), text: d.filename + " (" + d.n_rows + " filas" + (d.target ? ", objetivo " + d.target : ", sin objetivo") + ")" + (d.sintetico ? " · sintético" : "") });
        o.dataset.sensor = d.sensor || "";
        sel.appendChild(o);
      });
    });
    const has = function (v) { return ds.some(function (d) { return String(d.id) === v; }); };
    // por omisión: el último Landsat como referencia y el último dataset de otro satélite
    const rev = ds.slice().reverse();
    const a = rev.find(function (d) { return /^landsat/.test(d.sensor || ""); }) || rev.find(function (d) { return d.sensor; }) || ds[0];
    const b = a && (rev.find(function (d) { return d.sensor && d.sensor !== a.sensor; }) || rev.find(function (d) { return d.id !== a.id; }));
    if (has(keep[0])) ref.value = keep[0]; else if (a) { ref.value = String(a.id); syncSensor(ref, $("hz-sref")); }
    if (has(keep[1])) other.value = keep[1]; else if (b) { other.value = String(b.id); syncSensor(other, $("hz-sother")); }
  }
  function syncSensor(sel, target) {
    const o = sel.selectedOptions[0];
    target.value = o ? o.dataset.sensor : "";
  }

  function submit(ev) {
    ev.preventDefault();
    const img = source() === "imagenes";
    const body = {
      source: source(), ref_id: Number($("hz-ref").value), other_id: Number($("hz-other").value),
      sensor_ref: $(img ? "hz-iref" : "hz-sref").value, sensor_other: $(img ? "hz-iother" : "hz-sother").value,
      date_from: $("hz-from").value, date_to: $("hz-to").value, target_id: $("hz-target").value,
      combine: $("hz-combine").value, only_common: $("hz-scope").value === "comunes",
      cell_m: $("hz-cell").value, min_coverage_pct: $("hz-cover").value, holdout_pct: $("hz-holdout").value,
      block_km: $("hz-block").value, seed: $("hz-seed").value, keep_extra: $("hz-extra").checked,
    };
    sending = true; toggleSource();
    apiFetch(base() + "/run", { json: body }).then(function (r) {
      toast("Armonización #" + r.job_id + " en segundo plano");
      return refresh();
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { sending = false; toggleSource(); });
  }

  // ------------------------------------------------------------------ trabajos
  function badge(status) {
    const cls = { done: "bg-success", error: "bg-danger", cancelled: "bg-secondary", running: "bg-primary", pending: "bg-warning text-dark" }[status] || "bg-light text-dark";
    return el("span", { class: "badge " + cls, text: esEstado(status) });
  }
  function renderJobs(st) {
    const jobs = st.jobs;
    jobsPage = st.jobs_meta.page;
    renderPager($("hz-jobs-pager"), st.jobs_meta, function (n) { jobsPage = n; refresh(); });
    const tbody = $("hz-jobs");
    const open = new Set(Array.from(tbody.querySelectorAll("tr[data-job] details[open]")).map(function (d) { return d.closest("tr").dataset.job; }));
    tbody.innerHTML = "";
    if (!jobs.length) { tbody.appendChild(el("tr", {}, [el("td", { colspan: "6", class: "text-muted small", text: "Aún no hay armonizaciones." })])); return; }
    jobs.forEach(function (j) {
      const pct = Math.round(j.progress || 0);
      const actions = el("td", { class: "text-nowrap" });
      if (j.status === "done") {
        const b = el("button", { class: "btn btn-sm btn-outline-primary", type: "button", text: "Ver" });
        b.addEventListener("click", function () { openResult(j.id); });
        actions.appendChild(b);
      } else if (ACTIVE.indexOf(j.status) >= 0) {
        const b = el("button", { class: "btn btn-sm btn-outline-danger", title: "Cancelar", type: "button" }, [el("i", { class: "fa-solid fa-ban" })]);
        b.disabled = j.cancel_requested;
        b.addEventListener("click", function () { apiFetch("/api/jobs/" + j.id + "/cancel").then(refresh).catch(function (e) { toast(e.message, "error"); }); });
        actions.appendChild(b);
      }
      const details = el("details", { class: "small" }, [el("summary", { text: j.message || "" }), el("pre", { class: "job-log mt-1 mb-0", text: (j.log_tail || []).join("\n") })]);
      if (open.has(String(j.id))) details.open = true;
      tbody.appendChild(el("tr", { "data-job": String(j.id), "data-status": j.status }, [
        el("td", { text: String(j.id) }), el("td", { class: "small text-break", text: (j.result || {}).dataset || "—" }), el("td", {}, [badge(j.status)]),
        el("td", {}, [el("div", { class: "progress" }, [el("div", { class: "progress-bar bg-unir", style: "width:" + pct + "%", text: pct + "%" })])]),
        el("td", {}, [details]), actions]));
    });
  }

  // ------------------------------------------------------------------ resultados
  function openResult(id) {
    return apiFetch(base() + "/resultados/" + id, { method: "GET" }).then(function (r) {
      current = { id: id, res: r.resultado };
      renderResult();
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function renderResult() {
    const res = current.res;
    $("hz-empty").classList.add("d-none");
    $("hz-body").classList.remove("d-none");
    $("hz-title").textContent = "Armonización #" + current.id + " · " + res.dataset;
    $("hz-dl-ds").setAttribute("href", base() + "/resultados/" + current.id + "/dataset.csv");
    $("hz-dl-cells").setAttribute("href", base() + "/resultados/" + current.id + "/celdas.csv");
    verdict(res);
    const pairs = {};
    res.bandas_homologas.forEach(function (p) { pairs[p.banda] = p.referencia + " ↔ " + p.otro; });
    const tbody = $("hz-table").querySelector("tbody");
    tbody.innerHTML = "";
    res.bandas.forEach(function (b) {
      tbody.appendChild(el("tr", { "data-banda": b.banda }, [
        el("td", { class: "fw-semibold", text: REGION[b.banda] }), el("td", { text: pairs[b.banda] }),
        el("td", { class: "text-end", text: n(b.ganancia, 3) }), el("td", { class: "text-end", text: n(b.desplazamiento, 4) }),
        el("td", { class: "text-end", text: n(b.antes.sesgo, 4) }), el("td", { class: "text-end", text: n(b.despues.sesgo, 4) }),
        el("td", { class: "text-end", text: n(b.antes.rmse, 4) }), el("td", { class: "text-end fw-semibold", text: n(b.despues.rmse, 4) }),
        el("td", { class: "text-end", text: n(b.despues.r2, 2) }), el("td", { class: "text-end", text: n(b.r_validacion, 2) }),
        el("td", {}, [el("span", { class: "badge me-1 " + (b.fiable ? "bg-success" : "bg-warning text-dark"), text: !b.fiable ? "revisar" : b.aplicado ? "ajustada" : "ya concuerda" }),
          document.createTextNode(b.avisos.join("; ") + (b.aplicado ? "" : (b.avisos.length ? ". " : "") + "Conserva su valor original"))])]));
    });
    const sel = $("hz-band");
    sel.innerHTML = "";
    res.bandas.forEach(function (b) { sel.appendChild(el("option", { value: b.banda, text: REGION[b.banda] })); });
    sel.value = res.bandas.some(function (b) { return b.banda === "nir"; }) ? "nir" : res.bandas[0].banda;
    const cats = res.bandas.map(function (b) { return REGION[b.banda]; });
    bars("hz-chart-rmse", "RMSE en validación", cats, res.bandas, "rmse");
    bars("hz-chart-bias", "Sesgo en validación (otro − referencia)", cats, res.bandas, "sesgo");
    chartScatter(); chartMap(res);
  }

  function verdict(res) {
    const ok = res.bandas.filter(function (b) { return b.fiable; }).length, total = res.bandas.length;
    const used = res.bandas.filter(function (b) { return b.aplicado; }).length;
    const f = res.filas;
    let txt = "Dataset «" + res.dataset + "»: " + f.total + " filas y " + res.columnas.length + " bandas en celdas de " + n(res.malla.celda_m, 0) + " m (" + f.ambos + " con ambos satélites, " + f.referencia + " solo con la referencia y " + f.otro + " solo con el otro). Al crearlo quedó como dataset activo.";
    if (!res.objetivo) txt += " Solo lleva características: para modelar, repita eligiendo una variable objetivo.";
    if (res.estaciones) txt += " " + res.estaciones.celdas_con_imagen + " de " + res.estaciones.celdas_con_estacion + " celdas con estación tienen imagen.";
    if (res.fechas_solapadas === false) txt += " Atención: las fechas de los dos satélites no se solapan.";
    txt += " En " + res.coincidentes.validacion + " celdas de validación, los satélites concuerdan en " + ok + " de " + total + " bandas; el ajuste reduce el error y se aplica en " + used + ".";
    if (ok < total) txt += " Atención: revise la columna Lectura de las bandas marcadas «revisar».";
    if (ok < total && f.otro && res.modo !== "conjunto") txt += " Las " + f.otro + " filas rellenadas solo con el otro satélite aportan poca información propia.";
    if (res.sintetico) txt += " La irradiancia es SINTÉTICA: el resultado solo valida el procedimiento.";
    $("hz-verdict").textContent = txt;
    $("hz-verdict").className = "alert py-2 " + (ok < total || res.sintetico ? "alert-warning" : "alert-info");
  }

  function hc(id, opts) {
    if (!window.Highcharts) return;
    opts.credits = { enabled: false };
    opts.plotOptions = Object.assign({ series: { animation: false, turboThreshold: 0 } }, opts.plotOptions || {});
    Highcharts.chart($(id), opts);
  }
  function bars(id, title, cats, bands, key) {
    hc(id, {
      chart: { type: "column" }, title: { text: title }, xAxis: { categories: cats }, yAxis: { title: { text: "Reflectancia" } },
      tooltip: { shared: true, valueDecimals: 4 },
      series: [{ name: "Antes del ajuste", color: BEFORE, data: bands.map(function (b) { return b.antes[key]; }) },
        { name: "Después del ajuste", color: AFTER, data: bands.map(function (b) { return b.despues[key]; }) }],
    });
  }
  function chartScatter() {
    if (!current) return;
    const band = $("hz-band").value;
    const pts = (current.res.puntos[band] || []).filter(function (p) { return p[0] !== null && p[1] !== null; });
    let lo = Infinity, hi = -Infinity;
    pts.forEach(function (p) { p.forEach(function (v) { if (v < lo) lo = v; if (v > hi) hi = v; }); });
    hc("hz-chart-scatter", {
      chart: { type: "scatter" }, title: { text: REGION[band] + ": otro satélite frente a la referencia (validación)" },
      xAxis: { title: { text: "Referencia" } }, yAxis: { title: { text: "Otro satélite" } }, tooltip: { valueDecimals: 4 },
      series: [
        { name: "Antes del ajuste", color: BEFORE, marker: { radius: 2.5, symbol: "circle" }, data: pts.map(function (p) { return [p[0], p[1]]; }) },
        { name: "Después del ajuste", color: AFTER, marker: { radius: 2.5, symbol: "circle" }, data: pts.map(function (p) { return [p[0], p[2]]; }) },
        { type: "line", name: "1:1", color: "#888", dashStyle: "Dash", marker: { enabled: false }, enableMouseTracking: false, data: [[lo, lo], [hi, hi]] }],
    });
  }
  function chartMap(res) {
    hc("hz-chart-map", {
      chart: { type: "scatter" }, title: { text: "Procedencia de las celdas" + (res.objetivo ? " con " + res.objetivo : "") + " (EPSG:3857, km)" },
      xAxis: { title: { text: "x (km)" } }, yAxis: { title: { text: "y (km)" } }, tooltip: { valueDecimals: 1 },
      series: Object.keys(ORIGIN).map(function (o) {
        return { name: ORIGIN[o][0], color: ORIGIN[o][1], marker: { radius: o === "ambos" ? 2.5 : 4, symbol: "circle" },
          data: res.mapa.filter(function (p) { return p[2] === o; }).map(function (p) { return [p[0] / 1000, p[1] / 1000]; }) };
      }).filter(function (s) { return s.data.length; }),
    });
  }

  function refresh() {
    clearTimeout(pollTimer);
    return apiFetch(base() + "/status?jobs_page=" + jobsPage, { method: "GET" }).then(function (r) {
      renderJobs(r);
      renderSources(r);
      if (r.last_done && r.last_done !== lastDone && !r.running) openResult(r.last_done);
      if (!r.running) lastDone = r.last_done;
      pollTimer = setTimeout(refresh, r.running ? 1500 : 15000);
    }).catch(function (e) { toast(e.message, "error"); pollTimer = setTimeout(refresh, 10000); });
  }

  function init() {
    $("hz-form").addEventListener("submit", submit);
    $("hz-ref").addEventListener("change", function () { syncSensor($("hz-ref"), $("hz-sref")); });
    $("hz-other").addEventListener("change", function () { syncSensor($("hz-other"), $("hz-sother")); });
    $("hz-combine").addEventListener("change", function () { if ($("hz-combine").value === "referencia") $("hz-scope").value = "todas"; });
    $("hz-scope").addEventListener("change", function () { if ($("hz-scope").value === "comunes" && $("hz-combine").value === "referencia") $("hz-combine").value = "promedio"; });
    $("hz-band").addEventListener("change", chartScatter);
    document.querySelectorAll("input[name=hz-source]").forEach(function (r) { r.addEventListener("change", toggleSource); });
    renderSources(window.HZ);
    renderJobs(window.HZ);
    lastDone = window.HZ.last_done;
    if (lastDone) openResult(lastDone);
    pollTimer = setTimeout(refresh, window.HZ.jobs_running + window.HZ.jobs_queued ? 1500 : 15000);
  }

  return { init: init };
})();
