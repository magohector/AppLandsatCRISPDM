/* Fase 4 Modelado: entrenamiento manual, búsqueda con job, importación y acciones sobre modelos. */
const PageModelado = (function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  function numOrRaw(v) {
    const n = Number(v);
    return v.trim() !== "" && !Number.isNaN(n) ? n : v;
  }

  function isClf() { return $("model-page") && $("model-page").dataset.task === "clasificacion"; }

  function submitManual(e) {
    e.preventDefault();
    const pid = window.APP.pid;
    const body = {
      preparation_id: Number($("model-page").dataset.prep),
      algorithm: $("mm-algorithm").value,
      scaler_name: $("mm-scaler").value,
      kernel: $("mm-kernel").value,
      C: numOrRaw($("mm-C").value),
      gamma: numOrRaw($("mm-gamma").value),
      coef0: numOrRaw($("mm-coef0").value),
      degree: numOrRaw($("mm-degree").value),
    };
    if (body.algorithm === "mlp") {
      body.mlp = { early_stopping: $("mp-early_stopping").checked };
      ["hidden", "activation", "solver", "alpha", "max_iter", "seed", "learning_rate_init", "batch_size"].forEach(function (k) { body.mlp[k] = $("mp-" + k).value.trim(); });
    }
    if ($("mm-eps")) body.epsilon = numOrRaw($("mm-eps").value);
    if ($("mm-cw")) body.class_weight = $("mm-cw").value || null;
    apiFetch("/projects/" + pid + "/modelado/manual", { json: body }).then(function (res) {
      const mod = res.model;
      let text = "Modelo #" + mod.id + " entrenado";
      if (isClf()) {
        text += " · Accuracy " + fmt(mod.accuracy, 4) + " · F1 macro " + fmt(mod.f1_macro, 3);
      } else {
        text += " · R² test " + fmt(mod.r2, 4) + " · MAE " + fmt(mod.mae, 3) + " · RMSE " + fmt(mod.rmse, 3) + " · MedAE " + fmt(mod.medae, 3);
      }
      const seeds = ((mod.extra || {}).mlp || {}).semillas;
      if (seeds) text += " · " + seeds.metrica + " con " + seeds.n + " semillas: " + fmt(seeds.media, 3) + " ± " + fmt(seeds.sd, 3);
      const div = document.createElement("div");
      div.className = "alert alert-success mb-0";
      div.textContent = text;
      $("manual-result").innerHTML = "";
      $("manual-result").appendChild(div);
      toast("Modelo #" + mod.id + " entrenado");
      setTimeout(function () { location.reload(); }, seeds ? 4000 : 1200);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  /* Muestra solo los campos del algoritmo, del kernel y del optimizador elegidos. */
  function showFields() {
    const mlp = $("mm-algorithm").value === "mlp", kernel = $("mm-kernel").value;
    const usage = (window.PARAM_USAGE || {})[kernel] || [];
    document.querySelectorAll(".mm-svm").forEach(function (d) {
      const p = d.dataset.param;
      d.classList.toggle("d-none", mlp || (!!p && usage.indexOf(p) < 0));
    });
    const adam = $("mp-solver").value === "adam";
    document.querySelectorAll(".mm-mlp").forEach(function (d) { d.classList.toggle("d-none", !mlp || (d.classList.contains("mm-adam") && !adam)); });
    const opt = $("mm-kernel").selectedOptions[0];
    $("mm-usage").textContent = mlp ? "El objetivo se estandariza al entrenar. La red se repite con 5 semillas para medir cuánto depende de ellas."
      : opt && opt.dataset.formula ? "K = " + opt.dataset.formula
        : kernel === "rquadratic" ? "coef0 debe ser mayor que 0."
          : usage.length ? "" : "Este kernel no tiene parámetros propios.";
    if (!mlp && kernel === "rquadratic" && Number($("mm-coef0").value) === 0) $("mm-coef0").value = "1";
  }

  // ------------------------------------------------------------------ búsqueda (aleatoria, genética, bayesiana)
  const METHODS = { aleatoria: ["Aleatoria", "#8A8A8A"], genetica: ["Genética", "#EE6946"], bayesiana: ["Bayesiana", "#0098CD"] };
  function checked(name) { return Array.from(document.querySelectorAll("input[name=" + name + "]:checked")).map(function (c) { return c.value; }); }
  function tuneFields() {
    const mlp = $("mt-algorithm").value === "mlp";
    document.querySelectorAll(".mt-svm").forEach(function (d) { d.classList.toggle("d-none", mlp); });
    $("mt-block-box").classList.toggle("d-none", $("mt-scheme").value !== "espacial");
    const n = checked("mt-method").length * Number($("mt-trials").value || 0) * ($("mt-repeat").checked ? 5 : 1);
    $("mt-count").textContent = n ? n + " evaluaciones, " + (n * Number($("mt-cv").value || 0)) + " ajustes" : "";
  }
  function submitTune(e) {
    e.preventDefault();
    const pid = window.APP.pid;
    const body = { preparation_id: Number($("model-page").dataset.prep), algorithm: $("mt-algorithm").value, methods: checked("mt-method"),
      scalers: checked("mt-scaler"), kernels: checked("mt-kernel"), n_trials: Number($("mt-trials").value), scheme: $("mt-scheme").value,
      block_km: Number($("mt-block").value), cv: Number($("mt-cv").value), seed: Number($("mt-seed").value), max_minutes: Number($("mt-minutes").value),
      repeat: $("mt-repeat").checked };
    if ($("mt-scoring")) body.scoring = $("mt-scoring").value;
    if ($("mt-cw")) body.class_weight = $("mt-cw").checked ? "balanced" : null;
    const panel = $("form-tune").parentElement.querySelector("[data-job-panel]");
    runJob(panel, apiFetch("/projects/" + pid + "/modelado/tune", { json: body })).then(function (job) {
      toast(job.status === "done" ? "Búsqueda terminada" : "Búsqueda " + esEstado(job.status), job.status === "error" ? "error" : undefined);
      if (job.status !== "done") return;
      location.hash = "m-tune";                            // al recargar, la tabla incluye el modelo nuevo
      location.reload();
    }).catch(function (err) { toast(err.message, "error"); });
  }
  function loadTuning() {
    const id = $("mt-job").value;
    if (!id) return;
    apiFetch("/projects/" + window.APP.pid + "/modelado/tuning/" + id, { method: "GET" }).then(function (r) { drawTuning(r.result); })
      .catch(function (err) { toast(err.message, "error"); });
  }
  function row(cells, tag) {
    const tr = document.createElement("tr");
    cells.forEach(function (c) { const td = document.createElement(tag || "td"); td.textContent = c; tr.append(td); });
    return tr;
  }
  function value(v) { return typeof v === "number" ? Number(v.toPrecision(4)).toLocaleString("es-CO", { maximumSignificantDigits: 4 }) : String(v); }
  function text(params) { return Object.keys(params).map(function (k) { return k + " = " + value(params[k]); }).join(" · "); }
  function drawTuning(r) {
    const reg = r.tarea === "regresion", metric = reg ? "RMSE" : { accuracy: "Accuracy", balanced_accuracy: "Accuracy balanceada", f1_macro: "F1 macro" }[r.config.scoring];
    const best = $("mt-best"), t = r.prueba;
    best.className = "col-12";
    best.innerHTML = "";
    const box = document.createElement("div");
    box.className = "alert alert-success mb-0";
    const head = document.createElement("strong");
    head.textContent = "Mejor configuración: " + METHODS[r.ganador.metodo][0] + ", " + metric + " de validación " + value(r.ganador.valor) + " ± " + value(r.ganador.sd);
    const body = document.createElement("div");
    body.className = "small";
    body.textContent = text(r.ganador.params) + ". Modelo #" + r.modelo_id + " · en la partición de prueba: " +
      (reg ? "RMSE " + value(t.rmse) + ", R² " + value(t.r2) : "accuracy balanceada " + value(t.balanced_accuracy) + ", F1 macro " + value(t.f1_macro)) +
      ". Validación " + (r.config.scheme === "espacial" ? "por bloques de " + value(r.config.block_km) + " km" : "aleatoria") + ", " + r.pliegues + " pliegues, " + r.filas + " filas.";
    box.append(head, body);
    (r.notas || []).forEach(function (n) { const d = document.createElement("div"); d.className = "small text-muted"; d.textContent = n; box.append(d); });
    best.append(box);
    const many = r.estudios.length > r.resumen.length;
    Highcharts.chart($("mt-curve"), { credits: { enabled: false }, exporting: { enabled: false }, title: { text: "Mejor " + metric + " encontrado" },
      subtitle: { text: many ? "Una línea por semilla" : "Según el número de evaluaciones" }, xAxis: { title: { text: "Evaluación" }, min: 1, allowDecimals: false }, yAxis: { title: { text: metric } },
      tooltip: { valueDecimals: 4 }, plotOptions: { series: { marker: { enabled: false }, step: "left", lineWidth: many ? 1.2 : 2 } },
      series: r.estudios.map(function (s, i) {
        const first = r.estudios.findIndex(function (o) { return o.metodo === s.metodo; });
        return { name: METHODS[s.metodo][0], id: first === i ? s.metodo : undefined, linkedTo: first === i ? undefined : s.metodo, color: METHODS[s.metodo][1], opacity: many ? 0.7 : 1,
          data: s.curva.map(function (v, j) { return [j + 1, v]; }) };
      }) });
    const win = r.estudios.find(function (s) { return s.metodo === r.ganador.metodo && s.semilla === r.ganador.semilla; });
    const imp = Object.entries(win.importancia || {});
    Highcharts.chart($("mt-importance"), { chart: { type: "bar" }, credits: { enabled: false }, exporting: { enabled: false }, title: { text: "Importancia de cada parámetro" },
      subtitle: { text: imp.length ? "Parte de la variación del " + metric + " que explica (fANOVA)" : "No se pudo calcular" }, legend: { enabled: false },
      xAxis: { categories: imp.map(function (x) { return x[0]; }) }, yAxis: { min: 0, max: 1, title: { text: null } }, tooltip: { valueDecimals: 3 },
      series: [{ name: "Importancia", color: "#0098CD", data: imp.map(function (x) { return x[1]; }) }] });
    const sum = $("mt-summary");
    sum.tHead.replaceChildren(row(["Método", "Corridas", "Mejor " + metric, "Media de los mejores", "Evaluaciones", "Segundos"], "th"));
    sum.tBodies[0].replaceChildren(...r.resumen.map(function (s) {
      return row([s.etiqueta, s.corridas, value(s.mejor), s.sd === null ? value(s.media) : value(s.media) + " ± " + value(s.sd), s.evaluaciones, value(s.segundos)]);
    }));
    const all = [].concat.apply([], r.estudios.map(function (s) { return s.trials.filter(function (x) { return x.valor !== null && !x.repetida; }).map(function (x) { return Object.assign({ metodo: s.metodo }, x); }); }));
    all.sort(function (a, b) { return reg ? a.valor - b.valor : b.valor - a.valor; });
    const top = $("mt-top");
    top.tHead.replaceChildren(row([metric, "Método", "Parámetros"], "th"));
    top.tBodies[0].replaceChildren(...all.slice(0, 10).map(function (x) { return row([value(x.valor) + " ± " + value(x.sd), METHODS[x.metodo][0], text(x.params)]); }));
  }

  function submitSearch(e) {
    e.preventDefault();
    const pid = window.APP.pid;
    const form = $("form-search");
    const body = {
      preparation_id: Number($("model-page").dataset.prep),
      scalers: Array.from(form.querySelectorAll("input[name=scalers]:checked")).map((c) => c.value),
      kernels: Array.from(form.querySelectorAll("input[name=kernels]:checked")).map((c) => c.value),
      n_iter: Number($("ms-iter").value),
      cv: Number($("ms-cv").value),
    };
    if ($("ms-scoring")) body.scoring = $("ms-scoring").value;
    if ($("ms-cw")) body.class_weight = $("ms-cw").checked ? "balanced" : null;
    if (!body.scalers.length || !body.kernels.length) { toast("Seleccione escaladores y kernels", "error"); return; }
    const panel = form.parentElement.querySelector("[data-job-panel]");
    runJob(panel, apiFetch("/projects/" + pid + "/modelado/search", { json: body })).then(function (job) {
      toast(job.status === "done" ? "Búsqueda terminada" : "Búsqueda " + esEstado(job.status), job.status === "error" ? "error" : undefined);
      if (job.status === "done") setTimeout(function () { location.reload(); }, 1000);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function submitImport(e) {
    e.preventDefault();
    const pid = window.APP.pid;
    const fd = new FormData(e.target);
    apiFetch("/projects/" + pid + "/modelado/import", { formData: fd }).then(function (r) {
      toast("Importados " + (r.rows ? r.rows.length : 0) + " resultados");
      setTimeout(function () { location.reload(); }, 800);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function init() {
    const pid = window.APP.pid;
    if ($("mm-kernel")) {
      ["mm-algorithm", "mm-kernel", "mp-solver"].forEach(function (id) { $(id).addEventListener("change", showFields); });
      showFields();
      $("form-tune").addEventListener("submit", submitTune);
      $("form-tune").addEventListener("input", tuneFields);
      tuneFields();
      $("mt-job").addEventListener("change", loadTuning);
      document.querySelector('[data-bs-target="#m-tune"]').addEventListener("shown.bs.tab", loadTuning);
      if (location.hash === "#m-tune") bootstrap.Tab.getOrCreateInstance(document.querySelector('[data-bs-target="#m-tune"]')).show();
    }

    const manual = $("form-manual");
    if (manual) manual.addEventListener("submit", submitManual);
    const search = $("form-search");
    if (search) search.addEventListener("submit", submitSearch);
    const imp = $("form-import");
    if (imp) imp.addEventListener("submit", submitImport);

    document.querySelectorAll("[data-retrain]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        apiFetch("/projects/" + pid + "/modelado/" + btn.dataset.retrain + "/retrain", { json: {} })
          .then(function () { toast("Modelo reentrenado"); setTimeout(function () { location.reload(); }, 800); })
          .catch(function (err) { toast(err.message, "error"); });
      });
    });
    document.querySelectorAll("[data-delete]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (!confirm("¿Eliminar este modelo y sus archivos?")) return;
        apiFetch("/projects/" + pid + "/modelado/" + btn.dataset.delete + "/delete", { json: {} })
          .then(function () { location.reload(); })
          .catch(function (err) { toast(err.message, "error"); });
      });
    });
  }

  return { init: init };
})();
