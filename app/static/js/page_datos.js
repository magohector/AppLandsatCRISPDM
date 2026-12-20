/* Fase 2 Datos: CSV, mapeo, shape, malla, EDA y mapa. */
const PageDatos = (function () {
  "use strict";
  const PROPOSAL_KEY = "unir-proposal";
  let pid = null;
  let map = null;
  let shapeLayer = null;
  let sampleLayer = null;
  let gridLayer = null;
  let legendData = null;

  const dUrl = (p) => "/projects/" + pid + "/datos" + p;
  const aUrl = (p) => "/api/projects/" + pid + p;

  function $(id) { return document.getElementById(id); }

  function setSelect(id, value) {
    const sel = $(id);
    if (!sel || value === undefined || value === null) return;
    const opt = Array.from(sel.options).find((o) => o.value === String(value));
    if (opt) sel.value = String(value);
  }

  const GROUP_LABELS = {
    coordenadas: "Coordenadas", reflectancia: "Reflectancia (0–1)", termica: "Térmica", otras: "Otras", objetivo: "Objetivo",
  };
  const GROUP_OPTIONS = ["reflectancia", "termica", "otras"];

  /* Filas de la tabla #m-groups: coordenadas y objetivo quedan fijos; sólo se edita el resto. */
  function refreshGroupRows() {
    const x = $("m-x") ? $("m-x").value : null;
    const y = $("m-y") ? $("m-y").value : null;
    const t = $("m-target") ? $("m-target").value : null;
    document.querySelectorAll("#m-groups tbody tr[data-col]").forEach((tr) => {
      const col = tr.dataset.col;
      const sel = tr.querySelector(".m-group");
      const pill = tr.querySelector(".m-fixed");
      const hint = tr.querySelector(".m-hint");
      const feat = tr.querySelector(".m-feat");
      const fixed = col === x || col === y ? "Coordenadas" : (col === t ? "Objetivo" : null);
      if (fixed) {
        sel.hidden = true;
        pill.hidden = false;
        pill.textContent = fixed;
        feat.checked = false;
        feat.disabled = true;
        hint.hidden = true;
        return;
      }
      sel.hidden = false;
      pill.hidden = true;
      feat.disabled = false;
      hint.hidden = !(sel.value === "reflectancia" && tr.dataset.out01 === "1");
    });
  }

  /* Rellena el mapeo con la propuesta de autodetección. */
  function applyProposal(p) {
    if (!p) return;
    setSelect("m-x", p.x_col);
    setSelect("m-y", p.y_col);
    setSelect("m-epsg", p.epsg);
    setSelect("m-target", p.target_col || "");
    const feats = p.feature_cols || [];
    document.querySelectorAll("#m-groups .m-feat").forEach((cb) => {
      cb.checked = feats.indexOf(cb.value) >= 0;
    });
    const groups = p.groups || {};
    document.querySelectorAll("#m-groups .m-group").forEach((sel) => {
      const g = groups[sel.dataset.col];
      sel.value = GROUP_OPTIONS.indexOf(g) >= 0 ? g : "otras";
    });
    refreshGroupRows();
    (p.group_warnings || []).forEach((w) => toast(w));
    (p.warnings || []).forEach((w) => toast(w));
  }

  function renderPreview(data) {
    const host = $("form-csv").parentElement;
    let box = $("csv-preview");
    if (!box) {
      box = document.createElement("div");
      box.id = "csv-preview";
      box.className = "table-responsive mt-3";
      host.appendChild(box);
    }
    const cols = data.columns || [];
    const rows = data.preview || [];
    let html = '<div class="small text-muted mb-1">' + data.n_rows + " filas · " + data.n_cols + " columnas (vista previa de 20 filas)</div>";
    html += '<table class="table table-sm table-striped"><thead><tr>' + cols.map((c) => "<th>" + c + "</th>").join("") + "</tr></thead><tbody>";
    html += rows.map((r) => "<tr>" + cols.map((c) => "<td>" + (r[c] === null || r[c] === undefined ? "" : r[c]) + "</td>").join("") + "</tr>").join("");
    html += "</tbody></table>";
    box.innerHTML = html;
  }

  function uploadCsv(e) {
    e.preventDefault();
    const fd = new FormData(e.target);
    apiFetch(dUrl("/csv"), { formData: fd }).then((data) => {
      sessionStorage.setItem(PROPOSAL_KEY, JSON.stringify({ proposal: data.proposal, columns: data.columns, preview: data.preview, n_rows: data.n_rows, n_cols: data.n_cols }));
      toast("CSV cargado: " + data.n_rows + " filas. Revise el mapeo.");
      location.reload();
    }).catch((err) => toast(err.message, "error"));
  }

  function confirmMapping(e) {
    e.preventDefault();
    const btn = e.target.querySelector("button[type=submit]");
    const feats = Array.from(document.querySelectorAll("#m-groups .m-feat:checked")).map((c) => c.value);
    const columnGroups = {};
    document.querySelectorAll("#m-groups .m-group").forEach((sel) => {
      if (!sel.hidden) columnGroups[sel.dataset.col] = sel.value;
    });
    const body = {
      x_col: $("m-x").value,
      y_col: $("m-y").value,
      epsg: Number($("m-epsg").value),
      target_col: $("m-target").value || null,
      feature_cols: feats,
      column_groups: columnGroups,
    };
    if (btn && btn.dataset.datasetId) body.dataset_id = Number(btn.dataset.datasetId);
    if (btn && btn.dataset.gridId) body.grid_id = Number(btn.dataset.gridId);
    apiFetch(dUrl("/mapping"), { json: body }).then((res) => {
      const pct = res.pct_inside;
      toast("Mapeo confirmado" + (pct !== undefined && pct !== null ? " · " + Math.round(pct * 100) + " % de puntos dentro del shape" : ""));
      setTimeout(() => location.reload(), 800);
    }).catch((err) => toast(err.message, "error"));
  }

  function uploadShape(e) {
    e.preventDefault();
    const fd = new FormData();
    Array.from($("shape-files").files).forEach((f) => fd.append("files", f));
    const epsg = $("shape-epsg").value;
    if (epsg) fd.append("epsg", epsg);
    apiFetch(dUrl("/shape"), { formData: fd }).then((res) => {
      toast("Shape cargado · " + Number(res.area_km2).toLocaleString("es-CO", { maximumFractionDigits: 1 }) + " km²");
      setTimeout(() => location.reload(), 800);
    }).catch((err) => toast(err.message, "error"));
  }

  /* Malla subida: la mapeamos con la autodetección y se confirma sin pasos extra. */
  function uploadGrid(e) {
    e.preventDefault();
    const fd = new FormData(e.target);
    apiFetch(dUrl("/grid/upload"), { formData: fd }).then((res) => {
      const p = res.proposal || {};
      const body = {
        grid_id: res.grid_id,
        x_col: p.x_col,
        y_col: p.y_col,
        epsg: p.epsg || 3857,
        target_col: null,
        feature_cols: [],
      };
      return apiFetch(dUrl("/mapping"), { json: body }).then(() => {
        toast("Malla: " + res.n_points + " puntos · dx " + fmt(res.dx, 1) + " m · dy " + fmt(res.dy, 1) + " m");
        setTimeout(() => location.reload(), 800);
      });
    }).catch((err) => toast(err.message, "error"));
  }

  function generateGrid(e) {
    e.preventDefault();
    apiFetch(dUrl("/grid/generate"), { json: { resolution_m: Number($("gen-res").value) } }).then((res) => {
      toast("Malla generada: " + res.n_points + " puntos" + (res.warning ? " · " + res.warning : ""));
      setTimeout(() => location.reload(), 800);
    }).catch((err) => toast(err.message, "error"));
  }

  function renderStats(rows) {
    const box = $("eda-stats");
    if (!rows || !rows.rows || !rows.rows.length) { box.textContent = "Sin datos numéricos."; return; }
    const keys = ["count", "mean", "std", "min", "q25", "q50", "q75", "max", "nulls"];
    let html = '<table class="table table-sm"><thead><tr><th>Variable</th>' + keys.map((k) => "<th>" + k + "</th>").join("") + "</tr></thead><tbody>";
    let lastGroup = null;
    rows.rows.forEach((r) => {
      if (r.group !== lastGroup) {
        lastGroup = r.group;
        html += '<tr class="table-group"><th colspan="10">' + (GROUP_LABELS[r.group] || r.group) + "</th></tr>";
      }
      html += "<tr><td><strong>" + Maps.esc(r.col) + "</strong></td>" + keys.map((k) => "<td>" + fmt(r[k], 3) + "</td>").join("") + "</tr>";
    });
    box.innerHTML = html + "</tbody></table>";
    const byGroup = {};
    rows.rows.forEach((r) => { (byGroup[r.group] = byGroup[r.group] || []).push(r.col); });
    const optHtml = Object.keys(byGroup).map((g) =>
      '<optgroup label="' + (GROUP_LABELS[g] || g) + '">' +
      byGroup[g].map((c) => "<option>" + Maps.esc(c) + "</option>").join("") + "</optgroup>").join("");
    ["eda-hist-col", "eda-scatter-col"].forEach((id) => { $(id).innerHTML = optHtml; });
    loadHist();
    loadScatter();
  }

  /* Un boxplot por grupo de columnas (reflectancia, térmica, otras...). */
  function renderBoxGroups(res) {
    const host = $("box-groups");
    if (!host) return;
    const charts = (res && res.charts) || [];
    host.innerHTML = charts.map((c) => {
      const id = "chart-box-" + c.group;
      const title = c.group === "reflectancia" ? "Boxplot · Reflectancia (0–1)" : "Boxplot · " + c.label;
      return '<div class="col-lg-6"><div class="card app-card"><div class="card-header">' + title +
        '</div><div class="card-body"><div class="chart" id="' + id + '"></div></div></div></div>';
    }).join("");
    charts.forEach((c) => { Charts.boxplot($("chart-box-" + c.group), c); });
  }

  function loadStats() {
    apiFetch(aUrl("/eda/stats"), { method: "GET" }).then(renderStats).catch((err) => { $("eda-stats").textContent = err.message; });
    apiFetch(aUrl("/eda/box-groups"), { method: "GET" }).then(renderBoxGroups).catch(() => {});
    apiFetch(aUrl("/eda/corr"), { method: "GET" }).then((d) => Charts.heatmap($("chart-corr"), d)).catch(() => {});
  }

  function loadHist() {
    const col = $("eda-hist-col").value;
    if (!col) return;
    apiFetch(aUrl("/eda/hist?col=" + encodeURIComponent(col) + "&bins=20"), { method: "GET" }).then((d) => Charts.hist($("chart-hist"), d)).catch(() => {});
  }

  function loadScatter() {
    const col = $("eda-scatter-col").value;
    if (!col) return;
    apiFetch(aUrl("/eda/scatter?col=" + encodeURIComponent(col)), { method: "GET" }).then((d) => {
      Charts.scatter($("chart-scatter"), d.col, d.col, d.target, d.points);
    }).catch(() => {});
  }

  function clearLayer(layer) {
    if (layer) layer.clear();
    return null;
  }

  /* Puntos en columnas (format=columns): canvas para la malla completa, marcadores para muestras pequeñas. */
  function drawColumns(data, layerName) {
    if (!map) return null;
    legendData = data.legend;
    const cols = { lat: data.lat, lng: data.lng, v: data.v };
    const infoFn = (i) => "<strong>" + (data.v ? fmt(data.v[i], 3) : "Malla") + "</strong><br>" +
      data.lat[i].toFixed(5) + ", " + data.lng[i].toFixed(5);
    return Maps.addPointLayer(map, cols, { legend: data.legend, infoFn: infoFn, style: PointStyle.get(layerName), layer: layerName });
  }

  /* Contador con separador de miles por espacio: 109 747 puntos. */
  function countText(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " puntos";
  }

  function initMap() {
    Maps.load().then(() => {
      map = Maps.init("map-data", { center: { lat: 1.5, lng: -77.9 }, zoom: 8 });
      PointStyle.bind("map-data", (n) => (n === "samples" ? sampleLayer : gridLayer));
      shapeLayer = Maps.addShapeLayer(map, aUrl("/geo/shape.geojson"));
      fetch(aUrl("/geo/bounds"), { credentials: "same-origin" }).then((r) => r.json()).then((b) => {
        const box = (b.shape || b.dataset || b.grid);
        if (box) Maps.fit(map, box);
      });
      loadSamples();
    }).catch((err) => {
      $("map-data").innerHTML = '<div class="p-3 text-muted small">' + err.message + "</div>";
    });
  }

  function loadSamples() {
    if (!map) return;
    if ($("map-samples").checked) {
      apiFetch(aUrl("/geo/points?source=dataset&format=columns&max=0"), { method: "GET" }).then((d) => {
        sampleLayer = clearLayer(sampleLayer);
        sampleLayer = drawColumns(d, "samples");
        Maps.renderLegend("map-legend", d.legend, d.units, d.vmin, d.vmax);
      }).catch(() => {});
    } else {
      sampleLayer = clearLayer(sampleLayer);
    }
    loadGridPoints();
  }

  function loadGridPoints() {
    if (!map) return;
    gridLayer = clearLayer(gridLayer);
    const count = $("map-grid-count");
    if (!$("map-grid").checked) { if (count) count.textContent = ""; return; }
    apiFetch(aUrl("/geo/points?source=grid&format=columns&max=0"), { method: "GET" }).then((d) => {
      gridLayer = drawColumns(d, "grid");
      if (count) count.textContent = countText(d.total);
    }).catch(() => {});
  }

  function bindMap() {
    if (!$("map-shape") || !$("map-samples") || !$("map-grid")) return;
    $("map-shape").addEventListener("change", (e) => {
      if (!map) return;
      map.data.setStyle({ visible: e.target.checked, strokeColor: "#0098CD", strokeWeight: 2, fillColor: "#0098CD", fillOpacity: 0.08 });
    });
    $("map-samples").addEventListener("change", loadSamples);
    $("map-grid").addEventListener("change", loadGridPoints);
  }

  function init() {
    const root = $("data-page");
    pid = root.dataset.pid;
    const on = (id, ev, fn) => { const el = document.getElementById(id); if (el) el.addEventListener(ev, fn); };

    const stored = sessionStorage.getItem(PROPOSAL_KEY);
    if (stored) {
      sessionStorage.removeItem(PROPOSAL_KEY);
      const st = JSON.parse(stored);
      renderPreview(st);
      applyProposal(st.proposal);
      const tm = document.querySelector('[data-bs-target="#t-map"]'); if (tm) tm.click();
    }

    on("form-csv", "submit", uploadCsv);
    on("form-map", "submit", confirmMapping);
    ["m-x", "m-y", "m-target"].forEach((id) => { if ($(id)) $(id).addEventListener("change", refreshGroupRows); });
    document.querySelectorAll("#m-groups .m-group").forEach((sel) => sel.addEventListener("change", refreshGroupRows));
    refreshGroupRows();
    on("form-shape", "submit", uploadShape);
    on("form-grid", "submit", uploadGrid);
    on("form-gen", "submit", generateGrid);
    on("eda-hist-col", "change", loadHist);
    on("eda-scatter-col", "change", loadScatter);

    on("tab-eda", "shown.bs.tab", loadStats);
    on("tab-mapa", "shown.bs.tab", () => {
      if (!map) initMap(); else loadSamples();
    });
    bindMap();
  }

  return { init: init };
})();
