/* Gráficos de clasificación (Highcharts): matriz de confusión, ROC, PR, conteos, histograma por bordes y barras. */
(function () {
  "use strict";

  function fmt(v, d) {
    return Number(v).toLocaleString("es-CO", { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function shortLabel(i, label) { return "C" + (i + 1) + " · " + label; }

  function confusion(el, cm, mode) {
    const labels = cm.labels.map(shortLabel);
    const normalized = mode === "normalized";
    const matrix = normalized ? cm.normalized : cm.matrix;
    const max = Math.max.apply(null, [].concat.apply([], cm.matrix)) || 1;
    const data = [];
    matrix.forEach(function (row, y) {
      row.forEach(function (v, x) {
        const rel = normalized ? v : v / max;
        data.push({ x: x, y: y, value: v, dataLabels: { color: rel > 0.55 ? "#FFFFFF" : "#121212" } });
      });
    });
    return Highcharts.chart(el, {
      chart: { type: "heatmap" },
      title: { text: null },
      xAxis: { categories: labels, title: { text: "Predicha" }, labels: { rotation: -25 } },
      yAxis: { categories: labels, title: { text: "Real" }, reversed: true },
      colorAxis: { min: 0, max: normalized ? 1 : Math.max.apply(null, [].concat.apply([], cm.matrix)) || 1,
                   stops: [[0, "#FFFFFF"], [1, "#0098CD"]] },
      legend: { enabled: false },
      series: [{
        name: normalized ? "Proporción por fila" : "Muestras", borderWidth: 1, borderColor: "#E9E9E9", data: data,
        dataLabels: { enabled: true, formatter: function () {
          return normalized ? fmt(this.point.value * 100, 0) + " %" : this.point.value;
        } },
      }],
      tooltip: { formatter: function () {
        const real = labels[this.point.y], pred = labels[this.point.x];
        return "<b>Real:</b> " + real + "<br><b>Predicha:</b> " + pred + "<br><b>" +
               (normalized ? "Proporción" : "Muestras") + ":</b> " +
               (normalized ? fmt(this.point.value * 100, 1) + " %" : this.point.value);
      } },
    });
  }

  function roc(el, r, colors) {
    const series = r.classes.filter(function (c) { return c.auc !== null; }).map(function (c) {
      return {
        type: "line", name: shortLabel(c.index, c.label) + " (AUC " + fmt(c.auc, 3) + ")",
        color: colors[c.index], lineWidth: 2, marker: { enabled: false },
        data: c.fpr.map(function (f, i) { return [f, c.tpr[i]]; }),
      };
    });
    series.push({ type: "line", name: "Macro (AUC " + fmt(r.macro.auc, 3) + ")", color: "#121212", dashStyle: "ShortDash",
                  lineWidth: 2, marker: { enabled: false }, data: r.macro.fpr.map(function (f, i) { return [f, r.macro.tpr[i]]; }) });
    series.push({ type: "line", name: "Azar (AUC 0,5)", color: "#9A9A9A", dashStyle: "Dot", lineWidth: 1,
                  marker: { enabled: false }, enableMouseTracking: false, data: [[0, 0], [1, 1]] });
    return Highcharts.chart(el, {
      chart: { type: "line" },
      title: { text: null },
      xAxis: { min: 0, max: 1, title: { text: "Tasa de falsos positivos (FPR)" } },
      yAxis: { min: 0, max: 1, title: { text: "Tasa de verdaderos positivos (TPR)" } },
      tooltip: { shared: false, valueDecimals: 3 },
      series: series,
    });
  }

  function pr(el, p, colors) {
    const series = [];
    p.classes.filter(function (c) { return c.ap !== null; }).forEach(function (c) {
      series.push({ type: "line", name: shortLabel(c.index, c.label) + " (AP " + fmt(c.ap, 3) + ")", color: colors[c.index],
                    lineWidth: 2, marker: { enabled: false }, data: c.recall.map(function (r, i) { return [r, c.precision[i]]; }) });
      series.push({ type: "line", name: "Prevalencia " + shortLabel(c.index, c.label), color: colors[c.index], dashStyle: "Dash",
                    lineWidth: 1, showInLegend: false, enableMouseTracking: false, marker: { enabled: false },
                    data: [[0, c.prevalence], [1, c.prevalence]] });
    });
    return Highcharts.chart(el, {
      chart: { type: "line" },
      title: { text: null },
      xAxis: { min: 0, max: 1, title: { text: "Recall" } },
      yAxis: { min: 0, max: 1, title: { text: "Precisión" } },
      tooltip: { shared: false, valueDecimals: 3 },
      series: series,
    });
  }

  function counts(el, d) {
    return Highcharts.chart(el, {
      chart: { type: "column" },
      title: { text: null },
      xAxis: { categories: d.labels.map(shortLabel) },
      yAxis: { title: { text: "Muestras" } },
      legend: { enabled: false },
      series: [{ name: "Muestras", data: d.counts.map(function (c, i) { return { y: c, color: d.colors[i] }; }) }],
    });
  }

  function histEdges(el, h, edges) {
    const data = h.centers.map(function (c, i) { return [c, h.counts[i]]; });
    const lines = edges.slice(1, -1).map(function (e) {
      return { value: e, color: "#121212", width: 1, dashStyle: "Dash" };
    });
    return Highcharts.chart(el, {
      chart: { type: "column" },
      title: { text: null },
      xAxis: { title: { text: "Valor del objetivo" }, plotLines: lines },
      yAxis: { title: { text: "Muestras" } },
      legend: { enabled: false },
      plotOptions: { column: { pointPadding: 0, groupPadding: 0, borderWidth: 0 } },
      series: [{ name: "Muestras", data: data.map(function (p, i) {
        return { x: p[0], y: p[1], pointRange: h.width, color: "#0098CD" };
      }) }],
    });
  }

  function bars(el, c) {
    const series = [
      { name: "Accuracy", key: "accuracy" },
      { name: "Accuracy balanceada", key: "balanced_accuracy" },
      { name: "F1 macro", key: "f1_macro" },
      { name: "AUC macro", key: "roc_auc_macro" },
    ].map(function (s) { return { name: s.name, data: c[s.key] }; });
    return Highcharts.chart(el, {
      chart: { type: "column" },
      title: { text: null },
      xAxis: { categories: c.categories },
      yAxis: { min: 0, max: 1, title: { text: "Valor" } },
      series: series,
    });
  }

  window.ChartsClf = { roc: roc, pr: pr, confusion: confusion, counts: counts, histEdges: histEdges, bars: bars };
})();
