"""Simulación de google.maps compartida por las pruebas e2e (sprint 5, sección 14.2).

Se inyecta con add_init_script antes de cualquier otro script. Proyección Web Mercator con zoom y centro,
Map (centro, zoom, paneo, eventos idle/zoom_changed/center_changed/drag/mousemove, setOptions, getDiv,
getProjection, getPanes), OverlayView (setMap -> onAdd + draw), Marker (SVG proyectado sobre el contenedor),
InfoWindow (registra contenido y posición en window.__gmStub.infos), GroundOverlay y LatLng.
Ayudantes de prueba: __panBy(dx, dy), __setZoom(z), __emit(evento, arg), __redraw().
"""

# Argumentos de Chrome para e2e: sin tráfico de segundo plano (sincronización, componentes, dominios por defecto).
CHROME_ARGS = ["--no-sandbox", "--disable-background-networking", "--disable-sync", "--disable-component-update",
               "--disable-default-apps", "--disable-domain-reliability", "--no-first-run", "--metrics-recording-only"]

GMAPS_STUB = r"""
(function () {
  const TILE = 256;
  const reg = { maps: [], markers: [], infos: [], overlays: [] };
  window.__gmStub = reg;

  function wx(lng) { return (lng + 180) / 360 * TILE; }
  function wy(lat) {
    const s = Math.sin(Math.max(-85.05112878, Math.min(85.05112878, lat)) * Math.PI / 180);
    return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE;
  }
  function LatLng(lat, lng) { this._la = lat; this._lo = lng; }
  LatLng.prototype.lat = function () { return this._la; };
  LatLng.prototype.lng = function () { return this._lo; };

  function Emitter() { this._l = {}; }
  Emitter.prototype.addListener = function (ev, fn) {
    (this._l[ev] = this._l[ev] || []).push(fn);
    return { remove: function () {} };
  };
  Emitter.prototype.__emit = function (ev, arg) { (this._l[ev] || []).forEach(function (fn) { fn(arg); }); };

  function Point(x, y) { this.x = x; this.y = y; }
  function Size(w, h) { this.width = w; this.height = h; }
  function LatLngBounds() {}
  function InfoWindow() { this.content = ""; this.position = null; this.isOpen = false; reg.infos.push(this); }
  InfoWindow.prototype.setContent = function (c) { this.content = c; };
  InfoWindow.prototype.setPosition = function (p) { this.position = p; };
  InfoWindow.prototype.open = function (m) { this.isOpen = true; this.map = m; };
  InfoWindow.prototype.close = function () { this.isOpen = false; };
  function GroundOverlay() {}
  GroundOverlay.prototype.setMap = function () {};

  function OverlayView() {}
  OverlayView.prototype.setMap = function (map) {
    if (this.map) {
      const list = this.map.overlays;
      const at = list.indexOf(this);
      if (at >= 0) list.splice(at, 1);
      if (this.onRemove) this.onRemove();
      this.map = null;
    }
    if (map) {
      this.map = map;
      map.overlays.push(this);
      if (this.onAdd) this.onAdd();
      this.draw();
    }
  };
  OverlayView.prototype.getMap = function () { return this.map; };
  OverlayView.prototype.getPanes = function () { return { overlayLayer: this.map.overlay }; };
  OverlayView.prototype.getProjection = function () { return this.map ? this.map.getProjection() : null; };

  function GMap(el, opts) {
    Emitter.call(this);
    this.el = el;
    this.center = new LatLng((opts && opts.center && opts.center.lat) || 1.5, (opts && opts.center && opts.center.lng) || -77.9);
    this.zoom = (opts && opts.zoom) || 8;
    this.options = {};
    this.box = null;
    this.overlays = [];
    if (getComputedStyle(el).position === "static") el.style.position = "relative";
    this.overlay = document.createElement("div");
    this.overlay.style.cssText = "position:absolute;inset:0;overflow:hidden;background:#e9eef2;pointer-events:none";
    el.appendChild(this.overlay);
    this.data = { loadGeoJson: function () {}, setStyle: function () {}, addListener: function () {} };
    /* Controles propios: cada posición es una pila que se pinta en una esquina del mapa. */
    const ctlBox = document.createElement("div");
    ctlBox.className = "stub-controls-top-left";
    ctlBox.style.cssText = "position:absolute;top:0;left:0;display:flex;z-index:3";
    el.appendChild(ctlBox);
    this.controls = {};
    for (let i = 1; i <= 24; i++) {
      this.controls[i] = { push: function (n) { ctlBox.appendChild(n); }, getLength: function () { return ctlBox.children.length; } };
    }
    reg.maps.push(this);
  }
  GMap.prototype = Object.create(Emitter.prototype);
  GMap.prototype.constructor = GMap;
  /* Tamaño del contenedor con caché de 50 ms: evita un reflow por marcador al repintar muchos puntos. */
  GMap.prototype.size = function () {
    const now = performance.now();
    if (!this._sz || now - this._szAt > 50) {
      this._sz = [this.el.clientWidth || 800, this.el.clientHeight || 500];
      this._szAt = now;
    }
    return this._sz;
  };
  // Píxeles por unidad de wx/wy (wx va en unidades de 256 px por mundo): 2^zoom, como en Google Maps.
  GMap.prototype.scale = function () { return Math.pow(2, this.zoom); };
  GMap.prototype.project = function (lat, lng) {
    const sz = this.size(), S = this.scale();
    return {
      x: sz[0] / 2 + (wx(lng) - wx(this.center.lng())) * S,
      y: sz[1] / 2 + (wy(lat) - wy(this.center.lat())) * S,
    };
  };
  GMap.prototype.getProjection = function () {
    const self = this;
    return {
      fromLatLngToDivPixel: function (ll) { return self.project(ll.lat(), ll.lng()); },
      fromLatLngToContainerPixel: function (ll) { return self.project(ll.lat(), ll.lng()); },
    };
  };
  GMap.prototype.getPanes = function () { return { overlayLayer: this.overlay }; };
  GMap.prototype.getDiv = function () { return this.el; };
  GMap.prototype.getZoom = function () { return this.zoom; };
  GMap.prototype.getCenter = function () { return this.center; };
  GMap.prototype.setOptions = function (o) { Object.assign(this.options, o || {}); };
  GMap.prototype.__redraw = function () {
    this.overlays.slice().forEach(function (o) { o.draw(); });
    reg.markers.forEach(function (m) { if (m.map === this) m.render(); }, this);
  };
  GMap.prototype.fitBounds = function (b) {
    this.box = b;
    const sz = this.size();
    const zx = Math.log2(0.9 * sz[0] / ((wx(b.east) - wx(b.west)) || 1));
    const zy = Math.log2(0.9 * sz[1] / ((wy(b.south) - wy(b.north)) || 1));
    this.zoom = Math.max(0, Math.min(18, Math.floor(Math.min(zx, zy))));
    this.center = new LatLng((b.north + b.south) / 2, (b.east + b.west) / 2);
    this.__emit("center_changed");
    this.__redraw();
  };
  GMap.prototype.setZoom = function (z) {
    this.zoom = z;
    this.__emit("zoom_changed");
    this.__redraw();
  };
  GMap.prototype.setCenter = function (ll) {
    this.center = ll;
    this.__emit("center_changed");
    this.__redraw();
  };
  GMap.prototype.__setZoom = function (z) { this.setZoom(z); };
  /* Paneo en píxeles de pantalla: mueve el centro en el espacio de mundo. */
  GMap.prototype.__panBy = function (dx, dy) {
    const S = this.scale();
    const x = wx(this.center.lng()) + dx / S, y = wy(this.center.lat()) + dy / S;
    const lng = x / TILE * 360 - 180;
    const n = Math.PI - 2 * Math.PI * y / TILE;
    const lat = 180 / Math.PI * Math.atan(Math.sinh(n));
    this.center = new LatLng(lat, lng);
    this.__emit("drag");
    this.__emit("center_changed");
    this.__redraw();
  };
  GMap.prototype.panBy = GMap.prototype.__panBy;
  GMap.prototype.__emit = Emitter.prototype.__emit;

  function Marker(opts) {
    Emitter.call(this);
    this.opts = opts || {};
    this.icon = this.opts.icon || null;
    this.pos = this.opts.position;
    this.map = null;
    this.el = null;
    reg.markers.push(this);
    if (this.opts.map) this.setMap(this.opts.map);
  }
  Marker.prototype = Object.create(Emitter.prototype);
  Marker.prototype.constructor = Marker;
  Marker.prototype.setMap = function (m) { this.map = m; this.render(); };
  Marker.prototype.setIcon = function (i) { this.icon = i; this.render(); };
  Marker.prototype.getIcon = function () { return this.icon; };
  Marker.prototype.setVisible = function () {};
  Marker.prototype.render = function () {
    if (this.el) { this.el.remove(); this.el = null; }
    if (!this.map || !this.icon) return;
    const ic = this.icon, s = ic.scale, ay = ic.anchor ? ic.anchor.y : 0;
    const p = this.map.project(this.pos.lat, this.pos.lng);
    const attrs = ' fill="' + ic.fillColor + '" fill-opacity="' + ic.fillOpacity + '" stroke="' + ic.strokeColor +
      '" stroke-opacity="' + ic.strokeOpacity + '" stroke-width="' + ic.strokeWeight +
      '" vector-effect="non-scaling-stroke"';
    const shape = typeof ic.path === "number" ? '<circle r="1"' + attrs + '/>' : '<path d="' + ic.path + '"' + attrs + '/>';
    this.map.overlay.insertAdjacentHTML("beforeend",
      '<svg style="position:absolute;left:' + p.x + 'px;top:' + p.y + 'px;overflow:visible" width="1" height="1">' +
      '<g transform="translate(0,' + (-ay * s) + ') scale(' + s + ')">' + shape + '</g></svg>');
    this.el = this.map.overlay.lastElementChild;
  };

  window.google = {
    maps: {
      Map: GMap, Marker: Marker, InfoWindow: InfoWindow, GroundOverlay: GroundOverlay, OverlayView: OverlayView,
      LatLng: LatLng, Point: Point, Size: Size, LatLngBounds: LatLngBounds,
      SymbolPath: { CIRCLE: 0, BACKWARD_CLOSED_ARROW: 3, FORWARD_CLOSED_ARROW: 4 },
      ControlPosition: { TOP_LEFT: 1, TOP_CENTER: 2, TOP_RIGHT: 3, LEFT_TOP: 5, RIGHT_TOP: 7, BOTTOM_LEFT: 10, BOTTOM_RIGHT: 12 },
    },
  };
})();
"""
