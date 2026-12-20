/* Google Maps: carga única, capas del polígono, muestras, overlays, leyenda y consulta por clic. */
(function () {
  "use strict";

  let loading = null;

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmtNum(v) {
    return Number(v).toLocaleString("es-CO", { maximumFractionDigits: 3 });
  }

  function loadGoogleMaps() {
    if (window.google && window.google.maps) return Promise.resolve(window.google.maps);
    if (loading) return loading;
    const key = (window.APP && window.APP.mapsKey) || (window.PUBLIC && window.PUBLIC.mapsKey) || "";
    loading = new Promise(function (resolve, reject) {
      if (!key) {
        reject(new Error("Configure GOOGLE_MAPS_API_KEY en el archivo .env y reinicie la aplicación para ver el mapa."));
        return;
      }
      window.__gmapsReady = function () { resolve(window.google.maps); };
      const s = document.createElement("script");
      s.src = "https://maps.googleapis.com/maps/api/js?key=" + encodeURIComponent(key) + "&callback=__gmapsReady&loading=async&v=weekly";
      s.async = true;
      s.onerror = function () { reject(new Error("No se pudo cargar Google Maps")); };
      document.head.appendChild(s);
    });
    return loading;
  }

  function initMap(el, opts) {
    const o = opts || {};
    const node = typeof el === "string" ? document.getElementById(el) : el;
    const map = new google.maps.Map(node, {
      center: o.center || { lat: 1.5, lng: -77.9 },
      zoom: o.zoom || 8,
      mapTypeId: "roadmap",
      streetViewControl: false,
      fullscreenControl: false,
      mapTypeControl: true,
      mapTypeControlOptions: google.maps.ControlPosition ? { position: google.maps.ControlPosition.TOP_LEFT } : undefined,
    });
    dockFullscreenButton(map, node);
    return map;
  }

  /* El botón de pantalla completa se integra como control propio de Google Maps (arriba a la izquierda, junto a «Mapa / Satélite»):
     así Google lo coloca sin solaparse con «Mapa / Satélite» ni con los demás controles. */
  function dockFullscreenButton(map, node) {
    if (!node || !google.maps.ControlPosition || !map.controls) return;
    let scope = node.parentElement, btn = null;
    while (scope && !btn) {
      btn = scope.querySelector(".fs-overlay [data-fullscreen-target], .fs-overlay .fs-btn");
      if (scope.classList && (scope.classList.contains("fs-wrap") || scope.id === "public-main")) break;
      scope = scope.parentElement;
    }
    if (!btn) return;
    const holder = btn.closest(".fs-overlay");
    const ctl = document.createElement("div");
    ctl.className = "gm-fs-control";
    ctl.appendChild(btn);
    btn.classList.add("gm-fs-btn");
    if (holder) holder.remove();
    map.controls[google.maps.ControlPosition.TOP_LEFT].push(ctl);
  }

  /* Bounds: acepta {west,south,east,north} y devuelve LatLngBoundsLiteral. */
  function fitTo(map, b) {
    if (!b) return;
    map.fitBounds({ north: b.north, south: b.south, east: b.east, west: b.west });
  }

  function addShapeLayer(map, geojsonUrl) {
    map.data.loadGeoJson(geojsonUrl);
    map.data.setStyle({ strokeColor: "#0098CD", strokeWeight: 2, fillColor: "#0098CD", fillOpacity: 0.08, clickable: false });
    return map.data;
  }

  /* Color del punto: stop con el mayor valor <= v (la leyenda viene ordenada). */
  function colorFor(legend, v) {
    if (!legend || !legend.length) return "#0098CD";
    let lo = 0, hi = legend.length - 1, best = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (legend[mid].value <= v) { best = mid; lo = mid + 1; } else { hi = mid - 1; }
    }
    return legend[best].color;
  }

  /* Formas de los marcadores (trazados en -1..1, y hacia abajo). Coinciden con services/map_style.py (SHAPE_PATHS). */
  const SHAPES = {
    circle: "M 0,-1 C 0.5523,-1 1,-0.5523 1,0 C 1,0.5523 0.5523,1 0,1 C -0.5523,1 -1,0.5523 -1,0 C -1,-0.5523 -0.5523,-1 0,-1 Z",
    square: "M -1,-1 L 1,-1 L 1,1 L -1,1 Z",
    triangle: "M 0,-1 L 1,0.8 L -1,0.8 Z",
    diamond: "M 0,-1 L 1,0 L 0,1 L -1,0 Z",
    star: "M 0,-1 L 0.2351,-0.3236 L 0.9511,-0.309 L 0.3804,0.1236 L 0.5878,0.809 L 0,0.4 L -0.5878,0.809 L -0.3804,0.1236 L -0.9511,-0.309 L -0.2351,-0.3236 Z",
    cross: "M -0.3,-1 L 0.3,-1 L 0.3,-0.3 L 1,-0.3 L 1,0.3 L 0.3,0.3 L 0.3,1 L -0.3,1 L -0.3,0.3 L -1,0.3 L -1,-0.3 L -0.3,-0.3 Z",
    pin: "M 0,1 C -0.35,0.45 -0.9,0.1 -0.9,-0.4 C -0.9,-0.8 -0.5,-1 0,-1 C 0.5,-1 0.9,-0.8 0.9,-0.4 C 0.9,0.1 0.35,0.45 0,1 Z",
  };

  const DEFAULT_STYLE = { shape: "circle", size: 12, opacity: 0.9, stroke: true, color: null };

  /* Símbolo de Google Maps para un estilo; `color` se usa si el estilo no fija uno propio. */
  function iconFor(style, color) {
    const s = Object.assign({}, DEFAULT_STYLE, style || {});
    const shape = SHAPES[s.shape] ? s.shape : "circle";
    const size = Math.min(40, Math.max(4, Math.round(Number(s.size)) || 12));
    const opacity = Math.min(1, Math.max(0.2, Number(s.opacity) || 0.9));
    const stroke = !!s.stroke;
    return {
      path: (shape === "circle" && google.maps.SymbolPath) ? google.maps.SymbolPath.CIRCLE : SHAPES[shape],
      anchor: new google.maps.Point(0, shape === "pin" ? 1 : 0),
      scale: size / 2,
      fillColor: s.color || color || "#0098CD",
      fillOpacity: opacity,
      strokeColor: "#FFFFFF",
      strokeOpacity: stroke ? 1 : 0,
      strokeWeight: stroke ? (size >= 20 ? 2 : 1) : 0,
    };
  }

  /* Capa de puntos con marcadores (máximo 5 000 por defecto). Devuelve un objeto con setStyle, setVisible, clear, count. */
  function addPoints(map, points, opts) {
    const o = opts || {};
    const info = new google.maps.InfoWindow();
    const list = (points || []).slice(0, o.max || 5000);
    let style = Object.assign({}, DEFAULT_STYLE, o.style || {});
    let cache = {};
    let items = [];

    function iconOf(color) {
      if (!cache[color]) cache[color] = iconFor(style, color);
      return cache[color];
    }

    list.forEach(function (p) {
      const color = p.color || colorFor(o.legend, p.v);
      const marker = new google.maps.Marker({
        map: map,
        position: { lat: p.lat, lng: p.lng },
        icon: iconOf(color),
        optimized: true,
        clickable: !!o.infoFn,
      });
      if (o.infoFn) {
        marker.addListener("click", function () {
          info.setContent(o.infoFn(p));
          info.setPosition({ lat: p.lat, lng: p.lng });
          info.open(map);
        });
      }
      items.push({ marker: marker, color: color });
    });

    const layer = {
      name: o.layer || "",
      setStyle: function (partial) {
        style = Object.assign({}, style, partial || {});
        cache = {};
        items.forEach(function (it) { it.marker.setIcon(iconOf(it.color)); });
        return layer;
      },
      getStyle: function () { return Object.assign({}, style); },
      setVisible: function (visible) {
        items.forEach(function (it) { it.marker.setMap(visible ? map : null); });
        if (!visible) info.close();
      },
      clear: function () {
        items.forEach(function (it) { it.marker.setMap(null); });
        items = [];
        info.close();
      },
      count: function () { return items.length; },
      renderer: function () { return "marker"; },
      destroy: function () { layer.clear(); },
    };
    return layer;
  }

  /* Registro de capas canvas por mapa (sección 1.4-1.6): prioridad de clic y cursor. */
  const registries = new WeakMap();

  function installCursor(map, reg) {
    let frame = false, last = null;
    map.addListener("mousemove", function (e) {
      last = e && e.latLng ? e.latLng : null;
      if (frame) return;
      frame = true;
      requestAnimationFrame(function () {
        frame = false;
        if (!last || !reg.layers.length) return;
        const over = reg.hit(last, null, { peek: true });
        if (over !== reg.cursorOver) {
          reg.cursorOver = over;
          map.setOptions({ draggableCursor: over ? "pointer" : null });
        }
      });
    });
  }

  function registry(map) {
    let reg = registries.get(map);
    if (!reg) {
      reg = {
        layers: [], cursorOver: false,
        /* El píxel se ignora: la capa calcula su punto a partir de la coordenada. */
        hit: function (latLng, pixel, opts) {
          const peek = !!(opts && opts.peek);
          for (let i = reg.layers.length - 1; i >= 0; i--) {
            if (reg.layers[i].hitLatLng(latLng, peek)) return true;
          }
          return false;
        },
      };
      registries.set(map, reg);
      installCursor(map, reg);
      /* Clic sobre una capa canvas: abre su InfoWindow sin pasar por /sample (prioridad sobre el mapa). */
      map.addListener("click", function (e) {
        if (e && e.latLng) reg.hit(e.latLng, e.pixel);
      });
    }
    return reg;
  }

  /* Color de cada punto: opción getColor, o la leyenda con el valor. */
  function makeColorOf(cols, o) {
    return function (i) {
      if (typeof o.getColor === "function") return o.getColor(i);
      if (cols && cols.v && o.legend) return colorFor(o.legend, cols.v[i]);
      return "#0098CD";
    };
  }

  /* Capa de marcadores con la misma API que la capa canvas (menos de PointCanvas.THRESHOLD puntos). */
  function markerLayer(map, cols, o) {
    let inner = null;
    function build(c, style) {
      if (inner) inner.clear();
      const n = c && c.lat ? c.lat.length : 0;
      const colorOf = makeColorOf(c, o);
      const pts = [];
      for (let i = 0; i < n; i++) {
        pts.push({ lat: c.lat[i], lng: c.lng[i], v: c.v ? c.v[i] : null, color: colorOf(i), __i: i });
      }
      inner = addPoints(map, pts, {
        max: n || 1, style: style || o.style, layer: o.layer,
        infoFn: typeof o.infoFn === "function" ? function (p) { return o.infoFn(p.__i); } : null,
      });
    }
    build(cols, null);
    const wrapper = {
      name: o.layer || "",
      renderer: function () { return "marker"; },
      setData: function (c) { build(c, inner.getStyle()); return wrapper; },
      setStyle: function (p) { inner.setStyle(p); return wrapper; },
      getStyle: function () { return inner.getStyle(); },
      setVisible: function (v) { inner.setVisible(v); },
      clear: function () { inner.clear(); },
      count: function () { return inner.count(); },
      destroy: function () { inner.clear(); },
      hitTest: function () { return -1; },
    };
    return wrapper;
  }

  /* Decide el renderizador: canvas desde PointCanvas.THRESHOLD puntos; marcadores por debajo. */
  function addPointLayer(map, cols, opts) {
    const o = opts || {};
    const n = cols && cols.lat ? cols.lat.length : 0;
    if (n >= window.PointCanvas.THRESHOLD) {
      const layer = window.PointCanvas.create(map, {
        name: o.layer || "", getColor: makeColorOf(cols, o), style: o.style, infoFn: o.infoFn,
        decimate: o.decimate,
      });
      layer.setData(cols);
      return layer;
    }
    return markerLayer(map, cols, o);
  }

  /* Envoltorio deprecado: marcadores circulares con el estilo por defecto de "samples" (el radio se ignora). */
  function addPointCircles(map, points, legend, radius, infoFn) {
    return addPoints(map, points, {
      legend: legend, infoFn: infoFn,
      style: { shape: "circle", size: 12, opacity: 0.9, stroke: true, color: null },
    });
  }

  /* Acepta una capa de addPoints (se llama a clear) o una lista de marcadores (compatibilidad). */
  function clearCircles(x) {
    if (!x) return;
    if (typeof x.clear === "function") { x.clear(); return; }
    x.forEach(function (m) { m.setMap(null); });
  }

  /* La transparencia del PNG ya está horneada; `opacity` es un ajuste adicional (por defecto 1). */
  function addOverlay(map, url, bounds, opacity) {
    const overlay = new google.maps.GroundOverlay(url, {
      north: bounds.north, south: bounds.south, east: bounds.east, west: bounds.west,
    }, { opacity: opacity === undefined ? 1 : opacity, clickable: false });
    overlay.setMap(map);
    return overlay;
  }

  /* Leyenda continua (barra con gradiente) o discreta por clases (lista con colores). */
  function renderLegend(el, legend, units, vmin, vmax) {
    const node = typeof el === "string" ? document.getElementById(el) : el;
    if (!node) return;
    if (!legend || !legend.length) { node.innerHTML = ""; return; }
    if (legend[0].label !== undefined) {   // leyenda discreta de clases
      node.innerHTML = '<ul class="class-legend">' + legend.map(function (s) {
        return '<li><span class="sw" style="background:' + s.color + '"></span>Clase ' + (s.value + 1) + " · " + esc(s.label) + "</li>";
      }).join("") + "</ul>";
      return;
    }
    const stops = legend.map(function (s, i) {
      const pct = legend.length === 1 ? 0 : Math.round((i / (legend.length - 1)) * 100);
      return s.color + " " + pct + "%";
    });
    node.innerHTML =
      '<div class="legend-bar" style="background: linear-gradient(to right, ' + stops.join(",") + ');"></div>' +
      '<div class="d-flex justify-content-between small"><span>' + (vmin !== undefined && vmin !== null ? fmtNum(vmin) : "") +
      '</span><span>' + esc(units || "") + '</span><span>' + (vmax !== undefined && vmax !== null ? fmtNum(vmax) : "") + "</span></div>";
  }

  /* Consulta por clic: pide /sample?lat&lon y muestra el valor en un InfoWindow.
     opts: {url, targetName, units, isActive() -> false si otro modo (p. ej. predecir) tiene el clic}. */
  function enableClickInfo(map, opts) {
    const o = opts || {};
    const info = new google.maps.InfoWindow();
    return map.addListener("click", function (e) {
      if (o.isActive && !o.isActive()) return;
      if (e && e.latLng && registry(map).hit(e.latLng, e.pixel, { peek: true })) return;   // capas canvas: prioridad
      if (!e || !e.latLng) return;
      const lat = e.latLng.lat(), lng = e.latLng.lng();
      info.setPosition({ lat: lat, lng: lng });
      info.setContent('<div class="mt-iw"><div class="mt-iw-muted">Consultando…</div></div>');
      info.open(map);
      const base = typeof o.url === "function" ? o.url() : o.url;
      fetch(base + "?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lng), { credentials: "same-origin" })
        .then(function (r) { return r.json().then(function (j) { return { status: r.status, body: j }; }); })
        .then(function (res) {
          const coords = '<div class="mt-iw-muted">Lat ' + lat.toFixed(5) + " · Lon " + lng.toFixed(5) + "</div>";
          if (!res.body || !res.body.ok) {
            info.setContent('<div class="mt-iw">' + coords + '<div class="mt-iw-warn">' + esc((res.body && res.body.error) || "No se pudo consultar el punto") + "</div></div>");
            return;
          }
          const d = res.body;
          if (!d.inside) {
            info.setContent('<div class="mt-iw">' + coords + '<div class="mt-iw-warn">Fuera del área de estudio</div></div>');
            return;
          }
          let html = '<div class="mt-iw"><div class="mt-iw-title">' + esc((typeof o.targetName === "function" ? o.targetName() : o.targetName) || d.target_name || "Valor") + "</div>" +
            "<div>Valor: " + esc(fmtNum(d.value)) + " " + esc(d.units || "") + "</div>" +
            "<div>Incertidumbre (±σ): " + (d.std === null || d.std === undefined ? "—" : esc(fmtNum(d.std))) + "</div>";
          if (d.class_index !== null && d.class_index !== undefined) {
            html += "<div>Clase " + (d.class_index + 1) + ": " + esc(d.class_label || "") + "</div>";
          }
          html += coords + "</div>";
          info.setContent(html);
        })
        .catch(function () {
          info.setContent('<div class="mt-iw"><div class="mt-iw-warn">No se pudo consultar el punto</div></div>');
        });
    });
  }

  window.Maps = {
    load: loadGoogleMaps,
    init: initMap,
    fit: fitTo,
    addShapeLayer: addShapeLayer,
    SHAPES: SHAPES,
    iconFor: iconFor,
    addPoints: addPoints,
    addPointLayer: addPointLayer,
    registry: registry,
    addPointCircles: addPointCircles,
    clearCircles: clearCircles,
    addOverlay: addOverlay,
    renderLegend: renderLegend,
    colorFor: colorFor,
    enableClickInfo: enableClickInfo,
    esc: esc,
  };
})();
