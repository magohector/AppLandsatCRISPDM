/* Herramientas de mapa: consulta por clic, predicción en un punto (formulario, clic, lote CSV) y descarga. */
(function () {
  "use strict";

  const state = {
    map: null, urls: {}, taskType: "regresion", colors: [], legend: [], targetName: "Valor", units: "",
    markers: [], batchLayers: [], formSpec: null, csrf: "", lastCsv: null, count: 0, mode: "query", pointStyle: null,
  };

  function $(id) { return document.getElementById(id); }

  function setResult(kind, text) {
    const box = $("pp-result");
    if (!box) return;
    box.innerHTML = "";
    if (!text) return;
    const div = document.createElement("div");
    div.className = "alert alert-" + kind + " py-2 small mb-2";
    div.textContent = text;
    box.appendChild(div);
  }

  function addWarnings(list) {
    const box = $("pp-result");
    if (!box || !list || !list.length) return;
    list.forEach(function (w) {
      const div = document.createElement("div");
      div.className = "alert alert-warning py-1 small mb-1";
      div.textContent = w;
      box.appendChild(div);
    });
  }

  function fmt(v, d) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return Number(v).toLocaleString("es-CO", { maximumFractionDigits: d === undefined ? 3 : d });
  }

  function setMode(m) {
    state.mode = m;
    const q = $("mt-mode-query"), p = $("mt-mode-predict");
    if (q) q.classList.toggle("map-mode-active", m === "query");
    if (p) p.classList.toggle("map-mode-active", m === "predict");
    const panel = $("pp-form");
    if (panel) panel.classList.toggle("d-none", m !== "predict");
  }

  function headers(json) {
    const h = { "X-CSRF-Token": state.csrf };
    if (json) h["Content-Type"] = "application/json";
    return h;
  }

  function colorOf(d) {
    if (state.taskType === "clasificacion" && d.class_index !== null && d.class_index !== undefined) {
      return state.colors[d.class_index] || "#0098CD";
    }
    if (d.value !== null && d.value !== undefined && state.legend && state.legend.length) {
      return Maps.colorFor(state.legend, d.value);
    }
    return "#0098CD";
  }

  function placeMarker(lat, lng, color) {
    if (!state.map || !window.google) return null;
    const m = new google.maps.Marker({
      map: state.map, position: { lat: lat, lng: lng },
      icon: Maps.iconFor(state.pointStyle, color),
    });
    m.__color = color;
    state.markers.push(m);
    return m;
  }

  /* Cambio parcial del estilo de los marcadores de predicción (ya colocados y futuros). */
  function setPointStyle(partial) {
    state.pointStyle = Object.assign({}, state.pointStyle, partial || {});
    state.markers.forEach(function (m) { m.setIcon(Maps.iconFor(state.pointStyle, m.__color)); });
    state.batchLayers.forEach(function (layer) { layer.setStyle(partial || {}); });
  }

  /* Adaptador para PointStyle.bind: el control de estilo de la página trabaja sobre esta capa. */
  const layerAdapter = {
    setStyle: function (partial) { setPointStyle(partial); },
    getStyle: function () { return Object.assign({}, state.pointStyle); },
  };

  function setLatLng(lat, lng) {
    if ($("pp-lat")) $("pp-lat").value = lat.toFixed(6);
    if ($("pp-lon")) $("pp-lon").value = lng.toFixed(6);
  }

  function describe(d) {
    if (d.task_type === "clasificacion") {
      return d.class_index === null || d.class_index === undefined ? "—"
        : "Clase " + (d.class_index + 1) + " · " + (d.class_label || "");
    }
    return fmt(d.value) + (state.units ? " " + state.units : "");
  }

  function layerText(d) {
    if (!d.layer) return "Fuera del área de estudio";
    if (d.task_type === "clasificacion") return "Clase " + ((d.layer.class_index === null || d.layer.class_index === undefined) ? "—" : d.layer.class_index + 1);
    return fmt(d.layer.value) + (state.units ? " " + state.units : "");
  }

  function diffText(d) {
    if (d.task_type === "clasificacion") return d.agree === null || d.agree === undefined ? "—" : (d.agree ? "Concuerda" : "No concuerda");
    return d.diff === null || d.diff === undefined ? "—" : fmt(d.diff);
  }

  function addRow(d) {
    const tb = $("pp-table") && $("pp-table").querySelector("tbody");
    if (!tb) return;
    state.count += 1;
    const tr = document.createElement("tr");
    [state.count, fmt(d.lat, 5), fmt(d.lon, 5), describe(d), layerText(d), diffText(d), (d.warnings || []).join("; ")]
      .forEach(function (cell) {
        const td = document.createElement("td");
        td.className = "small";
        td.textContent = String(cell);
        tr.appendChild(td);
      });
    tb.appendChild(tr);
  }

  function errorText(res, body) {
    if (res.status === 429) {
      const retry = res.headers.get("Retry-After") || "60";
      return "Demasiadas solicitudes, espere " + retry + " s.";
    }
    return (body && body.error) || "No se pudo completar la predicción.";
  }

  function readFeatures() {
    const features = {};
    const inputs = document.querySelectorAll("#pp-form input[type=number][name]");
    inputs.forEach(function (el) {
      if (el.value !== "") features[el.name] = Number(el.value);
    });
    return features;
  }

  function buildForm(spec) {
    state.formSpec = spec;
    const form = $("pp-form");
    if (!form) return;
    form.innerHTML = "";
    (spec.groups || []).forEach(function (g) {
      const fs = document.createElement("fieldset");
      fs.className = "table-group";
      const lg = document.createElement("legend");
      const pill = document.createElement("span");
      pill.className = "group-pill";
      pill.textContent = g.label;
      lg.appendChild(pill);
      fs.appendChild(lg);
      g.features.forEach(function (f) {
        const row = document.createElement("div");
        row.className = "mb-1";
        const label = document.createElement("label");
        label.className = "form-label small mb-0";
        label.textContent = f.name + " (" + fmt(f.min, 4) + " – " + fmt(f.max, 4) + ")";
        const input = document.createElement("input");
        input.type = "number";
        input.className = "form-control form-control-sm";
        input.name = f.name;
        input.min = f.min;
        input.max = f.max;
        input.step = f.step;
        input.placeholder = fmt(f.mean, 4);
        input.id = "pp-f-" + f.name;
        label.htmlFor = input.id;
        row.appendChild(label);
        row.appendChild(input);
        fs.appendChild(row);
      });
      form.appendChild(fs);
    });
    if (spec.classes && spec.classes.colors) state.colors = spec.classes.colors;
  }

  function loadForm() {
    if (!state.urls.form || !$("pp-form")) return Promise.resolve();
    return fetch(state.urls.form, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d.ok) buildForm(d); else setResult("danger", d.error); })
      .catch(function () { setResult("danger", "No se pudo cargar el formulario de predicción."); });
  }

  function submitPoint() {
    const lat = Number($("pp-lat") && $("pp-lat").value), lon = Number($("pp-lon") && $("pp-lon").value);
    if ($("pp-lat").value === "" || $("pp-lon").value === "" || !Number.isFinite(lat) || !Number.isFinite(lon)) {
      setResult("danger", "Indique el punto haciendo clic en el mapa o escribiendo lat y lon.");
      return;
    }
    setResult("info", "Calculando…");
    fetch(state.urls.predict, {
      method: "POST", credentials: "same-origin", headers: headers(true),
      body: JSON.stringify({ lat: lat, lon: lon, features: readFeatures() }),
    })
      .then(function (res) { return res.json().then(function (body) { return { res: res, body: body }; }); })
      .then(function (r) {
        if (!r.body.ok) { setResult("danger", errorText(r.res, r.body)); return; }
        const d = r.body;
        setResult("success", "Predicción: " + describe(d) + " · capa: " + layerText(d));
        addWarnings(d.warnings);
        if (d.probabilities && d.probabilities.length) {
          const probs = d.probabilities.map(function (p) { return "C" + (p.index + 1) + ": " + fmt(p.p * 100, 1) + " %"; });
          addWarnings([probs.join(" · ")]);
        }
        placeMarker(lat, lon, colorOf(d));
        addRow(d);
      })
      .catch(function () { setResult("danger", "No se pudo completar la predicción."); });
  }

  function csvEscape(v) {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",;\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  function downloadCsv() {
    if (!state.lastCsv) return;
    const d = state.lastCsv;
    const lines = [d.columns.join(",")];
    d.rows.forEach(function (r) { lines.push(d.columns.map(function (c) { return csvEscape(r[c]); }).join(",")); });
    const blob = new Blob(["﻿" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "predicciones.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function downloadTemplate() {
    const feats = [];
    ((state.formSpec && state.formSpec.groups) || []).forEach(function (g) {
      g.features.forEach(function (f) { feats.push(f); });
    });
    const header = ["lat", "lon"].concat(feats.map(function (f) { return f.name; }));
    const means = ["", ""].concat(feats.map(function (f) { return f.mean === null || f.mean === undefined ? "" : String(f.mean); }));
    const blob = new Blob(["﻿" + header.join(",") + "\n" + means.join(",") + "\n"], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "plantilla_predicciones.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function runBatch() {
    const input = $("pp-csv-file");
    if (!input || !input.files || !input.files.length) { setResult("warning", "Seleccione un archivo CSV."); return; }
    const fd = new FormData();
    fd.append("file", input.files[0]);
    setResult("info", "Procesando el lote…");
    fetch(state.urls.csv, { method: "POST", credentials: "same-origin", headers: headers(false), body: fd })
      .then(function (res) { return res.json().then(function (body) { return { res: res, body: body }; }); })
      .then(function (r) {
        if (!r.body.ok) { setResult("danger", errorText(r.res, r.body)); return; }
        state.lastCsv = r.body;
        setResult("success", r.body.n + " filas procesadas · " + r.body.n_errors + " con error.");
        if ($("pp-download")) $("pp-download").disabled = false;
        const tb = $("pp-table") && $("pp-table").querySelector("tbody");
        const drawable = r.body.rows.filter(function (row) { return !row.error && row.inside !== false; });
        const colorRow = function (row) {
          return colorOf({ class_index: row.class_index, value: row.value, task_type: row.task_type, layer: null });
        };
        if (state.map && drawable.length >= window.PointCanvas.THRESHOLD) {
          // Lote grande: una capa canvas (sección 1.7); el marcador provisional sigue siendo Marker
          const cols = {
            lat: drawable.map(function (row) { return Number(row.lat); }),
            lng: drawable.map(function (row) { return Number(row.lon); }),
            v: null,
          };
          const colors = drawable.map(colorRow);
          state.batchLayers.push(Maps.addPointLayer(state.map, cols, {
            layer: "predictions-batch", style: state.pointStyle,
            getColor: function (i) { return colors[i]; },
          }));
        } else {
          drawable.forEach(function (row) { placeMarker(Number(row.lat), Number(row.lon), colorRow(row)); });
        }
        if (tb) r.body.rows.slice(0, 50).forEach(function (row) {
          state.count += 1;
          const tr = document.createElement("tr");
          const text = row.error ? "Error: " + row.error : (row.task_type === "clasificacion"
            ? (row.class_index === null ? "—" : "Clase " + (row.class_index + 1)) : fmt(row.value));
          [state.count, fmt(row.lat, 5), fmt(row.lon, 5), text, row.error ? "" : (row.layer_value === null ? "—" : fmt(row.layer_value)), "", (row.warnings || []).join("; ")]
            .forEach(function (cell) { const td = document.createElement("td"); td.className = "small"; td.textContent = String(cell); tr.appendChild(td); });
          tb.appendChild(tr);
        });
      })
      .catch(function () { setResult("danger", "No se pudo procesar el archivo."); });
  }

  function clearAll() {
    state.markers.forEach(function (m) { m.setMap(null); });
    state.markers = [];
    state.batchLayers.forEach(function (layer) { layer.destroy(); });
    state.batchLayers = [];
    state.count = 0;
    state.lastCsv = null;
    const tb = $("pp-table") && $("pp-table").querySelector("tbody");
    if (tb) tb.innerHTML = "";
    if ($("pp-download")) $("pp-download").disabled = true;
    setResult(null, "");
  }

  function bind() {
    const q = $("mt-mode-query"), p = $("mt-mode-predict");
    if (q) q.addEventListener("click", function () { setMode("query"); });
    if (p) p.addEventListener("click", function () { setMode("predict"); });
    if ($("pp-submit")) $("pp-submit").addEventListener("click", submitPoint);
    if ($("pp-csv-run")) $("pp-csv-run").addEventListener("click", runBatch);
    if ($("pp-download")) $("pp-download").addEventListener("click", downloadCsv);
    if ($("pp-template")) $("pp-template").addEventListener("click", downloadTemplate);
    if ($("pp-clear")) $("pp-clear").addEventListener("click", clearAll);
  }

  function init(opts) {
    const o = opts || {};
    if (state.initialised) { setUrls(o.urls); setConfig(o); return; }
    state.initialised = true;
    state.map = o.map;
    state.urls = o.urls || {};
    state.taskType = o.taskType || "regresion";
    state.colors = o.colors || [];
    state.legend = o.legend || [];
    state.targetName = o.targetName || "Valor";
    state.units = o.units || "";
    state.csrf = (window.APP && window.APP.csrf) || "";
    state.pointStyle = o.pointStyle || (window.PUBLIC && window.PUBLIC.pointStyle) ||
      (window.PointStyle ? window.PointStyle.get("predictions") : null) ||
      { shape: "circle", size: 12, opacity: 0.9, stroke: true, color: null };
    if (state.map) {
      Maps.enableClickInfo(state.map, {
        url: function () { return state.urls.sample; },
        targetName: function () { return state.targetName; }, units: state.units,
        isActive: function () { return state.mode !== "predict"; },
      });
      state.map.addListener("click", function (e) {
        if (state.mode !== "predict" || !e.latLng) return;
        const lat = e.latLng.lat(), lng = e.latLng.lng();
        setLatLng(lat, lng);
        placeMarker(lat, lng, "#EE6946");
      });
    }
    bind();
    setMode("query");
    loadForm();
  }

  function setUrls(urls) {
    state.urls = urls || {};
    if (state.initialised) loadForm();
  }

  function setConfig(cfg) {
    const c = cfg || {};
    if (c.taskType !== undefined) state.taskType = c.taskType;
    if (c.colors !== undefined) state.colors = c.colors || [];
    if (c.legend !== undefined) state.legend = c.legend || [];
    if (c.units !== undefined) state.units = c.units || "";
    if (c.targetName !== undefined) state.targetName = c.targetName || "Valor";
  }

  window.MapTools = {
    init: init, setUrls: setUrls, setConfig: setConfig, setMode: setMode, clearAll: clearAll,
    setPointStyle: setPointStyle, layerAdapter: layerAdapter,
  };
})();
