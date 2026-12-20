/* Nodos LiteGraph del pipeline (tipos landsat/*): iconos, colores de estado, zonas de conexión,
   cursor por zona, desconexión (arcos, slots y nodos) y herramientas de edición (sprint 5, B4). */
(function () {
  "use strict";

  const STATUS_COLORS = {
    pending: { box: "#9AA0A6", bg: "#3A3D40" },
    running: { box: "#0098CD", bg: "#0F3D52" },
    done: { box: "#48B283", bg: "#1E4A37" },
    error: { box: "#E5484D", bg: "#5A1F22" },
    cancelled: { box: "#F5A524", bg: "#5C4310" },
    skipped: { box: "#6C757D", bg: "#2B2E31" }
  };
  const LINK_COLORS = {
    "datos": "#0098CD",
    "particion": "#B6A760",
    "modelo": "#48B283",
    "modelos": "#48B283",
    "modelo,modelos": "#48B283",
    "seleccionado": "#EE6946",
    "modelo,seleccionado": "#48B283",
    "mapa": "#7C5CBF"
  };
  /* Color de la fase (sección 4 de la arquitectura). */
  const PHASE_COLORS = {
    prep: "#0098CD", model: "#48B283", evaluation: "#EE6946", validation: "#D6336C", kriging: "#B6A760", publish: "#7C5CBF"
  };
  const SLOT_HIT = { w: 28, h: 24 };
  const LINK_TOL = 8;
  const LINK_SEGMENTS = 16;
  const ERROR_COLOR = "#B3261E";
  const FONT = '900 14px "Font Awesome 6 Free"';
  const PREFIX = "landsat/";
  const DRAG_MIME = "application/x-landsat-node";

  let catalog = null;
  let activeCanvas = null;
  let fontReady = false;
  let selectedLinkId = null;
  let tool = "select";
  let spaceDown = false;
  let patched = false;
  let panning = false;

  function clone(v) {
    return JSON.parse(JSON.stringify(v));
  }

  function typeDef(key) {
    return ((catalog && catalog.types) || []).find(function (t) { return t.key === key; }) || null;
  }

  function enumLabel(def, prop, value) {
    const p = def ? def.properties.find(function (x) { return x.name === prop; }) : null;
    const hit = p && p.values ? p.values.find(function (v) { return v.value === value; }) : null;
    return hit ? hit.label : String(value);
  }

  /* Marcas de uso vigentes: deciden qué propiedades se muestran (active_usages en pipeline_graph.py). */
  function usages(node, paramUsage) {
    const p = node.properties || {};
    if (nodeKey(node) === "busqueda") {
      const optuna = (p.method || "rejilla") !== "rejilla";
      return [optuna ? "optuna" : "rejilla", !optuna || (p.algorithm || "svm") === "svm" ? "svm" : "mlp"];
    }
    if (p.algorithm === "mlp") return p.solver === "adam" ? ["mlp", "adam"] : ["mlp"];
    return ["svm"].concat(paramUsage[p.kernel] || []);
  }

  function nodeKey(node) {
    return String(node.type || "").replace(PREFIX, "");
  }

  /* Nodo lateral (Validación): recibe ramas de la cadena sin formar parte de ella. */
  function isSide(node) {
    const def = node ? typeDef(nodeKey(node)) : null;
    return !!(def && def.side);
  }

  function num(v) {
    return v === null || v === undefined ? "–" : String(v).replace(".", ",");
  }

  function notice(msg) {
    if (window.PipelineNodes && typeof window.PipelineNodes.onNotice === "function") {
      window.PipelineNodes.onNotice(msg);
    }
  }

  /* Texto de una línea con lo más relevante de cada nodo. */
  function summary(node) {
    const key = nodeKey(node);
    const p = node.properties || {};
    const def = typeDef(key);
    switch (key) {
      case "fuente":
        return catalog && catalog.dataset && catalog.dataset.filename ? catalog.dataset.filename : "sin dataset";
      case "variables":
        return (p.feature_cols || []).length + " variables";
      case "nulos":
        return enumLabel(def, "null_strategy", p.null_strategy);
      case "atipicos":
        return enumLabel(def, "outlier_strategy", p.outlier_strategy);
      case "escalador":
        return enumLabel(def, "scaler_name", p.scaler_name);
      case "discretizador":
        return num(p.n_classes) + " clases · " + enumLabel(def, "discretize_strategy", p.discretize_strategy);
      case "particion":
        return "prueba " + num(p.test_size) + " · semilla " + num(p.random_state);
      case "estimador":
        return p.algorithm === "mlp" ? "MLP " + p.hidden + " · " + p.activation : enumLabel(def, "kernel", p.kernel) + " · C " + num(p.C);
      case "busqueda":
        if (p.method && p.method !== "rejilla") {
          return enumLabel(def, "method", p.method) + " · " + (p.algorithm === "mlp" ? "MLP" : (p.kernels || []).length + " kernels") + " · " + num(p.n_trials) + " evaluaciones";
        }
        return (p.kernels || []).length + " kernels · " + num(p.n_iter) + " iteraciones";
      case "evaluacion":
        return "criterio " + enumLabel(def, "criterion", p.criterion) + (p.select === false ? "" : " · seleccionar");
      case "validacion":
        return "k " + num(p.k) + " · bloques " + (p.blocks_km || "–") + " km";
      case "kriging":
        return (p.sources || []).length + " fuentes · " + enumLabel(def, "variogram_model", p.variogram_model);
      case "publicacion":
        return (p.titulo || "sin título") + " · " + enumLabel(def, "fuente", p.fuente);
      default:
        return "";
    }
  }

  function reject(msg) {
    if (window.PipelineNodes && typeof window.PipelineNodes.onReject === "function") {
      window.PipelineNodes.onReject(msg);
    }
  }

  /* ¿Alcanza el nodo `target` siguiendo los enlaces salientes desde `start`? */
  function reaches(graph, start, target) {
    const seen = new Set();
    const pending = [start];
    while (pending.length) {
      const cur = pending.pop();
      if (cur === target) return true;
      if (seen.has(cur.id)) continue;
      seen.add(cur.id);
      (cur.outputs || []).forEach(function (out) {
        (out.links || []).forEach(function (lid) {
          const link = graph.links[lid];
          if (link) pending.push(graph.getNodeById(link.target_id));
        });
      });
    }
    return false;
  }

  /* ------------------------------------------------------------ dibujo del nodo */
  function roundTop(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h);
    ctx.lineTo(x, y + h);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  /* Botón de ejecutar de la barra de título: zona de clic propia en coordenadas locales del nodo (sprint 5). */
  const RUN_ZONE = { inset: 4, w: 26 };
  function runZone(size, titleHeight) {
    const right = size[0] - RUN_ZONE.inset;
    return {
      x0: right - RUN_ZONE.w, x1: right, y0: -titleHeight + 3, y1: -3,
      cx: right - RUN_ZONE.w / 2, cy: -titleHeight * 0.5
    };
  }

  function runnable(node) {
    const def = typeDef(nodeKey(node));
    return !!(def && def.runnable);
  }

  /* ¿El punto (x, y) del grafo cae en el botón de ejecutar del nodo? */
  function runZoneHit(node, x, y) {
    if (!runnable(node)) return false;
    const z = runZone(node.size, LiteGraph.NODE_TITLE_HEIGHT);
    const lx = x - node.pos[0], ly = y - node.pos[1];
    return lx >= z.x0 && lx <= z.x1 && ly >= z.y0 && ly <= z.y1;
  }

  function drawRunButton(node, ctx, titleHeight, size) {
    if (!runnable(node)) return;
    const z = runZone(size, titleHeight);
    ctx.beginPath();
    ctx.arc(z.cx, z.cy, 9, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(255,255,255,0.22)";
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(z.cx - 3, z.cy - 5);
    ctx.lineTo(z.cx + 5, z.cy);
    ctx.lineTo(z.cx - 3, z.cy + 5);
    ctx.closePath();
    ctx.fillStyle = "#FFFFFF";
    ctx.fill();
  }

  /* Caja del título: color del nodo, círculo de fase con el glifo, anillo de estado (boxcolor, H7) y el de ejecutar. */
  function drawTitleBox(node, ctx, titleHeight, size) {
    const def = typeDef(nodeKey(node));
    const phase = def ? def.phase : "prep";
    roundTop(ctx, 0, -titleHeight, size[0], titleHeight, 8);
    ctx.fillStyle = node.color || "#2E3338";
    ctx.fill();
    const cx = 16, cy = -titleHeight * 0.5;
    ctx.beginPath();
    ctx.arc(cx, cy, 11, 0, Math.PI * 2);
    ctx.fillStyle = PHASE_COLORS[phase] || "#0098CD";
    ctx.fill();
    if (fontReady && def && def.glyph) {
      ctx.font = FONT;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = "#FFFFFF";
      ctx.fillText(String.fromCodePoint(parseInt(def.glyph, 16)), cx, cy + 0.5);
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
    }
    if (node.boxcolor) {
      roundTop(ctx, 1, -titleHeight + 1, size[0] - 2, titleHeight - 2, 7);
      ctx.lineWidth = 2;
      ctx.strokeStyle = node.boxcolor;
      ctx.stroke();
    }
    drawRunButton(node, ctx, titleHeight, size);
  }

  function makeClass(def) {
    function N() {
      this.properties = clone(def.properties.reduce(function (acc, p) {
        acc[p.name] = p.default;
        return acc;
      }, {}));
      def.inputs.forEach(function (s) { this.addInput(s.name, s.type); }, this);
      def.outputs.forEach(function (s) { this.addOutput(s.name, s.type); }, this);
      this.size = [240, 84];
      this.serialize_widgets = false;
      this.collapsable = false;
    }
    N.title = def.title;
    /* LiteGraph pinta su propio título después de onDrawTitleText: se deja transparente para no duplicarlo (el título lo dibuja onDrawTitleText, junto al icono). */
    N.title_text_color = "rgba(0,0,0,0)";
    N.desc = def.title;
    N.collapsable = false;
    N.prototype.clonable = false;
    N.prototype.collapsable = false;

    N.prototype.onConnectInput = function (slot, type, outSlot, outNode) {
      if (outNode === this) {
        reject("Un nodo no puede conectarse consigo mismo");
        return false;
      }
      if (reaches(this.graph, this, outNode)) {
        reject("La conexión crearía un ciclo");
        return false;
      }
      return true;
    };

    N.prototype.onConnectOutput = function (slot, type, input, target) {
      const out = this.outputs[slot];
      const graph = this.graph;
      const main = ((out && out.links) || []).filter(function (lid) {
        const link = graph.links[lid];
        return link && !isSide(graph.getNodeById(link.target_id));
      });
      if (main.length >= 1 && !isSide(target)) {
        reject("Cada salida admite una sola conexión: el flujo es una cadena lineal");
        return false;
      }
      return true;
    };

    N.prototype.onDrawTitleBox = function (ctx, titleHeight, size) {
      drawTitleBox(this, ctx, titleHeight, size);
    };

    N.prototype.onDrawTitleText = function (ctx, titleHeight, size, scale, font, selected) {
      ctx.font = "14px sans-serif";
      ctx.fillStyle = selected ? "#FFFFFF" : "#EEE";
      ctx.textBaseline = "middle";
      let shown = this.title;
      const max = this.size[0] - 34 - RUN_ZONE.w - RUN_ZONE.inset - 4;
      while (shown.length > 1 && ctx.measureText(shown).width > max) {
        shown = shown.slice(0, -2) + "…";
      }
      ctx.fillText(shown, 34, -titleHeight * 0.5);
      ctx.textBaseline = "alphabetic";
    };

    N.prototype.onDrawForeground = function (ctx) {
      const text = this.statusSummary || summary(this);
      ctx.font = "11px sans-serif";
      ctx.fillStyle = "#EEE";
      let shown = text;
      const max = this.size[0] - 16;
      while (shown.length > 1 && ctx.measureText(shown).width > max) {
        shown = shown.slice(0, -2) + "…";
      }
      ctx.fillText(shown, 8, this.size[1] - 12);
    };

    N.prototype.getMenuOptions = function () {
      const node = this;
      return [
        { content: "Ejecutar este nodo", callback: function () { window.PagePipeline.runNode(node.id, false); } },
        { content: "Propiedades", callback: function () { window.PagePipeline.focusNode(node.id); } },
        { content: "Desconectar todo", callback: function () { disconnectNode(node); } },
        { content: "Eliminar", callback: function () { node.graph.remove(node); } }
      ];
    };
    return N;
  }

  /* ------------------------------------------------------------ zonas de conexión */
  /* Índice del slot (entrada o salida) del nodo cuya zona ampliada contiene (x, y); -1 si ninguno. */
  function hitSlot(node, isInput, x, y, slotPos) {
    const list = isInput ? node.inputs : node.outputs;
    if (!list) return -1;
    for (let i = 0; i < list.length; i++) {
      const p = node.getConnectionPos(isInput, i);
      if (Math.abs(x - p[0]) <= SLOT_HIT.w / 2 && Math.abs(y - p[1]) <= SLOT_HIT.h / 2) {
        if (slotPos) {
          slotPos[0] = p[0];
          slotPos[1] = p[1];
        }
        return i;
      }
    }
    return -1;
  }

  /* { isInput, index } del slot bajo (x, y) en el nodo, o null. */
  function slotAt(node, x, y) {
    let i = hitSlot(node, true, x, y, null);
    if (i >= 0) return { isInput: true, index: i };
    i = hitSlot(node, false, x, y, null);
    return i >= 0 ? { isInput: false, index: i } : null;
  }

  function slotLinked(node, hit) {
    if (hit.isInput) return node.inputs[hit.index].link !== null && node.inputs[hit.index].link !== undefined;
    return (node.outputs[hit.index].links || []).length > 0;
  }

  /* ------------------------------------------------------------ enlaces (curva de LiteGraph) */
  function distToSegment(px, py, ax, ay, bx, by) {
    const dx = bx - ax, dy = by - ay;
    const len2 = dx * dx + dy * dy;
    let t = len2 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
    t = Math.max(0, Math.min(1, t));
    const qx = ax + dx * t - px, qy = ay + dy * t - py;
    return Math.sqrt(qx * qx + qy * qy);
  }

  /* Enlace cuya curva pasa a menos de LINK_TOL del punto (x, y) en coordenadas del grafo, o null. */
  function linkAt(canvas, x, y) {
    const graph = canvas && canvas.graph;
    if (!graph) return null;
    let best = null;
    let bestDist = LINK_TOL;
    Object.keys(graph.links || {}).forEach(function (id) {
      const link = graph.links[id];
      if (!link) return;
      const a = graph.getNodeById(link.origin_id);
      const b = graph.getNodeById(link.target_id);
      if (!a || !b) return;
      const p0 = a.getConnectionPos(false, link.origin_slot);
      const p3 = b.getConnectionPos(true, link.target_slot);
      const dist = Math.hypot(p3[0] - p0[0], p3[1] - p0[1]);
      const off = dist * 0.25;
      const c1 = [p0[0] + off, p0[1]], c2 = [p3[0] - off, p3[1]];
      let prev = p0;
      for (let s = 1; s <= LINK_SEGMENTS; s++) {
        const t = s / LINK_SEGMENTS, u = 1 - t;
        const cur = [
          u * u * u * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t * t * t * p3[0],
          u * u * u * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t * t * t * p3[1]
        ];
        const d = distToSegment(x, y, prev[0], prev[1], cur[0], cur[1]);
        if (d <= bestDist) {
          bestDist = d;
          best = link;
        }
        prev = cur;
      }
    });
    return best;
  }

  /* ------------------------------------------------------------ desconexión (D9) */
  /* Aviso tras cualquier cambio de conexiones: la página refresca el acordeón y el estado "Sin guardar". */
  function changed(canvas) {
    canvas.setDirty(true, true);
    if (window.PipelineNodes && typeof window.PipelineNodes.onChange === "function") {
      window.PipelineNodes.onChange();
    }
  }

  function disconnectLink(canvas, linkId) {
    const graph = canvas.graph;
    if (!graph || !graph.links[linkId]) return false;
    if (selectedLinkId === linkId) selectedLinkId = null;
    graph.removeLink(linkId);
    changed(canvas);
    notice("Conexión eliminada");
    return true;
  }

  function disconnectSlot(node, hit) {
    if (hit.isInput) node.disconnectInput(hit.index);
    else node.disconnectOutput(hit.index);
    changed(activeCanvas);
    notice("Conexión eliminada");
  }

  function disconnectNode(node) {
    for (let i = 0; i < (node.inputs || []).length; i++) node.disconnectInput(i);
    for (let o = 0; o < (node.outputs || []).length; o++) node.disconnectOutput(o);
    changed(activeCanvas);
    notice("Conexiones del nodo eliminadas");
  }

  function linkMenu(canvas, link, e) {
    new LiteGraph.ContextMenu([{
      content: "Desconectar",
      callback: function () { disconnectLink(canvas, link.id); }
    }], { event: e, title: "Conexión" });
  }

  function slotMenu(canvas, node, hit, e) {
    const name = hit.isInput ? node.inputs[hit.index].name : node.outputs[hit.index].name;
    new LiteGraph.ContextMenu([{
      content: "Desconectar",
      callback: function () { disconnectSlot(node, hit); }
    }], { event: e, title: name });
  }

  /* El menú de nodo de LiteGraph muestra el tipo; se sustituye por el título del nodo. */
  function fixMenuTitle(node) {
    const t = document.querySelector(".litecontextmenu .litemenu-title");
    if (t) t.textContent = node.title;
  }

  /* ------------------------------------------------------------ parches de LiteGraph 0.7.18 (H1, H2) */
  function patchLiteGraph() {
    if (patched) return;
    patched = true;
    const P = LiteGraph.LGraphCanvas.prototype;
    const N = LiteGraph.LGraphNode.prototype;

    P.isOverNodeInput = function (node, x, y, slotPos) { return hitSlot(node, true, x, y, slotPos); };
    P.isOverNodeOutput = function (node, x, y, slotPos) { return hitSlot(node, false, x, y, slotPos); };

    N.getSlotInPosition = function (x, y) {
      const linkPos = new Float32Array(2);
      let i = hitSlot(this, true, x, y, linkPos);
      if (i >= 0) return { input: this.inputs[i], slot: i, link_pos: linkPos };
      i = hitSlot(this, false, x, y, linkPos);
      if (i >= 0) return { output: this.outputs[i], slot: i, link_pos: linkPos };
      return null;
    };

    /* El clic dentro de la zona de un slot se lleva al centro del slot: los rectángulos internos de
       LiteGraph (30 x 20) siempre aciertan. Solo aplica a pointerdown/mousedown. */
    const origAdjust = P.adjustMouseEvent;
    P.adjustMouseEvent = function (e) {
      origAdjust.call(this, e);
      if (!e || !this.graph || (e.type !== "pointerdown" && e.type !== "mousedown")) return;
      const node = this.graph.getNodeOnPos(e.canvasX, e.canvasY, this.visible_nodes, 5);
      if (!node) return;
      const center = new Float32Array(2);
      if (hitSlot(node, true, e.canvasX, e.canvasY, center) >= 0 ||
          hitSlot(node, false, e.canvasX, e.canvasY, center) >= 0) {
        e.canvasX = center[0];
        e.canvasY = center[1];
      }
    };

    P.showLinkMenu = function (link, e) {
      linkMenu(this, link, e);
      return false;
    };

    const origContext = P.processContextMenu;
    P.processContextMenu = function (node, e) {
      if (!this.graph) return origContext.call(this, node, e);
      if (!node) {
        const link = linkAt(this, e.canvasX, e.canvasY);
        if (link) {
          linkMenu(this, link, e);
          return;
        }
        return origContext.call(this, node, e);
      }
      const hit = slotAt(node, e.canvasX, e.canvasY);
      if (hit && slotLinked(node, hit)) {
        slotMenu(this, node, hit, e);
        return;
      }
      origContext.call(this, node, e);
      fixMenuTitle(node);
    };
  }

  /* Cursor según la zona bajo el puntero (sección 5.2). */
  function cursorFor(canvas, e) {
    const p = canvas.convertEventToCanvasOffset(e);
    const x = p[0], y = p[1];
    if (spaceDown || tool === "hand") return panning ? "grabbing" : "grab";
    if (canvas.connecting_node) return "crosshair";
    const graph = canvas.graph;
    const node = graph.getNodeOnPos(x, y, canvas.visible_nodes);
    if (tool === "connect") return node ? "crosshair" : "not-allowed";
    if (tool === "cut") {
      if (linkAt(canvas, x, y)) return "pointer";
      if (node) {
        const hit = slotAt(node, x, y);
        if (hit && slotLinked(node, hit)) return "pointer";
      }
      return "not-allowed";
    }
    if (node) {
      if (runZoneHit(node, x, y)) return "pointer";
      if (slotAt(node, x, y)) return "crosshair";
      if (x >= node.pos[0] + node.size[0] - 5 && y >= node.pos[1] + node.size[1] - 5) return "se-resize";
      return "move";
    }
    if (linkAt(canvas, x, y)) return "pointer";
    return "default";
  }

  /* Herramientas Mano y Desconectar y clic sobre un enlace (R5). Se enganchan en fase de captura del contenedor,
     así LiteGraph no recibe el evento (H2/H3). */
  function startPan(canvas, e) {
    let last = [e.clientX, e.clientY];
    panning = true;
    canvas.canvas.style.cursor = "grabbing";
    function move(ev) {
      const dx = ev.clientX - last[0], dy = ev.clientY - last[1];
      last = [ev.clientX, ev.clientY];
      canvas.ds.offset[0] += dx / canvas.ds.scale;
      canvas.ds.offset[1] += dy / canvas.ds.scale;
      canvas.setDirty(true, true);
    }
    function up() {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      panning = false;
      canvas.canvas.style.cursor = "grab";
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  /* LiteGraph atiende el ratón en «mousedown»: si el clic ya fue tratado aquí (ejecutar o Conectar), ese evento
     no debe llegar al lienzo, o arrastraría o seleccionaría el nodo. El foco no se toca (sin preventDefault). */
  let swallowMouseDown = false;
  function swallowMouse(e) {
    if (!swallowMouseDown) return;
    swallowMouseDown = false;
    e.stopPropagation();
  }

  /* Herramienta Conectar (paleta): clic en el origen y luego en el destino. Esc cancela (setTool). */
  let connectFrom = null;

  function connectClick(canvas, node) {
    if (!node) {
      connectFrom = null;
      canvas.deselectAllNodes();
      return;
    }
    if (!connectFrom) {
      connectFrom = node;
      canvas.deselectAllNodes();
      canvas.selectNodes([node]);
      if (window.PipelineNodes && typeof window.PipelineNodes.onNotice === "function") {
        window.PipelineNodes.onNotice("Origen: «" + node.title + "». Elija el destino (Esc cancela)");
      }
      return;
    }
    const origin = connectFrom;
    connectFrom = null;
    linkNodes(canvas, origin, node);
  }

  /* Primera salida del origen a la primera entrada compatible del destino. Mismas reglas que onConnectInput:
     tipos (LiteGraph.isValidConnection), ciclos y autoenlace. Cada rechazo avisa con un mensaje. */
  function linkNodes(canvas, origin, target) {
    if (origin === target) {
      reject("Un nodo no puede conectarse consigo mismo");
      return;
    }
    const out = origin.outputs && origin.outputs[0];
    if (!out) {
      reject("«" + origin.title + "» no tiene salidas");
      return;
    }
    if (!origin.onConnectOutput(0)) return;
    const inputs = target.inputs || [];
    let idx = -1;
    for (let i = 0; i < inputs.length; i++) {
      if (LiteGraph.isValidConnection(out.type, inputs[i].type)) {
        idx = i;
        break;
      }
    }
    if (idx < 0) {
      reject("Tipos incompatibles: «" + origin.title + "» no puede conectarse a «" + target.title + "»");
      return;
    }
    if (target.onConnectInput(idx, out.type, out, origin, 0) === false) return;
    if (!origin.connect(0, target, idx)) {
      reject("No se pudo crear el enlace");
      return;
    }
    changed(canvas);
  }

  function onPointerDown(canvas, e) {
    swallowMouseDown = false;
    if (!canvas.graph || e.button !== 0) return;
    if (tool === "hand" || spaceDown) {
      e.stopPropagation();
      startPan(canvas, e);
      return;
    }
    const p = canvas.convertEventToCanvasOffset(e);
    const x = p[0], y = p[1];
    if (tool === "cut") {
      e.stopPropagation();
      const link = linkAt(canvas, x, y);
      if (link) {
        disconnectLink(canvas, link.id);
        return;
      }
      const node = canvas.graph.getNodeOnPos(x, y, canvas.visible_nodes);
      if (node) {
        const hit = slotAt(node, x, y);
        if (hit && slotLinked(node, hit)) disconnectSlot(node, hit);
      }
      return;
    }
    const onNode = canvas.graph.getNodeOnPos(x, y, canvas.visible_nodes);
    if (tool === "connect") {
      e.stopPropagation();
      swallowMouseDown = true;
      connectClick(canvas, onNode);
      return;
    }
    /* Botón de ejecutar de la barra de título: misma acción que «Ejecutar este nodo» del menú contextual. */
    if (onNode && runZoneHit(onNode, x, y)) {
      e.stopPropagation();
      swallowMouseDown = true;
      window.PagePipeline.runNode(onNode.id, false);
      return;
    }
    /* Herramienta Seleccionar: un clic sobre un arco (fuera de nodos) lo deja seleccionado para Supr (R6). */
    const link = onNode ? null : linkAt(canvas, x, y);
    selectedLinkId = link ? link.id : null;
  }

  /* Se instala una vez por canvas: captura de ratón, cursor y mapa de herramientas. */
  function install(canvas, wrap) {
    activeCanvas = canvas;
    patchLiteGraph();
    wrap.addEventListener("pointerdown", function (e) { onPointerDown(canvas, e); }, true);
    wrap.addEventListener("mousedown", swallowMouse, true);
    canvas.canvas.addEventListener("mousemove", function (e) {
      if (!canvas.graph || panning) return;
      canvas.canvas.style.cursor = cursorFor(canvas, e);
    });
    if (document.fonts && document.fonts.load) {
      document.fonts.load(FONT).then(function () {
        fontReady = true;
        canvas.setDirty(true, true);
      }).catch(function () { fontReady = false; });
    }
  }

  /* Cambiar de herramienta cancela un origen pendiente de Conectar (Esc vuelve a Seleccionar). */
  function setTool(name) {
    tool = name;
    connectFrom = null;
    if (activeCanvas) activeCanvas.canvas.style.cursor = "";
  }

  function getTool() {
    return tool;
  }

  function setSpace(on) {
    spaceDown = !!on;
  }

  function selectedLink() {
    return selectedLinkId;
  }

  function clearSelectedLink() {
    selectedLinkId = null;
  }

  /* Estado del nodo (ejecución). Sin cambios de estructura. */
  function setStatus(node, status, text) {
    const colors = STATUS_COLORS[status];
    node.pipelineStatus = status;
    node.statusSummary = text || undefined;
    node.boxcolor = colors ? colors.box : undefined;
    node.bgcolor = colors ? colors.bg : undefined;
    node.setDirtyCanvas(true, true);
    if (typeof window.PipelineNodes.onStatus === "function") window.PipelineNodes.onStatus(node);
  }

  /* Limpia el registro del bundle y registra solo los tipos disponibles para la tarea (D7). */
  function register(cat) {
    catalog = cat;
    LiteGraph.clearRegisteredTypes();
    LiteGraph.NODE_SELECTED_TITLE_COLOR = "rgba(0,0,0,0)";
    LiteGraph.release_link_on_empty_shows_menu = false;
    LiteGraph.LGraphCanvas.link_type_colors = Object.assign(LiteGraph.LGraphCanvas.link_type_colors || {},
                                                            LINK_COLORS);
    cat.types.forEach(function (def) {
      if (!def.available) return;
      LiteGraph.registerNodeType(PREFIX + def.key, makeClass(def));
    });
  }

  function applySteps(graph, steps) {
    (steps || []).forEach(function (step) {
      const node = graph.getNodeById(step.node_id);
      if (!node) return;
      const extra = step.seconds !== null && step.seconds !== undefined ? " · " + step.seconds + " s" : "";
      setStatus(node, step.status, (step.summary || "") + extra);
    });
  }

  function clearStatus(graph) {
    graph._nodes.forEach(function (node) {
      node.pipelineStatus = undefined;
      node.statusSummary = undefined;
      node.boxcolor = undefined;
      node.bgcolor = undefined;
      node.setDirtyCanvas(true, true);
    });
  }

  function markErrors(graph, errors) {
    clearErrors(graph);
    (errors || []).forEach(function (err) {
      const node = err.node_id !== null && err.node_id !== undefined ? graph.getNodeById(err.node_id) : null;
      if (node) {
        node.color = ERROR_COLOR;
        node.setDirtyCanvas(true, true);
      }
    });
  }

  function clearErrors(graph) {
    graph._nodes.forEach(function (node) {
      if (node.color === ERROR_COLOR) {
        node.color = undefined;
        node.setDirtyCanvas(true, true);
      }
    });
  }

  window.PipelineNodes = {
    STATUS_COLORS: STATUS_COLORS,
    LINK_COLORS: LINK_COLORS,
    PHASE_COLORS: PHASE_COLORS,
    isSide: isSide,
    SLOT_HIT: SLOT_HIT,
    LINK_TOL: LINK_TOL,
    LINK_SEGMENTS: LINK_SEGMENTS,
    DRAG_MIME: DRAG_MIME,
    register: register,
    install: install,
    nodeKey: nodeKey,
    usages: usages,
    summary: summary,
    setStatus: setStatus,
    applySteps: applySteps,
    clearStatus: clearStatus,
    markErrors: markErrors,
    clearErrors: clearErrors,
    linkAt: linkAt,
    slotAt: slotAt,
    slotLinked: slotLinked,
    cursorFor: cursorFor,
    disconnectLink: disconnectLink,
    disconnectNode: disconnectNode,
    fontReady: function () { return fontReady; },
    setTool: setTool,
    getTool: getTool,
    setSpace: setSpace,
    selectedLink: selectedLink,
    clearSelectedLink: clearSelectedLink,
    onReject: function () {},
    onNotice: function () {},
    onChange: function () {},
    onStatus: function () {}
  };
})();
