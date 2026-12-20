/* Serie de escenas (sprint 12): catálogo, piloto y carga completa con estimación previa. */
const PageEscenas = (function () {
  "use strict";
  const COLORS = { landsat7: "#EE6946", landsat8: "#0098CD", landsat9: "#1F4E79", terra: "#4C9A5B", aqua: "#8A8A8A" };
  let state = null, page = 1, busy = false, touched = false;

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/escenas"; }
  function n(v, d) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO", { maximumFractionDigits: d || 0 }); }
  function size(b) { return b === null || b === undefined ? "—" : b >= 1e9 ? n(b / 1e9, 1) + " GB" : n(b / 1e6, b < 1e7 ? 1 : 0) + " MB"; }
  function time(s) { return s === null || s === undefined ? "—" : s >= 5400 ? n(s / 3600, 1) + " h" : s >= 90 ? n(s / 60) + " min" : n(s) + " s"; }
  function row(cells, tag) {
    const tr = document.createElement("tr");
    cells.forEach(function (c) { const td = document.createElement(tag || "td"); td.textContent = c; tr.append(td); });
    return tr;
  }
  function sensors() { return Array.from(document.querySelectorAll("input[name=sr-sensor]:checked")).map(function (c) { return c.value; }); }
  function filter() { return { d0: $("sr-from").value, d1: $("sr-to").value, cloud: $("sr-cloud").value, cover: $("sr-cover").value, sensors: sensors(), lectura: $("sr-read").value }; }
  function chosen() { const s = sensors(); return state.sensores.filter(function (r) { return s.indexOf(r.sensor) >= 0; }); }
  function sum(rows, k) { return rows.reduce(function (a, r) { return a + (r[k] || 0); }, 0); }
  function measured(rows) { return rows.length === sensors().length && rows.length > 0 && rows.every(function (r) { return r.bytes_escena !== undefined; }); }

  function draw() {
    const box = $("sr-pg");
    const errs = Object.values(state.bases).map(function (b) { return b.error; }).filter(Boolean);
    const msg = state.faltan.length ? "Configure PostgreSQL en .env: " + state.faltan.join(", ") : errs.length ? "PostgreSQL: " + errs[0] : "";
    box.textContent = msg;
    box.classList.toggle("d-none", !msg);
    const t = $("sr-table");
    t.tBodies[0].replaceChildren(...state.sensores.map(function (r) {
      const tr = row([r.nombre, n(r.catalogo), n(r.elegidas), n(r.cargadas), n(r.vacias), n(r.errores), n(r.pendientes), n(r.filas), size(r.falta_bytes), time(r.falta_segundos), size(r.falta_disco)]);
      tr.dataset.sensor = r.sensor;
      return tr;
    }));
    if (!state.sensores.length) {
      const tr = row(["Todavía no hay catálogo. Actualícelo para ver cuántas escenas hay."]);
      tr.cells[0].colSpan = 11;
      t.tBodies[0].append(tr);
    }
    const rows = chosen(), ready = measured(rows), left = sum(rows, "pendientes");
    t.tFoot.replaceChildren(...(state.sensores.length ? [row(["Total elegido", n(sum(rows, "catalogo")), n(sum(rows, "elegidas")), n(sum(rows, "cargadas")), n(sum(rows, "vacias")), n(sum(rows, "errores")), n(left), n(sum(rows, "filas")),
      ready ? size(sum(rows, "falta_bytes")) : "—", ready ? time(sum(rows, "falta_segundos")) : "—", ready ? size(sum(rows, "falta_disco")) : "—"], "th")] : []));
    $("sr-note").textContent = (ready ? "Lo que falta se calcula con el promedio por escena de las ya leídas. " : "Cargue el piloto para estimar cuánto falta. ") +
      "Si cambia la lectura, las escenas Landsat ya leídas se vuelven a leer para no mezclar resoluciones. Disco libre: " + n(state.libre_gb, 1) + " GB; la carga se detiene si bajan de " + state.minimo_gb + " GB.";
    $("sr-all").disabled = busy || !ready || !left;
    chart();
  }

  function chart() {
    const months = Array.from(new Set(state.meses.map(function (m) { return m.mes; }))).sort();
    $("sr-months").classList.toggle("d-none", !months.length);
    if (!months.length) return;
    const keys = Object.keys(window.SR.sensors).filter(function (k) { return state.meses.some(function (m) { return m.sensor === k; }); });
    Highcharts.chart($("sr-months"), { chart: { type: "column" }, title: { text: "Puntos despejados por mes" }, credits: { enabled: false }, exporting: { enabled: false },
      xAxis: { categories: months, tickInterval: Math.max(1, Math.ceil(months.length / 12)) }, yAxis: { title: { text: "Puntos" }, min: 0 },
      plotOptions: { column: { stacking: "normal", borderWidth: 0 } },
      series: keys.map(function (k) {
        const by = {};
        state.meses.forEach(function (m) { if (m.sensor === k) by[m.mes] = m.puntos; });
        return { name: window.SR.sensors[k], color: COLORS[k], data: months.map(function (m) { return by[m] || 0; }) };
      }) });
  }

  function refresh() {
    const f = filter();
    if (!f.sensors.length || !f.d0 || !f.d1) return Promise.resolve();
    const q = new URLSearchParams({ d0: f.d0, d1: f.d1, cloud: f.cloud, cover: f.cover, lectura: f.lectura, sensors: f.sensors.join(",") });
    return apiFetch(base() + "/resumen?" + q, { method: "GET" }).then(function (r) { state = r.state; draw(); }).catch(function (e) { toast(e.message, "error"); });
  }

  function list(p) {
    page = p || 1;
    if (!touched && state.sensores.length && !state.sensores.some(function (r) { return r.sensor === $("sr-f-sensor").value; })) $("sr-f-sensor").value = state.sensores[0].sensor;
    const q = new URLSearchParams({ sensor: $("sr-f-sensor").value, estado: $("sr-f-state").value, page: page });
    $("sr-csv").href = base() + "/promedio.csv?" + new URLSearchParams({ sensor: $("sr-f-sensor").value, d0: $("sr-from").value, d1: $("sr-to").value });
    apiFetch(base() + "/lista?" + q, { method: "GET" }).then(function (r) {
      $("sr-list").tBodies[0].replaceChildren(...r.escenas.map(function (e) {
        const tr = row([e.item_id, e.fecha, e.tesela || "—", e.nubes === null ? "—" : n(e.nubes) + " %", n(e.cobertura, 1) + " %", window.SR.states[e.estado] || e.estado, n(e.validos), e.bytes === null ? "—" : n(e.bytes / 1e6, 1)]);
        if (e.error) tr.title = e.error;
        return tr;
      }));
      if (!r.escenas.length) { const tr = row(["No hay escenas con ese filtro."]); tr.cells[0].colSpan = 8; $("sr-list").tBodies[0].append(tr); }
      renderPager($("sr-pager"), r.meta, list);
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function setBusy(v) {
    busy = v;
    document.querySelectorAll("#form-series [data-accion]").forEach(function (b) { if (b.id !== "sr-all") b.disabled = v; });
    draw();
  }

  function follow(promise) {
    const panel = document.querySelector('[data-job-id="series"]') || document.querySelector("[data-job-panel]");
    setBusy(true);
    const timer = setInterval(refresh, 15000);
    return runJob(panel, promise).then(function (job) {
      toast(job.status === "done" ? "Carga terminada" : job.message || "La carga se detuvo", job.status === "error" ? "error" : undefined);
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { clearInterval(timer); setBusy(false); refresh().then(function () { list(1); }); });
  }
  function run(action, extra) {
    if (!sensors().length) { toast("Elija al menos un sensor", "error"); return; }
    follow(apiFetch(base() + "/run", { json: Object.assign({ accion: action }, filter(), extra || {}) }));
  }
  function ask() {
    const rows = chosen();
    $("sr-confirm-text").textContent = "Se leerán " + n(sum(rows, "pendientes")) + " escenas: unos " + size(sum(rows, "falta_bytes")) + " de tráfico, " +
      time(sum(rows, "falta_segundos")) + " y " + size(sum(rows, "falta_disco")) + " en PostgreSQL. Puede cancelar cuando quiera y seguir después. ¿Cargarlas ahora?";
    $("sr-confirm").classList.remove("d-none");
    $("sr-yes").focus();
  }

  function init() {
    state = window.SR.state;
    draw();
    list(1);
    $("form-series").addEventListener("submit", function (e) { e.preventDefault(); });
    $("form-series").addEventListener("change", function () { $("sr-confirm").classList.add("d-none"); refresh(); });
    document.querySelectorAll("#form-series [data-accion]").forEach(function (b) {
      b.addEventListener("click", function () { if (b.dataset.accion === "completa") ask(); else run(b.dataset.accion); });
    });
    $("sr-yes").addEventListener("click", function () { $("sr-confirm").classList.add("d-none"); run("completa", { confirmar: true }); });
    $("sr-no").addEventListener("click", function () { $("sr-confirm").classList.add("d-none"); });
    ["sr-f-sensor", "sr-f-state"].forEach(function (id) { $(id).addEventListener("change", function () { touched = true; list(1); }); });
    if (window.SR.job) follow(Promise.resolve({ job_id: window.SR.job }));
  }
  return { init: init };
})();
