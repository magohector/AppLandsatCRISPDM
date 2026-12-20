/* Laboratorio de kernels (sprint 12): editor del árbol, análisis en el servidor y gráficas de Mercer y KKT. */
const PageKernels = (function () {
  "use strict";

  const LAB = window.KERNEL_LAB;
  const COLORS = ["#8A8A8A", "#0098CD", "#EE6946"];        // fuera de la solución, libres, acotados
  const OPS = { sum: "Suma ponderada", product: "Producto", scale: "Escala a·K", shift: "Desplazamiento K + c",
                power: "Potencia K^d", exp: "Exponencial exp(K)", normalize: "Normalización" };
  const SYM = { gamma: "γ", degree: "grado", coef0: "c" };
  let tree = null;
  let timer = null, seq = 0, turn = 0;

  function $(id) { return document.getElementById(id); }
  function num(v, d) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("es-CO", { maximumSignificantDigits: d || 4 }); }
  function sci(v) { const a = Math.abs(v); return a !== 0 && (a < 1e-3 || a >= 1e6) ? v.toExponential(1).replace(".", ",") : num(v, 3); }
  function el(tag, attrs, kids) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (k === "text") e.textContent = v; else if (k === "class") e.className = v; else e.setAttribute(k, v);
    });
    (kids || []).forEach(function (c) { if (c) e.append(c); });
    return e;
  }

  // ------------------------------------------------------------------ árbol
  function leaf(k, over) {
    const d = { op: "kernel", kernel: k };
    LAB.kernels[k].params.forEach(function (p) {
      d[p] = p === "degree" ? 2 : p === "coef0" ? (/^(sigmoid|hyperbolic)$/.test(k) ? 0 : 1) : 1;
    });
    return Object.assign(d, over || {});
  }
  function kidsOf(n) { return n.children || (n.child ? [n.child] : []); }
  function leaves(n) { return n.op === "kernel" ? 1 : kidsOf(n).reduce(function (a, c) { return a + leaves(c); }, 0); }
  function firstLeaf(n) { return n.op === "kernel" ? n : firstLeaf(kidsOf(n)[0]); }
  function names() {
    const d = $("kn-data").value;
    if (d === "proyecto") return LAB.project.features;
    return LAB.examples[d].task === "regresion" ? ["x1"] : ["x1", "x2"];
  }
  function cleanFeatures(n) {              // al cambiar de datos se quitan las variables que ya no existen
    if (n.op !== "kernel") { kidsOf(n).forEach(cleanFeatures); return; }
    if (!n.features) return;
    n.features = n.features.filter(function (f) { return names().indexOf(f) >= 0; });
    if (!n.features.length) n.features = undefined;
  }
  function wrap(node, op) {
    if (op === "sum") return { op: op, children: [node, leaf("linear")], weights: [1, 1] };
    if (op === "product") return { op: op, children: [node, leaf("linear")] };
    return Object.assign({ op: op, child: node }, op === "scale" ? { a: 2 } : op === "shift" ? { c: 1 } : op === "power" ? { d: 2 } : {});
  }
  function changeType(node, value) {
    if (LAB.kernels[value]) {
      const next = leaf(value);
      next.features = firstLeaf(node).features;
      return next;
    }
    if (node.op === "kernel") return wrap(node, value);
    const list = kidsOf(node), nary = value === "sum" || value === "product";
    if (!nary) return wrap(list.length > 1 ? node : list[0], value);
    if (list.length < 2) return wrap(list[0], value);
    const out = { op: value, children: list };
    if (value === "sum") out.weights = list.map(function () { return 1; });
    return out;
  }
  function refresh() { render(); schedule(); }

  function numInput(label, value, help, set, step) {
    const id = "kn-in-" + (++seq);
    const i = el("input", { class: "form-control form-control-sm", id: id, type: "number", step: step || "any", value: value, "data-help": help, style: "width:6.2rem" });
    i.addEventListener("change", function () {
      const v = Number(i.value);
      const bad = i.value.trim() === "" || !Number.isFinite(v);
      i.classList.toggle("is-invalid", bad);
      if (bad) return;
      set(v);
      schedule();
    });
    return el("div", {}, [el("label", { class: "form-label", for: id, text: label }), i]);
  }

  function iconButton(cls, icon, label, action) {
    const b = el("button", { type: "button", class: "btn btn-sm " + cls, "aria-label": label, title: label }, [el("i", { class: "fa-solid " + icon })]);
    b.addEventListener("click", action);
    return b;
  }

  function renderNode(node, replace, discard) {
    const isLeaf = node.op === "kernel";
    const box = el("div", { class: "kn-node" + (isLeaf ? "" : " is-op") });
    const id = "kn-in-" + (++seq);
    const sel = el("select", { class: "form-select form-select-sm", id: id, "data-help": "kn-type", style: "max-width:15rem" });
    Object.entries(LAB.groups).forEach(function ([g, label]) {
      const og = el("optgroup", { label: label });
      Object.entries(LAB.kernels).forEach(function ([k, v]) { if (v.group === g) og.append(el("option", { value: k, text: v.label })); });
      sel.append(og);
    });
    const ops = el("optgroup", { label: "Operaciones" });
    Object.entries(OPS).forEach(function ([k, v]) { ops.append(el("option", { value: k, text: v })); });
    sel.append(ops);
    sel.value = isLeaf ? node.kernel : node.op;
    sel.addEventListener("change", function () { replace(changeType(node, sel.value)); refresh(); });
    const row = el("div", { class: "d-flex flex-wrap gap-2 align-items-end" }, [el("div", {}, [el("label", { class: "form-label", for: id, text: isLeaf ? "Kernel" : "Operación" }), sel])]);
    if (isLeaf) {
      LAB.kernels[node.kernel].params.forEach(function (p) {
        row.append(numInput(SYM[p], node[p], "kn-" + p, function (v) { node[p] = v; }, p === "degree" ? "1" : "any"));
      });
    } else if (node.op === "scale") row.append(numInput("a", node.a, "kn-scale", function (v) { node.a = v; }));
    else if (node.op === "shift") row.append(numInput("c", node.c, "kn-shift", function (v) { node.c = v; }));
    else if (node.op === "power") row.append(numInput("d", node.d, "kn-power", function (v) { node.d = v; }, "1"));
    if (node.child) row.append(iconButton("btn-outline-secondary", "fa-turn-up", "Quitar la operación y dejar su contenido", function () { replace(node.child); refresh(); }));
    if (discard) row.append(iconButton("btn-outline-danger ms-auto", "fa-trash", "Quitar este kernel", function () { discard(); refresh(); }));
    box.append(row);
    if (isLeaf) {
      if (names().length > 1) box.append(featurePicker(node));
      return box;
    }
    const list = el("div", { class: "kn-kids" });
    if (node.child) list.append(renderNode(node.child, function (n) { node.child = n; }));
    (node.children || []).forEach(function (c, i) {
      const item = el("div", { class: "d-flex gap-2" });
      if (node.op === "sum") item.append(numInput("peso", node.weights[i], "kn-weight", function (v) { node.weights[i] = v; }));
      const child = renderNode(c, function (n) { node.children[i] = n; }, function () {
        node.children.splice(i, 1);
        if (node.weights) node.weights.splice(i, 1);
        if (node.children.length === 1) replace(node.children[0]);
      });
      child.classList.add("flex-grow-1");
      item.append(child);
      list.append(item);
    });
    if (node.children && leaves(tree) < LAB.max_leaves) {
      const b = el("button", { type: "button", class: "btn btn-sm btn-outline-dark", style: "justify-self:start" }, [el("i", { class: "fa-solid fa-plus me-1" }), "Añadir kernel"]);
      b.addEventListener("click", function () {
        node.children.push(leaf("linear"));
        if (node.weights) node.weights.push(1);
        refresh();
      });
      list.append(b);
    }
    box.append(list);
    return box;
  }

  function featurePicker(node) {
    const all = names(), det = el("details", { class: "mt-1 small" });
    const title = function () { return node.features ? "Variables: " + node.features.join(", ") : "Variables: todas"; };
    const sum = el("summary", { text: title() });
    const list = el("div", { class: "d-flex flex-wrap gap-2 mt-1" });
    all.forEach(function (f) {
      const c = el("input", { type: "checkbox", value: f });
      c.checked = !node.features || node.features.indexOf(f) >= 0;
      c.addEventListener("change", function () {
        const on = Array.from(list.querySelectorAll("input:checked")).map(function (i) { return i.value; });
        if (!on.length) { c.checked = true; toast("Deje al menos una variable", "error"); return; }
        node.features = on.length === all.length ? undefined : on;
        sum.textContent = title();
        schedule();
      });
      list.append(el("label", { class: "chip" }, [c, " " + f]));
    });
    det.append(sum, list);
    return det;
  }

  function render() {
    $("kn-tree").replaceChildren(renderNode(tree, function (n) { tree = n; }));
    window.AppHelp.apply($("kn-tree"));
  }

  // ------------------------------------------------------------------ análisis
  function schedule() { clearTimeout(timer); timer = setTimeout(analyze, 250); }
  function valueC() { return Math.pow(10, Number($("kn-C").value)); }
  function analyze() {
    const mine = ++turn;
    const finish = function () { document.body.dataset.knReady = String(mine); };
    $("kn-C-val").textContent = num(valueC(), 3);
    $("kn-eps-val").textContent = num(Number($("kn-eps").value), 3);
    const body = { tree: tree, data: $("kn-data").value, C: valueC(), eps: Number($("kn-eps").value), class_idx: Number($("kn-class").value || 0) };
    return apiFetch("/projects/" + window.APP.pid + "/kernels/analizar", { json: body }).then(function (r) {
      if (mine !== turn) return;
      $("kn-error").classList.add("d-none");
      show(r);
      finish();
    }).catch(function (e) {
      if (mine !== turn) return;
      $("kn-error").textContent = e.message;
      $("kn-error").classList.remove("d-none");
      finish();
    });
  }

  function chart(id, opts) {
    Highcharts.chart($(id), Object.assign({ credits: { enabled: false }, exporting: { enabled: false } }, opts));
  }
  function axis(text, over) { return Object.assign({ title: { text: text } }, over || {}); }

  function show(r) {
    const reg = r.tarea === "regresion", v = r.mercer.veredicto, gs = r.kkt.grupos.map(function (g) { return g.nombre; });
    $("kn-formula").textContent = r.formula;
    $("kn-note").textContent = r.nota || "Datos simulados con semilla fija.";
    $("kn-verdict").className = "p-3 mb-3 " + v.tono;
    $("kn-verdict").replaceChildren(el("strong", { text: v.titulo }), el("div", { class: "small", text: v.texto }));
    const g = $("kn-groups");
    g.replaceChildren();
    r.kkt.grupos.forEach(function (x, i) { g.append(el("span", { class: "me-3" }, [el("i", { class: "fa-solid fa-circle me-1", style: "color:" + COLORS[i] }), x.nombre + ": " + x.n])); });
    if (!r.kkt.convergio) g.append(el("div", { class: "text-danger", text: "El algoritmo llegó al máximo de iteraciones: la solución no es definitiva. Pruebe con un C menor." }));
    drawFit(r, reg, gs);
    theory(reg);
    const body = $("kn-conds").querySelector("tbody");
    body.replaceChildren();
    r.kkt.condiciones.forEach(function (c) {
      body.append(el("tr", {}, [el("td", { text: c.nombre }), el("td", { class: "kn-math", text: c.condicion }), el("td", { class: "text-end", text: sci(c.valor) }),
        el("td", { class: "text-end text-muted", text: sci(c.tolerancia) }), el("td", {}, [el("span", { class: "badge " + (c.ok ? "bg-success" : "bg-danger"), text: c.ok ? "cumple" : "no cumple" })])]));
    });
    $("kn-gap").textContent = "Primal " + num(r.kkt.primal, 6) + " · dual " + num(r.kkt.dual, 6) + " · brecha " + sci(r.kkt.brecha) + ". " +
      (v.convexo ? "El problema es convexo: cumplir las KKT equivale a estar en el óptimo global." : "El problema no es convexo: las KKT son necesarias, pero no garantizan el óptimo global.");
    drawMultipliers(r, reg, gs);
    const path = r.camino.map(function (p) { return num(p.C, 2); });
    chart("kn-path", { chart: { type: "column" }, title: { text: "Vectores de soporte al variar C" }, xAxis: axis("C", { categories: path }), yAxis: axis("Puntos", { min: 0 }),
      plotOptions: { column: { stacking: "normal" } }, series: [{ name: "Libres", color: COLORS[1], data: r.camino.map(function (p) { return p.libres; }) },
        { name: "Acotados", color: COLORS[2], data: r.camino.map(function (p) { return p.acotados; }) }] });
    drawMercer(r);
  }

  function byGroup(r, gs, make) {
    return gs.map(function (name, i) {
      return { type: "scatter", name: name, color: COLORS[i], marker: { symbol: "circle", radius: 4, lineWidth: 0.5, lineColor: "#fff" },
        data: r.puntos.grupo.map(function (g, j) { return g === i ? make(j) : null; }).filter(Boolean) };
    });
  }

  function drawFit(r, reg, gs) {
    const p = r.puntos;
    if (r.curva) {
      const line = r.curva.x.map(function (x, i) { return [x, r.curva.f[i]]; });
      const tube = r.curva.x.map(function (x, i) { return [x, r.curva.f[i] - r.eps, r.curva.f[i] + r.eps]; });
      const pts = byGroup(r, gs, function (j) { return [p.x[j][0], p.y[j]]; }).map(function (s) { s.zIndex = 2; return s; });
      chart("kn-fit", { title: { text: "Función f(x) y tubo de ancho ε" }, xAxis: axis("x1"), yAxis: axis("y"),
        series: [{ type: "arearange", name: "Tubo ±ε", data: tube, color: "#8CCFE6", fillOpacity: 0.45, lineWidth: 0, marker: { enabled: false }, enableMouseTracking: false, zIndex: 0 },
          { type: "line", name: "f(x)", data: line, color: "#121212", marker: { enabled: false }, zIndex: 1 }].concat(pts) });
    } else if (r.plano) {
      const t = r.plano.t, step = t[1] - t[0], cells = [];
      r.plano.f.forEach(function (row, i) { row.forEach(function (f, j) { cells.push([t[j], t[i], Math.max(-2, Math.min(2, f))]); }); });
      const pts = gs.map(function (name, i) {
        return { type: "scatter", name: name, color: COLORS[i], colorAxis: false, marker: { symbol: "circle" }, data: p.grupo.map(function (g, j) {
          return g !== i ? null : { x: p.x[j][0], y: p.x[j][1], marker: { symbol: p.y[j] > 0 ? "circle" : "triangle", radius: 5, fillColor: COLORS[i], lineWidth: 1, lineColor: "#121212" } };
        }).filter(Boolean) };
      });
      chart("kn-fit", { title: { text: "Valor de f(x): la frontera es f = 0" }, subtitle: { text: "Círculo: clase positiva · triángulo: clase negativa" },
        xAxis: axis("x1", { min: 0, max: 1 }), yAxis: axis("x2", { min: 0, max: 1, startOnTick: false, endOnTick: false }),
        colorAxis: { min: -2, max: 2, stops: [[0, "#E39A80"], [0.5, "#FFFFFF"], [1, "#6DBBD8"]], labels: { format: "{value}" } },
        series: [{ type: "heatmap", name: "f(x)", data: cells, colsize: step, rowsize: step, borderWidth: 0, showInLegend: false, enableMouseTracking: false }].concat(pts) });
    } else {
      chart("kn-fit", { title: { text: (reg ? "Real frente a estimado" : "Margen de cada punto") + " (" + r.variables.length + " variables)" },
        xAxis: axis(reg ? "Valor real" : "Punto"), yAxis: axis(reg ? "f(x)" : "y · f(x)"),
        series: byGroup(r, gs, function (j) { return reg ? [p.y[j], p.f[j]] : [j, p.r[j]]; }) });
    }
  }

  function drawMultipliers(r, reg, gs) {
    const p = r.puntos, marks = reg ? [[-r.eps, "−ε"], [r.eps, "ε"]] : [[1, "1"]];
    chart("kn-mult", { title: { text: "Holgura complementaria" }, subtitle: { text: reg ? "α es 0 dentro del tubo, intermedio en el borde y C fuera" : "α es 0 fuera del margen, intermedio en el borde y C dentro" },
      xAxis: axis(reg ? "Residuo r = y − f(x)" : "Margen y · f(x)", { plotLines: marks.map(function (m) { return { value: m[0], color: "#606060", dashStyle: "Dash", width: 1, label: { text: m[1] } }; }) }),
      yAxis: axis("Multiplicador α", { min: 0, max: r.C * 1.05, endOnTick: false, plotLines: [{ value: r.C, color: COLORS[2], dashStyle: "Dot", width: 1, label: { text: "C" } }] }),
      series: byGroup(r, gs, function (j) { return [p.r[j], p.alfa[j]]; }) });
  }

  function drawMercer(r) {
    const m = r.mercer.numerico;
    $("kn-why").replaceChildren(...r.mercer.razones.map(function (t) { return el("li", { text: t }); }));
    $("kn-num").replaceChildren(el("div", { text: "Menor valor propio: " + sci(m.min) + (m.negativos ? " (" + m.negativos + " negativos)" : "") }),
      el("div", { text: "Tras centrar la matriz: " + sci(m.min_centrada) }), el("div", { text: "Rango numérico: " + m.rango + " de " + m.n }),
      el("div", { class: "text-muted mt-1", text: "La prueba numérica puede descartar un kernel, pero no demostrar que sea válido." }));
    const top = Math.max(Math.abs(m.max), Math.abs(m.min), 1e-300);
    chart("kn-spec", { title: { text: "Valores propios" }, subtitle: { text: "Escala logarítmica, relativos al mayor · rojo: negativos" }, legend: { enabled: false }, xAxis: axis("Orden"),
      yAxis: axis("log₁₀ |λ / λmáx|", { max: 0 }), tooltip: { headerFormat: "", pointFormat: "λ = {point.raw}" },
      series: [{ type: "scatter", name: "λ", marker: { radius: 2.5, symbol: "circle" }, data: m.espectro.map(function (v, i) {
        return { x: i + 1, y: Math.max(-18, Math.log10(Math.max(Math.abs(v) / top, 1e-18))), color: v < -m.tolerancia ? "#D93025" : "#0098CD", raw: sci(v) };
      }) }] });
    const cells = [];
    let lo = Infinity, hi = -Infinity;
    r.gram.forEach(function (row, i) { row.forEach(function (v, j) { cells.push([j, i, v]); lo = Math.min(lo, v); hi = Math.max(hi, v); }); });
    chart("kn-gram", { chart: { type: "heatmap" }, title: { text: "Matriz de Gram" }, subtitle: { text: r.curva ? "Puntos ordenados por x1" : "Puntos ordenados por y" },
      xAxis: axis(null, { labels: { enabled: false }, tickLength: 0 }), yAxis: axis(null, { labels: { enabled: false }, reversed: true, gridLineWidth: 0 }),
      colorAxis: { min: lo, max: hi > lo ? hi : lo + 1, minColor: "#F4F4F4", maxColor: "#005A78" }, series: [{ name: "K", data: cells, borderWidth: 0 }] });
  }

  function theory(reg) {
    const items = reg ? [
      ["Primal", "mín ½‖w‖² + C Σ(ξᵢ + ξᵢ*), con |yᵢ − f(xᵢ)| ≤ ε + ξᵢ y ξᵢ ≥ 0"],
      ["Dual", "máx −½ βᵀKβ − ε Σ|βᵢ| + yᵀβ, con Σβᵢ = 0 y |βᵢ| ≤ C, donde β = α − α*"],
      ["Estacionariedad", "w = Σ βᵢ φ(xᵢ), Σ βᵢ = 0 y ηᵢ = C − αᵢ"],
      ["Solución", "f(x) = Σ βᵢ K(xᵢ, x) + b"],
      ["Holgura complementaria", "αᵢ(ε + ξᵢ − |rᵢ|) = 0 y (C − αᵢ) ξᵢ = 0"]] : [
      ["Primal", "mín ½‖w‖² + C Σξᵢ, con yᵢ f(xᵢ) ≥ 1 − ξᵢ y ξᵢ ≥ 0"],
      ["Dual", "máx Σαᵢ − ½ Σ αᵢαⱼyᵢyⱼK(xᵢ, xⱼ), con Σ αᵢyᵢ = 0 y 0 ≤ αᵢ ≤ C"],
      ["Estacionariedad", "w = Σ αᵢyᵢ φ(xᵢ), Σ αᵢyᵢ = 0 y ηᵢ = C − αᵢ"],
      ["Solución", "f(x) = Σ αᵢyᵢ K(xᵢ, x) + b"],
      ["Holgura complementaria", "αᵢ(1 − ξᵢ − yᵢ f(xᵢ)) = 0 y (C − αᵢ) ξᵢ = 0"]];
    const dl = el("dl", { class: "mb-0" });
    items.forEach(function (i) { dl.append(el("dt", { text: i[0] }), el("dd", { class: "kn-math", text: i[1] })); });
    $("kn-theory").replaceChildren(dl);
  }

  // ------------------------------------------------------------------ ejemplos y guardados
  const PRESETS = {
    "RBF": function () { return leaf("rbf", { gamma: 10 }); },
    "RBF + lineal": function () { return { op: "sum", weights: [1, 0.5], children: [leaf("rbf", { gamma: 10 }), leaf("linear")] }; },
    "Triangular (propuesto)": function () { return leaf("triangle", { gamma: 0.5 }); },
    "Triangular × truncado (propuestos)": function () { return { op: "product", children: [leaf("triangle", { gamma: 0.8 }), leaf("truncated", { gamma: 1 })] }; },
    "Exponencial de un polinomio normalizado": function () { return { op: "exp", child: { op: "normalize", child: leaf("poly") } }; },
    "Sigmoide (no válido en general)": function () { return leaf("sigmoid", { gamma: 4, coef0: -1 }); }
  };

  function renderSpecs(list) {
    LAB.specs = list;
    const sel = $("kn-preset");
    sel.replaceChildren(el("option", { value: "", text: "Elija un ejemplo o un kernel guardado" }));
    const a = el("optgroup", { label: "Ejemplos" });
    Object.keys(PRESETS).forEach(function (k) { a.append(el("option", { value: "ejemplo-" + k, text: k })); });
    sel.append(a);
    const host = $("kn-specs");
    host.replaceChildren();
    if (!list.length) { host.append(el("div", { class: "small text-muted", text: "Los kernels guardados se pueden elegir en Modelado y en el pipeline." })); return; }
    const b = el("optgroup", { label: "Guardados" });
    sel.append(b);
    list.forEach(function (s) {
      b.append(el("option", { value: "guardado-" + s.id, text: s.name }));
      const drop = iconButton("btn-link text-danger p-0 ms-2", "fa-trash", "Eliminar " + s.name, function () {
        apiFetch("/projects/" + window.APP.pid + "/kernels/" + s.id + "/eliminar", { json: {} }).then(function (r) { renderSpecs(r.specs); toast("Kernel eliminado"); })
          .catch(function (e) { toast(e.message, "error"); });
      });
      host.append(el("div", { class: "small" }, [el("strong", { text: s.name }), " · ", el("span", { class: "kn-math", text: s.formula }),
        s.verdict === "sin" ? el("span", { class: "badge bg-warning text-dark ms-1", text: "sin garantía" }) : null, drop]));
    });
  }

  function load(t) { tree = JSON.parse(JSON.stringify(t)); cleanFeatures(tree); refresh(); }

  function onData() {
    const d = $("kn-data").value, task = d === "proyecto" ? LAB.project.task : LAB.examples[d].task;
    $("kn-eps-box").classList.toggle("d-none", task !== "regresion");
    $("kn-class-box").classList.toggle("d-none", !(d === "proyecto" && task === "clasificacion"));
    cleanFeatures(tree);
    refresh();
  }

  function init() {
    tree = PRESETS.RBF();
    renderSpecs(LAB.specs);
    $("kn-preset").addEventListener("change", function () {
      const v = $("kn-preset").value;
      const s = LAB.specs.find(function (x) { return "guardado-" + x.id === v; });
      if (s) { $("kn-name").value = s.name; load(s.tree); }
      else if (PRESETS[v.replace("ejemplo-", "")]) load(PRESETS[v.replace("ejemplo-", "")]());
    });
    $("kn-data").addEventListener("change", onData);
    ["kn-C", "kn-eps"].forEach(function (id) { $(id).addEventListener("input", schedule); });
    $("kn-class").addEventListener("change", schedule);
    $("kn-save").addEventListener("submit", function (e) {
      e.preventDefault();
      apiFetch("/projects/" + window.APP.pid + "/kernels/guardar", { json: { name: $("kn-name").value, tree: tree } }).then(function (r) {
        renderSpecs(r.specs);
        toast("Kernel «" + r.spec.name + "» guardado");
      }).catch(function (err) { toast(err.message, "error"); });
    });
    document.querySelectorAll("[data-use]").forEach(function (b) {
      b.addEventListener("click", function () { load(leaf(b.dataset.use)); window.scrollTo({ top: 0, behavior: "smooth" }); });
    });
    onData();
  }

  return { init: init };
})();
