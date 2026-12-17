// Prize Wall: sorting, search, set filter and trend range for the server-rendered table.
(function () {
  "use strict";
  var table = document.getElementById("cards");
  if (!table) return;
  var tbody = table.tBodies[0];
  var rows = Array.prototype.slice.call(tbody.rows);
  var q = document.getElementById("q");
  var setSel = document.getElementById("set");
  var shown = document.getElementById("shown");
  var state = { key: "est", dir: -1 };

  function val(row, key) {
    var v = row.getAttribute("data-" + key);
    if (key === "name" || key === "set") return v || "";
    return v === "" || v === null ? null : parseFloat(v);
  }

  function sortRows() {
    var key = state.key, dir = state.dir;
    rows.sort(function (a, b) {
      var x = val(a, key), y = val(b, key);
      // Rows with no data always go last, whichever way we sort.
      if (x === null && y === null) return val(a, "name") < val(b, "name") ? -1 : 1;
      if (x === null) return 1;
      if (y === null) return -1;
      if (x < y) return -dir;
      if (x > y) return dir;
      return val(a, "name") < val(b, "name") ? -1 : 1;
    });
    rows.forEach(function (r) { tbody.appendChild(r); });
    Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th) {
      if (th.getAttribute("data-sort") === key) {
        th.setAttribute("aria-sort", dir > 0 ? "ascending" : "descending");
      } else if (th.hasAttribute("data-sort")) {
        th.removeAttribute("aria-sort");
      }
    });
  }

  function filterRows() {
    var term = (q.value || "").trim().toLowerCase();
    var set = setSel.value;
    // "@available" = the latest sets, listed in the option's data-sets.
    var sets = set.charAt(0) === "@" ? (setSel.options[setSel.selectedIndex].getAttribute("data-sets") || "").split("|") : null;
    var n = 0;
    rows.forEach(function (r) {
      var ok = (!term || r.getAttribute("data-name").indexOf(term) !== -1) &&
               (!set || (sets ? sets.indexOf(r.getAttribute("data-set")) !== -1 : r.getAttribute("data-set") === set));
      r.hidden = !ok;
      if (ok) n++;
    });
    shown.textContent = n === rows.length ? "" : n + " of " + rows.length + " shown";
  }

  Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th) {
    var key = th.getAttribute("data-sort");
    if (!key) return;
    th.tabIndex = 0;
    function go() {
      if (state.key === key) state.dir = -state.dir;
      else { state.key = key; state.dir = (key === "name" || key === "setorder") ? 1 : -1; }
      sortRows();
    }
    th.addEventListener("click", go);
    th.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
  });

  q.addEventListener("input", filterRows);
  setSel.addEventListener("change", filterRows);

  Array.prototype.forEach.call(document.querySelectorAll("[data-range]"), function (btn) {
    btn.addEventListener("click", function () {
      table.className = "range-" + btn.getAttribute("data-range");
      Array.prototype.forEach.call(document.querySelectorAll("[data-range]"), function (b) {
        b.classList.toggle("on", b === btn);
      });
    });
  });

  sortRows();
  filterRows();
})();
