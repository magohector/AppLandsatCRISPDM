/* Página pública /p/<slug>: mapa de solo lectura con leyenda, opacidad adicional,
   consulta por clic y, si el propietario lo permite, predicción en un punto o por CSV. Sin sesión ni Highcharts. */
(function () {
  "use strict";

  const cfg = window.PUBLIC || {};

  function $(id) { return document.getElementById(id); }

  function start() {
    const el = $("public-map");
    if (!el) return;
    Maps.load().then(function () {
      const map = Maps.init(el, { zoom: 8 });
      const b = cfg.bounds;
      if (b) Maps.fit(map, b);
      Maps.addShapeLayer(map, cfg.geojson);

      const op = $("opacity");
      // El PNG ya lleva la opacidad horneada; el deslizador solo añade transparencia adicional.
      if (op) op.value = cfg.opacityBaked ? 1 : 0.6;
      const overlay = Maps.addOverlay(map, cfg.overlay, b, Number(op ? op.value : 1));
      if (op) op.addEventListener("input", function () { overlay.setOpacity(Number(op.value)); });

      Maps.renderLegend("public-legend", cfg.legend, cfg.units, cfg.vmin, cfg.vmax);

      const discrete = cfg.taskType === "clasificacion";
      const colors = discrete ? (cfg.legend || []).map(function (s) { return s.color; }) : [];
      const urls = cfg.allowPredict
        ? cfg.urls
        : { sample: cfg.urls.sample };
      MapTools.init({
        map: map, urls: urls, taskType: cfg.taskType, colors: colors,
        legend: cfg.legend || [], targetName: cfg.targetName || "Valor", units: cfg.units || "",
        pointStyle: cfg.pointStyle,
      });
    }).catch(function (err) {
      el.innerHTML = '<div class="p-4 text-muted">' + Maps.esc(err.message) + "</div>";
    });
  }

  document.addEventListener("DOMContentLoaded", start);
})();

/* Panel derecho plegable del mapa público: se recuerda en el navegador del visitante. */
(function () {
  "use strict";
  const KEY = "landsat.publicPanel.collapsed";
  function setCollapsed(on, save) {
    const main = document.getElementById("public-main");
    if (!main) return;
    main.classList.toggle("panel-collapsed", on);
    const open = document.getElementById("public-panel-open");
    const close = document.getElementById("public-panel-close");
    if (open) open.setAttribute("aria-expanded", String(!on));
    if (close) close.setAttribute("aria-expanded", String(!on));
    if (save) { try { localStorage.setItem(KEY, on ? "1" : "0"); } catch (e) { /* almacenamiento no disponible */ } }
  }
  document.addEventListener("DOMContentLoaded", function () {
    let saved = false;
    try { saved = localStorage.getItem(KEY) === "1"; } catch (e) { saved = false; }
    setCollapsed(saved, false);
    const open = document.getElementById("public-panel-open");
    const close = document.getElementById("public-panel-close");
    if (close) close.addEventListener("click", function () { setCollapsed(true, true); if (open) open.focus(); });
    if (open) open.addEventListener("click", function () { setCollapsed(false, true); if (close) close.focus(); });
  });
})();
