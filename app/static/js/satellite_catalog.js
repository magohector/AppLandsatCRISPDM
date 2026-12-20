/* Ventana «Gestionar listas» de la página Satélite: agrega, edita y elimina proveedores, productos y satélites. */
const SatelliteCatalog = (function () {
  "use strict";

  const LEVELS = ["provider", "product", "satellite"];
  const NAMES = { provider: "proveedor", product: "producto", satellite: "satélite" };
  const KEY_MAX = { provider: 20, product: 40, satellite: 20 };
  const picked = { provider: null, product: null, satellite: null };
  let form = null;            // {level, id} en edición; id null al agregar
  let onChange = function () {};

  function $(id) { return document.getElementById(id); }
  function base() { return "/projects/" + window.APP.pid + "/satelital/catalogo"; }
  function byId(list, id) { return (list || []).find(function (x) { return x.id === id; }); }
  function items(level) {
    const prov = byId(window.SAT.catalog.providers, picked.provider);
    if (level === "provider") return window.SAT.catalog.providers;
    if (level === "product") return prov ? prov.products : [];
    const prod = prov && byId(prov.products, picked.product);
    return prod ? prod.satellites : [];
  }
  function current(level) { return byId(items(level), picked[level]); }

  function render() {
    LEVELS.forEach(function (level) {
      const list = items(level);
      if (!current(level)) picked[level] = list.length ? list[0].id : null;
      const host = $("cat-list-" + level);
      host.replaceChildren();
      if (!list.length) {
        const empty = document.createElement("div");
        empty.className = "text-muted small p-2";
        empty.textContent = "Sin elementos";
        host.append(empty);
      }
      list.forEach(function (it) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "list-group-item list-group-item-action" + (it.id === picked[level] ? " active" : "");
        b.dataset.catKey = it.key;
        b.title = it.key;
        b.textContent = it.label;
        b.addEventListener("click", function () { picked[level] = it.id; closeForm(); render(); });
        host.append(b);
      });
      const col = document.querySelector('[data-cat-level="' + level + '"]');
      col.querySelector('[data-cat-act="edit"]').disabled = col.querySelector('[data-cat-act="delete"]').disabled = !list.length;
      const up = LEVELS[LEVELS.indexOf(level) - 1];
      col.querySelector('[data-cat-act="add"]').disabled = !!up && !current(up);
    });
  }

  function closeForm() {
    form = null;
    $("cat-form").classList.add("d-none");
    $("cat-confirm").classList.add("d-none");
  }

  function openForm(level, item) {
    closeForm();
    form = { level: level, id: item ? item.id : null };
    $("cat-form-title").textContent = (item ? "Editar " : "Agregar ") + NAMES[level];
    document.querySelectorAll("#cat-form [data-cat-for]").forEach(function (n) { n.classList.toggle("d-none", n.dataset.catFor !== level); });
    const it = item || {};
    $("cat-key").value = it.key || "";
    $("cat-key").disabled = !!item;
    $("cat-key").maxLength = KEY_MAX[level];
    $("cat-label").value = it.label || "";
    $("cat-url").value = it.stac_url || "";
    $("cat-auth").value = it.auth || "none";
    $("cat-collection").value = it.collection || "";
    $("cat-cloud").checked = !!it.cloud_filter;
    $("cat-nodates").checked = !!it.ignore_dates;
    $("cat-bands").value = (it.bands || []).map(function (b) {
      return ((it.default_bands || []).indexOf(b[0]) >= 0 ? "*" : "") + b[0] + " = " + b[1];
    }).join("\n");
    $("cat-platforms").value = (it.platforms || []).join(", ");
    $("cat-form").classList.remove("d-none");
    $(item ? "cat-label" : "cat-key").focus();
  }

  function apply(r, msg) {
    onChange(r);
    closeForm();
    render();
    toast(msg);
  }

  function save(ev) {
    ev.preventDefault();
    if (!form) return;
    const level = form.level, id = form.id;
    const up = LEVELS[LEVELS.indexOf(level) - 1];
    const body = { key: $("cat-key").value.trim(), label: $("cat-label").value, parent_id: up ? picked[up] : null };
    if (level === "provider") { body.stac_url = $("cat-url").value.trim(); body.auth = $("cat-auth").value; }
    if (level === "product") {
      body.collection = $("cat-collection").value;
      body.bands = $("cat-bands").value;
      body.cloud_filter = $("cat-cloud").checked;
      body.ignore_dates = $("cat-nodates").checked;
    }
    if (level === "satellite") body.platforms = $("cat-platforms").value;
    apiFetch(base() + "/" + level + (id ? "/" + id : ""), { method: id ? "PUT" : "POST", json: body }).then(function (r) {
      picked[level] = r.id;
      apply(r, "Se guardó el " + NAMES[level]);
    }).catch(function (e) { toast(e.message, "error"); });
  }

  function askDelete(level) {
    closeForm();
    const it = current(level);
    if (!it) return;
    const inner = level === "provider" ? it.products.length + " producto(s) y sus satélites" : level === "product" ? it.satellites.length + " satélite(s)" : "";
    $("cat-confirm-text").textContent = "¿Eliminar el " + NAMES[level] + " «" + it.label + "»" + (inner ? " con " + inner : "") + "? Las escenas ya descargadas se conservan.";
    $("cat-delete").onclick = function () {
      apiFetch(base() + "/" + level + "/" + it.id, { method: "DELETE" }).then(function (r) {
        picked[level] = null;
        apply(r, "Se eliminó «" + r.label + "»");
      }).catch(function (e) { toast(e.message, "error"); });
    };
    $("cat-confirm").classList.remove("d-none");
  }

  function init(changed) {
    onChange = changed;
    document.querySelectorAll("[data-cat-level]").forEach(function (col) {
      const level = col.dataset.catLevel;
      col.querySelector('[data-cat-act="add"]').addEventListener("click", function () { openForm(level, null); });
      col.querySelector('[data-cat-act="edit"]').addEventListener("click", function () { if (current(level)) openForm(level, current(level)); });
      col.querySelector('[data-cat-act="delete"]').addEventListener("click", function () { askDelete(level); });
    });
    $("cat-form").addEventListener("submit", save);
    $("cat-cancel").addEventListener("click", closeForm);
    $("cat-keep").addEventListener("click", closeForm);
    $("cat-restore").addEventListener("click", function () {
      apiFetch(base() + "/restaurar", { json: {} }).then(function (r) {
        apply(r, r.added ? "Se agregaron " + r.added + " elementos de la base por defecto" : "La base por defecto ya está completa");
      }).catch(function (e) { toast(e.message, "error"); });
    });
    $("cat-modal").addEventListener("show.bs.modal", function () {
      const prov = window.SAT.catalog.providers.find(function (p) { return p.key === $("sat-provider").value; });
      const prod = prov && prov.products.find(function (p) { return p.key === $("sat-product").value; });
      const sat = prod && prod.satellites.find(function (x) { return x.key === $("sat-satellite").value; });
      picked.provider = prov ? prov.id : null;
      picked.product = prod ? prod.id : null;
      picked.satellite = sat ? sat.id : null;
      closeForm();
      render();
    });
  }

  return { init: init };
})();
