// Keeps two things from going stale: the footer year, and the Germany real
// estate figures, which change with every weekly retrain of that model.
// The HTML carries real values too, so without JavaScript, or when the API
// doesn't answer, the page simply shows the last ones written into it.
//
//   <span data-live="year">2026</span>       every footer
//   ±<span data-live="error">16</span>%      see FIGURES below for the names
(function () {
  function fill(name, text) {
    var els = document.querySelectorAll('[data-live="' + name + '"]');
    for (var i = 0; i < els.length; i++) els[i].textContent = text;
  }

  fill("year", String(new Date().getFullYear()));

  if (!document.querySelector('[data-live]:not([data-live="year"])')) return;

  function percent(value) {
    if (!(value >= 3 && value <= 50)) throw new Error("implausible error figure");
    return String(Math.round(value));
  }

  var FIGURES = {
    error: function (m) { return percent(m.metrics.holdout.median_ape_pct); },
    "error-city": function (m) { return percent(m.metrics.holdout_city_only_no_details.median_ape_pct); },
    "error-mean": function (m) { return percent(m.metrics.holdout.mape_pct); },
    listings: function (m) {
      if (!(m.n_rows_total >= 1000)) throw new Error("implausible listing count");
      return (Math.floor(m.n_rows_total / 100) * 100).toLocaleString("en-US") + "+";
    },
    cities: function (m) {
      if (!(m.cities.length >= 1)) throw new Error("no cities");
      return String(m.cities.length);
    },
    date: function (m) {
      var d = new Date(m.trained_at);
      if (isNaN(d)) throw new Error("no training date");
      return d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
    }
  };

  fetch("https://germany-real-estate.oganbayril.com/model")
    .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then(function (m) {
      // work all of them out first: either every figure is from this model or none is
      var values = {};
      for (var name in FIGURES) values[name] = FIGURES[name](m);
      for (name in values) fill(name, values[name]);
    })
    .catch(function () { /* keep what the page came with */ });
})();
