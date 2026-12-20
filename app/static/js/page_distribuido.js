/* Módulo 3: procesamiento distribuido (TFM §4.1.3, Ec. 25-30). Perfil del equipo y de PostgreSQL, lanzamiento y
   seguimiento de corridas (polling de /distribuido/status), medición del número de procesos y descarga de R3. */
const PageDistribuido = (function () {
  "use strict";

  const ACTIVE = ["pending", "running"];
  const SAT_LABEL = { landsat7: "Landsat 7", modis: "MODIS" };
  let pollTimer = null;
  let lastChart = "";
  let jobsPage = 1;
  let runsPage = 1;
  let irradiance = null;
  let chosen = null;         // corrida de la gráfica, "satélite:id"
  let manual = false;        // true cuando la eligió el usuario

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/distribuido"; }
  function num(v) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO"); }
  function sec(v) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO", { minimumFractionDigits: 3, maximumFractionDigits: 3 }); }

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

  // ------------------------------------------------------------------ perfil
  function loadProfile() {
    const host = $("dp-profile");
    apiFetch(base() + "/perfil?satellite=" + encodeURIComponent($("dp-sat").value), { method: "GET" }).then(function (r) {
      const p = r.perfil, s = p.pg || {};
      host.innerHTML = "";
      const rows = [
        ["Servidor", p.host + " · PostgreSQL " + (s.server_version || "")],
        ["Equipo de la app", num(p.nucleos_logicos) + " núcleos lógicos · RAM " + (p.ram_gb === null ? "—" : num(p.ram_gb) + " GB")],
        ["max_connections / reservadas", (s.max_connections || "—") + " / " + (s.superuser_reserved_connections || "0") + (s.reserved_connections ? " + " + s.reserved_connections : "")],
        ["Conexiones activas", num(p.conexiones_activas)],
        ["max_worker_processes · max_parallel_workers · por gather", [s.max_worker_processes, s.max_parallel_workers, s.max_parallel_workers_per_gather].join(" · ")],
        ["work_mem · shared_buffers · effective_cache_size", [s.work_mem, s.shared_buffers, s.effective_cache_size].join(" · ")],
        ["Procesos posibles", num(p.max_procesos) + " (conexiones libres) · se medirán: " + r.candidatos.join(", ")],
      ];
      host.appendChild(el("table", { class: "table table-sm mb-0" }, [el("tbody", {}, rows.map(function ([k, v]) {
        return el("tr", {}, [el("th", { class: "fw-normal text-muted", text: k }), el("td", { text: v })]);
      }))]));
    }).catch(function (e) {
      host.innerHTML = "";
      host.appendChild(el("div", { class: "text-danger", text: "No se pudo consultar PostgreSQL: " + e.message }));
    });
  }

  // ------------------------------------------------------------------ lanzar
  function submit(ev) {
    ev.preventDefault();
    if (source() === "csv" && !irradiance) { toast("Cargue primero el CSV con la irradiancia", "error"); return; }
    manual = false;          // al terminar se muestra la corrida nueva
    const body = {
      satellite: $("dp-sat").value, source: source(), date_from: $("dp-from").value || null, date_to: $("dp-to").value || null,
      processes: $("dp-procs").value, repeats: Number($("dp-reps").value || 3),
      stations: Number($("dp-stations").value || 434), seed: Number($("dp-seed").value || 0), regenerate: $("dp-regen").checked,
    };
    $("dp-run").disabled = true;
    apiFetch(base() + "/run", { json: body }).then(function (r) {
      toast("Procesamiento distribuido #" + r.job_id + " en segundo plano");
      refresh();
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { $("dp-run").disabled = false; });
  }

  // ------------------------------------------------------------------ trabajos
  function badge(status) {
    const cls = { done: "bg-success", error: "bg-danger", cancelled: "bg-secondary", running: "bg-primary", pending: "bg-warning text-dark" }[status] || "bg-light text-dark";
    return el("span", { class: "badge " + cls, text: esEstado(status) });
  }

  function jobRow(j) {
    const p = j.params || {};
    const pct = Math.round(j.progress || 0);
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
    return el("tr", { "data-job": String(j.id) }, [
      el("td", { text: String(j.id) }), el("td", { text: p.sensor ? "Serie: " + p.sensor : SAT_LABEL[p.satellite] || p.satellite || "" }),
      el("td", { text: String(p.processes || "") }), el("td", {}, [badge(j.status)]),
      el("td", {}, [el("div", { class: "progress" }, [el("div", { class: "progress-bar bg-unir", role: "progressbar", style: "width:" + pct + "%", text: pct + "%" })])]),
      el("td", {}, [el("details", { class: "small" }, [el("summary", { text: j.message || "" }), el("pre", { class: "job-log mt-1 mb-0", text: (j.log_tail || []).join("\n") })])]),
      actions,
    ]);
  }

  function renderJobs(st) {
    const jobs = st.jobs;
    jobsPage = st.jobs_meta.page;
    renderPager($("dp-jobs-pager"), st.jobs_meta, function (n) { jobsPage = n; refresh(); });
    const tbody = $("dp-jobs");
    const open = new Set(Array.from(tbody.querySelectorAll("tr[data-job] details[open]")).map(function (d) { return d.closest("tr").dataset.job; }));
    tbody.innerHTML = "";
    if (!jobs.length) { tbody.appendChild(el("tr", {}, [el("td", { colspan: "7", class: "text-muted small", text: "Aún no hay corridas." })])); return; }
    jobs.forEach(function (j) {
      const row = jobRow(j);
      if (open.has(String(j.id))) row.querySelector("details").open = true;
      tbody.appendChild(row);
    });
  }

  // ------------------------------------------------------------------ irradiancia desde CSV
  function source() { return $("dp-src-csv").checked ? "csv" : "sintetica"; }

  function toggleSource() {
    const csv = source() === "csv";
    $("dp-csv-box").classList.toggle("d-none", !csv);
    $("dp-measured").classList.toggle("d-none", !csv);
    $("dp-synthetic").classList.toggle("d-none", csv);
    document.querySelectorAll(".dp-syn").forEach(function (n) { n.classList.toggle("d-none", csv); });
  }

  function renderIrradiance(meta) {
    irradiance = meta;
    const host = $("dp-csv-info");
    $("dp-csv-del").classList.toggle("d-none", !meta);
    if (!meta) { host.className = "small mb-2 text-muted"; host.textContent = "Una fila por estación, con sus dos coordenadas y la irradiancia. El orden y el nombre de las columnas se detectan; puede corregirlos."; return; }
    let txt = "Cargado: " + meta.archivo + " · " + num(meta.n) + " estaciones · irradiancia " + num(meta.min) + " a " + num(meta.max) + " (media " + num(meta.media) + ") · columnas " +
      meta.x_col + ", " + meta.y_col + ", " + meta.value_col + " · EPSG:" + meta.epsg;
    if (meta.descartadas) txt += " · " + num(meta.descartadas) + " filas sin datos numéricos, descartadas";
    const outside = meta.dentro_del_area !== null && meta.dentro_del_area < meta.n;
    if (outside) txt += " · solo " + num(meta.dentro_del_area) + " dentro del rectángulo del área de trabajo";
    host.className = "small mb-2 " + (outside ? "text-danger" : "text-success");
    host.textContent = txt;
  }

  /* Lee la primera línea del archivo para ofrecer sus columnas en las listas. */
  function readHeader() {
    const f = $("dp-csv-file").files[0];
    if (!f) return;
    f.slice(0, 65536).text().then(function (t) {
      const line = t.replace(/^\uFEFF/, "").split(/\r?\n/)[0] || "";
      const sep = [",", ";", "\t", "|"].sort(function (p, q) { return line.split(q).length - line.split(p).length; })[0];
      const cols = line.split(sep).map(function (c) { return c.trim().replace(/^"|"$/g, ""); }).filter(Boolean);
      ["dp-csv-x", "dp-csv-y", "dp-csv-value"].forEach(function (id) {
        $(id).replaceChildren(el("option", { value: "", text: "Detectar" }));
        cols.forEach(function (c) { $(id).appendChild(el("option", { value: c, text: c })); });
      });
    });
  }

  function uploadCsv(ev) {
    ev.preventDefault();
    const f = $("dp-csv-file").files[0];
    if (!f) { toast("Seleccione el CSV con la irradiancia", "error"); return; }
    const fd = new FormData();
    fd.append("file", f);
    fd.append("x_col", $("dp-csv-x").value);
    fd.append("y_col", $("dp-csv-y").value);
    fd.append("value_col", $("dp-csv-value").value);
    fd.append("epsg", $("dp-csv-epsg").value);
    $("dp-csv-send").disabled = true;
    apiFetch(base() + "/irradiancia", { formData: fd }).then(function (r) {
      renderIrradiance(r.irradiance);
      toast("Irradiancia cargada: " + r.irradiance.n + " estaciones");
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { $("dp-csv-send").disabled = false; });
  }

  function deleteCsv() {
    apiFetch(base() + "/irradiancia", { method: "DELETE" }).then(function () { renderIrradiance(null); toast("CSV de irradiancia quitado"); })
      .catch(function (e) { toast(e.message, "error"); });
  }

  // ------------------------------------------------------------------ corridas y gráfica de la elegida
  function runKey(r) { return r.satellite + ":" + r.id; }

  function choose(r) {
    chosen = runKey(r);
    document.querySelectorAll("#dp-runs tr[data-run]").forEach(function (tr) {
      const on = tr.dataset.key === chosen;
      tr.classList.toggle("table-active", on);
      tr.querySelector("input[type=radio]").checked = on;
    });
    renderCharts(r);
  }

  function renderRuns(st) {
    const runs = st.runs;
    runsPage = st.runs_meta.page;
    renderPager($("dp-runs-pager"), st.runs_meta, function (n) { runsPage = n; refresh(); });
    const tbody = $("dp-runs");
    tbody.innerHTML = "";
    if (!runs.length) tbody.appendChild(el("tr", {}, [el("td", { colspan: "14", class: "text-muted", text: "Sin corridas todavía." })]));
    runs.forEach(function (r) {
      const ok = r.estado === "terminada" && r.dif_max !== null && r.dif_max < 1e-6;
      const link = r.estado === "terminada" ? el("a", { href: base() + "/corridas/" + r.satellite + "/" + r.id + ".csv", text: "R3 CSV" }) : null;
      const name = "corrida " + r.id + " de " + (SAT_LABEL[r.satellite] || r.satellite);
      const radio = el("input", { type: "radio", class: "form-check-input", name: "dp-run-pick", "aria-label": "Ver la gráfica de la " + name });
      const tr = el("tr", { "data-run": String(r.id), "data-key": runKey(r), title: "Ver la gráfica de la " + name }, [
        el("td", {}, [radio]),
        el("td", { text: String(r.id) }), el("td", { text: SAT_LABEL[r.satellite] || r.satellite }),
        el("td", { text: (r.fecha_desde || "inicio") + " → " + (r.fecha_hasta || "fin") }),
        el("td", { class: "text-end", text: num(r.n) }), el("td", { class: "text-end", text: num(r.procesos) }), el("td", { class: "text-end", text: num(r.m) }),
        el("td", { class: "text-end", text: sec(r.t_distribuido) }), el("td", { class: "text-end", text: sec(r.t_secuencial) }),
        el("td", { class: "text-end", text: num(r.filas_r1) }), el("td", { class: "text-end", text: num(r.filas_r3) }),
        el("td", {}, [el("span", { class: "badge " + (ok ? "bg-success" : "bg-light text-dark"), text: ok ? "Ec. 30 = Ec. 25" : "—" })]),
        el("td", { text: r.estado + (r.irradiancia_sintetica === null ? "" : r.irradiancia_sintetica ? " · sintética" : " · medida") }), el("td", {}, [link]),
      ]);
      tr.addEventListener("click", function (ev) {
        if (ev.target.closest("a")) return;
        manual = true;
        choose(r);
      });
      tbody.appendChild(tr);
    });
    // Sin elección del usuario se muestra la última corrida terminada; la elegida se conserva al refrescar o paginar.
    const mine = runs.find(function (r) { return runKey(r) === chosen; });
    const latest = runs.find(function (r) { return r.estado === "terminada"; }) || runs[0];
    if (manual && mine) choose(mine);
    else if (!manual && latest) choose(latest);
    else if (!runs.length) renderCharts(null);
  }

  function renderCharts(r) {
    const key = r ? JSON.stringify([runKey(r), r.estado, r.medicion, r.t_distribuido]) : "";
    if (key === lastChart) return;
    lastChart = key;
    const bench = $("dp-chart"), stages = $("dp-chart-stages");
    [bench, stages].forEach(function (h) {
      const old = window.Highcharts && Highcharts.charts.find(function (c) { return c && c.renderTo === h; });
      if (old) old.destroy();
      h.replaceChildren();
    });
    if (!r) return;
    const title = "Corrida " + r.id + " (" + (SAT_LABEL[r.satellite] || r.satellite) + ")";
    const note = function (host, text) { host.appendChild(el("div", { class: "text-muted small border rounded p-3", text: text })); };
    if (r.estado !== "terminada") { note(bench, title + ": " + r.estado + ", sin resultados que graficar."); return; }
    if (!window.Highcharts) return;
    if (r.medicion && r.medicion.length) {
      Highcharts.chart(bench, {
        chart: { height: 340 },
        title: { text: title + ": tiempo según el número de procesos" },
        subtitle: { text: "Ec. 28-30 con n = " + num(r.n) + " filas" },
        xAxis: { categories: r.medicion.map(function (m) { return String(m.procesos); }), title: { text: "Procesos de PostgreSQL en paralelo" } },
        yAxis: [{ title: { text: "Segundos (mediana)" }, min: 0 }, { title: { text: "Aceleración (×)" }, opposite: true, min: 0 }],
        tooltip: { shared: true, valueDecimals: 3 },
        plotOptions: { series: { animation: false } },
        series: [
          { type: "column", name: "Mediana (s)", data: r.medicion.map(function (m) { return m.mediana; }) },
          { type: "line", name: "Aceleración vs. 1 proceso", yAxis: 1, data: r.medicion.map(function (m) { return m.aceleracion; }) },
          { type: "line", name: "Directa Ec. 25 (s)", dashStyle: "Dash", marker: { enabled: false }, data: r.medicion.map(function () { return r.t_secuencial; }) },
        ],
        credits: { enabled: false },
      });
    } else note(bench, title + ": se ejecutó con " + num(r.procesos) + " proceso(s) fijos, sin medir otros. Use «auto (medir)» para comparar.");
    const steps = [["Preparación (numerar A)", r.t_preparacion], ["Particiones (Ec. 28)", r.t_particiones], ["Unión (Ec. 29)", r.t_union],
      ["Promedio final (Ec. 30)", r.t_final], ["Directa (Ec. 25, control)", r.t_secuencial], ["Unión con irradiancia (Ec. 27)", r.t_join]];
    Highcharts.chart(stages, {
      chart: { type: "bar", height: 340 },
      title: { text: title + ": segundos por etapa" },
      xAxis: { categories: steps.map(function (x) { return x[0]; }) },
      yAxis: { title: { text: "Segundos" }, min: 0 },
      legend: { enabled: false },
      tooltip: { valueDecimals: 3, valueSuffix: " s" },
      plotOptions: { series: { animation: false, dataLabels: { enabled: true, format: "{y:.3f}" } } },
      series: [{ name: "Tiempo", data: steps.map(function (x) { return x[1]; }) }],
      credits: { enabled: false },
    });
  }

  function refresh() {
    clearTimeout(pollTimer);
    return apiFetch(base() + "/status?jobs_page=" + jobsPage + "&runs_page=" + runsPage, { method: "GET" }).then(function (r) {
      renderJobs(r); renderRuns(r);
      pollTimer = setTimeout(refresh, r.running ? 2000 : 15000);
    }).catch(function (e) { toast(e.message, "error"); pollTimer = setTimeout(refresh, 10000); });
  }

  function init() {
    $("dp-form").addEventListener("submit", submit);
    $("dp-sat").addEventListener("change", loadProfile);
    $("dp-csv-form").addEventListener("submit", uploadCsv);
    $("dp-csv-file").addEventListener("change", readHeader);
    $("dp-csv-del").addEventListener("click", deleteCsv);
    document.querySelectorAll("input[name=dp-source]").forEach(function (r) { r.addEventListener("change", toggleSource); });
    renderIrradiance(window.DP.irradiance);
    $("dp-src-csv").checked = !!window.DP.irradiance;
    $("dp-src-syn").checked = !window.DP.irradiance;
    toggleSource();
    renderJobs(window.DP);
    renderRuns(window.DP);
    loadProfile();
    pollTimer = setTimeout(refresh, window.DP.jobs_running + window.DP.jobs_queued ? 2000 : 15000);
  }

  return { init: init };
})();
