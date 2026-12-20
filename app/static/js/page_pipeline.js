/* Página del pipeline gráfico: carga, guardado con control de versión, validación, ejecución,
   paleta de herramientas, atajos y panel de propiedades en acordeón (sprint 5, B4). */
(function () {
  "use strict";

  const PHASE_ORDER = ["prep", "model", "evaluation", "validation", "kriging", "publish"];
  const PHASE_LABELS = {
    prep: "Preparación", model: "Modelado", evaluation: "Evaluación", validation: "Validación", kriging: "Kriging", publish: "Publicación"
  };
  const ZOOM_MIN = 0.3, ZOOM_MAX = 2.5;

  const state = {
    pid: null, base: "", task: null, catalog: null, graph: null, canvas: null, panel: null,
    version: 0, serverVersion: 0, snapshot: null, running: false, jobId: null, loading: false,
    selectedId: null, errorNodes: [], nodeResults: {}, fingerprints: {}, stale: {}, nodeRun: null, fpTimer: null
  };

  function $(id) {
    return document.getElementById(id);
  }

  function url(path) {
    return state.base + (path ? "/" + path : "");
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function typeDef(key) {
    return ((state.catalog && state.catalog.types) || []).find(function (t) { return t.key === key; }) || null;
  }

  function titleOf(node) {
    const def = typeDef(window.PipelineNodes.nodeKey(node));
    return def ? def.title : node.title;
  }

  function serialize() {
    const d = state.graph.serialize();
    d.extra = { schema: 2 };
    return d;
  }

  /* Forma comparable del grafo: nodos ordenados por id (posición redondeada) y enlaces. */
  function normalized() {
    const d = state.graph.serialize();
    const nodes = d.nodes.map(function (n) {
      return { id: n.id, type: n.type, pos: [Math.round(n.pos[0]), Math.round(n.pos[1])], properties: n.properties };
    }).sort(function (a, b) { return a.id - b.id; });
    return JSON.stringify({ nodes: nodes, links: d.links });
  }

  /* snapshot null: el grafo mostrado (plantilla) no está guardado en el servidor. */
  function isDirty() {
    if (!state.graph) return false;
    return state.snapshot === null || normalized() !== state.snapshot;
  }

  function updateDirty() {
    if (!state.graph) return;
    $("pl-dirty").hidden = !isDirty();
    $("pl-version").textContent = state.version ? "Versión guardada: " + state.version : "Sin guardar en el servidor";
  }

  /* Bloquea edición y herramientas mientras hay un trabajo en curso (D9). */
  function setBusy(on) {
    ["pl-save", "pl-run", "pl-validate", "pl-template", "pl-discard"].forEach(function (id) {
      $(id).disabled = on;
    });
    $("pl-cancel").disabled = !on;
    document.querySelectorAll("#pl-palette button, .pl-node-run").forEach(function (b) { b.disabled = on; });
    if (state.canvas) state.canvas.read_only = on;
  }

  /* ------------------------------------------------------------ carga */
  /* Carga el grafo y devuelve cuántos nodos se reubicaron por solapar (ver separateOverlaps). */
  function loadGraph(data) {
    state.loading = true;
    state.graph.configure(JSON.parse(JSON.stringify(data)));
    state.loading = false;
    const broken = state.graph._nodes.filter(function (n) { return n.has_errors; });
    broken.forEach(function (n) { state.graph.remove(n); });
    if (broken.length) toast("Se quitaron " + broken.length + " nodos de tipos no disponibles", "error");
    const moved = separateOverlaps();
    if (moved) toast(moved === 1 ? "Se reubicó 1 nodo que se solapaba" : "Se reubicaron " + moved + " nodos que se solapaban");
    window.PipelineNodes.clearStatus(state.graph);
    window.PipelineNodes.clearErrors(state.graph);
    fitView();
    refreshProps();
    return moved;
  }

  function loadInitial() {
    let lastJob = null;
    return apiFetch(url("graph"), { method: "GET" }).then(function (res) {
      lastJob = res.last_job_id;
      state.version = res.version;
      state.serverVersion = res.version;
      state.nodeResults = res.node_results || {};
      if (res.exists) {
        /* Si hubo reubicaciones, el guardado en servidor aún tiene las posiciones antiguas: queda «sin guardar». */
        const moved = loadGraph(res.graph);
        state.snapshot = moved ? null : normalized();
        return null;
      }
      return apiFetch(url("template"), { method: "GET" }).then(function (t) {
        loadGraph(t.graph);
        state.snapshot = null;
        notify(t.notes);
      });
    }).then(function () {
      updateDirty();
      applyResultStatuses();
      refreshStale();
      if (!lastJob) return null;
      return apiFetch("/api/jobs/" + lastJob, { method: "GET" }).then(function (job) {
        const steps = (job.result || {}).steps || [];
        if (job.status === "running" || job.status === "pending") {
          startWatch(job.id, steps);
        } else {
          window.PipelineNodes.applySteps(state.graph, steps);
        }
      }).catch(function () { return null; });
    });
  }

  function notify(notes) {
    (notes || []).forEach(function (n) { toast(n); });
  }

  /* ------------------------------------------------------------ nodos y vista */
  function onNodeAdded(node) {
    if (!state.loading) {
      const dup = state.graph._nodes.some(function (n) { return n !== node && n.type === node.type; });
      if (dup) {
        state.graph.remove(node);
        toast("Solo se permite un nodo «" + titleOf(node) + "»", "error");
        return;
      }
    }
    refreshProps();
  }

  /* Rejilla compartida con el servidor (pipeline_graph.grid_pos): 4 columnas, paso 280 x 200.
     Rectángulo de un nodo: 240 x 84 más 30 de barra de título por encima de pos. */
  const GRID = { x0: 40, y0: 60, dx: 280, dy: 200, cols: 4 };
  const NODE_SIZE = [240, 84];
  const TITLE_H = 30;

  function gridPos(i) {
    return [GRID.x0 + GRID.dx * (i % GRID.cols), GRID.y0 + GRID.dy * Math.floor(i / GRID.cols)];
  }

  function rectAt(pos, size) {
    return [pos[0], pos[1] - TITLE_H, pos[0] + size[0], pos[1] + size[1]];
  }

  /* ¿El rectángulo solapa alguno de la lista? (los bordes que se tocan no cuentan). */
  function overlapsAny(rect, rects) {
    return rects.some(function (r) {
      return rect[0] < r[2] && r[0] < rect[2] && rect[1] < r[3] && r[1] < rect[3];
    });
  }

  /* Posición preferida si no solapa `rects`; si no, la primera celda libre de la rejilla (o la preferida). */
  function freeSpot(pos, size, rects) {
    if (!overlapsAny(rectAt(pos, size), rects)) return pos;
    for (let i = 0; i < 100; i++) {
      const g = gridPos(i);
      if (!overlapsAny(rectAt(g, size), rects)) return g;
    }
    return pos;
  }

  /* Reubica en celdas libres los nodos guardados que solapan a otro (p. ej. Publicación en [0, 0] sobre Fuente).
     Recorre por id: el primero conserva su sitio. Devuelve cuántos se movieron. */
  function separateOverlaps() {
    const placed = [];
    let moved = 0;
    state.graph._nodes.slice().sort(function (a, b) { return a.id - b.id; }).forEach(function (n) {
      if (overlapsAny(rectAt(n.pos, n.size), placed)) {
        const p = freeSpot(n.pos, n.size, placed);
        if (p !== n.pos) {
          n.pos = p;
          moved++;
        }
      }
      placed.push(rectAt(n.pos, n.size));
    });
    return moved;
  }

  /* Alta de un nodo del tipo indicado. Con `pos` (coordenadas del grafo) o en el centro de la vista.
     Nunca se deja encima de otro nodo (la vista centrada en un nodo lo colocaría sobre él). */
  function addNodeOfType(key, pos) {
    const type = "landsat/" + key;
    if (state.graph._nodes.some(function (n) { return n.type === type; })) {
      const def = typeDef(key);
      toast("Solo se permite un nodo «" + (def ? def.title : key) + "»", "error");
      return null;
    }
    const node = LiteGraph.createNode(type);
    if (!node) return null;
    if (!pos) {
      const va = state.canvas.visible_area;
      pos = [va[0] + va[2] / 2 - 120, va[1] + va[3] / 2 - 40];
    }
    const rects = state.graph._nodes.map(function (n) { return rectAt(n.pos, n.size); });
    pos = freeSpot(pos, NODE_SIZE, rects);
    node.pos = [pos[0], pos[1]];
    state.graph.add(node);
    if (key === "validacion") connectValidation(node);
    state.canvas.setDirty(true, true);
    updateDirty();
    return node;
  }

  /* Validación recibe dos entradas: el modelo (de Evaluación o, si no hay, del estimador) y el dataset (de Fuente). */
  function connectValidation(node) {
    const byKey = function (k) { return state.graph._nodes.find(function (n) { return window.PipelineNodes.nodeKey(n) === k; }); };
    const model = byKey("evaluacion") || byKey("estimador");
    const source = byKey("fuente");
    if (model) model.connect(0, node, 0);
    if (source) source.connect(0, node, 1);
  }

  /* Orden de la cadena desde la fuente; los nodos sueltos van después, por id. */
  function chainNodes() {
    const graph = state.graph;
    const source = graph._nodes.find(function (n) { return window.PipelineNodes.nodeKey(n) === "fuente"; });
    const order = [];
    const seen = new Set();
    let cur = source || null;
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id);
      order.push(cur);
      const out = cur.outputs && cur.outputs[0];
      cur = ((out && out.links) || []).map(function (lid) {
        return graph.links[lid] ? graph.getNodeById(graph.links[lid].target_id) : null;
      }).find(function (n) { return n && !window.PipelineNodes.isSide(n); }) || null;
    }
    graph._nodes.slice().sort(function (a, b) { return a.id - b.id; }).forEach(function (n) {
      if (!seen.has(n.id)) order.push(n);
    });
    return order;
  }

  function focusNode(id) {
    const node = state.graph.getNodeById(id);
    if (!node) return;
    state.canvas.deselectAllNodes();
    state.canvas.selectNodes([node]);
    state.canvas.centerOnNode(node);
    showProps(node);
    state.canvas.setDirty(true, true);
  }

  function fitView() {
    if (!state.graph) return;
    const c = state.canvas;
    const ds = c.ds;
    const nodes = state.graph._nodes;
    if (!nodes.length) {
      ds.reset();
      c.setDirty(true, true);
      return;
    }
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    nodes.forEach(function (n) {
      x0 = Math.min(x0, n.pos[0]);
      y0 = Math.min(y0, n.pos[1]);
      x1 = Math.max(x1, n.pos[0] + n.size[0]);
      y1 = Math.max(y1, n.pos[1] + n.size[1]);
    });
    const w = x1 - x0, h = y1 - y0;
    const cw = c.canvas.width, ch = c.canvas.height;
    const scale = Math.min(cw / (w + 80), ch / (h + 80), 1.2);
    ds.scale = scale;
    ds.offset[0] = cw / (2 * scale) - x0 - w / 2;
    ds.offset[1] = ch / (2 * scale) - y0 - h / 2;
    c.setDirty(true, true);
  }

  /* Recorre la cadena desde la fuente; los nodos sueltos quedan después, en la misma cuadrícula. */
  function arrange() {
    chainNodes().forEach(function (n, i) { n.pos = gridPos(i); });
    fitView();
    state.canvas.setDirty(true, true);
    updateDirty();
  }

  function resizeCanvas() {
    if (state.canvas) state.canvas.resize();
  }

  /* ------------------------------------------------------------ paleta de herramientas (D10) */
  function buildPalette(cat) {
    const host = $("pl-palette-groups");
    host.replaceChildren();
    PHASE_ORDER.forEach(function (phase) {
      const types = cat.types.filter(function (t) { return t.available && t.phase === phase; });
      if (!types.length) return;
      const group = el("div", "pl-palette-group");
      group.dataset.phase = phase;
      group.append(el("div", "pl-palette-title", PHASE_LABELS[phase]));
      types.forEach(function (t) {
        const btn = el("button", "pl-palette-node");
        btn.type = "button";
        btn.draggable = true;
        btn.dataset.paletteNode = t.key;
        btn.title = t.title;
        btn.setAttribute("aria-label", t.title);
        const icon = el("i", "fa-solid " + t.icon);
        icon.setAttribute("aria-hidden", "true");
        btn.append(icon);
        btn.addEventListener("click", function () { addNodeOfType(t.key, null); });
        btn.addEventListener("dragstart", function (e) {
          e.dataTransfer.setData(window.PipelineNodes.DRAG_MIME, t.key);
          e.dataTransfer.effectAllowed = "copy";
        });
        group.append(btn);
      });
      host.append(group);
    });
  }

  function setTool(name) {
    window.PipelineNodes.setTool(name);
    document.querySelectorAll(".pl-tool[data-tool]").forEach(function (b) {
      const on = b.dataset.tool === name;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  function zoomBy(factor) {
    const ds = state.canvas.ds;
    const next = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, ds.scale * factor));
    ds.scale = next;
    state.canvas.setDirty(true, true);
  }

  /* Supr / Retroceso: primero el arco seleccionado (R6), luego los nodos seleccionados. */
  function deleteSelection() {
    const linkId = window.PipelineNodes.selectedLink();
    if (linkId !== null) {
      window.PipelineNodes.clearSelectedLink();
      window.PipelineNodes.disconnectLink(state.canvas, linkId);
      updateDirty();
      return;
    }
    const nodes = Object.values(state.canvas.selected_nodes || {});
    nodes.forEach(function (n) { state.graph.remove(n); });
    updateDirty();
  }

  /* Atajos (sección 7.3). Solo con el foco en el lienzo y sin modificadores. */
  function onKeyDown(e) {
    if (!state.canvas || e.target !== state.canvas.canvas) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    const lower = k.length === 1 ? k.toLowerCase() : k;
    let handled = true;
    if (lower === "v") setTool("select");
    else if (lower === "h") setTool("hand");
    else if (lower === "x") setTool("cut");
    else if (k === " ") window.PipelineNodes.setSpace(true);
    else if (k === "+" || k === "=") zoomBy(1.2);
    else if (k === "-") zoomBy(1 / 1.2);
    else if (k === "0") fitView();
    else if (lower === "f") { if (window.AppFullscreen) window.AppFullscreen.toggle($("pl-editor")); }
    else if (k === "Escape") {
      if (window.PipelineNodes.getTool() !== "select") setTool("select");
      else {
        window.PipelineNodes.clearSelectedLink();
        state.canvas.deselectAllNodes();
      }
    } else if (k === "Delete" || k === "Backspace") deleteSelection();
    else handled = false;
    if (handled) {
      e.preventDefault();
      e.stopPropagation();
      updateDirty();
    }
  }

  function onKeyUp(e) {
    if (e.key === " ") window.PipelineNodes.setSpace(false);
  }

  /* ------------------------------------------------------------ panel de propiedades en acordeón (D11, sección 8) */
  function showProps(node) {
    state.selectedId = node ? node.id : null;
    expandItem(state.selectedId);
  }

  /* Muestra solo el elemento del nodo `id` (los demás se pliegan). */
  function expandItem(id) {
    $("pl-props").querySelectorAll(".pl-prop-item").forEach(function (item) {
      const on = Number(item.dataset.node) === id;
      item.classList.toggle("is-selected", on);
      item.querySelector(".pl-prop-head").setAttribute("aria-expanded", on ? "true" : "false");
      item.querySelector(".pl-prop-body").hidden = !on;
    });
  }

  /* Reconstruye el acordeón: solo cuando cambia la estructura (alta, baja o conexión). */
  function refreshProps() {
    if (!state.graph) return;
    const host = $("pl-props");
    host.replaceChildren();
    const nodes = chainNodes();
    if (!nodes.length) {
      host.append(el("span", "text-muted small", "Sin nodos. Añada uno desde la paleta."));
      return;
    }
    nodes.forEach(function (node) { host.append(propItem(node)); });
    expandItem(state.selectedId);
    markErrorItems();
    scheduleFingerprints();
  }

  function propItem(node) {
    const key = window.PipelineNodes.nodeKey(node);
    const def = typeDef(key);
    const item = el("div", "pl-prop-item");
    item.dataset.node = String(node.id);
    item.dataset.type = key;
    const head = el("button", "pl-prop-head");
    head.type = "button";
    head.setAttribute("aria-expanded", "false");
    const icon = el("span", "pl-prop-icon");
    const glyph = el("i", "fa-solid " + (def ? def.icon : "fa-circle"));
    glyph.setAttribute("aria-hidden", "true");
    icon.append(glyph);
    const stale = el("span", "pl-stale-badge badge text-bg-warning", "Desactualizado");
    stale.hidden = true;
    head.append(icon, el("span", "pl-prop-title", titleOf(node)), el("span", "pl-prop-summary"),
                stale, el("span", "pl-prop-status"));
    head.addEventListener("click", function () { focusNode(node.id); });
    const body = el("div", "pl-prop-body");
    body.hidden = true;
    item.append(head, body);
    fillBody(node, body);
    updateItem(node);
    return item;
  }

  function itemOf(node) {
    return $("pl-props").querySelector('.pl-prop-item[data-node="' + node.id + '"]');
  }

  /* Actualiza resumen y estado sin reconstruir campos (no se pierde el foco al editar). */
  function updateItem(node) {
    const item = itemOf(node);
    if (!item) return;
    item.querySelector(".pl-prop-summary").textContent = node.statusSummary || window.PipelineNodes.summary(node);
    const isStale = !!state.stale[node.id];
    item.classList.toggle("is-stale", isStale);
    item.querySelector(".pl-stale-badge").hidden = !isStale;
    const status = item.querySelector(".pl-prop-status");
    status.dataset.status = node.pipelineStatus || "";
    status.title = node.pipelineStatus ? node.statusSummary || node.pipelineStatus : "";
  }

  function markErrorItems() {
    $("pl-props").querySelectorAll(".pl-prop-item").forEach(function (item) {
      item.classList.toggle("has-error", state.errorNodes.indexOf(Number(item.dataset.node)) >= 0);
    });
  }

  function fillBody(node, body) {
    body.replaceChildren();
    body.append(runButton(node));
    const key = window.PipelineNodes.nodeKey(node);
    const def = typeDef(key);
    if (def && def.has_results) body.append(resultsButton(node));
    if (key === "fuente") {
      const ds = state.catalog.dataset || {};
      body.append(el("p", "small mb-0", "Dataset activo: " + (ds.filename || "sin dataset confirmado")));
      return;
    }
    if (!def) return;
    const usage = window.PipelineNodes.usages(node, state.catalog.param_usage || {});
    const form = document.createElement("form");
    form.noValidate = true;
    form.addEventListener("submit", function (e) { e.preventDefault(); });
    def.properties.forEach(function (p) {
      if (p.usage && usage.indexOf(p.usage) < 0) return;
      form.append(propField(node, p));
    });
    body.append(form);
    addChips(node, body);
  }

  /* Chips de conexión (D9.6): "← «Nodo»" por entrada y "→ «Nodo»" por salida, con ✕ para desconectar. */
  function addChips(node, body) {
    const chips = el("div", "pl-chips");
    (node.inputs || []).forEach(function (input, i) {
      const link = input.link !== null && input.link !== undefined ? state.graph.links[input.link] : null;
      if (!link) return;
      const from = state.graph.getNodeById(link.origin_id);
      chips.append(chip("← «" + (from ? titleOf(from) : "?") + "»", function () {
        node.disconnectInput(i);
        onStructureChange();
      }));
    });
    (node.outputs || []).forEach(function (out, o) {
      (out.links || []).forEach(function (lid) {
        const link = state.graph.links[lid];
        if (!link) return;
        const to = state.graph.getNodeById(link.target_id);
        chips.append(chip("→ «" + (to ? titleOf(to) : "?") + "»", function () {
          node.disconnectOutput(o, to);
          onStructureChange();
        }));
      });
    });
    if (chips.childNodes.length) body.append(chips);
  }

  function chip(text, onRemove) {
    const wrap = el("span", "pl-chip badge text-bg-light me-1 mb-1");
    wrap.append(el("span", null, text));
    const rm = el("button", "btn btn-link btn-sm p-0 ms-1", "✕");
    rm.type = "button";
    rm.setAttribute("aria-label", "Quitar conexión");
    rm.addEventListener("click", onRemove);
    wrap.append(rm);
    return wrap;
  }

  function onStructureChange() {
    state.canvas.setDirty(true, true);
    updateDirty();
    refreshProps();
  }

  function commitProp(node, name, value) {
    node.properties[name] = value;
    node.statusSummary = undefined;
    node.setDirtyCanvas(true, true);
    updateDirty();
    scheduleFingerprints();
    if (["kernel", "algorithm", "method", "solver"].indexOf(name) >= 0) {
      fillBody(node, itemOf(node).querySelector(".pl-prop-body"));
      updateItem(node);
    } else {
      updateItem(node);
    }
  }

  /* Campo de una propiedad con su ayuda (help.js: pl.<nodo>.<propiedad>). */
  function propField(node, p) {
    const wrap = buildField(node, p);
    const text = window.AppHelp.text("pl." + window.PipelineNodes.nodeKey(node) + "." + p.name);
    window.AppHelp.decorate(wrap.querySelector(".form-label, .form-check-label"), text);
    return wrap;
  }

  function buildField(node, p) {
    const wrap = el("div", "mb-2");
    const id = "pl-p-" + node.id + "-" + p.name;
    const value = node.properties[p.name];

    if (p.kind === "columns" || p.kind === "multi") {
      const items = p.kind === "columns"
        ? ((state.catalog.dataset || {}).features || []).map(function (f) { return { value: f, label: f }; })
        : p.values || [];
      return listField(node, p, items, wrap);
    }

    if (p.kind === "bool") {
      const row = el("div", "form-check");
      const box = el("input", "form-check-input");
      box.type = "checkbox";
      box.id = id;
      box.checked = !!value;
      box.addEventListener("change", function () { commitProp(node, p.name, box.checked); });
      const lab = el("label", "form-check-label small", p.label);
      lab.htmlFor = id;
      row.append(box, lab);
      wrap.append(row);
      return wrap;
    }

    const lab = el("label", "form-label small mb-1", p.label);
    lab.htmlFor = id;
    wrap.append(lab);

    if (p.kind === "enum") {
      const select = el("select", "form-select form-select-sm");
      select.id = id;
      (p.values || []).forEach(function (v) {
        const opt = el("option", null, v.label);
        opt.value = v.value;
        select.append(opt);
      });
      select.value = value === null || value === undefined ? "" : String(value);
      select.addEventListener("change", function () { commitProp(node, p.name, select.value); });
      wrap.append(select);
      return wrap;
    }

    if (p.kind === "textarea") {
      const area = el("textarea", "form-control form-control-sm");
      area.id = id;
      area.rows = 3;
      area.maxLength = p.max || 5000;
      area.value = value === null || value === undefined ? "" : String(value);
      area.addEventListener("change", function () { commitProp(node, p.name, area.value); });
      wrap.append(area);
      return wrap;
    }

    if (p.kind === "color") {
      const row = el("div", "d-flex gap-2 align-items-center");
      const picker = el("input", "form-control form-control-color");
      picker.type = "color";
      picker.id = id;
      picker.value = /^#[0-9A-Fa-f]{6}$/.test(value || "") ? value : "#000000";
      picker.addEventListener("change", function () { commitProp(node, p.name, picker.value.toUpperCase()); });
      const none = el("button", "btn btn-sm btn-outline-secondary", "Sin color");
      none.type = "button";
      none.addEventListener("click", function () { commitProp(node, p.name, ""); });
      row.append(picker, none);
      wrap.append(row);
      return wrap;
    }

    const input = el("input", "form-control form-control-sm");
    input.id = id;
    input.value = value === null || value === undefined ? "" : String(value);
    if (p.kind === "text") {
      input.type = "text";
      input.maxLength = p.max || 500;
      input.addEventListener("change", function () { commitProp(node, p.name, input.value); });
      wrap.append(input);
      return wrap;
    }
    if (p.kind === "int" || p.kind === "float") {
      input.type = "number";
      input.step = p.kind === "int" ? "1" : "any";
      if (p.min !== null && p.min !== undefined) input.min = String(p.min);
      if (p.max !== null && p.max !== undefined) input.max = String(p.max);
    } else {
      input.type = "text";
    }
    input.addEventListener("change", function () {
      const raw = input.value.trim();
      let parsed = null;
      if (raw !== "") {
        const asNum = Number(raw);
        if (p.kind === "gamma" && !Number.isFinite(asNum)) parsed = raw;
        else if (Number.isFinite(asNum)) parsed = p.kind === "int" ? Math.trunc(asNum) : asNum;
        else parsed = raw;
      }
      commitProp(node, p.name, parsed);
    });
    wrap.append(input);
    return wrap;
  }

  function listField(node, p, items, wrap) {
    const legend = el("div", "form-label small mb-1", p.label);
    const group = el("fieldset", "pl-checks");
    group.append(legend);
    const current = Array.isArray(node.properties[p.name]) ? node.properties[p.name] : [];
    const boxes = [];
    items.forEach(function (it, i) {
      const row = el("div", "form-check");
      const box = el("input", "form-check-input");
      box.type = "checkbox";
      box.id = "pl-p-" + node.id + "-" + p.name + "-" + i;
      box.value = it.value;
      box.checked = current.indexOf(it.value) >= 0;
      box.addEventListener("change", function () {
        commitProp(node, p.name, boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }));
      });
      const lab = el("label", "form-check-label small", it.label);
      lab.htmlFor = box.id;
      row.append(box, lab);
      group.append(row);
      boxes.push(box);
    });
    if (p.kind === "columns") {
      const all = el("button", "btn btn-link btn-sm p-0 me-3", "Todas");
      all.type = "button";
      const none = el("button", "btn btn-link btn-sm p-0", "Ninguna");
      none.type = "button";
      all.addEventListener("click", function () {
        boxes.forEach(function (b) { b.checked = true; });
        commitProp(node, p.name, boxes.map(function (b) { return b.value; }));
      });
      none.addEventListener("click", function () {
        boxes.forEach(function (b) { b.checked = false; });
        commitProp(node, p.name, []);
      });
      const actions = el("div", "mt-1");
      actions.append(all, none);
      group.append(actions);
    }
    wrap.append(group);
    return wrap;
  }

  /* ------------------------------------------------------------ validación */
  function renderErrors(res) {
    const list = $("pl-error-list");
    list.replaceChildren();
    const valid = res.valid === true;
    window.PipelineNodes.markErrors(state.graph, valid ? [] : (res.errors || []));
    state.errorNodes = valid ? [] : (res.errors || [])
      .filter(function (err) { return err.node_id !== null && err.node_id !== undefined; })
      .map(function (err) { return Number(err.node_id); });
    markErrorItems();
    if (valid) {
      list.append(el("li", "text-success", "El grafo es válido: " + (res.steps || []).length + " pasos"));
    }
    (res.errors || []).forEach(function (err) {
      const li = el("li", "pipeline-error-item");
      if (err.node_id !== null && err.node_id !== undefined) {
        const btn = el("button", "btn btn-link btn-sm p-0", err.message);
        btn.type = "button";
        btn.dataset.node = String(err.node_id);
        btn.addEventListener("click", function () { focusNode(err.node_id); });
        li.append(btn);
      } else {
        li.append(el("span", null, err.message));
      }
      list.append(li);
    });
    (res.warnings || []).forEach(function (w) {
      list.append(el("li", "text-muted", "Aviso: " + (typeof w === "string" ? w : w.message)));
    });
  }

  function validate() {
    return apiFetch(url("validate"), { json: { graph: serialize() } }).then(function (res) {
      renderErrors(res);
      return res;
    }).catch(function (err) {
      if (err.data && err.data.errors) renderErrors(err.data);
      else toast(err.message, "error");
      return null;
    });
  }

  /* ------------------------------------------------------------ guardado */
  function showConflict() {
    bootstrap.Modal.getOrCreateInstance($("pl-conflict-modal")).show();
  }

  function save(force) {
    return apiFetch(url("graph"), { method: "PUT", json: { graph: serialize(), version: state.version, force: !!force } })
      .then(function (res) {
        state.version = res.version;
        state.serverVersion = res.version;
        state.snapshot = normalized();
        updateDirty();
        toast("Grafo guardado (versión " + res.version + ")");
        if (res.warnings && res.warnings.length) toast(res.warnings.join(" · "), "error");
      }).catch(function (err) {
        if (err.status === 409 && err.data && err.data.code === "version_conflict") {
          state.serverVersion = err.data.version;
          showConflict();
        } else {
          toast(err.message, "error");
        }
      });
  }

  function reloadSaved() {
    return apiFetch(url("graph"), { method: "GET" }).then(function (res) {
      state.version = res.version;
      state.serverVersion = res.version;
      if (res.exists) {
        loadGraph(res.graph);
        state.snapshot = normalized();
      } else {
        state.snapshot = null;
      }
      updateDirty();
      toast("Versión guardada recargada");
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function discard() {
    if (!window.confirm("¿Descartar el grafo guardado de este proyecto?")) return;
    apiFetch(url("graph"), { method: "DELETE" }).then(function () {
      state.version = 0;
      state.serverVersion = 0;
      return apiFetch(url("template"), { method: "GET" });
    }).then(function (t) {
      loadGraph(t.graph);
      state.snapshot = null;
      updateDirty();
      notify(t.notes);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  function template() {
    const hasNodes = state.graph._nodes.length > 0;
    if ((isDirty() || hasNodes) &&
        !window.confirm("Se reemplazará el grafo actual por uno generado desde los formularios.")) return;
    apiFetch(url("template"), { method: "GET" }).then(function (t) {
      loadGraph(t.graph);
      state.snapshot = null;
      updateDirty();
      notify(t.notes);
    }).catch(function (err) { toast(err.message, "error"); });
  }

  /* ------------------------------------------------------------ ejecución */
  function runText() {
    const kinds = state.graph._nodes.map(function (n) { return window.PipelineNodes.nodeKey(n); });
    let text = "Se creará una preparación nueva y activa, se entrenarán modelos";
    if (kinds.indexOf("evaluacion") >= 0) {
      text += ", se cambiará el modelo seleccionado del proyecto si «Seleccionar el mejor» está activo";
    }
    if (kinds.indexOf("validacion") >= 0) text += ", se validará el modelo con el dataset activo";
    if (kinds.indexOf("kriging") >= 0) text += " y se generarán mapas de kriging";
    if (kinds.indexOf("publicacion") >= 0) text += " y se publicará (o actualizará) el mapa público";
    return text + ".";
  }

  function run() {
    return validate().then(function (res) {
      if (!res || res.valid !== true) return;
      $("pl-run-text").textContent = runText();
      bootstrap.Modal.getOrCreateInstance($("pl-run-modal")).show();
    });
  }

  function confirmRun() {
    bootstrap.Modal.getOrCreateInstance($("pl-run-modal")).hide();
    apiFetch(url("run"), { json: { graph: serialize(), version: state.version } }).then(function (res) {
      state.version = res.version;
      state.serverVersion = res.version;
      state.snapshot = normalized();
      updateDirty();
      startWatch(res.job_id, res.steps);
    }).catch(function (err) {
      const code = err.data && err.data.code;
      if (err.status === 400 && err.data && err.data.errors) renderErrors(err.data);
      else if (code === "version_conflict") {
        state.serverVersion = err.data.version;
        showConflict();
      } else toast(err.message, "error");
    });
  }

  /* ------------------------------------------------------------ ejecución por nodo (sección 9) */
  function runButton(node) {
    const btn = el("button", "btn btn-sm btn-outline-dark pl-node-run mb-2", "Ejecutar nodo");
    btn.type = "button";
    btn.addEventListener("click", function () { runNode(node.id, false); });
    return btn;
  }

  function runNode(nid, force) {
    const node = state.graph ? state.graph.getNodeById(nid) : null;
    if (!node) return Promise.resolve();
    if (state.running) {
      toast("Ya hay una tarea en curso", "error");
      return Promise.resolve();
    }
    return apiFetch(url("nodes/" + nid + "/run"), { json: { graph: serialize(), version: state.version, force: !!force } })
      .then(function (res) {
        state.version = res.version;
        state.serverVersion = res.version;
        state.snapshot = normalized();
        updateDirty();
        if (res.mode === "job") {
          state.nodeRun = nid;
          startWatch(res.job_id, res.steps);
          return null;
        }
        window.PipelineNodes.setStatus(node, "done", res.summary);
        toast(res.summary);
        return reloadResults();
      }).catch(function (err) {
        const code = err.data && err.data.code;
        if (err.status === 400 && err.data && err.data.errors) renderErrors(err.data);
        else if (code === "version_conflict") {
          state.serverVersion = err.data.version;
          showConflict();
        } else toast(err.message, "error");
      });
  }

  /* Estado persistido de cada nodo (último resultado en el servidor). */
  function applyResultStatuses() {
    if (!state.graph) return;
    state.graph._nodes.forEach(function (n) {
      const r = state.nodeResults[n.id];
      if (r && !n.pipelineStatus) window.PipelineNodes.setStatus(n, r.status, r.summary || undefined);
    });
  }

  function reloadResults() {
    return apiFetch(url("graph"), { method: "GET" }).then(function (res) {
      state.nodeResults = res.node_results || {};
      applyResultStatuses();
      return refreshStale();
    }).catch(function (err) { toast(err.message, "error"); });
  }

  /* Huellas en servidor (H8): un nodo cuya huella guardada difiere está desactualizado; lo que depende de él también. */
  function scheduleFingerprints() {
    clearTimeout(state.fpTimer);
    state.fpTimer = setTimeout(refreshStale, 800);
  }

  function refreshStale() {
    if (!state.graph) return Promise.resolve();
    return apiFetch(url("fingerprints"), { json: { graph: serialize() } }).then(function (res) {
      state.fingerprints = res.fingerprints || {};
      state.graph._nodes.forEach(function (node) {
        const r = state.nodeResults[node.id];
        state.stale[node.id] = !!(r && r.fingerprint && r.fingerprint !== state.fingerprints[String(node.id)]);
        const item = itemOf(node);
        if (!item) return;
        item.classList.toggle("is-stale", !!state.stale[node.id]);
        item.querySelector(".pl-stale-badge").hidden = !state.stale[node.id];
      });
    }).catch(function () { return null; });
  }

  function onTick(job) {
    window.PipelineNodes.applySteps(state.graph, (job.result || {}).steps || []);
    state.canvas.setDirty(true, true);
  }

  function finish(job) {
    const nodeId = state.nodeRun;
    state.nodeRun = null;
    state.running = false;
    state.canvas.read_only = false;
    setBusy(false);
    window.PipelineNodes.applySteps(state.graph, (job.result || {}).steps || []);
    state.canvas.setDirty(true, true);
    if (nodeId !== null) {
      const step = ((job.result || {}).steps || [])[0];
      if (job.status === "done") toast((step && step.summary) || "Nodo ejecutado");
      else if (job.status === "cancelled") toast("Cancelado por el usuario");
      else toast(job.message || "Error al ejecutar el nodo", "error");
      reloadResults();
      return;
    }
    if (job.status === "done") toast("Pipeline terminado");
    else if (job.status === "cancelled") toast("Cancelado por el usuario");
    else toast(job.message || "Error en el pipeline", "error");
  }

  function startWatch(jobId, steps) {
    state.running = true;
    state.jobId = jobId;
    state.canvas.read_only = true;
    setBusy(true);
    showPanel(state.panel, jobId);
    window.PipelineNodes.applySteps(state.graph, steps || []);
    state.canvas.setDirty(true, true);
    pollJob(jobId, state.panel, 1500, onTick).then(finish).catch(function (err) {
      state.running = false;
      state.canvas.read_only = false;
      setBusy(false);
      toast(err.message, "error");
    });
  }

  function cancel() {
    if (!state.jobId) return;
    apiFetch("/api/jobs/" + state.jobId + "/cancel").then(function () {
      toast("Cancelación solicitada");
    }).catch(function (err) { toast(err.message, "error"); });
  }

  /* ------------------------------------------------------------ arranque */
  function bindButtons() {
    $("pl-validate").addEventListener("click", validate);
    $("pl-save").addEventListener("click", function () { save(false); });
    $("pl-run").addEventListener("click", run);
    $("pl-run-confirm").addEventListener("click", confirmRun);
    $("pl-cancel").addEventListener("click", cancel);
    $("pl-template").addEventListener("click", template);
    $("pl-arrange").addEventListener("click", arrange);
    $("pl-fit").addEventListener("click", fitView);
    $("pl-discard").addEventListener("click", discard);
    $("pl-zoom-in").addEventListener("click", function () { zoomBy(1.2); });
    $("pl-zoom-out").addEventListener("click", function () { zoomBy(1 / 1.2); });
    document.querySelectorAll(".pl-tool[data-tool]").forEach(function (b) {
      b.addEventListener("click", function () { setTool(b.dataset.tool); });
    });
    $("pl-conflict-reload").addEventListener("click", function () {
      bootstrap.Modal.getOrCreateInstance($("pl-conflict-modal")).hide();
      reloadSaved();
    });
    $("pl-conflict-force").addEventListener("click", function () {
      bootstrap.Modal.getOrCreateInstance($("pl-conflict-modal")).hide();
      state.version = state.serverVersion;
      save(true);
    });
  }

  function bindPalette() {
    const wrap = $("pl-canvas-wrap");
    wrap.addEventListener("dragover", function (e) {
      if (e.dataTransfer && Array.from(e.dataTransfer.types).indexOf(window.PipelineNodes.DRAG_MIME) >= 0) {
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }
    });
    wrap.addEventListener("drop", function (e) {
      const key = e.dataTransfer ? e.dataTransfer.getData(window.PipelineNodes.DRAG_MIME) : "";
      if (!key) return;
      e.preventDefault();
      addNodeOfType(key, state.canvas.convertEventToCanvasOffset(e));
    });
  }

  /* Ver resultados (sección 11 del documento de arquitectura): modal con gráficos según el tipo de nodo. */
  let resultNode = null;
  let resultCharts = [];

  /* /real-vs-pred devuelve train y test como pares [real, predicho] más la recta y = x. Mismas series y colores
     que Evaluación (page_evaluacion.js); sin este mapeo el gráfico no recibía ningún punto. */
  function realVsPredData(d) {
    return {
      xTitle: "Real", yTitle: "Predicho", line: d.line,
      series: [
        { name: "Entrenamiento", data: d.train || [], color: "#B6A760", radius: 2.5 },
        { name: "Prueba", data: d.test || [], color: "#0098CD", radius: 3 }
      ]
    };
  }

  function resultsButton(node) {
    const btn = el("button", "btn btn-sm btn-outline-dark pl-node-results mb-2", "Ver resultados");
    btn.type = "button";
    btn.addEventListener("click", function () { openResults(node.id); });
    return btn;
  }

  function openResults(nid) {
    resultNode = nid;
    $("pl-results-title").textContent = "Resultados";
    $("pl-results-body").replaceChildren(el("p", "small text-muted", "Cargando resultados..."));
    bootstrap.Modal.getOrCreateInstance($("pl-results-modal")).show();
  }

  /* Al cerrar el modal se destruyen los gráficos para no dejar instancias de Highcharts vivas. */
  function clearResults() {
    resultCharts.forEach(function (c) { if (c && typeof c.destroy === "function") c.destroy(); });
    resultCharts = [];
    resultNode = null;
    $("pl-results-body").replaceChildren();
  }

  function addChart(parent, title, draw) {
    parent.append(el("h3", "h6 mt-3", title));
    const box = el("div", "pl-chart");
    parent.append(box);
    const chart = draw(box);
    if (chart) resultCharts.push(chart);
  }

  function resultSummary(res) {
    const box = el("div", "small mb-2");
    box.append(el("div", null, "Estado: " + (res.status ? window.esEstado(res.status) : "sin ejecutar")));
    if (res.summary) box.append(el("div", null, "Resumen: " + res.summary));
    if (res.finished_at) box.append(el("div", null, "Terminado: " + res.finished_at));
    if (res.stale) box.append(el("div", "pl-stale-badge badge text-bg-warning mt-1", "Resultado desactualizado: ejecute el nodo de nuevo"));
    if (!res.available) box.append(el("p", "text-muted mt-2", "Sin resultados todavía."));
    return box;
  }

  function statsTable(parent, rows) {
    const keys = ["count", "mean", "std", "min", "q25", "q50", "q75", "max", "nulls"];
    if (!rows || !rows.rows || !rows.rows.length) { parent.append(el("p", "text-muted small", "Sin datos numéricos.")); return; }
    const table = el("table", "table table-sm");
    const head = el("tr");
    head.append(el("th", null, "Variable"));
    keys.forEach(function (k) { head.append(el("th", null, k)); });
    table.append(el("thead"));
    table.querySelector("thead").append(head);
    const tbody = el("tbody");
    rows.rows.forEach(function (r) {
      const tr = el("tr");
      tr.append(el("td", null, r.col));
      keys.forEach(function (k) { tr.append(el("td", null, window.fmt(r[k], 3))); });
      tbody.append(tr);
    });
    table.append(tbody);
    parent.append(table);
  }

  /* Filtra la tabla de comparación de modelos a los ids del nodo (sección 11.3). */
  function filterChart(d, ids) {
    const keep = [];
    d.rows.forEach(function (r, i) { if (!ids.length || ids.indexOf(r.id) >= 0) keep.push(i); });
    const out = {};
    Object.keys(d.chart).forEach(function (k) { out[k] = keep.map(function (i) { return d.chart[k][i]; }); });
    return out;
  }

  function drawKind(res, body) {
    const refs = res.refs || {};
    const node = state.graph ? state.graph.getNodeById(resultNode) : null;
    const props = (node && node.properties) || {};
    const isClf = state.task === "clasificacion";
    const modelId = refs.model_id != null ? refs.model_id : (refs.model_ids || []).slice(-1)[0];
    const depId = refs.deployment_id != null ? refs.deployment_id : (refs.deployment_ids || []).slice(-1)[0];
    const pidPath = "/api/projects/" + state.pid;
    if (res.kind === "fuente") {
      return apiFetch(pidPath + "/eda/stats", { method: "GET" }).then(function (d) { statsTable(body, d); });
    }
    if (res.kind === "variables") {
      return apiFetch(pidPath + "/eda/corr", { method: "GET" }).then(function (d) {
        addChart(body, "Correlación", function (box) { return Charts.heatmap(box, d); });
        return apiFetch(pidPath + "/eda/box-groups", { method: "GET" });
      }).then(function (g) {
        (g.charts || []).forEach(function (c) {
          addChart(body, "Cajas: " + c.group, function (box) { return Charts.boxplot(box, c); });
        });
      });
    }
    if (res.kind === "discretizador") {
      return apiFetch(pidPath + "/prep/discretize-preview", {
        json: { n_classes: props.n_classes, discretize_strategy: props.discretize_strategy }
      }).then(function (d) {
        addChart(body, "Histograma con bordes de clase", function (box) { return ChartsClf.histEdges(box, d.hist, d.edges); });
        addChart(body, "Muestras por clase", function (box) {
          return ChartsClf.counts(box, { labels: d.labels, counts: d.counts, colors: d.colors });
        });
      });
    }
    if (res.kind === "busqueda" || res.kind === "evaluacion") {
      return apiFetch(pidPath + "/models/compare", { method: "GET" }).then(function (d) {
        const data = filterChart(d, refs.model_ids || []);
        addChart(body, "Comparación de modelos", function (box) {
          return isClf ? ChartsClf.bars(box, data) : Charts.bars(box, data);
        });
      });
    }
    if (res.kind === "estimador") {
      if (modelId == null) return Promise.resolve();
      if (isClf) {
        return apiFetch("/api/models/" + modelId + "/clf-metrics", { method: "GET" }).then(function (d) {
          addChart(body, "Matriz de confusión", function (box) { return ChartsClf.confusion(box, d.confusion, "absolute"); });
          addChart(body, "Curva ROC", function (box) { return ChartsClf.roc(box, d.roc, d.colors); });
          addChart(body, "Precisión y exhaustividad", function (box) { return ChartsClf.pr(box, d.pr, d.colors); });
        });
      }
      return apiFetch("/api/models/" + modelId + "/real-vs-pred", { method: "GET" }).then(function (d) {
        addChart(body, "Real frente a predicho", function (box) { return Charts.scatterLine(box, realVsPredData(d)); });
        return apiFetch("/api/models/" + modelId + "/residuals", { method: "GET" });
      }).then(function (r) {
        addChart(body, "Residuos", function (box) { return Charts.residuals(box, r); });
        addChart(body, "Distribución de residuos", function (box) {
          return Charts.hist(box, { col: "residuo", categories: r.hist.categories, counts: r.hist.counts }, "#48B283");
        });
      });
    }
    if (res.kind === "validacion") {
      if (refs.validation_job_id == null) return Promise.resolve();
      const vbase = "/projects/" + state.pid + "/validacion";
      return apiFetch(vbase + "/experimentos/" + refs.validation_job_id, { method: "GET" }).then(function (d) {
        const r = d.resultado;
        const table = el("table", "table table-sm");
        const head = el("tr");
        ["Esquema", "Pliegues", "RMSE", "MAE", "R²"].forEach(function (h) { head.append(el("th", null, h)); });
        const thead = el("thead");
        thead.append(head);
        const tbody = el("tbody");
        r.resultados.forEach(function (x) {
          const tr = el("tr");
          [x.esquema, String(x.pliegues), window.fmt(x.rmse, 2), window.fmt(x.mae, 2), window.fmt(x.r2, 3)]
            .forEach(function (v) { tr.append(el("td", null, v)); });
          tbody.append(tr);
        });
        table.append(thead, tbody);
        const link = el("a", "small", "Abrir el experimento en Validación");
        link.href = vbase + "?exp=" + refs.validation_job_id;
        body.append(table, link);
      });
    }
    if (res.kind === "kriging") {
      if (depId == null) return Promise.resolve();
      return apiFetch("/api/deployments/" + depId + "/variogram", { method: "GET" }).then(function (d) {
        if (!d || !d.lags) { body.append(el("p", "text-muted small", "Sin variograma guardado.")); return; }
        addChart(body, "Variograma", function (box) { return Charts.variogram(box, d); });
      });
    }
    if (res.kind === "publicacion" && refs.slug) {
      const link = el("a", "small", "/p/" + refs.slug);
      link.href = "/p/" + refs.slug;
      body.append(link);
    }
    return Promise.resolve();
  }

  function renderResults() {
    const nid = resultNode;
    if (nid === null) return;
    apiFetch(url("nodes/" + nid + "/results"), { method: "GET" }).then(function (res) {
      if (resultNode !== nid) return null;
      const def = typeDef(res.kind);
      $("pl-results-title").textContent = "Resultados: " + ((def && def.title) || res.kind);
      const body = $("pl-results-body");
      body.replaceChildren(resultSummary(res));
      if (!res.available) return null;
      return drawKind(res, body);
    }).catch(function (err) {
      if (resultNode === nid) $("pl-results-body").append(el("p", "text-danger small", err.message));
    });
  }

  function init() {
    const root = $("pipeline-page");
    if (!root) return;
    state.pid = root.dataset.pid;
    const resultsModal = $("pl-results-modal");
    if (resultsModal) {
      resultsModal.addEventListener("shown.bs.modal", renderResults);
      resultsModal.addEventListener("hidden.bs.modal", clearResults);
    }
    state.base = "/projects/" + state.pid + "/pipeline";
    state.panel = root.querySelector("[data-job-panel]");
    apiFetch(url("catalog"), { method: "GET" }).then(function (cat) {
      state.catalog = cat;
      state.task = cat.task;
      window.PipelineNodes.onReject = function (msg) { toast(msg, "error"); };
      window.PipelineNodes.onNotice = function (msg) { toast(msg); };
      window.PipelineNodes.onChange = function () { updateDirty(); refreshProps(); };
      window.PipelineNodes.onStatus = function (node) { updateItem(node); };
      window.PipelineNodes.register(cat);

      state.graph = new LiteGraph.LGraph();
      state.canvas = new LiteGraph.LGraphCanvas("#pl-canvas", state.graph);
      state.canvas.allow_searchbox = false;
      state.canvas.getMenuOptions = function () {
        return [{ content: "Agregar nodo", has_submenu: true, callback: LiteGraph.LGraphCanvas.onMenuAdd }];
      };
      state.canvas.onNodeSelected = showProps;
      state.canvas.onNodeDblClicked = showProps;
      state.canvas.onNodeDeselected = function () { showProps(null); };
      state.canvas.onShowNodePanel = showProps;
      state.graph.onNodeAdded = onNodeAdded;
      state.graph.onNodeRemoved = refreshProps;
      state.graph.onConnectionChange = refreshProps;

      window.PipelineNodes.install(state.canvas, $("pl-canvas-wrap"));
      buildPalette(cat);
      bindButtons();
      bindPalette();
      bindCancel(state.panel);
      resizeCanvas();
      window.addEventListener("resize", resizeCanvas);
      window.addEventListener("appfullscreenchange", resizeCanvas);
      $("pl-editor").addEventListener("keydown", onKeyDown, true);
      document.addEventListener("keyup", onKeyUp, true);
      window.addEventListener("beforeunload", function (e) {
        if (isDirty() && !state.running) {
          e.preventDefault();
          e.returnValue = "";
        }
      });
      setInterval(updateDirty, 1000);
      return loadInitial();
    }).catch(function (err) {
      toast(err.message, "error");
    });
  }

  window.PagePipeline = {
    init: init,
    state: state,
    showProps: showProps,
    focusNode: focusNode,
    validate: validate,
    save: save,
    run: run,
    fitView: fitView,
    arrange: arrange,
    addNodeOfType: addNodeOfType,
    setTool: setTool,
    runNode: runNode,
    refreshStale: refreshStale
  };
})();
