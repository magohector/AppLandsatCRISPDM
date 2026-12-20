/* Estilo de puntos por usuario (localStorage) y enlace con los controles de la macro point_style_control. */
(function () {
  "use strict";

  const SHAPE_NAMES = ["circle", "square", "triangle", "diamond", "star", "cross", "pin"];
  const KEYS = ["shape", "size", "opacity", "stroke", "color"];
  const HEX_RE = /^#[0-9A-Fa-f]{6}$/;
  const GENERIC = { shape: "circle", size: 12, opacity: 0.9, stroke: true, color: null };

  function cfg() {
    return (window.APP && window.APP.mapStyle) || {};
  }

  function storageKey() {
    const uid = window.APP ? window.APP.userId : null;
    return "landsat.mapStyle.v1.u" + (uid === null || uid === undefined ? "anon" : uid);
  }

  function defaults(layer) {
    const d = (cfg().defaults || {})[layer];
    return Object.assign({}, d || GENERIC);
  }

  /* Aplica las reglas del servidor: descarta en silencio las claves inválidas y completa con el defecto. */
  function sanitize(layer, raw) {
    const out = defaults(layer);
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
    const shapes = cfg().shapes || SHAPE_NAMES;
    const limits = cfg().limits || {};
    const size = limits.size || { min: 4, max: 40 };
    const opacity = limits.opacity || { min: 0.2, max: 1 };
    KEYS.forEach(function (k) {
      if (!Object.prototype.hasOwnProperty.call(raw, k)) return;
      const v = raw[k];
      if (k === "shape" && shapes.indexOf(v) >= 0) out.shape = v;
      else if (k === "size" && typeof v === "number" && isFinite(v) && Math.floor(v) === v &&
               v >= size.min && v <= size.max) out.size = v;
      else if (k === "opacity" && typeof v === "number" && isFinite(v)) {
        const r = Math.round(v * 100) / 100;
        if (r >= opacity.min && r <= opacity.max) out.opacity = r;
      } else if (k === "stroke" && typeof v === "boolean") out.stroke = v;
      else if (k === "color") {
        if (v === null) out.color = null;
        else if (typeof v === "string" && HEX_RE.test(v)) out.color = v.toUpperCase();
      }
    });
    return out;
  }

  function readAll() {
    try {
      const all = JSON.parse(window.localStorage.getItem(storageKey()) || "null");
      return all && typeof all === "object" && !Array.isArray(all) ? all : {};
    } catch (e) {
      return {};
    }
  }

  function writeAll(all) {
    try {
      window.localStorage.setItem(storageKey(), JSON.stringify(all));
    } catch (e) {
      /* almacenamiento no disponible: el estilo solo dura la sesión de la página */
    }
  }

  function notify(layer, style) {
    document.dispatchEvent(new CustomEvent("pointstyle:change", { detail: { layer: layer, style: style } }));
  }

  function get(layer) {
    return sanitize(layer, readAll()[layer]);
  }

  function set(layer, partial) {
    const merged = sanitize(layer, Object.assign({}, get(layer), partial || {}));
    const all = readAll();
    all[layer] = merged;
    writeAll(all);
    notify(layer, merged);
    return merged;
  }

  function reset(layer) {
    const all = readAll();
    delete all[layer];
    writeAll(all);
    const d = defaults(layer);
    notify(layer, d);
    return d;
  }

  function apply(layer, pointLayer) {
    if (pointLayer && typeof pointLayer.setStyle === "function") pointLayer.setStyle(get(layer));
    return pointLayer;
  }

  /* Enlaza los controles [data-point-style][data-map=mapId] con la capa devuelta por getLayer(nombre). */
  function bind(mapId, getLayer) {
    const root = document.querySelector('[data-point-style][data-map="' + mapId + '"]');
    if (!root) return;
    const layerSel = root.querySelector('[data-ps="layer"]');
    const sizeIn = root.querySelector('[data-ps="size"]');
    const opacityIn = root.querySelector('[data-ps="opacity"]');
    const strokeIn = root.querySelector('[data-ps="stroke"]');
    const colorIn = root.querySelector('[data-ps="color"]');
    const modeIns = root.querySelectorAll('[data-ps="colormode"]');
    const resetBtn = root.querySelector('[data-ps="reset"]');
    const sizeOut = root.querySelector('[data-ps-out="size"]');
    const opacityOut = root.querySelector('[data-ps-out="opacity"]');
    const shapeBtns = root.querySelectorAll("[data-ps-shape]");

    function currentLayer() {
      return layerSel ? layerSel.value : "";
    }

    function fill() {
      const st = get(currentLayer());
      if (sizeIn) sizeIn.value = st.size;
      if (opacityIn) opacityIn.value = st.opacity;
      if (strokeIn) strokeIn.checked = !!st.stroke;
      modeIns.forEach(function (r) { r.checked = r.value === (st.color ? "fixed" : "value"); });
      if (colorIn) colorIn.value = st.color || "#0098CD";
      shapeBtns.forEach(function (b) {
        const on = b.getAttribute("data-ps-shape") === st.shape;
        b.setAttribute("aria-checked", on ? "true" : "false");
        b.classList.toggle("active", on);
      });
      if (sizeOut) sizeOut.textContent = String(st.size);
      if (opacityOut) opacityOut.textContent = st.opacity.toFixed(2).replace(".", ",");
    }

    function update(partial) {
      const name = currentLayer();
      set(name, partial);
      const target = getLayer(name);
      if (target && typeof target.setStyle === "function") target.setStyle(partial);
      fill();
    }

    if (layerSel) layerSel.addEventListener("change", fill);
    root.addEventListener("show.bs.dropdown", fill);
    if (sizeIn) sizeIn.addEventListener("input", function () { update({ size: parseInt(sizeIn.value, 10) }); });
    if (opacityIn) opacityIn.addEventListener("input", function () { update({ opacity: parseFloat(opacityIn.value) }); });
    if (strokeIn) strokeIn.addEventListener("change", function () { update({ stroke: strokeIn.checked }); });
    modeIns.forEach(function (r) {
      r.addEventListener("change", function () {
        if (r.value === "value") update({ color: null });
        else if (r.value === "fixed" && colorIn) update({ color: colorIn.value });
      });
    });
    if (colorIn) {
      colorIn.addEventListener("input", function () {
        modeIns.forEach(function (r) { r.checked = r.value === "fixed"; });
        update({ color: colorIn.value });
      });
    }
    shapeBtns.forEach(function (b) {
      b.addEventListener("click", function () { update({ shape: b.getAttribute("data-ps-shape") }); });
    });
    if (resetBtn) {
      resetBtn.addEventListener("click", function () {
        const name = currentLayer();
        reset(name);
        const target = getLayer(name);
        if (target && typeof target.setStyle === "function") target.setStyle(get(name));
        fill();
      });
    }
    fill();
  }

  window.PointStyle = {
    defaults: defaults,
    sanitize: sanitize,
    get: get,
    set: set,
    reset: reset,
    bind: bind,
    apply: apply,
  };
})();
