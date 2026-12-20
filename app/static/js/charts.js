/* Gráficos Highcharts con la paleta UNIR. Cada función recibe el JSON de /api. */
(function () {
  "use strict";

  if (window.Highcharts) {
    const AX = { labels: { style: { color: "#606060", fontSize: "12px" } }, title: { style: { color: "#1F1F1F", fontWeight: "600" } },
                 lineColor: "#D3D3D3", tickColor: "#D3D3D3", gridLineColor: "#E9E9E9" };
    Highcharts.setOptions({
      colors: ["#0098CD", "#EE6946", "#48B283", "#1868AF", "#B6A760", "#121212", "#606060", "#7FCBE6"],
      credits: { enabled: false },
      chart: { backgroundColor: "transparent", style: { fontFamily: '"Plus Jakarta Sans", Arial, sans-serif' } },
      title: { style: { color: "#121212", fontWeight: "700", fontSize: "16px" } },
      subtitle: { style: { color: "#606060" } },
      xAxis: AX, yAxis: AX,
      legend: { itemStyle: { color: "#1F1F1F", fontWeight: "600" }, itemHoverStyle: { color: "#006C8F" } },
      tooltip: { backgroundColor: "#FFFFFF", borderColor: "#D3D3D3", style: { color: "#1F1F1F" } },
      exporting: {
        fallbackToExportServer: false,
        libURL: "/static/vendor/highcharts/lib",
        buttons: { contextButton: { menuItems: ["viewFullscreen", "printChart", "separator", "downloadPNG", "downloadJPEG", "downloadSVG", "separator", "downloadCSV", "downloadXLS"] } },
      },
      lang: { decimalPoint: ",", thousandsSep: ".", contextButtonTitle: "Menú del gráfico", viewFullscreen: "Pantalla completa", exitFullscreen: "Salir de pantalla completa", printChart: "Imprimir gráfico", downloadPNG: "Descargar PNG", downloadJPEG: "Descargar JPEG", downloadSVG: "Descargar SVG", downloadCSV: "Descargar CSV", downloadXLS: "Descargar XLS", viewData: "Ver tabla de datos", hideData: "Ocultar tabla de datos", noData: "Sin datos", resetZoom: "Restablecer zoom" },
    });
  }

  function hist(el, data, color) {
    return Highcharts.chart(el, {
      chart: { type: "column" },
      title: { text: null },
      xAxis: { categories: data.categories, title: { text: data.col } },
      yAxis: { title: { text: "Frecuencia" } },
      legend: { enabled: false },
      plotOptions: { column: { pointPadding: 0, groupPadding: 0.05 } },
      series: [{ name: "Frecuencia", data: data.counts, color: color || "#0098CD" }],
    });
  }

  function boxplot(el, data) {
    const series = [{ name: "Caja", data: data.data, color: "#1868AF", fillColor: "#E5F5FB", medianColor: "#EE6946", medianWidth: 2 }];
    if (data.outliers && data.outliers.length) {
      series.push({ name: "Atípicos", type: "scatter", data: data.outliers, color: "#EE6946", marker: { radius: 3 } });
    }
    return Highcharts.chart(el, {
      chart: { type: "boxplot" },
      title: { text: null },
      xAxis: { categories: data.categories },
      yAxis: { title: { text: "Valor" } },
      legend: { enabled: false },
      series: series,
    });
  }

  function heatmap(el, data) {
    return Highcharts.chart(el, {
      chart: { type: "heatmap" },
      title: { text: null },
      xAxis: { categories: data.labels },
      yAxis: { categories: data.labels, title: null, reversed: true },
      colorAxis: { min: -1, max: 1, stops: [[0, "#EE6946"], [0.5, "#ffffff"], [1, "#0098CD"]] },
      legend: { align: "right", layout: "vertical", verticalAlign: "middle" },
      tooltip: { formatter: function () { return data.labels[this.point.x] + " / " + data.labels[this.point.y] + ": r = " + this.point.value.toFixed(3); } },
      series: [{ name: "r de Pearson", borderWidth: 0, data: data.data, dataLabels: { enabled: data.labels.length <= 8, format: "{point.value:.2f}" } }],
    });
  }

  function scatter(el, title, xTitle, yTitle, points) {
    return Highcharts.chart(el, {
      chart: { type: "scatter", zooming: { type: "xy" } },
      title: { text: null },
      xAxis: { title: { text: xTitle } },
      yAxis: { title: { text: yTitle } },
      legend: { enabled: false },
      series: [{ name: title, data: points, color: "#0098CD", marker: { radius: 2.5 } }],
    });
  }

  /* data.series: [{name, data, color, radius}] (varias series); sin ella, una serie "Muestras" con data.points. */
  function scatterLine(el, data) {
    const groups = data.series || [{ name: "Muestras", data: data.points, color: "#0098CD", radius: 2.5 }];
    const series = groups.map(function (g) {
      return { name: g.name, type: "scatter", data: g.data, color: g.color, marker: { radius: g.radius || 2.5 } };
    });
    if (data.line) series.push({ name: "y = x", type: "line", data: data.line, color: "#121212", marker: { enabled: false }, dashStyle: "ShortDash" });
    return Highcharts.chart(el, {
      chart: { type: "scatter", zooming: { type: "xy" } },
      title: { text: null },
      xAxis: { title: { text: data.xTitle || "Valor" } },
      yAxis: { title: { text: data.yTitle || "Valor" } },
      legend: { enabled: !!data.line },
      series: series,
    });
  }

  function residuals(el, data) {
    return Highcharts.chart(el, {
      chart: { type: "scatter", zooming: { type: "xy" } },
      title: { text: null },
      xAxis: { title: { text: "Predicho" } },
      yAxis: { title: { text: "Residuo (real − predicho)" }, plotLines: [{ value: 0, color: "#121212", width: 1 }] },
      legend: { enabled: false },
      series: [{ name: "Residuos", data: data.scatter, color: "#EE6946", negativeColor: "#1868AF", threshold: 0, marker: { radius: 2.5 } }],
    });
  }

  function variogram(el, data) {
    return Highcharts.chart(el, {
      chart: { type: "scatter" },
      title: { text: null },
      xAxis: { title: { text: "Distancia (m)" }, min: 0 },
      yAxis: { title: { text: "Semivarianza" }, min: 0 },
      tooltip: { shared: true },
      series: [
        { name: "Experimental", data: data.lags.map(function (x, i) { return [x, data.semivariance[i]]; }), color: "#0098CD" },
        { name: "Ajuste " + (data.params && data.params.model ? data.params.model : ""), type: "line", data: (Array.isArray(data.fitted) ? data.lags.map(function (x, i) { return [x, data.fitted[i]]; }) : (data.fitted && data.fitted.lags ? data.fitted.lags.map(function (x, i) { return [x, data.fitted.values[i]]; }) : [])), color: "#EE6946", lineWidth: 2.5, marker: { enabled: false } },
      ],
    });
  }

  function bars(el, data) {
    return Highcharts.chart(el, {
      chart: { type: "column" },
      title: { text: null },
      xAxis: { categories: data.categories },
      yAxis: [{ title: { text: "R²" } }, { title: { text: "RMSE / MAE" }, opposite: true }],
      series: [
        { name: "R²", data: data.r2, color: "#0098CD", yAxis: 0 },
        { name: "MAE", data: data.mae, color: "#EE6946", yAxis: 1 },
        { name: "RMSE", data: data.rmse, color: "#1868AF", yAxis: 1 },
      ],
    });
  }

  window.Charts = { hist: hist, boxplot: boxplot, heatmap: heatmap, scatter: scatter, scatterLine: scatterLine, residuals: residuals, variogram: variogram, bars: bars };
})();
