/* Capa de puntos en canvas 2D sobre google.maps.OverlayView (sprint 5, sección 1).
   Expone window.PointCanvas. Formas iguales a Maps.SHAPES; descarte por celda de pantalla; rejilla espacial
   para el clic y el cursor. El canvas cubre el viewport con un margen del 25 % por lado. */
(function () {
  "use strict";

  const THRESHOLD = 1000;
  const MARGIN_FRAC = 0.25;
  const CELL_PX = 32;
  const GRID_MAX = 512;
  const TILE = 256;
  const DPR_MAX = 2;
  const PIXEL_BUDGET = 16e6;
  const DEFAULT_COLOR = "#0098CD";
  const LAT_MAX = 85.05112878;
  const RAD = Math.PI / 180;
  let OverlayCtor = null;

  function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

  function num(v, fallback) { const x = Number(v); return Number.isFinite(x) ? x : fallback; }

  /* Estilo normalizado: mismos límites que el servidor (map_style.py). */
  function normalizeStyle(raw) {
    const s = Object.assign({ shape: "circle", size: 12, opacity: 0.9, stroke: true, color: null }, raw || {});
    const shapes = (window.Maps && window.Maps.SHAPES) || {};
    return {
      shape: (s.shape === "circle" || shapes[s.shape]) ? s.shape : "circle",
      size: clamp(Math.round(num(s.size, 12)), 4, 40),
      opacity: clamp(num(s.opacity, 0.9), 0.2, 1),
      stroke: !!s.stroke,
      color: s.color ? String(s.color) : null,
    };
  }

  /* Coordenadas de mundo Web Mercator (0-256). */
  function worldOfLng(lng) { return (lng + 180) / 360 * TILE; }
  function worldOfLat(lat) {
    const s = Math.sin(clamp(lat, -LAT_MAX, LAT_MAX) * RAD);
    return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE;
  }

  function dprFor(cw, ch) {
    let d = Math.min(window.devicePixelRatio || 1, DPR_MAX);
    while (d > 1 && (cw * d) * (ch * d) > PIXEL_BUDGET) d = Math.max(1, d - 0.25);
    return d;
  }

  function shapePath(shape) {
    const p = new Path2D();
    if (shape === "circle") { p.arc(0, 0, 1, 0, 2 * Math.PI); return p; }
    return new Path2D(window.Maps.SHAPES[shape]);
  }

  /* La clase de OverlayView se define al primer uso: google.maps existe solo tras Maps.load(). */
  function overlayClass() {
    if (!OverlayCtor) {
      OverlayCtor = class CanvasOverlay extends google.maps.OverlayView {
        constructor(owner) { super(); this.owner = owner; }
        onAdd() { this.owner.attach(); }
        onRemove() { this.owner.detach(); }
        draw() { this.owner.draw(); }
      };
    }
    return OverlayCtor;
  }

  function create(map, opts) {
    const o = opts || {};
    const Overlay = overlayClass();
    const info = new google.maps.InfoWindow();
    const st = {
      map: map, name: o.name || "", getColor: typeof o.getColor === "function" ? o.getColor : null,
      infoFn: typeof o.infoFn === "function" ? o.infoFn : null, decimate: o.decimate !== false,
      style: normalizeStyle(o.style), visible: true, destroyed: false,
      n: 0, lat: null, lng: null, wx: null, wy: null, colors: null,
      px: null, py: null, vis: null, ownerBuf: null,
      canvas: null, ctx: null, ov: null, ro: null, onFs: null,
      built: false, pending: false, zoom: -1, cw: 0, ch: 0, cwx: 0, cwy: 0, scale: 1, dpr: 1, dims: "",
      sprites: {}, index: null, indexZoom: -1, gx: null, gy: null,
      draws: 0, repositions: 0, drawn: 0, lastDrawMs: 0, lastRepositionMs: 0,
    };

    function attach() {
      const c = document.createElement("canvas");
      c.className = "pt-canvas";
      c.style.position = "absolute";
      c.style.pointerEvents = "none";
      st.canvas = c;
      st.ctx = c.getContext("2d");
      st.ov.getPanes().overlayLayer.appendChild(c);
      if (typeof ResizeObserver === "function") {
        st.ro = new ResizeObserver(function () {
          const div = map.getDiv();
          if (div.clientWidth + "x" + div.clientHeight !== st.dims) scheduleFull();
        });
        st.ro.observe(map.getDiv());
      }
      st.onFs = function () { scheduleFull(); };
      window.addEventListener("appfullscreenchange", st.onFs);
    }

    function detach() {
      if (st.canvas) st.canvas.remove();
      st.canvas = null;
      st.ctx = null;
      if (st.ro) { st.ro.disconnect(); st.ro = null; }
      if (st.onFs) { window.removeEventListener("appfullscreenchange", st.onFs); st.onFs = null; }
    }

    function tolerance() { return Math.max(st.style.size / 2, 6); }

    /* Sprite por color (forma, tamaño, borde y opacidad horneados); ancla en el centro o en la punta (pin). */
    function sprite(color) {
      const s = st.style;
      const key = color + "|" + s.shape + "|" + s.size + "|" + s.opacity + "|" + s.stroke + "|" + st.dpr;
      let spr = st.sprites[key];
      if (spr) return spr;
      const W = s.size + 4, dpr = st.dpr, half = s.size / 2, pin = s.shape === "pin";
      const cv = document.createElement("canvas");
      cv.width = Math.ceil(W * dpr);
      cv.height = Math.ceil(W * dpr);
      const g = cv.getContext("2d");
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      const ax = W / 2, ay = pin ? s.size + 2 : W / 2, cy = pin ? ay - half : ay;
      g.translate(ax, cy);
      g.scale(half, half);
      const path = shapePath(s.shape);
      g.globalAlpha = s.opacity;
      g.fillStyle = color;
      g.fill(path);
      if (s.stroke) {
        g.globalAlpha = 1;
        g.strokeStyle = "#FFFFFF";
        g.lineWidth = (s.size >= 20 ? 2 : 1) / half;
        g.stroke(path);
      }
      spr = { cv: cv, ax: ax, ay: ay, w: W, h: W };
      st.sprites[key] = spr;
      return spr;
    }

    function ensureBuffers(n) {
      if (!st.px || st.px.length !== n) {
        st.px = new Float64Array(n);
        st.py = new Float64Array(n);
        st.vis = new Int32Array(n);
      }
    }

    function ownerBuffer(size) {
      if (!st.ownerBuf || st.ownerBuf.length < size) st.ownerBuf = new Int32Array(size);
      const b = st.ownerBuf.subarray(0, size);
      b.fill(-1);
      return b;
    }

    /* Pasada 1 (dueños por celda) y pasada 2 (dibujo en orden de datos). Devuelve los puntos dibujados. */
    function paint(cw, ch, scale, cwx, cwy) {
      const n = st.n, s = st.style, half = s.size / 2, mg = half + 1;
      const ox = cwx * scale - cw / 2, oy = cwy * scale - ch / 2;
      ensureBuffers(n);
      let k = 0;
      for (let i = 0; i < n; i++) {
        const x = st.wx[i] * scale - ox, y = st.wy[i] * scale - oy;
        if (x >= -mg && x <= cw + mg && y >= -mg && y <= ch + mg) {
          st.px[i] = x;
          st.py[i] = y;
          st.vis[k++] = i;
        }
      }
      const ctx = st.ctx;
      const cs = Math.max(1, Math.floor(s.size / 2));
      const ncx = Math.ceil(cw / cs), ncy = Math.ceil(ch / cs);
      const owner = st.decimate ? ownerBuffer(ncx * ncy) : null;
      const cellOf = function (i) {
        const cx = clamp(Math.floor(st.px[i] / cs), 0, ncx - 1);
        const cy = clamp(Math.floor(st.py[i] / cs), 0, ncy - 1);
        return cy * ncx + cx;
      };
      if (owner) for (let q = 0; q < k; q++) owner[cellOf(st.vis[q])] = st.vis[q];
      const fast = s.shape === "square" && !s.stroke;
      const fixed = s.color;
      ctx.globalAlpha = fast ? s.opacity : 1;
      let lastColor = null, drawn = 0;
      for (let q = 0; q < k; q++) {
        const i = st.vis[q];
        if (owner && owner[cellOf(i)] !== i) continue;
        const color = fixed || st.colors[i] || DEFAULT_COLOR;
        if (fast) {
          if (color !== lastColor) { ctx.fillStyle = color; lastColor = color; }
          ctx.fillRect(st.px[i] - half, st.py[i] - half, s.size, s.size);
        } else {
          const spr = sprite(color);
          ctx.drawImage(spr.cv, st.px[i] - spr.ax, st.py[i] - spr.ay, spr.w, spr.h);
        }
        drawn += 1;
      }
      ctx.globalAlpha = 1;
      return drawn;
    }

    function fullDraw() {
      if (!st.canvas || st.destroyed) return;
      const t0 = performance.now();
      const m = st.map, z = m.getZoom(), c = m.getCenter(), div = m.getDiv();
      const W = div.clientWidth, H = div.clientHeight;
      if (z === undefined || z === null || !c || !W || !H) return;
      const scale = Math.pow(2, z);   // wx/wy ya van en unidades de TILE (256 px por mundo)
      const cwx = worldOfLng(c.lng()), cwy = worldOfLat(c.lat());
      const cw = Math.ceil(1.5 * W), ch = Math.ceil(1.5 * H);
      const dpr = dprFor(cw, ch);
      if (dpr !== st.dpr) st.sprites = {};
      const cv = st.canvas;
      cv.width = Math.round(cw * dpr);
      cv.height = Math.round(ch * dpr);
      cv.style.width = cw + "px";
      cv.style.height = ch + "px";
      Object.assign(st, { cw: cw, ch: ch, zoom: z, cwx: cwx, cwy: cwy, scale: scale, dpr: dpr, built: true, dims: W + "x" + H });
      const pr = st.ov.getProjection() ? st.ov.getProjection().fromLatLngToDivPixel(c) : null;
      if (pr) {
        cv.style.left = (pr.x - cw / 2) + "px";
        cv.style.top = (pr.y - ch / 2) + "px";
      }
      st.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      st.ctx.clearRect(0, 0, cw, ch);
      st.drawn = (st.n && st.visible) ? paint(cw, ch, scale, cwx, cwy) : 0;
      st.draws += 1;
      st.lastDrawMs = performance.now() - t0;
      window.dispatchEvent(new CustomEvent("pointlayer:ready", {
        detail: { layer: st.name, renderer: "canvas", n: st.n, ms: st.lastDrawMs },
      }));
    }

    function scheduleFull() {
      if (st.pending || st.destroyed) return;
      st.pending = true;
      requestAnimationFrame(function () {
        st.pending = false;
        if (!st.destroyed) fullDraw();
      });
    }

    /* Solo recoloca el canvas (el mundo dentro del canvas no cambia): sin redibujo de puntos. */
    function reposition(cwx, cwy) {
      const t0 = performance.now();
      const proj = st.ov.getProjection();
      const c = st.map.getCenter();
      const pr = proj ? proj.fromLatLngToDivPixel(c) : null;
      if (pr) {
        st.canvas.style.left = (pr.x + (st.cwx - cwx) * st.scale - st.cw / 2) + "px";
        st.canvas.style.top = (pr.y + (st.cwy - cwy) * st.scale - st.ch / 2) + "px";
      }
      st.repositions += 1;
      st.lastRepositionMs = performance.now() - t0;
    }

    function draw() {
      if (st.destroyed || !st.canvas) return;
      const m = st.map, z = m.getZoom(), c = m.getCenter(), div = m.getDiv();
      const W = div.clientWidth, H = div.clientHeight;
      if (z === undefined || z === null || !c || !W || !H) return;
      const cwx = worldOfLng(c.lng()), cwy = worldOfLat(c.lat());
      const scale = Math.pow(2, z);   // wx/wy ya van en unidades de TILE (256 px por mundo)
      const cw = Math.ceil(1.5 * W), ch = Math.ceil(1.5 * H);
      const moved = Math.abs((cwx - st.cwx) * scale) > MARGIN_FRAC * W ||
        Math.abs((cwy - st.cwy) * scale) > MARGIN_FRAC * H;
      if (!st.built || z !== st.zoom || cw !== st.cw || ch !== st.ch || moved) {
        scheduleFull();
      } else {
        reposition(cwx, cwy);
      }
    }

    /* Rejilla espacial en píxeles globales del zoom actual (ordenación por conteo). */
    function ensureIndex(z) {
      if (st.index && st.indexZoom === z) return;
      const n = st.n;
      st.index = null;
      st.indexZoom = z;
      if (!n) return;
      const scale = Math.pow(2, z);   // wx/wy ya van en unidades de TILE (256 px por mundo)
      const gx = new Float64Array(n), gy = new Float64Array(n);
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (let i = 0; i < n; i++) {
        gx[i] = st.wx[i] * scale;
        gy[i] = st.wy[i] * scale;
        if (Number.isFinite(gx[i]) && Number.isFinite(gy[i])) {
          if (gx[i] < minX) minX = gx[i];
          if (gx[i] > maxX) maxX = gx[i];
          if (gy[i] < minY) minY = gy[i];
          if (gy[i] > maxY) maxY = gy[i];
        }
      }
      if (minX === Infinity) return;
      let cs = CELL_PX;
      const span = Math.max(maxX - minX, maxY - minY);
      if (span / cs > GRID_MAX) cs = Math.ceil(span / GRID_MAX);
      const ncx = Math.floor((maxX - minX) / cs) + 1, ncy = Math.floor((maxY - minY) / cs) + 1;
      const ncell = ncx * ncy;
      const cellOf = new Int32Array(n);
      const start = new Int32Array(ncell + 1);
      for (let i = 0; i < n; i++) {
        if (!Number.isFinite(gx[i]) || !Number.isFinite(gy[i])) { cellOf[i] = -1; continue; }
        const cell = Math.floor((gy[i] - minY) / cs) * ncx + Math.floor((gx[i] - minX) / cs);
        cellOf[i] = cell;
        start[cell + 1] += 1;
      }
      for (let c = 0; c < ncell; c++) start[c + 1] += start[c];
      const fillAt = start.slice(0, ncell);
      const items = new Int32Array(start[ncell]);
      for (let i = 0; i < n; i++) if (cellOf[i] >= 0) items[fillAt[cellOf[i]]++] = i;
      st.index = { minX: minX, minY: minY, cs: cs, ncx: ncx, ncy: ncy, start: start, items: items };
      st.gx = gx;
      st.gy = gy;
    }

    /* Punto más cercano dentro de la tolerancia; empate -> el último en orden de datos. */
    function hitGlobal(gpx, gpy, tol) {
      const idx = st.index;
      if (!idx) return -1;
      const cs = idx.cs;
      const cx0 = Math.floor((gpx - idx.minX) / cs), cy0 = Math.floor((gpy - idx.minY) / cs);
      const r = Math.ceil(tol / cs), tol2 = tol * tol;
      let best = -1, bestD = Infinity;
      for (let cy = cy0 - r; cy <= cy0 + r; cy++) {
        if (cy < 0 || cy >= idx.ncy) continue;
        for (let cx = cx0 - r; cx <= cx0 + r; cx++) {
          if (cx < 0 || cx >= idx.ncx) continue;
          const cell = cy * idx.ncx + cx;
          for (let k = idx.start[cell]; k < idx.start[cell + 1]; k++) {
            const i = idx.items[k];
            const dx = st.gx[i] - gpx, dy = st.gy[i] - gpy;
            const d = dx * dx + dy * dy;
            if (d <= tol2 && (d < bestD || (d === bestD && i > best))) { best = i; bestD = d; }
          }
        }
      }
      return best;
    }

    function hitLatLng(latLng, peek) {
      if (st.destroyed || !st.n || !st.visible || !st.infoFn || !latLng) return false;
      const z = st.map.getZoom();
      ensureIndex(z);
      const scale = Math.pow(2, z);   // wx/wy ya van en unidades de TILE (256 px por mundo)
      const i = hitGlobal(worldOfLng(latLng.lng()) * scale, worldOfLat(latLng.lat()) * scale, tolerance());
      if (i < 0) return false;
      if (!peek) {
        const html = st.infoFn(i);
        if (html) {
          info.setContent(html);
          info.setPosition({ lat: st.lat[i], lng: st.lng[i] });
          info.open(st.map);
        }
      }
      return true;
    }

    function fullNow() { if (st.canvas) fullDraw(); }

    const layer = {
      name: st.name,
      setData: function (cols) {
        const lat = cols && cols.lat ? cols.lat : [], lng = cols && cols.lng ? cols.lng : [];
        const n = lat.length;
        st.n = n;
        st.lat = Float64Array.from(lat);
        st.lng = Float64Array.from(lng);
        st.wx = new Float64Array(n);
        st.wy = new Float64Array(n);
        st.colors = new Array(n);
        for (let i = 0; i < n; i++) {
          st.wx[i] = worldOfLng(st.lng[i]);
          st.wy[i] = worldOfLat(st.lat[i]);
          st.colors[i] = st.getColor ? st.getColor(i) : DEFAULT_COLOR;
        }
        st.index = null;
        st.indexZoom = -1;
        st.px = st.py = st.vis = null;
        fullNow();
        return layer;
      },
      setStyle: function (partial) {
        st.style = normalizeStyle(Object.assign({}, st.style, partial || {}));
        st.sprites = {};
        fullNow();
        return layer;
      },
      getStyle: function () { return Object.assign({}, st.style); },
      setVisible: function (visible) {
        st.visible = !!visible;
        if (st.canvas) st.canvas.style.display = st.visible ? "" : "none";
        if (!st.visible) info.close();
        fullNow();
      },
      clear: function () {
        st.n = 0;
        st.lat = st.lng = st.wx = st.wy = st.colors = null;
        st.index = null;
        st.indexZoom = -1;
        info.close();
        fullNow();
      },
      count: function () { return st.n; },
      renderer: function () { return "canvas"; },
      destroy: function () {
        if (st.destroyed) return;
        st.destroyed = true;
        info.close();
        const reg = window.Maps.registry(map);
        const at = reg.layers.indexOf(layer);
        if (at >= 0) reg.layers.splice(at, 1);
        st.ov.setMap(null);
      },
      hitTest: function (px, py) {
        if (!st.n) return -1;
        ensureIndex(st.map.getZoom());
        return hitGlobal(px, py, tolerance());
      },
      hitLatLng: function (latLng, peek) { return hitLatLng(latLng, peek); },
      latLngAt: function (i) { return st.n ? { lat: st.lat[i], lng: st.lng[i] } : null; },
      stats: function () {
        return {
          renderer: "canvas", n: st.n, drawn: st.drawn, draws: st.draws, repositions: st.repositions,
          lastDrawMs: st.lastDrawMs, lastRepositionMs: st.lastRepositionMs,
        };
      },
    };
    st.attach = attach;
    st.detach = detach;
    st.draw = draw;
    st.ov = new Overlay(st);
    st.ov.setMap(map);
    window.Maps.registry(map).layers.push(layer);
    return layer;
  }

  window.PointCanvas = { THRESHOLD: THRESHOLD, create: create };
})();
