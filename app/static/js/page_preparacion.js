/* Fase 3 Preparación: grupos de variables, discretización (clasificación), versiones y activación. */
const PagePreparacion = (function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  /* Estado del interruptor de grupo: marcado, sin marcar o mixto (indeterminate). */
  function syncToggle(toggle) {
    const members = Array.from(document.querySelectorAll("input[data-group='" + toggle.dataset.groupToggle + "']"));
    const on = members.filter(function (m) { return m.checked; }).length;
    toggle.checked = members.length > 0 && on === members.length;
    toggle.indeterminate = on > 0 && on < members.length;
  }

  function bindGroups() {
    document.querySelectorAll("[data-group-toggle]").forEach(function (toggle) {
      toggle.addEventListener("change", function () {
        document.querySelectorAll("input[data-group='" + toggle.dataset.groupToggle + "']").forEach(function (m) {
          m.checked = toggle.checked;
        });
        syncToggle(toggle);
      });
      syncToggle(toggle);
    });
    document.querySelectorAll("input[data-group]").forEach(function (m) {
      m.addEventListener("change", function () {
        const toggle = document.querySelector("[data-group-toggle='" + m.dataset.group + "']");
        if (toggle) syncToggle(toggle);
      });
    });
  }

  function selectedFeatures(form) {
    return Array.from(form.querySelectorAll("input[name=feature_cols]:checked")).map(function (c) { return c.value; });
  }

  function discretizeFields() {
    if (!$("d-n")) return null;
    return {
      n_classes: Number($("d-n").value),
      discretize_strategy: $("d-strategy").value,
      stratify: $("d-stratify").checked,
    };
  }

  function showWarnings(list) {
    const box = $("d-warnings");
    box.innerHTML = "";
    (list || []).forEach(function (w) {
      const div = document.createElement("div");
      div.className = "alert alert-warning py-2 small";
      div.textContent = w;
      box.appendChild(div);
    });
  }

  /* Vista previa de la discretización: histograma con bordes, conteos por clase y tabla. */
  function preview(form) {
    const body = {
      feature_cols: selectedFeatures(form),
      null_strategy: form.null_strategy.value,
      outlier_strategy: form.outlier_strategy.value,
      n_classes: Number($("d-n").value),
      discretize_strategy: $("d-strategy").value,
    };
    const btn = $("d-preview");
    btn.disabled = true;
    apiFetch("/api/projects/" + window.APP.pid + "/prep/discretize-preview", { json: body }).then(function (d) {
      showWarnings(d.warnings);
      const labels = d.labels || [];
      const colors = d.colors || [];
      if (d.hist) ChartsClf.histEdges("chart-d-hist", d.hist, d.edges || []);
      ChartsClf.counts("chart-d-counts", { labels: labels, counts: d.counts || [], colors: colors });
      const tbody = document.querySelector("#d-table tbody");
      tbody.innerHTML = "";
      labels.forEach(function (label, i) {
        const tr = document.createElement("tr");
        const cells = [
          String(i + 1),
          fmt((d.edges || [])[i], 1),
          fmt((d.edges || [])[i + 1], 1),
          label,
          String((d.counts || [])[i] !== undefined ? d.counts[i] : ""),
          fmt((d.percents || [])[i], 1),
        ];
        cells.forEach(function (text, j) {
          const td = document.createElement("td");
          if (j >= 4) td.className = "text-end";
          td.textContent = text;
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
    }).catch(function (err) {
      toast(err.message, "error");
    }).finally(function () { btn.disabled = false; });
  }

  function init() {
    const pid = window.APP.pid;
    const form = $("form-prep");
    if (!form) return;
    bindGroups();

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const body = Object.assign({
        feature_cols: selectedFeatures(form),
        null_strategy: form.null_strategy.value,
        outlier_strategy: form.outlier_strategy.value,
        scaler_name: form.scaler_name.value,
        test_size: Number(form.test_size.value),
        random_state: Number(form.random_state.value),
      }, discretizeFields() || {});
      if (!body.feature_cols.length) { toast("Seleccione al menos una variable predictora", "error"); return; }
      const btn = form.querySelector("button[type=submit]");
      btn.disabled = true;
      apiFetch("/projects/" + pid + "/preparacion", { json: body }).then(function (r) {
        const box = $("prep-result");
        let text = "Versión v" + r.version + ": " + r.n_before + " → " + r.n_after +
          " filas · train " + r.n_train + " / test " + r.n_test +
          " · nulos eliminados " + r.n_null_removed + " · outliers eliminados " + r.n_outliers_removed;
        if (r.labels) text += " · Clases: " + r.labels.join(", ");
        box.innerHTML = "";
        const div = document.createElement("div");
        div.className = "alert alert-success mb-0";
        div.textContent = text;
        box.appendChild(div);
        toast("Preparación v" + r.version + " creada");
        setTimeout(function () { location.reload(); }, 1200);
      }).catch(function (err) {
        toast(err.message, "error");
        btn.disabled = false;
      });
    });

    if ($("d-preview")) $("d-preview").addEventListener("click", function () { preview(form); });

    document.querySelectorAll("[data-activate]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        apiFetch("/projects/" + pid + "/preparacion/" + btn.dataset.activate + "/activate", { json: {} })
          .then(function () { location.reload(); })
          .catch(function (err) { toast(err.message, "error"); });
      });
    });
  }

  return { init: init };
})();
