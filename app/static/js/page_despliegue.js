/* Fase 6 Despliegue: kriging con job y opacidad, capas en el mapa, regenerar capas,
   predicción pública, herramientas de mapa (consulta y predicción en punto/CSV) y publicación. */
const PageDespliegue = (function () {
  "use strict";

  let map = null;
  let overlay = null;

  function $(id) { return document.getElementById(id); }

  function fmtOpacity(v) { return Number(v).toFixed(2).replace(".", ","); }

  function urlsFor(did) {
    if (!did) return {};
    const base = "/api/deployments/" + did + "/";
    return { sample: base + "sample", form: base + "predict-form", predict: base + "predict", csv: base + "predict-csv" };
  }

  function reloadSoon() { setTimeout(function () { location.reload(); }, 800); }

  function startKriging(e) {
    e.preventDefault();
    const pid = window.APP.pid;
    const form = $("form-kriging");
    const body = {
      sources: Array.from(form.querySelectorAll("input[name=sources]:checked")).map(function (c) { return c.value; }),
      variogram_model: $("k-var").value,
      nlags: Number($("k-nlags").value),
      block_size: Number($("k-block").value),
      opacity: Number($("k-opacity").value),
    };
    if (!body.sources.length) { toast("Seleccione al menos una capa", "error"); return; }
    const panel = form.parentElement.querySelector("[data-job-panel]");
    runJob(panel, apiFetch("/projects/" + pid + "/despliegue/kriging", { json: body })).then(function (job) {
      if (job.status === "done") {
        toast("Kriging terminado");
        reloadSoon();
      } else {
        toast("Kriging " + esEstado(job.status) + (job.message ? ": " + job.message : ""), "error");
      }
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function applyConfig(did, m) {
    const isClf = m.task_type === "clasificacion";
    const orig = m.source === "original";
    let target;
    if (isClf) target = orig ? "Clase observada" : "Clase predicha";
    else target = orig ? "Valor original" : "Valor predicho";
    MapTools.setUrls(urlsFor(did));
    MapTools.setConfig({
      taskType: m.task_type,
      colors: isClf && m.classes ? m.classes.colors : [],
      legend: m.legend || [],
      units: m.units || "",
      targetName: target,
    });
  }

  function showLayer(did) {
    return apiFetch("/api/deployments/" + did + "/meta", { method: "GET" }).then(function (m) {
      const op = $("layer-opacity");
      // PNG antiguo (opacity NULL) viene opaco: el deslizador empieza en 0,6 para no tapar el mapa.
      const initial = m.opacity === null || m.opacity === undefined ? 0.6 : 1;
      if (op) op.value = initial;
      if (overlay) overlay.setMap(null);
      overlay = null;
      if (map) {
        overlay = Maps.addOverlay(map, m.overlay_url, m.bounds_4326, Number(op ? op.value : 1));
        Maps.fit(map, m.bounds_4326);
      }
      Maps.renderLegend("map-legend", m.legend, m.units, m.vmin, m.vmax);
      applyConfig(did, m);
      return m;
    });
  }

  function loadVariogram(did) {
    apiFetch("/api/deployments/" + did + "/variogram", { method: "GET" }).then(function (v) {
      if ($("chart-variogram")) Charts.variogram($("chart-variogram"), v);
    }).catch(function () {});
  }

  function loadCompare() {
    const box = $("compare-box");
    if (!box) return;
    apiFetch("/api/projects/" + window.APP.pid + "/deployments/compare", { method: "GET" }).then(function (c) {
      if (c.mean_abs_diff === null || c.mean_abs_diff === undefined) return;
      box.innerHTML =
        '<div class="small">Diferencia media absoluta entre el mapa original y el predicho: <strong>' +
        fmt(c.mean_abs_diff, 3) + "</strong> (en " + (c.predicted && c.predicted.units ? c.predicted.units : "unidades del objetivo") + ").</div>";
    }).catch(function () {});
  }

  function initMap() {
    const pid = window.APP.pid;
    const sel = $("layer-select");
    const first = sel && sel.value ? sel.value : null;
    Maps.load().then(function () {
      map = Maps.init("map-deploy", { zoom: 8 });
      Maps.addShapeLayer(map, "/api/projects/" + pid + "/geo/shape.geojson");
      MapTools.init({
        map: map, urls: urlsFor(first), taskType: window.APP.taskType,
        colors: [], legend: [], targetName: "Valor", units: "",
      });
      PointStyle.bind("map-deploy", function () { return MapTools.layerAdapter; });
      if (first) showLayer(first);
    }).catch(function (err) {
      $("map-deploy").innerHTML = '<div class="p-3 text-muted small">' + Maps.esc(err.message) + "</div>";
    });
  }

  function regenerate(btn) {
    const pid = window.APP.pid;
    const k = $("k-opacity");
    // La opacidad del deslizador del kriging es la que se aplica al regenerar.
    const body = k ? { opacity: Number(k.value) } : {};
    btn.disabled = true;
    apiFetch("/projects/" + pid + "/despliegue/" + btn.dataset.regenerate + "/regenerate", { json: body })
      .then(function (r) {
        toast("Capas regeneradas con opacidad " + fmtOpacity(r.opacity));
        reloadSoon();
      })
      .catch(function (err) { btn.disabled = false; toast(err.message, "error"); });
  }

  function publish(form) {
    const did = form.dataset.dep;
    const body = {
      title: form.title.value,
      description: form.description.value,
      allow_public_predict: !!(form.allow_public_predict && form.allow_public_predict.checked),
      point_style: PointStyle.get("predictions"),
    };
    apiFetch("/projects/" + window.APP.pid + "/despliegue/" + did + "/publish", { json: body }).then(function (r) {
      toast("Publicado en " + r.url);
      reloadSoon();
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function updatePublicStyle(btn) {
    const did = btn.dataset.pointStylePublish;
    apiFetch("/projects/" + window.APP.pid + "/despliegue/" + did + "/point-style", {
      json: { point_style: PointStyle.get("predictions") },
    }).then(function () {
      toast("Estilo público actualizado");
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function togglePublicPredict(sw) {
    const did = sw.dataset.dep;
    apiFetch("/projects/" + window.APP.pid + "/despliegue/" + did + "/allow-public-predict", { json: { allow: sw.checked } })
      .then(function (r) {
        toast(r.allow_public_predict ? "Predicción pública habilitada" : "Predicción pública deshabilitada");
      })
      .catch(function (err) { sw.checked = !sw.checked; toast(err.message, "error"); });
  }

  function init() {
    const pid = window.APP.pid;
    const form = $("form-kriging");
    if (form) form.addEventListener("submit", startKriging);

    const k = $("k-opacity");
    if (k) k.addEventListener("input", function () { $("k-opacity-out").textContent = fmtOpacity(k.value); });

    const sel = $("layer-select");
    if (sel) {
      sel.addEventListener("change", function () {
        showLayer(sel.value);
        loadVariogram(sel.value);
      });
      if (sel.value) loadVariogram(sel.value);
    }
    const op = $("layer-opacity");
    if (op) op.addEventListener("input", function () { if (overlay) overlay.setOpacity(Number(op.value)); });

    document.querySelectorAll(".publish-form").forEach(function (f) {
      f.addEventListener("submit", function (e) { e.preventDefault(); publish(f); });
    });
    document.querySelectorAll(".predict-switch").forEach(function (sw) {
      sw.addEventListener("change", function () { togglePublicPredict(sw); });
    });
    document.querySelectorAll("[data-regenerate]").forEach(function (btn) {
      btn.addEventListener("click", function () { regenerate(btn); });
    });
    document.querySelectorAll("[data-point-style-publish]").forEach(function (btn) {
      btn.addEventListener("click", function () { updatePublicStyle(btn); });
    });
    document.querySelectorAll("[data-unpublish]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        apiFetch("/projects/" + pid + "/despliegue/" + btn.dataset.unpublish + "/unpublish", { json: {} })
          .then(function () { location.reload(); }).catch(function (err) { toast(err.message, "error"); });
      });
    });
    document.querySelectorAll("tr[data-dep] [data-delete]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (!confirm("¿Eliminar este mapa y sus archivos?")) return;
        apiFetch("/projects/" + pid + "/despliegue/" + btn.dataset.delete + "/delete", { json: {} })
          .then(function () { location.reload(); }).catch(function (err) { toast(err.message, "error"); });
      });
    });

    if (sel) initMap();
    loadCompare();
  }

  return { init: init };
})();
