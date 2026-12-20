/* Sprint 9: validación del modelado. Lanza experimentos, sigue los trabajos y muestra métricas por fuente y esquema,
   la curva de RMSE según el lado del bloque, el variograma, la prueba pareada, observado vs. predicho y los pliegues. */
const PageValidacion = (function () {
  "use strict";

  const ACTIVE = ["pending", "running"];
  const COLORS = { landsat: "#1f77b4", modis: "#d62728" };
  const PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"];
  let pollTimer = null;
  let jobsPage = 1;
  let lastDone = null;       // último terminado ya mostrado
  let current = null;        // {id, res, oof}
  let models = [];
  const selected = new Set();

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/validacion"; }
  function n(v, d) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function color(name, i) { return COLORS[name] || PALETTE[i % PALETTE.length]; }
  function el(tag, attrs, children) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (k === "text") e.textContent = v; else if (k === "class") e.className = v; else e.setAttribute(k, v);
    });
    (children || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }

  // ------------------------------------------------------------------ datasets
  function renderDatasets(ds) {
    const host = $("vl-datasets");
    host.innerHTML = "";
    if (!ds.length) { host.appendChild(el("div", { class: "text-muted small", text: "No hay datasets con mapeo confirmado y variable objetivo. Súbalos en Datos o genere R3 en Distribuido." })); return; }
    if (!selected.size) ds.forEach(function (d) { if (/landsat|modis/i.test(d.filename)) selected.add(d.id); });
    ds.forEach(function (d) {
      const cb = el("input", { class: "form-check-input", type: "checkbox", id: "vl-ds-" + d.id, value: String(d.id) });
      cb.checked = selected.has(d.id);
      cb.addEventListener("change", function () { if (cb.checked) selected.add(d.id); else selected.delete(d.id); });
      host.appendChild(el("div", { class: "form-check form-check-inline" }, [cb,
        el("label", { class: "form-check-label", for: "vl-ds-" + d.id }, [
          document.createTextNode(d.filename + " (" + d.n_rows + " filas, objetivo " + d.target + ") "),
          d.sintetico ? el("span", { class: "badge bg-warning text-dark", text: "sintético" }) : null,
          d.active ? el("span", { class: "badge bg-secondary ms-1", text: "activo" }) : null])]));
    });
    host.querySelectorAll("input").forEach(function (i) { i.title = AppHelp.text(i.id); });
  }

  // ------------------------------------------------------------------ modelo
  function modelText(m) {
    return "#" + m.id + " · " + m.kernel + " · R² " + n(m.r2, 3) + " · RMSE " + n(m.rmse, 2) + (m.selected ? " · seleccionado" : "");
  }

  function renderModels(models) {
    const sel = $("vl-model");
    const sign = JSON.stringify(models);
    if (sel.dataset.sign === sign) return;
    const first = !sel.dataset.sign;
    const keep = sel.value;
    sel.dataset.sign = sign;
    sel.replaceChildren(el("option", { value: "", text: "Escribir los parámetros a mano" }));
    models.forEach(function (m) { sel.appendChild(el("option", { value: String(m.id), text: modelText(m) })); });
    const chosen = models.find(function (m) { return m.selected; });
    sel.value = first ? (chosen ? String(chosen.id) : "") : keep;
    if (sel.selectedIndex < 0) sel.value = "";
    onModel(models);
  }

  function onModel(models) {
    const m = models.find(function (x) { return String(x.id) === $("vl-model").value; });
    document.querySelectorAll(".vl-manual").forEach(function (d) { d.classList.toggle("d-none", !!m); });
    const extra = m ? Object.entries(m.params).filter(function (p) { return ["C", "gamma", "epsilon", "degree", "coef0", "activation", "solver", "alpha"].indexOf(p[0]) >= 0 && p[1] !== null; })
      .map(function (p) { return p[0] + " = " + p[1]; }).join(", ") : "";
    $("vl-model-note").textContent = m
      ? "Se usan su kernel, escalador (" + m.scaler + "), variables y parámetros (" + extra + "). En cada pliegue se vuelve a entrenar, para que nunca vea las estaciones con que se prueba."
      : models.length ? "Se entrena un SVR con los parámetros de abajo." : "El proyecto aún no tiene modelos de regresión entrenados: se usa un SVR con los parámetros de abajo.";
  }

  // ------------------------------------------------------------------ lanzar
  function submit(ev) {
    ev.preventDefault();
    const blocks = $("vl-blocks").value.split(/[;,\s]+/).filter(Boolean).map(Number);
    const body = {
      dataset_ids: Array.from(selected), k: Number($("vl-k").value), seed: Number($("vl-seed").value),
      block_sizes_km: blocks, buffer_km: Number($("vl-buffer").value || 0), auto_block: $("vl-auto").checked, paired: $("vl-paired").checked,
      model_id: $("vl-model").value || null,
      model: { kernel: $("vl-kernel").value, C: Number($("vl-c").value), gamma: Number($("vl-gamma").value),
        epsilon: Number($("vl-eps").value), scaler: $("vl-scaler").value },
    };
    $("vl-run").disabled = true;
    apiFetch(base() + "/run", { json: body }).then(function (r) {
      toast("Experimento #" + r.job_id + " en segundo plano");
      refresh();
    }).catch(function (e) { toast(e.message, "error"); }).finally(function () { $("vl-run").disabled = false; });
  }

  // ------------------------------------------------------------------ trabajos
  function badge(status) {
    const cls = { done: "bg-success", error: "bg-danger", cancelled: "bg-secondary", running: "bg-primary", pending: "bg-warning text-dark" }[status] || "bg-light text-dark";
    return el("span", { class: "badge " + cls, text: esEstado(status) });
  }
  function renderJobs(st) {
    const jobs = st.jobs;
    jobsPage = st.jobs_meta.page;
    renderPager($("vl-jobs-pager"), st.jobs_meta, function (n) { jobsPage = n; refresh(); });
    const tbody = $("vl-jobs");
    const open = new Set(Array.from(tbody.querySelectorAll("tr[data-job] details[open]")).map(function (d) { return d.closest("tr").dataset.job; }));
    tbody.innerHTML = "";
    if (!jobs.length) { tbody.appendChild(el("tr", {}, [el("td", { colspan: "7", class: "text-muted small", text: "Aún no hay experimentos." })])); return; }
    jobs.forEach(function (j) {
      const pct = Math.round(j.progress || 0);
      const actions = el("td", { class: "text-nowrap" });
      if (j.status === "done") {
        const b = el("button", { class: "btn btn-sm btn-outline-primary", type: "button", text: "Ver" });
        b.addEventListener("click", function () { openExperiment(j.id); });
        actions.appendChild(b);
      } else if (ACTIVE.indexOf(j.status) >= 0) {
        const b = el("button", { class: "btn btn-sm btn-outline-danger", title: "Cancelar", type: "button" }, [el("i", { class: "fa-solid fa-ban" })]);
        b.disabled = j.cancel_requested;
        b.addEventListener("click", function () { apiFetch("/api/jobs/" + j.id + "/cancel").then(refresh).catch(function (e) { toast(e.message, "error"); }); });
        actions.appendChild(b);
      }
      const details = el("details", { class: "small" }, [el("summary", { text: j.message || "" }), el("pre", { class: "job-log mt-1 mb-0", text: (j.log_tail || []).join("\n") })]);
      if (open.has(String(j.id))) details.open = true;
      tbody.appendChild(el("tr", { "data-job": String(j.id) }, [
        el("td", { text: String(j.id) }), el("td", { text: ((j.result || {}).fuentes || []).join(", ") || ((j.params || {}).dataset_ids || []).join(", ") }),
        el("td", { text: String((j.params || {}).k || "") }), el("td", {}, [badge(j.status)]),
        el("td", {}, [el("div", { class: "progress" }, [el("div", { class: "progress-bar bg-unir", style: "width:" + pct + "%", text: pct + "%" })])]),
        el("td", {}, [details]), actions]));
    });
  }

  // ------------------------------------------------------------------ resultados
  function openExperiment(id) {
    return Promise.all([
      apiFetch(base() + "/experimentos/" + id, { method: "GET" }),
      fetch(base() + "/experimentos/" + id + "/oof.csv", { credentials: "same-origin" }).then(function (r) { return r.ok ? r.text() : ""; }),
    ]).then(function ([r, csv]) {
      current = { id: id, res: r.resultado, oof: parseCsv(csv) };
      renderResult();
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function parseCsv(text) {
    const lines = text.trim().split(/\r?\n/);
    if (lines.length < 2) return [];
    const head = lines[0].split(",");
    return lines.slice(1).map(function (l) {
      const v = l.split(","); const o = {};
      head.forEach(function (h, i) { o[h] = (h === "fuente" || h === "esquema") ? v[i] : Number(v[i]); });
      return o;
    });
  }

  function fmtP(p) { return p === null || p === undefined ? "—" : (p < 0.0001 ? "< 0,0001" : n(p, 4)); }

  function honestScheme(res) { return res.esquemas[res.esquemas.length - 1]; }

  function renderResult() {
    const res = current.res;
    $("vl-empty").classList.add("d-none");
    $("vl-body").classList.remove("d-none");
    $("vl-exp-title").textContent = "Experimento #" + current.id + " · " + res.fuentes.join(" vs. ") + " · objetivo " + res.objetivo +
      (res.modelo_id ? " · modelo #" + res.modelo_id : "");
    $("vl-oof").setAttribute("href", base() + "/experimentos/" + current.id + "/oof.csv");
    verdict(res);
    const tbody = $("vl-table").querySelector("tbody");
    tbody.innerHTML = "";
    res.resultados.forEach(function (r) {
      tbody.appendChild(el("tr", { "data-fuente": r.fuente, "data-esquema": r.esquema }, [
        el("td", { text: r.fuente }), el("td", { text: r.esquema }), el("td", { class: "text-end", text: String(r.pliegues) }),
        el("td", { class: "text-end fw-semibold", text: n(r.rmse, 2) }), el("td", { class: "text-end", text: n(r.mae, 2) }), el("td", { class: "text-end", text: n(r.r2, 3) }),
        el("td", { class: "text-end", text: n(r.rmse_pliegues_media, 2) + " ± " + n(r.rmse_pliegues_sd, 2) }),
        el("td", { class: "text-end", text: r.optimismo_pct === null ? "—" : n(r.optimismo_pct, 1) + " %" }),
        el("td", { class: "text-end", text: n(r.dist_media_km, 1) })]));
    });
    const pb = $("vl-pairs").querySelector("tbody");
    pb.innerHTML = "";
    (res.pareadas || []).forEach(function (p) {
      const pTest = p.p_bloques !== null && p.p_bloques !== undefined ? p.p_bloques : p.p_valor;
      const sig = pTest !== null && pTest < 0.05;
      const better = p.mejor === "a" ? p.a : p.mejor === "b" ? p.b : null;
      pb.appendChild(el("tr", {}, [el("td", { text: p.esquema }), el("td", { text: p.a + " vs. " + p.b }),
        el("td", { class: "text-end", text: n(p.rmse_a, 2) }), el("td", { class: "text-end", text: n(p.rmse_b, 2) }),
        el("td", { class: "text-end", text: n(p.mediana_diferencia, 2) }), el("td", { class: "text-end", text: p.gana_a + " / " + p.gana_b }),
        el("td", { class: "text-end", text: fmtP(p.p_valor) }),
        el("td", { class: "text-end", text: fmtP(p.p_bloques) + (p.n_bloques ? " (" + p.n_bloques + ")" : "") }),
        el("td", { text: pTest === null ? (p.nota || "") : (sig && better ? better + " con menor error (significativo al 5 %)" : "sin diferencia significativa") })]));
    });
    if (!(res.pareadas || []).length) pb.appendChild(el("tr", {}, [el("td", { colspan: "9", class: "text-muted", text: "Se necesita más de una fuente emparejada." })]));
    const sel = $("vl-scheme");
    sel.innerHTML = "";
    res.esquemas.forEach(function (s) { sel.appendChild(el("option", { value: s, text: s })); });
    sel.value = honestScheme(res);
    chartRmse(res); chartVariogram(res); chartsScheme();
  }

  function verdict(res) {
    const honest = honestScheme(res);
    const rows = res.resultados.filter(function (r) { return r.esquema === honest; }).sort(function (a, b) { return a.rmse - b.rmse; });
    const best = rows[0];
    const pair = (res.pareadas || []).find(function (p) { return p.esquema === honest && (p.a === best.fuente || p.b === best.fuente); });
    let txt = "Con la validación más exigente (" + honest + "), la fuente con menor error es " + best.fuente + " (RMSE " + n(best.rmse, 2) + ", R² " + n(best.r2, 3) + ")";
    if (rows.length > 1) txt += " frente a " + rows[1].fuente + " (RMSE " + n(rows[1].rmse, 2) + ")";
    txt += ".";
    if (pair && pair.p_valor !== null) {
      const pb = pair.p_bloques;
      txt += " Wilcoxon: p = " + fmtP(pair.p_valor) + " por estación" + (pb !== null && pb !== undefined ? " y p = " + fmtP(pb) + " por bloques de 20 km" : "") + ".";
      const pRef = pb !== null && pb !== undefined ? pb : pair.p_valor;
      txt += pRef < 0.05 ? " La diferencia es significativa." : " La diferencia no es significativa con la prueba prudente.";
    }
    if (honest !== "aleatoria" && best.optimismo_pct !== null && best.optimismo_pct !== undefined) {
      txt += best.optimismo_pct > 0 ? " La partición aleatoria subestima su RMSE en " + n(best.optimismo_pct, 1) + " %." : " Aquí la partición aleatoria no subestima el error.";
    }
    const synth = (res.fuentes_info || []).filter(function (f) { return f.sintetico; }).map(function (f) { return f.fuente; });
    if (synth.length) txt += " Atención: " + synth.join(", ") + " tiene irradiancia SINTÉTICA; el resultado solo valida el procedimiento.";
    $("vl-verdict").textContent = txt;
    $("vl-verdict").className = "alert py-2 " + (synth.length ? "alert-warning" : "alert-info");
  }

  function hc(host, opts) {
    if (!window.Highcharts) return;
    opts.credits = { enabled: false };
    opts.plotOptions = Object.assign({ series: { animation: false } }, opts.plotOptions || {});
    Highcharts.chart(host, opts);
  }

  function chartRmse(res) {
    const cats = res.esquemas;
    hc($("vl-chart-rmse"), {
      title: { text: "RMSE fuera de pliegue según la partición" },
      subtitle: { text: "aleatoria → bloques espaciales cada vez más grandes" },
      xAxis: { categories: cats }, yAxis: { title: { text: "RMSE (" + res.objetivo + ")" } }, tooltip: { shared: true, valueDecimals: 2 },
      series: res.fuentes.map(function (f, i) {
        return { type: "line", name: f, color: color(f, i), data: cats.map(function (s) { const r = res.resultados.find(function (x) { return x.fuente === f && x.esquema === s; }); return r ? r.rmse : null; }) };
      }),
    });
  }

  function chartVariogram(res) {
    const vg = res.variograma || {};
    if (!vg.lags) { $("vl-chart-vg").textContent = "Variograma no disponible: " + (vg.error || ""); return; }
    const km = function (a) { return a.map(function (v) { return v / 1000; }); };
    const lags = km(vg.lags);
    hc($("vl-chart-vg"), {
      title: { text: "Variograma de " + res.objetivo + (vg.range ? " · rango " + n(vg.range / 1000, 1) + " km" : "") },
      xAxis: { title: { text: "Distancia (km)" }, plotLines: vg.range ? [{ value: vg.range / 1000, color: "#888", dashStyle: "Dash", label: { text: "rango" } }] : [] },
      yAxis: { title: { text: "Semivarianza" }, min: 0 }, tooltip: { valueDecimals: 2 },
      series: [
        { type: "scatter", name: "Experimental", data: lags.map(function (l, i) { return [l, vg.semivariance[i]]; }) },
        { type: "line", name: "Esférico ajustado", marker: { enabled: false }, data: lags.map(function (l, i) { return [l, vg.fitted[i]]; }) },
      ],
    });
  }

  function chartsScheme() {
    if (!current) return;
    const scheme = $("vl-scheme").value;
    const rows = current.oof.filter(function (r) { return r.esquema === scheme; });
    const res = current.res;
    const all = rows.map(function (r) { return r.observado; });
    let lo = Infinity, hi = -Infinity;
    all.forEach(function (v) { if (v < lo) lo = v; if (v > hi) hi = v; });
    hc($("vl-chart-scatter"), {
      chart: { type: "scatter" }, title: { text: "Observado vs. predicho fuera de pliegue · " + scheme },
      xAxis: { title: { text: "Observado" } }, yAxis: { title: { text: "Predicho" } }, tooltip: { valueDecimals: 1 },
      series: res.fuentes.map(function (f, i) {
        return { name: f, color: color(f, i), marker: { radius: 2.5 }, data: rows.filter(function (r) { return r.fuente === f; }).map(function (r) { return [r.observado, r.predicho]; }) };
      }).concat([{ type: "line", name: "1:1", color: "#888", dashStyle: "Dash", marker: { enabled: false }, enableMouseTracking: false, data: [[lo, lo], [hi, hi]] }]),
    });
    const first = rows.filter(function (r) { return r.fuente === res.fuentes[0]; });
    const folds = Array.from(new Set(first.map(function (r) { return r.pliegue; }))).sort(function (a, b) { return a - b; });
    hc($("vl-chart-folds"), {
      chart: { type: "scatter" }, title: { text: "Pliegues de " + scheme + " (estaciones en EPSG:3857, km)" },
      xAxis: { title: { text: "x (km)" } }, yAxis: { title: { text: "y (km)" } }, tooltip: { valueDecimals: 1 },
      series: folds.map(function (f) {
        return { name: "Pliegue " + (f + 1), color: PALETTE[f % PALETTE.length], marker: { radius: 2.5, symbol: "circle" },
          data: first.filter(function (r) { return r.pliegue === f; }).map(function (r) { return [r.x / 1000, r.y / 1000]; }) };
      }),
    });
  }

  function refresh() {
    clearTimeout(pollTimer);
    return apiFetch(base() + "/status?jobs_page=" + jobsPage, { method: "GET" }).then(function (r) {
      renderJobs(r);
      models = r.models;
      renderModels(models);
      renderDatasets(r.datasets);
      if (r.last_done && r.last_done !== lastDone && !r.running) openExperiment(r.last_done);
      if (!r.running) lastDone = r.last_done;
      pollTimer = setTimeout(refresh, r.running ? 1500 : 15000);
    }).catch(function (e) { toast(e.message, "error"); pollTimer = setTimeout(refresh, 10000); });
  }

  function init() {
    $("vl-form").addEventListener("submit", submit);
    $("vl-scheme").addEventListener("change", chartsScheme);
    renderDatasets(window.VL.datasets || []);
    models = window.VL.models || [];
    renderModels(models);
    $("vl-model").addEventListener("change", function () { onModel(models); });
    renderJobs(window.VL);
    lastDone = window.VL.last_done;
    const asked = Number(new URLSearchParams(window.location.search).get("exp"));     // enlace desde el pipeline
    if (asked || lastDone) openExperiment(asked || lastDone);
    pollTimer = setTimeout(refresh, window.VL.jobs_running + window.VL.jobs_queued ? 1500 : 15000);
  }

  return { init: init };
})();
