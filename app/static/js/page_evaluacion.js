/* Fase 5 Evaluación: tabla ordenable, selección de modelo, gráficos (regresión o clasificación) y mapa de predicción. */
const PageEvaluacion = (function () {
  "use strict";

  let map = null;
  let evalLayer = null;
  let clfData = null;   // última respuesta de clf-metrics, para redibujar la matriz al cambiar el modo

  function $(id) { return document.getElementById(id); }
  function isClf() { return window.APP.taskType === "clasificacion"; }

  function sortTable(th) {
    const table = $("eval-table");
    const key = th.dataset.sort;
    const tbody = table.querySelector("tbody");
    const rows = Array.from(tbody.querySelectorAll("tr"));
    const asc = th.dataset.dir !== "asc";
    th.dataset.dir = asc ? "asc" : "desc";
    rows.sort(function (a, b) {
      const va = a.dataset[key], vb = b.dataset[key];
      const na = Number(va), nb = Number(vb);
      const cmp = (!Number.isNaN(na) && !Number.isNaN(nb)) ? na - nb : String(va).localeCompare(String(vb));
      return asc ? cmp : -cmp;
    });
    rows.forEach((r) => tbody.appendChild(r));
  }

  function loadCompare() {
    const pid = window.APP.pid;
    apiFetch("/api/projects/" + pid + "/models/compare", { method: "GET" }).then(function (d) {
      if (!d.chart) return;
      if (isClf()) {
        if ($("chart-clf-bars")) ChartsClf.bars($("chart-clf-bars"), d.chart);
      } else if ($("chart-bars")) {
        Charts.bars($("chart-bars"), d.chart);
      }
    }).catch(function () {});
  }

  /* Informe por clase y promedios (macro, ponderado, accuracy). */
  function renderReport(d) {
    const tbody = document.querySelector("#clf-report tbody");
    tbody.innerHTML = "";
    const addRow = function (cells, cls) {
      const tr = document.createElement("tr");
      if (cls) tr.className = cls;
      cells.forEach(function (text, j) {
        const td = document.createElement("td");
        if (j >= 2) td.className = "text-end";
        td.textContent = text;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    };
    (d.classes || []).forEach(function (c) {
      addRow(["C" + (c.index + 1), c.label, fmt(c.precision, 3), fmt(c.recall, 3), fmt(c.f1, 3), String(c.support)]);
    });
    ["macro avg", "weighted avg"].forEach(function (k) {
      const a = d[k];
      if (!a) return;
      addRow([k === "macro avg" ? "Promedio macro" : "Promedio ponderado", "", fmt(a.precision, 3), fmt(a.recall, 3), fmt(a.f1, 3), String(a.support)], "table-light");
    });
    if (d.accuracy !== undefined) addRow(["Accuracy", "", "", "", fmt(d.accuracy, 3), ""], "table-light");

    const warn = $("clf-warnings");
    warn.innerHTML = "";
    (d.warnings || []).forEach(function (w) {
      const div = document.createElement("div");
      div.className = "alert alert-warning py-2 small";
      div.textContent = w;
      warn.appendChild(div);
    });
  }

  function drawConfusion() {
    if (!clfData || !$("chart-cm")) return;
    const mode = document.querySelector("input[name=cm-mode]:checked");
    ChartsClf.confusion("chart-cm", clfData.confusion, mode ? mode.value : "absolute");
  }

  function loadClfModel(mid) {
    apiFetch("/api/models/" + mid + "/clf-metrics", { method: "GET" }).then(function (d) {
      clfData = d;
      const colors = d.colors || [];
      ChartsClf.roc("chart-roc", d.roc, colors);
      ChartsClf.pr("chart-pr", d.pr, colors);
      drawConfusion();
      renderReport(Object.assign({}, d.report || {}, { warnings: d.warnings || [] }));
    }).catch(function () {
      clfData = null;
      $("clf-warnings").innerHTML = '<div class="alert alert-warning py-2 small">Este modelo no tiene métricas detalladas; reentrénelo en Modelado.</div>';
      document.querySelector("#clf-report tbody").innerHTML = "";
    });
  }

  function loadRegModel(mid) {
    apiFetch("/api/models/" + mid + "/real-vs-pred", { method: "GET" }).then(function (d) {
      Highcharts.chart("chart-rvp", {
        chart: { type: "scatter", zooming: { type: "xy" } },
        title: { text: null },
        xAxis: { title: { text: "Real" } },
        yAxis: { title: { text: "Predicho" } },
        series: [
          { name: "Entrenamiento", data: d.train, color: "#B6A760", marker: { radius: 2.5 } },
          { name: "Prueba", data: d.test, color: "#0098CD", marker: { radius: 3 } },
          { name: "y = x", type: "line", data: d.line, color: "#121212", marker: { enabled: false }, dashStyle: "ShortDash" },
        ],
      });
    }).catch(function () {});

    apiFetch("/api/models/" + mid + "/residuals", { method: "GET" }).then(function (d) {
      Charts.residuals($("chart-resid"), d);
      Charts.hist($("chart-rhist"), { col: "residuo", categories: d.hist.categories, counts: d.hist.counts }, "#48B283");
    }).catch(function () {});
  }

  function loadModel(mid) {
    if (isClf()) loadClfModel(mid); else loadRegModel(mid);
    drawPredMap(mid);
  }

  function drawPredMap(mid) {
    const pid = window.APP.pid;
    Maps.load().then(function () {
      if (!map) {
        map = Maps.init("map-eval", { zoom: 8 });
        PointStyle.bind("map-eval", function () { return evalLayer; });
        Maps.addShapeLayer(map, "/api/projects/" + pid + "/geo/shape.geojson");
        fetch("/api/projects/" + pid + "/geo/bounds", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (b) {
          const box = b.shape || b.dataset;
          if (box) Maps.fit(map, box);
        });
      }
      return apiFetch("/api/projects/" + pid + "/geo/points?source=pred&model_id=" + mid + "&format=columns&max=0", { method: "GET" });
    }).then(function (d) {
      if (!d) return;
      if (evalLayer) evalLayer.clear();
      const info = function (i) {
        if (d.discrete) {
          return "<strong>Real:</strong> " + Maps.esc(d.labels[d.real[i]]) + "<br><strong>Predicha:</strong> " +
            Maps.esc(d.labels[d.pred[i]]) + "<br><strong>" + (d.correct[i] ? "Concordancia" : "Discordancia") + "</strong>";
        }
        return "<strong>Real:</strong> " + fmt(d.real[i], 3) + "<br><strong>Predicho:</strong> " + fmt(d.pred[i], 3) + "<br><strong>Residuo:</strong> " + fmt(d.res[i], 3);
      };
      evalLayer = Maps.addPointLayer(map, { lat: d.lat, lng: d.lng, v: d.v }, { legend: d.legend, infoFn: info, style: PointStyle.get("eval"), layer: "eval" });
      Maps.renderLegend("map-legend", d.legend, d.units, d.vmin, d.vmax);
    }).catch(function (err) {
      const el = $("map-eval");
      if (el) el.innerHTML = '<div class="p-3 text-muted small">' + Maps.esc(err.message) + "</div>";
    });
  }

  function selectModel(mid) {
    apiFetch("/projects/" + window.APP.pid + "/evaluacion/select", { json: { model_id: Number(mid) } }).then(function () {
      toast("Modelo #" + mid + " seleccionado para el despliegue");
      setTimeout(function () { location.reload(); }, 800);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function init() {
    document.querySelectorAll("#eval-table th[data-sort]").forEach(function (th) {
      th.style.cursor = "pointer";
      th.addEventListener("click", function () { sortTable(th); });
    });
    document.querySelectorAll("[data-select]").forEach(function (btn) {
      btn.addEventListener("click", function () { selectModel(btn.dataset.select); });
    });
    document.querySelectorAll("input[name=cm-mode]").forEach(function (r) {
      r.addEventListener("change", drawConfusion);
    });
    const sel = $("eval-model");
    if (!sel) return;
    sel.addEventListener("change", function () { loadModel(sel.value); });
    loadCompare();
    loadModel(sel.value);
  }

  return { init: init };
})();
