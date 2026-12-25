/* AlphaDev Console frontend (vanilla JS, dependency-free, read-only).
 * Renders /api/view-model with explicit loading/empty/error/stale/UNKNOWN/NOT_RUN/DISCONNECTED states.
 * All text is inserted with textContent/createTextNode; no HTML string injection is used.
 */
(function () {
  "use strict";

  var THEME_KEY = "alphadev-console-theme";
  var SCREEN_META = {
    overview: {
      label: "Overview",
      subtitle: "Projects, engineering quality & health, service connectivity, agent execution, acceptance, blockers, coverage and governance summary."
    },
    code: {
      label: "Code",
      subtitle: "Repositories & commits, contracts registry, SQL schema/migrations/drift, architecture & SOLID findings, coverage and CI/MR evidence."
    },
    agents: {
      label: "Agents",
      subtitle: "Persistent agents, roles/teams, current tasks, contracts/canons, Git/SHA, context continuity, violations and quality links."
    },
    models: {
      label: "Models",
      subtitle: "Provider/model/version/reasoning profile, roles, task classes, tokens/cache/reasoning, actual cost vs UNKNOWN, outcomes and evidence-bound comparisons."
    }
  };
  var appState = {
    viewModel: null,
    screen: "overview",
    lastFocus: null,
    sourceLinksEnabled: false
  };

  // ---------------------------------------------------------------------
  // safe DOM helpers (no HTML string injection)
  // ---------------------------------------------------------------------

  function safeUrl(raw) {
    if (typeof raw !== "string") {
      return null;
    }
    var trimmed = raw.trim();
    if (!/^https?:\/\//i.test(trimmed)) {
      return null;
    }
    try {
      var parsed = new URL(trimmed);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (err) {
      return null;
    }
    return null;
  }

  function sourceHref(rawPath, line) {
    if (typeof rawPath !== "string" || !rawPath || appState.sourceLinksEnabled !== true) {
      return null;
    }
    var trimmed = rawPath.trim();
    if (!trimmed || /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed) || trimmed.charAt(0) === "/" || trimmed.indexOf("\\") >= 0 || trimmed.indexOf("..") >= 0) {
      return null;
    }
    var target = "/api/source?path=" + encodeURIComponent(trimmed);
    if (typeof line === "number" && line >= 0) {
      target += "#L" + String(line);
    }
    return target;
  }

  function setAttr(node, key, value) {
    if (value === null || value === undefined || value === false) {
      return;
    }
    if (key === "class") {
      node.className = String(value);
      return;
    }
    if (key === "text") {
      node.textContent = String(value);
      return;
    }
    if (key === "dataset") {
      Object.keys(value).forEach(function (dataKey) {
        if (/^[a-zA-Z0-9_-]+$/.test(dataKey)) {
          node.dataset[dataKey] = String(value[dataKey]);
        }
      });
      return;
    }
    if (key === "on") {
      Object.keys(value).forEach(function (eventName) {
        if (typeof value[eventName] === "function") {
          node.addEventListener(eventName, value[eventName]);
        }
      });
      return;
    }
    if (key === "href") {
      var href = safeUrl(value);
      if (!href && typeof value === "string" && value.indexOf("/api/source?path=") === 0) {
        href = value;
      }
      if (href) {
        node.setAttribute("href", href);
        node.setAttribute("rel", "noopener noreferrer");
        if (safeUrl(value)) {
          node.setAttribute("target", "_blank");
        }
      }
      return;
    }
    if (/^on/i.test(key)) {
      return;
    }
    if (value === true) {
      node.setAttribute(key, "");
      return;
    }
    node.setAttribute(key, String(value));
  }

  function appendChildren(node, children) {
    if (children === null || children === undefined || children === false) {
      return;
    }
    if (Array.isArray(children)) {
      children.forEach(function (child) {
        appendChildren(node, child);
      });
      return;
    }
    if (typeof children === "string" || typeof children === "number" || typeof children === "boolean") {
      node.appendChild(document.createTextNode(String(children)));
      return;
    }
    if (children instanceof Node) {
      node.appendChild(children);
    }
  }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        setAttr(node, key, attrs[key]);
      });
    }
    appendChildren(node, children);
    return node;
  }

  function clear(node) {
    if (node) {
      node.replaceChildren();
    }
  }

  function formatCell(value) {
    if (value === null || value === undefined || value === "") {
      return el("span", { class: "cell-missing", text: "UNKNOWN" });
    }
    if (typeof value === "boolean") {
      return el("span", { class: "mono", text: value ? "true" : "false" });
    }
    if (typeof value === "object") {
      return el("span", { class: "cell-muted mono", text: JSON.stringify(value) });
    }
    return document.createTextNode(String(value));
  }

  function slashCell(left, right) {
    return el("span", {}, [
      left === null || left === undefined || left === "" ? el("span", { class: "cell-missing", text: "UNKNOWN" }) : String(left),
      " / ",
      right === null || right === undefined || right === "" ? el("span", { class: "cell-missing", text: "UNKNOWN" }) : String(right)
    ]);
  }

  // ---------------------------------------------------------------------
  // statuses and badges
  // ---------------------------------------------------------------------

  function statusTone(status) {
    var value = String(status || "UNKNOWN").toUpperCase();
    if (value === "OK" || value === "VALUE" || value === "PASS" || value === "CURRENT" || value === "VERIFIED" || value === "PRESENT" || value === "ACCEPT" || value === "COMPARABLE" || value === "DECLARED" || value === "CLEAN" || value === "SUFFICIENT_EVIDENCE" || value === "READY") {
      return "ok";
    }
    if (value === "PARTIAL" || value === "STALE" || value === "BLOCKED" || value === "NOT_RUN" || value === "NOT_APPLICABLE" || value === "HISTORICAL" || value === "INSUFFICIENT_EVIDENCE" || value === "REWORK" || value === "REVIEW_REQUIRED" || value === "BASELINED" || value === "DEGRADED" || value === "WRONG_SHA") {
      return "warn";
    }
    if (value === "FAIL" || value === "INVALID" || value === "REJECT" || value === "ERROR" || value === "MISMATCH" || value === "NOT_QUALIFIED" || value === "MISSING" || value === "DIRTY" || value === "ERROR_EXIT") {
      return "danger";
    }
    if (value === "DISCONNECTED") {
      return "disconnected";
    }
    if (value === "LOADING") {
      return "info";
    }
    return "muted";
  }

  function badge(status) {
    var label = status === null || status === undefined || status === "" ? "UNKNOWN" : String(status);
    return el("span", { class: "badge status-" + statusTone(label), text: label });
  }

  // ---------------------------------------------------------------------
  // theme (persisted in localStorage)
  // ---------------------------------------------------------------------

  function readStoredTheme() {
    try {
      var value = window.localStorage.getItem(THEME_KEY);
      return value === "dark" || value === "light" ? value : null;
    } catch (err) {
      return null;
    }
  }

  function storeTheme(theme) {
    try {
      window.localStorage.setItem(THEME_KEY, theme);
    } catch (err) {
      // localStorage may be unavailable; theme still applies for this session.
    }
  }

  function applyTheme(theme) {
    var next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    var toggle = document.getElementById("theme-toggle");
    if (toggle) {
      toggle.setAttribute("aria-pressed", next === "dark" ? "true" : "false");
      toggle.setAttribute("aria-label", next === "dark" ? "Switch to light mode" : "Switch to dark mode");
      var label = toggle.querySelector(".theme-label");
      if (label) {
        label.textContent = next === "dark" ? "Light mode" : "Dark mode";
      }
    }
  }

  function initTheme() {
    var stored = readStoredTheme();
    var prefersDark = false;
    try {
      prefersDark = Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    } catch (err) {
      prefersDark = false;
    }
    applyTheme(stored || (prefersDark ? "dark" : "light"));
    var toggle = document.getElementById("theme-toggle");
    if (toggle) {
      toggle.addEventListener("click", function () {
        var current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
        var next = current === "dark" ? "light" : "dark";
        applyTheme(next);
        storeTheme(next);
      });
    }
  }

  // ---------------------------------------------------------------------
  // app state and navigation
  // ---------------------------------------------------------------------

  function showAppState(message, kind) {
    var box = document.getElementById("app-state");
    if (!box) {
      return;
    }
    clear(box);
    box.hidden = false;
    box.className = "app-state" + (kind === "error" ? " state-error" : (kind === "loading" ? "" : " state-muted"));
    box.setAttribute("role", kind === "error" ? "alert" : "status");
    if (kind === "loading") {
      box.appendChild(el("span", { class: "loading-bar", "aria-hidden": "true" }));
    }
    box.appendChild(el("span", { text: message }));
    if (kind === "error") {
      box.appendChild(el("button", {
        type: "button",
        class: "btn btn-xs",
        text: "Retry",
        on: { click: function () { loadViewModel(); } }
      }));
    }
  }

  function hideAppState() {
    var box = document.getElementById("app-state");
    if (box) {
      box.hidden = true;
      clear(box);
    }
  }

  function screenFromHash() {
    var raw = String(window.location.hash || "").replace(/^#/, "").toLowerCase();
    return SCREEN_META[raw] ? raw : "overview";
  }

  function setScreen(screen, updateHash) {
    if (!SCREEN_META[screen]) {
      screen = "overview";
    }
    appState.screen = screen;
    if (updateHash && window.location.hash !== "#" + screen) {
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, "", "#" + screen);
      } else {
        window.location.hash = screen;
      }
    }
    document.querySelectorAll("[data-screen]").forEach(function (link) {
      if (link.getAttribute("data-screen") === screen) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });
    renderScreen();
  }

  function initNavigation() {
    document.querySelectorAll("[data-screen]").forEach(function (link) {
      link.addEventListener("click", function (event) {
        event.preventDefault();
        setScreen(link.getAttribute("data-screen"), true);
      });
    });
    window.addEventListener("hashchange", function () {
      setScreen(screenFromHash(), false);
    });
    setScreen(screenFromHash(), false);
  }

  // ---------------------------------------------------------------------
  // shared renderers
  // ---------------------------------------------------------------------

  function emptyState(message, state) {
    return el("div", { class: "empty-state", role: "status" }, [
      badge(state || "UNKNOWN"),
      el("span", { text: message || "No data supplied." })
    ]);
  }

  function notesList(notes) {
    if (!Array.isArray(notes) || notes.length === 0) {
      return null;
    }
    return el("ul", { class: "notes-list" }, notes.map(function (note) {
      return el("li", { text: String(note) });
    }));
  }

  function section(title, opts, children) {
    var options = opts || {};
    var headerLeft = el("div", { class: "section-header-left" }, [
      el("h2", { class: "section-title", text: title }),
      options.state ? badge(options.state) : null,
      options.count ? el("span", { class: "section-count", text: options.count }) : null
    ]);
    var header = el("div", { class: "section-header" }, [headerLeft]);
    var body = [];
    if (options.subtitle) {
      body.push(el("p", { class: "section-subtitle", text: options.subtitle }));
    }
    body.push(children);
    if (options.notes) {
      body.push(notesList(options.notes));
    }
    return el("section", {
      class: "card" + (options.className ? " " + options.className : ""),
      id: options.id || null
    }, [
      header,
      el("div", { class: "section-body" }, body)
    ]);
  }

  function detailsDisclosure(title, state, content, open) {
    var summary = el("summary", {}, [
      el("span", { text: title }),
      state ? badge(state) : null
    ]);
    var details = el("details", { class: "disclosure" }, [
      summary,
      el("div", { class: "disclosure-body" }, content)
    ]);
    if (open) {
      details.setAttribute("open", "");
    }
    return details;
  }

  function metricCard(metric) {
    var status = metric && metric.status ? metric.status : "UNKNOWN";
    var valueText = metric && metric.display ? String(metric.display) : status;
    var isMissing = !metric || metric.value === null || metric.value === undefined ||
      ["UNKNOWN", "NOT_RUN", "DISCONNECTED", "INVALID", "NOT_APPLICABLE", "STALE", "BLOCKED"].indexOf(String(status)) >= 0;
    var top = el("div", { class: "metric-top" }, [
      el("span", { class: "metric-label", text: metric && metric.label ? metric.label : (metric && metric.id ? metric.id : "Metric") }),
      badge(status)
    ]);
    var valueNode = el("div", { class: "metric-value" + (isMissing ? " is-missing" : ""), text: valueText });
    var children = [top, valueNode];
    if (metric && Array.isArray(metric.notes) && metric.notes.length > 0) {
      children.push(el("ul", { class: "metric-notes" }, metric.notes.slice(0, 2).map(function (note) {
        return el("li", { text: String(note) });
      })));
    }
    children.push(el("div", { class: "metric-footer" }, [
      el("span", { class: "metric-id", text: metric && metric.id ? metric.id : "" }),
      el("button", {
        type: "button",
        class: "btn btn-xs",
        text: "Evidence",
        "aria-label": "Inspect evidence for " + (metric && metric.label ? metric.label : "metric"),
        on: {
          click: function () {
            openDrawer({
              title: metric && metric.label ? metric.label : "Metric",
              subtitle: metric ? metric.id + " · " + status : "",
              provenance: metric ? metric.provenance : null,
              drilldown: metric ? metric.drilldown : null,
              notes: metric ? metric.notes : []
            });
          }
        }
      })
    ]));
    return el("article", {
      class: "metric-card",
      dataset: { metricId: metric && metric.id ? metric.id : "" },
      "aria-label": (metric && metric.label ? metric.label : "metric") + ": " + valueText + " (" + status + ")"
    }, children);
  }

  function metricsGrid(metrics, emptyLabel, state) {
    if (!Array.isArray(metrics) || metrics.length === 0) {
      return emptyState((emptyLabel || "Metrics") + " not available in supplied snapshot.", state || "UNKNOWN");
    }
    return el("div", { class: "metrics-grid" }, metrics.map(metricCard));
  }

  function dataTable(columns, rows, opts) {
    var options = opts || {};
    if (!Array.isArray(rows) || rows.length === 0) {
      return emptyState(options.emptyLabel || "No rows provided by the supplied snapshot.", options.state || "UNKNOWN");
    }
    var headerCells = columns.map(function (column) {
      return el("th", { scope: "col", class: column.className || null, text: column.label });
    });
    var head = el("thead", {}, el("tr", {}, headerCells));
    var bodyRows = rows.map(function (row, rowIndex) {
      var cells = columns.map(function (column) {
        var raw;
        try {
          raw = column.render ? column.render(row, rowIndex) : row[column.key];
        } catch (err) {
          raw = "ERROR";
        }
        var content = raw instanceof Node ? raw : formatCell(raw);
        return el("td", { class: column.className || null }, content);
      });
      return el("tr", {}, cells);
    });
    var table = el("table", { class: "data-table" }, [
      options.caption ? el("caption", { class: "sr-only", text: options.caption }) : null,
      head,
      el("tbody", {}, bodyRows)
    ]);
    return el("div", { class: "table-wrap" }, table);
  }

  function statusCell(value) {
    if (value === null || value === undefined || value === "") {
      return badge("UNKNOWN");
    }
    return badge(value);
  }

  function inspectButton(row, title, detailBuilder) {
    return el("button", {
      type: "button",
      class: "btn btn-xs",
      text: "Inspect",
      "aria-label": "Inspect evidence for " + title,
      on: {
        click: function () {
          var extra = detailBuilder ? detailBuilder(row) : [];
          openDrawer({
            title: title,
            provenance: row ? row.provenance : null,
            drilldown: row ? row.drilldown : null,
            notes: Array.isArray(row && row.notes) ? row.notes : [],
            extra: extra
          });
        }
      }
    });
  }

  function freshnessText(freshness) {
    if (!freshness || typeof freshness !== "object") {
      return "UNKNOWN";
    }
    var status = freshness.status || "UNKNOWN";
    var parts = [status];
    if (freshness.age_seconds !== null && freshness.age_seconds !== undefined) {
      parts.push("age " + freshness.age_seconds + "s");
    }
    if (freshness.max_age_seconds !== null && freshness.max_age_seconds !== undefined) {
      parts.push("max " + freshness.max_age_seconds + "s");
    }
    return parts.join(" · ");
  }

  function kvList(pairs) {
    var dl = el("dl", { class: "kv-grid" });
    pairs.forEach(function (pair) {
      if (!pair || pair[1] === null || pair[1] === undefined || pair[1] === "") {
        return;
      }
      dl.appendChild(el("dt", { text: pair[0] }));
      dl.appendChild(el("dd", {}, pair[1] instanceof Node ? pair[1] : document.createTextNode(String(pair[1]))));
    });
    return dl;
  }

  function pillList(values, emptyText) {
    var list = Array.isArray(values) ? values.filter(function (item) {
      return item !== null && item !== undefined && item !== "";
    }) : [];
    if (list.length === 0) {
      return el("span", { class: "cell-missing", text: emptyText || "UNKNOWN" });
    }
    return el("span", { class: "provenance-inline" }, list.map(function (value) {
      return el("span", { class: "pill", text: typeof value === "object" ? JSON.stringify(value) : String(value) });
    }));
  }

  function referenceNode(ref) {
    var kind = ref && ref.kind ? String(ref.kind) : "record";
    var target = ref && ref.ref ? String(ref.ref) : "UNKNOWN";
    var meta = [];
    if (ref && ref.label) {
      meta.push(el("span", { class: "muted small", text: String(ref.label) }));
    }
    ["path", "rule", "contract_id", "canon_id", "artifact", "evidence_ref", "source_sha", "sha"].forEach(function (key) {
      if (ref && ref[key]) {
        meta.push(el("span", { class: "pill", text: key + "=" + ref[key] }));
      }
    });
    if (ref && ref.line !== null && ref.line !== undefined) {
      meta.push(el("span", { class: "pill", text: "line=" + ref.line }));
    }
    if (ref && ref.status) {
      meta.push(badge(ref.status));
    }
    var url = safeUrl(target);
    var sourceKinds = ["source_file", "contract", "canon", "rule", "artifact"];
    var relativeSource = ref && (ref.path || ref.ref) && sourceKinds.indexOf(kind) >= 0 && !url ? sourceHref(ref.path || ref.ref, ref.line) : null;
    var main;
    if (url) {
      main = el("a", { href: url, class: "mono", text: target });
    } else if (relativeSource) {
      main = el("a", { href: relativeSource, class: "mono source-link", text: target, title: "Open allowlisted repository source (read-only)" });
    } else {
      main = el("code", { text: target });
    }
    return el("li", {}, [
      badge(kind),
      el("div", { class: "ref-main" }, [main]),
      el("div", { class: "ref-meta" }, meta)
    ]);
  }

  function renderProvenanceSection(prov) {
    if (!prov || typeof prov !== "object") {
      return el("div", { class: "drawer-section" }, [
        el("h3", { text: "Provenance" }),
        el("p", { class: "drawer-empty", text: "No provenance supplied (UNKNOWN)." })
      ]);
    }
    return el("div", { class: "drawer-section" }, [
      el("h3", { text: "Provenance" }),
      kvList([
        ["Source IDs", pillList(prov.source_ids, "UNKNOWN")],
        ["Source paths", pillList(prov.source_paths, "UNKNOWN")],
        ["Evidence refs", pillList(prov.evidence_refs, "none recorded")],
        ["Source SHAs", pillList(prov.source_shas, "UNKNOWN")],
        ["Candidate SHAs", pillList(prov.candidate_shas, "UNKNOWN")],
        ["SHA status", badge(prov.sha_status || "UNKNOWN")],
        ["Observed at", prov.observed_at || "UNKNOWN"],
        ["Freshness", badge(prov.freshness ? prov.freshness.status : "UNKNOWN")],
        ["Freshness detail", freshnessText(prov.freshness)],
        ["Stale", prov.stale === null || prov.stale === undefined ? "UNKNOWN" : String(prov.stale)],
        ["Candidate match", prov.candidate_match === null || prov.candidate_match === undefined ? "UNKNOWN" : String(prov.candidate_match)],
        ["Content digests", pillList(prov.content_digests, "none")]
      ])
    ]);
  }

  function renderDrilldownSection(drilldown) {
    var sectionNode = el("div", { class: "drawer-section" }, [el("h3", { text: "Drill-down references" })]);
    if (!drilldown || typeof drilldown !== "object") {
      sectionNode.appendChild(el("p", { class: "drawer-empty", text: "No drill-down references supplied (UNKNOWN)." }));
      return sectionNode;
    }
    if (drilldown.summary) {
      sectionNode.appendChild(el("p", { class: "small muted", text: String(drilldown.summary) }));
    }
    var refs = Array.isArray(drilldown.references) ? drilldown.references : [];
    if (refs.length === 0) {
      sectionNode.appendChild(el("p", { class: "drawer-empty", text: "No references recorded." }));
      return sectionNode;
    }
    sectionNode.appendChild(el("ul", { class: "ref-list" }, refs.map(referenceNode)));
    return sectionNode;
  }

  function openDrawer(opts) {
    var drawer = document.getElementById("evidence-drawer");
    if (!drawer) {
      return;
    }
    appState.lastFocus = document.activeElement;
    var titleNode = document.getElementById("drawer-title");
    if (titleNode) {
      titleNode.textContent = opts.title || "Evidence";
    }
    var body = document.getElementById("drawer-body");
    clear(body);
    if (opts.subtitle) {
      body.appendChild(el("p", { class: "mono small muted", text: String(opts.subtitle) }));
    }
    if (Array.isArray(opts.extra)) {
      opts.extra.forEach(function (node) {
        if (node) {
          body.appendChild(node);
        }
      });
    }
    body.appendChild(renderProvenanceSection(opts.provenance));
    body.appendChild(renderDrilldownSection(opts.drilldown));
    if (Array.isArray(opts.notes) && opts.notes.length > 0) {
      var notesSection = el("div", { class: "drawer-section" }, [el("h3", { text: "Notes" })]);
      notesSection.appendChild(notesList(opts.notes));
      body.appendChild(notesSection);
    }
    if (typeof drawer.showModal === "function") {
      if (!drawer.open) {
        drawer.showModal();
      }
    } else {
      drawer.setAttribute("open", "");
    }
  }

  function closeDrawer() {
    var drawer = document.getElementById("evidence-drawer");
    if (!drawer) {
      return;
    }
    if (typeof drawer.close === "function" && drawer.open) {
      drawer.close();
    } else {
      drawer.removeAttribute("open");
    }
    if (appState.lastFocus && typeof appState.lastFocus.focus === "function") {
      try {
        appState.lastFocus.focus();
      } catch (err) {
        // ignore focus restoration failure
      }
    }
  }

  function initDrawer() {
    var drawer = document.getElementById("evidence-drawer");
    var closeButton = document.getElementById("drawer-close");
    if (closeButton) {
      closeButton.addEventListener("click", closeDrawer);
    }
    if (drawer) {
      drawer.addEventListener("click", function (event) {
        if (event.target === drawer) {
          closeDrawer();
        }
      });
      drawer.addEventListener("close", function () {
        if (appState.lastFocus && typeof appState.lastFocus.focus === "function") {
          try {
            appState.lastFocus.focus();
          } catch (err) {
            // ignore
          }
        }
      });
    }
  }

  function extraSection(title, nodes) {
    var children = [el("h3", { text: title })];
    (nodes || []).forEach(function (node) {
      if (node) {
        children.push(node);
      }
    });
    return el("div", { class: "drawer-section" }, children);
  }

  // ---------------------------------------------------------------------
  // block renderers
  // ---------------------------------------------------------------------

  function renderQualityBlock(quality, options) {
    var q = quality || {};
    var opts = options || {};
    var children = [];
    if (!q.state) {
      children.push(emptyState("Quality summary not supplied.", "UNKNOWN"));
      return section(opts.title || "Engineering quality (cross-cutting)", { state: "UNKNOWN" }, children);
    }
    children.push(el("p", { class: "section-subtitle", text: "Verdicts are separate from activity and resource usage; critical gates reject regardless of score." }));
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Verdicts" }), badge(q.state)]),
      metricsGrid(q.verdicts, "Quality verdicts", q.state)
    ]));
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Quality metrics Q01–Q15" })]),
      metricsGrid(q.metrics, "Quality metrics", q.state)
    ]));
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Critical gates" })]),
      metricsGrid(q.critical_gates, "Critical gates", q.state)
    ]));
    var receipts = Array.isArray(q.receipts) ? q.receipts : [];
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Quality receipts" }), el("span", { class: "section-count", text: String(receipts.length) })]),
      receipts.length === 0
        ? emptyState("No quality receipts supplied; quality state is " + (q.state || "NOT_RUN") + ".", q.state || "NOT_RUN")
        : dataTable([
            { label: "Task", render: function (row) { return row.task_id || "UNKNOWN"; } },
            { label: "Project", render: function (row) { return row.project_id || "UNKNOWN"; } },
            { label: "Verdicts", render: function (row) {
                return el("div", { class: "cell-stack" }, [
                  badge(row.overall_verdict || "UNKNOWN"),
                  el("span", { class: "small muted", text: "quality=" + (row.quality_verdict || "UNKNOWN") + " · resource=" + (row.resource_verdict || "UNKNOWN") })
                ]);
              } },
            { label: "Source SHA", className: "nowrap", render: function (row) { return el("code", { text: row.source_sha || "UNKNOWN" }); } },
            { label: "", render: function (row) {
                return inspectButton(row, "Quality receipt " + (row.task_id || "UNKNOWN"), function (item) {
                  return [extraSection("Receipt summary", [kvList([
                    ["Task", item.task_id],
                    ["Project", item.project_id],
                    ["First pass", item.first_pass === null || item.first_pass === undefined ? "UNKNOWN" : String(item.first_pass)],
                    ["Rework iterations", item.rework_iterations === null || item.rework_iterations === undefined ? "UNKNOWN" : String(item.rework_iterations)],
                    ["Context retention", item.context_retention === null || item.context_retention === undefined ? "UNKNOWN" : String(item.context_retention)],
                    ["Quality verdict", item.quality_verdict],
                    ["Resource verdict", item.resource_verdict],
                    ["Overall verdict", item.overall_verdict],
                    ["Reviewer", item.reviewer || "UNKNOWN"]
                  ])])];
                });
              } }
          ], receipts, { caption: "Quality receipts", emptyLabel: "No quality receipts supplied.", state: q.state })
    ]));
    if (Array.isArray(q.notes) && q.notes.length > 0) {
      children.push(notesList(q.notes));
    }
    return section(opts.title || "Engineering quality (cross-cutting)", {
      state: q.state,
      subtitle: "Quality First metrics Q01–Q15 and critical gates; fail-closed when evidence is NOT_RUN/UNKNOWN."
    }, children);
  }

  function inspectChips(row) {
    var chips = [];
    if (row && row.verification_status) {
      chips.push(el("span", { class: "pill", text: "validation=" + row.verification_status }));
    }
    if (row && row.candidate_match === false) {
      chips.push(badge("WRONG_SHA"));
    } else if (row && row.candidate_match === true) {
      chips.push(el("span", { class: "small muted", text: "candidate_match=true" }));
    }
    if (row && Array.isArray(row.flags) && row.flags.length > 0) {
      row.flags.slice(0, 4).forEach(function (flag) {
        chips.push(el("span", { class: "pill", text: String(flag) }));
      });
    }
    return el("div", { class: "ref-meta" }, chips);
  }

  function renderGovernanceSubblock(name, block) {
    var b = block || {};
    var state = b.state || "UNKNOWN";
    if (!b.state) {
      return emptyState(name.replace(/_/g, " ") + " not supplied.", "UNKNOWN");
    }
    var children = [];
    children.push(metricsGrid(b.measurements, name.replace(/_/g, " ") + " measurements", state));
    var items = Array.isArray(b.items) ? b.items : [];
    if (name === "canons") {
      children.push(dataTable([
        { label: "Canon ID", render: function (row) { return el("code", { text: row.canon_id || row.id }); } },
        { label: "Title / version", render: function (row) { return (row.title || "UNKNOWN") + (row.version ? " · " + row.version : ""); } },
        { label: "Type / validation", render: function (row) {
            return el("div", { class: "cell-stack" }, [
              el("span", { class: "small", text: row.contract_type || "UNKNOWN" }),
              badge(row.verification_status || "UNKNOWN")
            ]);
          } },
        { label: "Status", render: function (row) { return statusCell(row.status); } },
        { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
        { label: "SHA-256", className: "nowrap", render: function (row) { return el("code", { text: row.sha256 ? String(row.sha256).slice(0, 16) + "…" : "UNKNOWN" }); } },
        { label: "", render: function (row) {
            return inspectButton(row, "Canon " + (row.canon_id || row.id), function (item) {
              return [extraSection("Canon registry record", [kvList([
                ["Canon ID / path", item.canon_id || item.path],
                ["Title", item.title],
                ["Contract type", item.contract_type || "UNKNOWN"],
                ["Lifecycle status", item.status || "UNKNOWN"],
                ["Validation status", item.verification_status || "UNKNOWN"],
                ["Version", item.version || "UNKNOWN"],
                ["Owners", item.owner_status || "UNKNOWN"],
                ["Consumers", item.consumers_status || "UNKNOWN"],
                ["Content SHA-256", item.content_sha256 || item.sha256 || "UNKNOWN"],
                ["Current pass eligible", item.current_pass_eligible === null || item.current_pass_eligible === undefined ? "UNKNOWN" : String(item.current_pass_eligible)],
                ["Freshness", freshnessText(item.freshness)]
              ]), inspectChips(item)])];
            });
          } }
      ], items, { emptyLabel: "No canon reference rows supplied.", state: state }));
    } else if (name === "contracts") {
      children.push(dataTable([
        { label: "Kind", render: function (row) { return row.kind || "UNKNOWN"; } },
        { label: "Contract", render: function (row) { return el("code", { text: row.contract_id || "UNKNOWN" }); } },
        { label: "Detail", render: function (row) {
            if (row.kind === "contract_revision") {
              return (row.revision_id || "UNKNOWN") + " · " + (row.change_type || "UNKNOWN") + (row.content_sha256 ? " · sha " + String(row.content_sha256).slice(0, 12) : "");
            }
            return row.name || row.consumer_id || row.revision_id || row.lineage_status || row.change_type || "UNKNOWN";
          } },
        { label: "Type / lineage", render: function (row) {
            return el("span", { class: "cell-stack" }, [
              el("span", { class: "small", text: row.contract_type || row.relation || "UNKNOWN" }),
              badge(row.lineage_status || row.change_type || row.relation || row.verification_status || "UNKNOWN")
            ]);
          } },
        { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
        { label: "", render: function (row) {
            return inspectButton(row, "Contract record " + (row.contract_id || row.id), function (item) {
              return [extraSection("Contract registry record", [kvList([
                ["Contract ID", item.contract_id],
                ["Kind", item.kind],
                ["Name", item.name],
                ["Contract type", item.contract_type || "UNKNOWN"],
                ["Revision / version", (item.revision_id || item.version || "UNKNOWN") + (item.previous_version ? " (prev " + item.previous_version + ")" : "")],
                ["Change type / lineage", item.change_type || item.lineage_status || item.relation || "UNKNOWN"],
                ["Content SHA-256", item.content_sha256 || "UNKNOWN"],
                ["Blob SHA", item.blob_sha || "UNKNOWN"],
                ["Git commit SHA", item.git_commit_sha || "UNKNOWN"],
                ["Git path", item.git_path || item.contract_path || item.consumer_path || "UNKNOWN"],
                ["Revision basis", item.revision_basis || "UNKNOWN"],
                ["Resolution", item.resolution_detail || "UNKNOWN"],
                ["Validation status", item.verification_status || "UNKNOWN"],
                ["Current pass eligible", item.current_pass_eligible === null || item.current_pass_eligible === undefined ? "UNKNOWN" : String(item.current_pass_eligible)],
                ["Freshness", freshnessText(item.freshness)]
              ]), inspectChips(item)])];
            });
          } }
      ], items, { emptyLabel: "No contract references/revisions/consumers supplied.", state: state }));
    } else if (name === "sql") {
      children.push(dataTable([
        { label: "Kind", render: function (row) { return row.kind || "UNKNOWN"; } },
        { label: "ID", render: function (row) { return el("code", { text: row.observation_id || row.migration_id || row.id }); } },
        { label: "Subject / migration", render: function (row) {
            return row.subject || row.schema_name || [row.from_version, row.to_version].filter(Boolean).join("→") || (row.migration_path ? row.migration_path : "UNKNOWN") || "UNKNOWN";
          } },
        { label: "Drift / test", render: function (row) {
            if (row.kind === "schema_observation") {
              return statusCell(row.drift_status || "UNKNOWN");
            }
            return el("span", { class: "small", text: "rollback=" + (row.rollback_tested === null || row.rollback_tested === undefined ? "UNKNOWN" : String(row.rollback_tested)) + " · destructive=" + (row.destructive === null || row.destructive === undefined ? "UNKNOWN" : String(row.destructive)) });
          } },
        { label: "Validation", render: function (row) { return statusCell(row.verification_status || "UNKNOWN"); } },
        { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
        { label: "", render: function (row) {
            return inspectButton(row, "SQL governance " + (row.observation_id || row.migration_id || row.id), function (item) {
              var pairs;
              if (item.kind === "schema_observation") {
                pairs = [
                  ["Observation scope", item.observation_scope || "UNKNOWN"],
                  ["Subject", item.subject],
                  ["Schema", item.schema_name || "UNKNOWN"],
                  ["Drift status", item.drift_status || "UNKNOWN"],
                  ["Drift details", Array.isArray(item.drift_details) && item.drift_details.length ? item.drift_details.join("; ") : "none"],
                  ["Fingerprint", item.fingerprint || "UNKNOWN"],
                  ["Verification status", item.verification_status || "UNKNOWN"],
                  ["Current pass eligible", item.current_pass_eligible === null || item.current_pass_eligible === undefined ? "UNKNOWN" : String(item.current_pass_eligible)],
                  ["Notes", Array.isArray(item.notes) && item.notes.length ? item.notes.join(" | ") : "none"]
                ];
              } else {
                pairs = [
                  ["Migration ID", item.migration_id || item.id],
                  ["Migration path", item.migration_path || "UNKNOWN"],
                  ["From / to version", (item.from_version || "UNKNOWN") + " → " + (item.to_version || "UNKNOWN")],
                  ["Reversible", item.reversible === null || item.reversible === undefined ? "UNKNOWN" : String(item.reversible)],
                  ["Forward tested", item.forward_tested === null || item.forward_tested === undefined ? "UNKNOWN" : String(item.forward_tested)],
                  ["Rollback tested", item.rollback_tested === null || item.rollback_tested === undefined ? "UNKNOWN" : String(item.rollback_tested)],
                  ["Destructive", item.destructive === null || item.destructive === undefined ? "UNKNOWN" : String(item.destructive)],
                  ["Verification status", item.verification_status || "UNKNOWN"],
                  ["Notes", Array.isArray(item.notes) && item.notes.length ? item.notes.join(" | ") : "none"]
                ];
              }
              return [extraSection("SQL governance record", [kvList(pairs), inspectChips(item)])];
            });
          } }
      ], items, { emptyLabel: "No schema observations or migration checks supplied.", state: state }));
    } else if (name === "gates" || name === "independent_acceptance") {
      children.push(dataTable([
        { label: "Project", render: function (row) { return row.project_id || "UNKNOWN"; } },
        { label: "Gate", render: function (row) { return el("code", { text: row.gate || "UNKNOWN" }); } },
        { label: "Status", render: function (row) { return statusCell(row.status); } },
        { label: "Current candidate pass", render: function (row) {
            var value = row.current_candidate_pass;
            return el("span", { class: "cell-stack" }, [
              badge(value === true ? "PASS" : value === false ? "FAIL" : "UNKNOWN"),
              el("span", { class: "small muted", text: value === true ? "current eligible" : "not current pass" })
            ]);
          } },
        { label: "Records", className: "numeric", render: function (row) {
            return slashCell(row.current_records, row.total_records);
          } },
        { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
        { label: "", render: function (row) {
            return inspectButton(row, "Gate " + (row.project_id || "UNKNOWN") + "/" + (row.gate || "UNKNOWN"), function (item) {
              return [extraSection("Gate detail", [kvList([
                ["Project", item.project_id],
                ["Gate", item.gate],
                ["Status", item.status],
                ["current_candidate_pass", item.current_candidate_pass === null || item.current_candidate_pass === undefined ? "UNKNOWN" : String(item.current_candidate_pass)],
                ["Counts", item.counts && typeof item.counts === "object" ? JSON.stringify(item.counts) : "UNKNOWN"],
                ["Current counts", item.current_counts && typeof item.current_counts === "object" ? JSON.stringify(item.current_counts) : "UNKNOWN"],
                ["Flags", Array.isArray(item.flags) && item.flags.length ? item.flags.join(", ") : "none"]
              ])])];
            });
          } }
      ], items, { emptyLabel: "No governance gate rows supplied.", state: state }));
    }
    if (Array.isArray(b.notes) && b.notes.length > 0) {
      children.push(notesList(b.notes));
    }
    if (b.provenance || b.drilldown) {
      children.push(el("div", { class: "metric-footer" }, [
        el("span", { class: "small muted", text: "Governance block provenance and references" }),
        el("button", {
          type: "button",
          class: "btn btn-xs",
          text: "Block evidence",
          "aria-label": "Inspect evidence for " + name.replace(/_/g, " "),
          on: {
            click: function () {
              openDrawer({
                title: name.replace(/_/g, " ") + " governance evidence",
                provenance: b.provenance,
                drilldown: b.drilldown,
                notes: b.notes || []
              });
            }
          }
        })
      ]));
    }
    return children;
  }

  function renderCoverageBlock(coverage, options) {
    var cov = coverage || {};
    var opts = options || {};
    var state = cov.state || "UNKNOWN";
    var children = [];
    children.push(metricsGrid(cov.metrics, "Coverage metrics", state));
    var rows = Array.isArray(cov.rows) ? cov.rows : [];
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Coverage rows" }), el("span", { class: "section-count", text: String(rows.length) })]),
      rows.length === 0
        ? emptyState("No coverage rows supplied (" + state + "). Missing coverage is never zero.", state)
        : dataTable([
            { label: "Source", render: function (row) { return row.source_kind === "coverage_receipts" ? "receipts (weighted)" : "governance telemetry"; } },
            { label: "Project", render: function (row) { return row.project_id || "UNKNOWN"; } },
            { label: "Metric", render: function (row) { return row.metric || "UNKNOWN"; } },
            { label: "Status", render: function (row) { return statusCell(row.status); } },
            { label: "Covered / total", className: "numeric", render: function (row) { return slashCell(row.covered, row.total); } },
            { label: "Percent", className: "numeric", render: function (row) {
                if (row.metric === "regression") {
                  return row.regression_flag === true ? "regression" : row.regression_flag === false ? "no regression" : "UNKNOWN";
                }
                return row.percent === null || row.percent === undefined ? "UNKNOWN" : String(row.percent) + "%";
              } },
            { label: "Reports", className: "numeric", render: function (row) { return formatCell(row.report_count); } },
            { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
            { label: "", render: function (row) { return inspectButton(row, "Coverage " + (row.project_id || "") + " " + (row.metric || "")); } }
          ], rows, { caption: "Coverage rows", emptyLabel: "No coverage rows supplied.", state: state })
    ]));
    var receipts = Array.isArray(cov.receipts) ? cov.receipts : [];
    if (receipts.length > 0) {
      children.push(el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Coverage receipts" }), el("span", { class: "section-count", text: String(receipts.length) })]),
        dataTable([
          { label: "Receipt", render: function (row) { return el("code", { text: row.receipt_id || row.id }); } },
          { label: "Repository", render: function (row) { return row.repository_id || "UNKNOWN"; } },
          { label: "Status", render: function (row) { return statusCell(row.gate_status || row.status); } },
          { label: "Lines", className: "numeric", render: function (row) {
              var s = row.summary || {};
              return s.percent === null || s.percent === undefined ? (s.status || "UNKNOWN") : String(s.percent) + "%";
            } },
          { label: "Branches", className: "numeric", render: function (row) {
              var b = row.breakouts && row.breakouts.branch ? row.breakouts.branch : {};
              return b.percent === null || b.percent === undefined ? (b.status || "UNKNOWN") : String(b.percent) + "%";
            } },
          { label: "Changed lines", className: "numeric", render: function (row) {
              var c = row.changed_lines || {};
              return c.percent === null || c.percent === undefined ? (c.status || "UNKNOWN") : String(c.percent) + "%";
            } },
          { label: "Regression", render: function (row) { return row.regression_flag === true ? badge("FAIL") : row.regression_flag === false ? badge("PASS") : badge("UNKNOWN"); } },
          { label: "Candidate match", render: function (row) {
              if (row.candidate_match === false) { return badge("WRONG_SHA"); }
              if (row.candidate_match === true) { return badge("CURRENT"); }
              return badge("UNKNOWN");
            } },
          { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
          { label: "", render: function (row) {
              return inspectButton(row, "Coverage receipt " + (row.receipt_id || row.id), function (item) {
                return [extraSection("Coverage receipt detail", [kvList([
                  ["Receipt", item.receipt_id],
                  ["Project", item.project_id],
                  ["Repository", item.repository_id],
                  ["Source SHA", item.source_sha],
                  ["Candidate match", item.candidate_match === null || item.candidate_match === undefined ? "UNKNOWN" : String(item.candidate_match)],
                  ["Baseline SHA", item.baseline_sha],
                  ["Status / gate", String(item.status) + " / " + String(item.gate_status)],
                  ["Line summary", JSON.stringify(item.summary)],
                  ["Branch", JSON.stringify(item.breakouts ? item.breakouts.branch : null)],
                  ["Changed lines", JSON.stringify(item.changed_lines)],
                  ["Regression flag", item.regression_flag === null || item.regression_flag === undefined ? "UNKNOWN" : String(item.regression_flag)],
                  ["Policy profile", item.policy_profile_id || "UNKNOWN"],
                  ["Observed at", item.observed_at || "UNKNOWN"],
                  ["Freshness", freshnessText(item.freshness)],
                  ["Gate checks", Array.isArray(item.gate_checks) && item.gate_checks.length ? item.gate_checks.map(function (check) { return (check.id || "check") + "=" + (check.status || "UNKNOWN"); }).join("; ") : "none"]
                ])])];
              });
            } }
        ], receipts, { caption: "Coverage receipts", emptyLabel: "No coverage receipts supplied.", state: state })
      ]));
    }
    var govRows = Array.isArray(cov.governance_rows) ? cov.governance_rows : [];
    if (govRows.length > 0) {
      children.push(detailsDisclosure("Governance telemetry coverage rows (source-reported)", state, dataTable([
        { label: "Project", render: function (row) { return row.project_id; } },
        { label: "Metric", render: function (row) { return row.metric; } },
        { label: "Status", render: function (row) { return statusCell(row.status); } },
        { label: "Covered / total", className: "numeric", render: function (row) { return slashCell(row.covered, row.total); } },
        { label: "Percent", className: "numeric", render: function (row) { return row.percent === null || row.percent === undefined ? "UNKNOWN" : String(row.percent) + "%"; } },
        { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
        { label: "", render: function (row) { return inspectButton(row, "Governance coverage " + (row.project_id || "") + " " + (row.metric || "")); } }
      ], govRows, { emptyLabel: "No governance coverage rows.", state: state }), false));
    }
    if (Array.isArray(cov.notes) && cov.notes.length > 0) {
      children.push(notesList(cov.notes));
    }
    return section(opts.title || "Coverage (weighted counts, never averaged percentages)", {
      state: state,
      subtitle: "Line, branch, function, changed-line and regression coverage with exact counts and provenance."
    }, children);
  }

  // ---------------------------------------------------------------------
  // screens
  // ---------------------------------------------------------------------

  function qualificationLine(qualification) {
    var q = qualification && typeof qualification === "object" ? qualification : {};
    return el("span", { class: "cell-stack" }, [
      el("span", { class: "small", text: "static: " + (q.static || "UNKNOWN") }),
      el("span", { class: "small", text: "local: " + (q.local_integration || "UNKNOWN") }),
      el("span", { class: "small", text: "live: " + (q.live_integration || "UNKNOWN") }),
      el("span", { class: "small", text: "e2e: " + (q.end_to_end || "UNKNOWN") })
    ]);
  }

  function performanceText(value) {
    return value === null || value === undefined ? "UNKNOWN (no measurement)" : String(value);
  }

  function renderServiceDetail(row) {
    var extras = [];
    extras.push(extraSection("Service identity", [kvList([
      ["Service ID", row.service_id || row.id],
      ["Name", row.name || "UNKNOWN"],
      ["Component", row.component || "UNKNOWN"],
      ["Required", row.required === true ? "yes" : row.required === false ? "no" : "UNKNOWN"],
      ["Overall status", row.status || "UNKNOWN"],
      ["Description", row.description || "UNKNOWN"],
      ["Repository ref", row.repository_ref || "UNKNOWN"],
      ["Git SHA", row.git_sha || "UNKNOWN"],
      ["Artifact digest", row.artifact_digest || "UNKNOWN"],
      ["Release component", row.release_component || "UNKNOWN"],
      ["Bounded context", row.bounded_context || "UNKNOWN"]
    ])]));
    var rt = row.runtime && typeof row.runtime === "object" ? row.runtime : {};
    extras.push(extraSection("Runtime health / readiness", [kvList([
      ["Readiness", badge(rt.readiness || "UNKNOWN")],
      ["Health", rt.health || "UNKNOWN"],
      ["Observed at", rt.observed_at || "UNKNOWN"],
      ["Evidence ref", rt.evidence_ref || "UNKNOWN"],
      ["Reason", rt.reason || "UNKNOWN"]
    ])]));
    var perf = row.performance && typeof row.performance === "object" ? row.performance : {};
    extras.push(extraSection("Performance (null unless real measurement exists)", [kvList([
      ["Measurement status", perf.measurement_status || "UNKNOWN"],
      ["Latency p50 (ms)", performanceText(perf.latency_p50_ms)],
      ["Latency p95 (ms)", performanceText(perf.latency_p95_ms)],
      ["Error rate", performanceText(perf.error_rate)],
      ["Recovery time (ms)", performanceText(perf.recovery_time_ms)],
      ["Reason", perf.reason || "UNKNOWN"]
    ])]));
    extras.push(extraSection("Qualification statuses", [
      kvList([
        ["Static", badge((row.qualification && row.qualification.static) || "UNKNOWN")],
        ["Local integration", badge((row.qualification && row.qualification.local_integration) || "UNKNOWN")],
        ["Live integration", badge((row.qualification && row.qualification.live_integration) || "UNKNOWN")],
        ["End-to-end", badge((row.qualification && row.qualification.end_to_end) || "UNKNOWN")]
      ])
    ]));
    var contracts = row.contracts && typeof row.contracts === "object" ? row.contracts : {};
    extras.push(extraSection("Contracts", [kvList([
      ["Provided", pillList(contracts.provided, "none recorded")],
      ["Consumed", pillList(contracts.consumed, "none recorded")]
    ])]));
    var deps = Array.isArray(row.dependencies) ? row.dependencies : [];
    extras.push(extraSection("Dependencies (progressive detail)", [
      deps.length === 0
        ? el("p", { class: "small muted", text: "No dependency links recorded for this service." })
        : dataTable([
            { label: "Dependency", render: function (dep) { return el("code", { text: dep.service_id || "UNKNOWN" }); } },
            { label: "Required", render: function (dep) { return dep.required === true ? "required" : "optional"; } },
            { label: "Kind / connectivity", render: function (dep) { return (dep.kind || "UNKNOWN") + " · " + (dep.connectivity || "UNKNOWN"); } },
            { label: "Reason", render: function (dep) { return dep.reason || "UNKNOWN"; } },
            { label: "Evidence", render: function (dep) { return el("code", { text: dep.evidence_ref || "UNKNOWN" }); } }
          ], deps, { caption: "Service dependencies", emptyLabel: "No dependencies recorded.", state: row.status || "UNKNOWN" })
    ]));
    extras.push(extraSection("Trace references", [kvList([
      ["Source refs", pillList(row.source_refs, "UNKNOWN")],
      ["Evidence refs", pillList(row.evidence_refs, "UNKNOWN")]
    ])]));
    return extras;
  }

  function renderLinkDetail(row) {
    var verification = row.verification && typeof row.verification === "object" ? row.verification : {};
    return [extraSection("Dependency link detail", [kvList([
      ["Service", row.service_id || "UNKNOWN"],
      ["Dependency", row.dependency_service_id || "UNKNOWN"],
      ["Required", row.required === true ? "yes" : "optional"],
      ["Link kind", row.link_kind || "UNKNOWN"],
      ["Connectivity", badge(row.connectivity || "UNKNOWN")],
      ["Evidence ref", row.evidence_ref || "UNKNOWN"],
      ["Observed at", row.observed_at || "UNKNOWN"],
      ["Owner", row.owner || "UNKNOWN"],
      ["Reason", row.reason || "UNKNOWN"],
      ["Verification kind", verification.kind || "none"],
      ["Verification status", badge(verification.status || "UNKNOWN")],
      ["Verification ref", verification.ref || "none"],
      ["Verification reason", verification.reason || "UNKNOWN"],
      ["Verification owner", verification.owner || "UNKNOWN"],
      ["Evidence refs", pillList(row.evidence_refs, "none recorded")]
    ])])];
  }

  function renderServicesBlock(services) {
    var svc = services && typeof services === "object" ? services : {};
    var state = svc.state || "UNKNOWN";
    var rows = Array.isArray(svc.services) ? svc.services : [];
    var links = Array.isArray(svc.links) ? svc.links : [];
    var children = [];
    children.push(el("p", {
      class: "small muted",
      text: "Derived read-only from Runtime Registry, architecture ownership, contracts, release evidence and sanitized receipts. Link PASS is scoped to local/release/read-only evidence; live E2E stays NOT_RUN/BLOCKED where recorded; performance remains null/UNKNOWN unless measured."
    }));
    children.push(metricsGrid(svc.measurements, "Service connectivity measurements", state));
    var serviceTable = rows.length === 0
      ? emptyState("No service rows supplied (" + state + ").", state)
      : dataTable([
          { label: "Service", render: function (row) {
              return el("span", { class: "cell-stack" }, [
                el("code", { text: row.service_id || row.id }),
                el("span", { class: "small muted", text: row.name || "UNKNOWN" })
              ]);
            } },
          { label: "Component / required", render: function (row) {
              return el("span", { class: "cell-stack" }, [
                el("span", { class: "small", text: row.component || "UNKNOWN" }),
                el("span", { class: "small muted", text: row.required === true ? "required" : "optional" })
              ]);
            } },
          { label: "Runtime readiness", render: function (row) {
              var rt = row.runtime && typeof row.runtime === "object" ? row.runtime : {};
              return el("span", { class: "cell-stack" }, [badge(rt.readiness || "UNKNOWN"), el("span", { class: "small muted", text: rt.health || "UNKNOWN" })]);
            } },
          { label: "Qualification", render: function (row) { return qualificationLine(row.qualification); } },
          { label: "Git SHA / artifact", render: function (row) {
              return el("span", { class: "cell-stack" }, [
                el("code", { text: String(row.git_sha || "UNKNOWN").slice(0, 16) }),
                el("span", { class: "small muted", text: row.artifact_digest ? String(row.artifact_digest).slice(0, 22) + "…" : "artifact UNKNOWN" })
              ]);
            } },
          { label: "Performance", render: function (row) {
              var perf = row.performance && typeof row.performance === "object" ? row.performance : {};
              var latency = perf.latency_p50_ms === null || perf.latency_p50_ms === undefined ? "latency UNKNOWN" : "p50 " + String(perf.latency_p50_ms) + "ms";
              var errors = perf.error_rate === null || perf.error_rate === undefined ? "error rate UNKNOWN" : "error rate " + String(perf.error_rate);
              return el("span", { class: "cell-stack" }, [
                el("span", { class: "small", text: (perf.measurement_status || "UNKNOWN") + " · no synthetic values" }),
                el("span", { class: "small muted", text: latency + " · " + errors })
              ]);
            } },
          { label: "Dependencies", className: "numeric", render: function (row) {
              return el("span", { class: "small", text: String(row.dependency_count === undefined ? "UNKNOWN" : row.dependency_count) + " (" + String(row.required_dependency_count === undefined ? "UNKNOWN" : row.required_dependency_count) + " required)" });
            } },
          { label: "Freshness", render: function (row) {
              var fresh = row.provenance && row.provenance.freshness ? row.provenance.freshness : {};
              var nodes = [badge(fresh.status || "UNKNOWN")];
              if (row.provenance && row.provenance.candidate_match === false) {
                nodes.push(badge("WRONG_SHA"));
              }
              return el("span", { class: "ref-meta" }, nodes);
            } },
          { label: "", render: function (row) {
              return inspectButton(row, "Service " + (row.service_id || row.id), function (item) { return renderServiceDetail(item); });
            } }
        ], rows, { caption: "Service connectivity records", emptyLabel: "No services supplied.", state: state });
    children.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Services" }), el("span", { class: "section-count", text: rows.length + " row(s)" })]),
      serviceTable
    ]));
    var linkTable = links.length === 0
      ? emptyState("No dependency links supplied (" + state + ").", state)
      : dataTable([
          { label: "Service → dependency", render: function (row) {
              return el("span", { class: "cell-stack" }, [
                el("code", { text: (row.service_id || "UNKNOWN") + " → " + (row.dependency_service_id || "UNKNOWN") }),
                el("span", { class: "small muted", text: (row.required === true ? "required" : "optional") + " · " + (row.link_kind || "UNKNOWN") })
              ]);
            } },
          { label: "Connectivity", render: function (row) { return statusCell(row.connectivity); } },
          { label: "Verification", render: function (row) {
              var verification = row.verification && typeof row.verification === "object" ? row.verification : {};
              return el("span", { class: "cell-stack" }, [
                el("span", { class: "ref-meta" }, [badge(verification.status || "UNKNOWN"), el("span", { class: "small muted", text: verification.kind || "none" })]),
                el("code", { class: "small", text: verification.ref || "no executable ref" })
              ]);
            } },
          { label: "Evidence ref", render: function (row) { return el("code", { class: "small", text: row.evidence_ref || "UNKNOWN" }); } },
          { label: "Freshness", render: function (row) {
              var fresh = row.provenance && row.provenance.freshness ? row.provenance.freshness : {};
              var nodes = [badge(fresh.status || "UNKNOWN")];
              if (row.provenance && row.provenance.candidate_match === false) {
                nodes.push(badge("WRONG_SHA"));
              }
              return el("span", { class: "ref-meta" }, nodes);
            } },
          { label: "Reason", render: function (row) { return el("span", { class: "small", text: row.reason || "UNKNOWN" }); } },
          { label: "", render: function (row) {
              return inspectButton(row, "Dependency link " + (row.service_id || "UNKNOWN") + " -> " + (row.dependency_service_id || "UNKNOWN"), function (item) { return renderLinkDetail(item); });
            } }
        ], links, { caption: "Service dependency links", emptyLabel: "No dependency links supplied.", state: state });
    children.push(detailsDisclosure(
      "Dependency links & executable verification (" + links.length + " link(s))",
      state,
      linkTable,
      false
    ));
    return section("Service connectivity", {
      state: state,
      count: rows.length + " service(s) · " + links.length + " link(s)",
      subtitle: "Derived services, dependencies, connectivity, runtime health/readiness, qualification and evidence drill-down (no synthetic operational values).",
      notes: svc.notes
    }, children);
  }

  function screenHeader(screen, state) {
    var meta = SCREEN_META[screen] || SCREEN_META.overview;
    return el("div", { class: "screen-header" }, [
      el("div", {}, [
        el("h1", { class: "screen-title", tabindex: "-1", text: meta.label }),
        el("p", { class: "screen-subtitle", text: meta.subtitle })
      ]),
      badge(state || "UNKNOWN")
    ]);
  }

  function renderProjectDetail(row) {
    var ts = row.task_snapshot && typeof row.task_snapshot === "object" ? row.task_snapshot : null;
    var countsText = ts && ts.counts && typeof ts.counts === "object" ? Object.keys(ts.counts).map(function (key) { return key + "=" + ts.counts[key]; }).join(", ") : "UNKNOWN";
    var extras = [extraSection("Project detail", [kvList([
      ["Project ID", row.project_id || row.id],
      ["Source origin", row.source_origin || "UNKNOWN"],
      ["Last observed", row.last_observed || "UNKNOWN"],
      ["Source IDs", Array.isArray(row.source_ids) && row.source_ids.length ? row.source_ids.join(", ") : "UNKNOWN"],
      ["Repositories", Array.isArray(row.repositories) && row.repositories.length ? row.repositories.join(", ") : "UNKNOWN"],
      ["Entity counts", row.entity_counts && typeof row.entity_counts === "object" ? JSON.stringify(row.entity_counts) : "UNKNOWN"],
      ["Task outcomes", row.task_outcomes && typeof row.task_outcomes === "object" ? JSON.stringify(row.task_outcomes) : "UNKNOWN"],
      ["Runtime status", row.runtime_status || "UNKNOWN"],
      ["Runtime detail", row.runtime_detail || "UNKNOWN"],
      ["Qualification verdict", row.qualification_verdict || "UNKNOWN"],
      ["Qualification detail", row.qualification_detail || "UNKNOWN"],
      ["Module count", row.module_count === null || row.module_count === undefined ? "UNKNOWN" : String(row.module_count)],
      ["Bounded contexts", row.bounded_context_count === null || row.bounded_context_count === undefined ? "UNKNOWN" : String(row.bounded_context_count)],
      ["Evidence index entries", row.evidence_index_count === null || row.evidence_index_count === undefined ? "UNKNOWN" : String(row.evidence_index_count)]
    ])])];
    if (Array.isArray(row.governance_gates) && row.governance_gates.length > 0) {
      extras.push(extraSection("Project governance gates", [el("div", { class: "provenance-inline" }, row.governance_gates.map(function (gate) {
        return el("span", { class: "pill", text: (gate.gate || "gate") + "=" + (gate.status || "UNKNOWN") + (gate.current_candidate_pass === true ? " (current)" : " (not current)") });
      }))]));
    }
    if (ts) {
      var taskRows = Array.isArray(ts.tasks) ? ts.tasks : [];
      extras.push(extraSection("Task snapshot (board states, not verified acceptance)", [
        kvList([
          ["Source", ts.source_path || "UNKNOWN"],
          ["Total tasks", ts.total === null || ts.total === undefined ? "UNKNOWN" : String(ts.total)],
          ["State counts", countsText],
          ["Latest update", ts.latest_updated_at || "UNKNOWN"],
          ["Accepted tasks", ts.accepted_tasks === null || ts.accepted_tasks === undefined ? "UNKNOWN" : String(ts.accepted_tasks)],
          ["Acceptance status", ts.acceptance_status || "UNKNOWN"],
          ["Freshness", freshnessText(ts.freshness)]
        ]),
        dataTable([
          { label: "Identifier", render: function (task) { return el("code", { text: task.identifier || "UNKNOWN" }); } },
          { label: "State", render: function (task) { return statusCell(task.state); } },
          { label: "Title", render: function (task) { return task.title || "UNKNOWN"; } },
          { label: "Updated", className: "nowrap", render: function (task) { return el("code", { text: task.updated_at || "UNKNOWN" }); } }
        ], taskRows.slice(0, 40), { caption: "Board tasks", emptyLabel: "No task rows in snapshot.", state: taskRows.length ? "OK" : "UNKNOWN" })
      ]));
    }
    return extras;
  }

  function formatResourceBytes(value) {
    if (typeof value !== "number" || !isFinite(value) || value < 0) { return "UNKNOWN"; }
    if (value >= 1073741824) { return (value / 1073741824).toFixed(1) + " GiB"; }
    if (value >= 1048576) { return (value / 1048576).toFixed(0) + " MiB"; }
    return String(value) + " B";
  }

  function renderExecutionNodesBlock(exec, opts) {
    var options = opts || {};
    var nodes = Array.isArray(exec.nodes) ? exec.nodes : [];
    var activeRuns = Array.isArray(exec.active_runs) ? exec.active_runs : [];
    var recentRuns = Array.isArray(exec.recent_runs) ? exec.recent_runs : [];
    var qual = exec.qualification || {};
    var nodeTable = dataTable([
      { label: "Node", render: function (row) {
          return el("span", { class: "cell-stack" }, [
            el("span", { text: row.node_label || row.node_id || "UNKNOWN" }),
            el("span", { class: "small muted", text: (row.node_id || "UNKNOWN") + " · " + (row.placement || "UNKNOWN") })
          ]);
        } },
      { label: "Availability", render: function (row) { return statusCell(row.availability || "UNKNOWN"); } },
      { label: "SSH", render: function (row) {
          if (row.ssh_reachable === true) { return badge("PASS"); }
          if (row.ssh_reachable === false) { return badge("UNREACHABLE"); }
          return badge("N/A");
        } },
      { label: "Worker", render: function (row) {
          if (row.worker_ready === true) { return badge("READY"); }
          if (row.worker_ready === false) { return badge("NOT_RUN"); }
          return badge("UNKNOWN");
        } },
      { label: "Capacity / resources", render: function (row) {
          var res = row.resources || {};
          var capacity = res.capacity_status || "UNKNOWN";
          if (capacity === "NOT_MEASURED") { return el("span", { class: "small muted", text: "NOT_MEASURED" }); }
          var parts = [];
          parts.push(res.cpu_cores === null || res.cpu_cores === undefined ? "CPU UNKNOWN" : res.cpu_cores + " cores");
          parts.push(res.memory_bytes === null || res.memory_bytes === undefined ? "RAM UNKNOWN" : formatResourceBytes(res.memory_bytes) + " RAM");
          parts.push(res.storage_available_bytes === null || res.storage_available_bytes === undefined ? "storage UNKNOWN" : formatResourceBytes(res.storage_available_bytes) + " free");
          if (res.memory_available_bytes !== null && res.memory_available_bytes !== undefined) { parts.push(formatResourceBytes(res.memory_available_bytes) + " avail"); }
          if (res.load1 !== null && res.load1 !== undefined) { parts.push("load1 " + res.load1); }
          return el("span", { class: "small", text: parts.join(" · ") });
        } },
      { label: "Heartbeat", className: "nowrap", render: function (row) {
          return el("span", { class: "cell-stack" }, [
            el("span", { class: "small", text: row.last_heartbeat_at || "UNKNOWN" }),
            el("span", { class: "small muted", text: "auth: codex " + ((row.auth && row.auth.codex) || "UNKNOWN") + " · opencode " + ((row.auth && row.auth.opencode) || "UNKNOWN") })
          ]);
        } },
      { label: "Active runs", className: "numeric", render: function (row) { return String(row.active_run_count === null || row.active_run_count === undefined ? "UNKNOWN" : row.active_run_count); } }
    ], nodes, { caption: "Execution nodes", emptyLabel: "No execution-node rows supplied.", state: exec.state || "UNKNOWN" });

    function runTable(rows, caption, emptyLabel) {
      return dataTable([
        { label: "Run / Task", render: function (row) {
            return el("span", { class: "cell-stack" }, [
              el("code", { text: row.run_id || "UNKNOWN" }),
              el("span", { class: "small muted", text: row.task_id || "UNKNOWN" })
            ]);
          } },
        { label: "Node / Agent / Role", render: function (row) {
            return el("span", { class: "small", text: (row.node_id || "UNKNOWN") + " · agent=" + (row.agent_id || "UNKNOWN") + " · role=" + (row.role_id || "UNKNOWN") });
          } },
        { label: "Session / Parent", render: function (row) {
            return el("span", { class: "small", text: (row.session_id || "UNKNOWN") + " · parent=" + (row.parent_task_id || "UNKNOWN") });
          } },
        { label: "Source SHA", className: "nowrap", render: function (row) { return el("code", { text: String(row.source_sha || "UNKNOWN").slice(0, 12) }); } },
        { label: "Status", render: function (row) { return statusCell(row.status || "UNKNOWN"); } },
        { label: "Branch / Worktree", render: function (row) {
            return el("span", { class: "cell-stack" }, [
              el("span", { class: "small", text: row.branch || "UNKNOWN" }),
              el("span", { class: "small muted", text: row.worktree || "UNKNOWN" })
            ]);
          } },
        { label: "Elapsed", className: "numeric", render: function (row) {
            return typeof row.elapsed_seconds === "number" ? row.elapsed_seconds.toFixed(1) + " s" : "UNKNOWN";
          } },
        { label: "Heartbeat / Finished", className: "nowrap", render: function (row) {
            return el("span", { class: "small", text: (row.heartbeat_at || "UNKNOWN") + (row.finished_at ? " · finished " + row.finished_at : "") });
          } },
        { label: "Commit / Log", render: function (row) {
            return el("span", { class: "cell-stack" }, [
              el("code", { class: "small", text: String(row.commit_sha || "—") }),
              el("span", { class: "small muted", text: row.log_path || "log UNKNOWN" })
            ]);
          } }
      ], rows, { caption: caption, emptyLabel: emptyLabel, state: exec.state || "UNKNOWN" });
    }

    var qualRows = Object.keys(qual).map(function (key) { return { key: key, value: qual[key] }; });
    return section(options.title || "Execution nodes", {
      state: exec.state,
      count: nodes.length + " node(s) · " + activeRuns.length + " active run(s) · " + recentRuns.length + " recent run(s)",
      subtitle: "Observed through the authorized execution-node adapter. SSH reachability, worker readiness and machine availability are separate fields; active runs come from recorded run state, not tmux inference.",
      notes: exec.notes
    }, [
      nodeTable,
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Active runs" }), el("span", { class: "section-count", text: activeRuns.length + " row(s)" })]),
        runTable(activeRuns, "Active execution-node runs", "No active runs reported by the node snapshot.")
      ]),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Recent runs" }), el("span", { class: "section-count", text: recentRuns.length + " row(s)" })]),
        runTable(recentRuns, "Recent execution-node runs", "No recent run rows in the supplied snapshot.")
      ]),
      qualRows.length ? el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Node qualification flags" })]),
        dataTable([
          { label: "Flag", render: function (row) { return el("code", { text: row.key }); } },
          { label: "Value", render: function (row) { return statusCell(typeof row.value === "boolean" ? (row.value ? "PASS" : "BLOCKED") : String(row.value)); } }
        ], qualRows, { caption: "Node qualification flags", emptyLabel: "No qualification flags.", state: exec.state || "UNKNOWN" })
      ]) : null
    ]);
  }

  function renderOverview(vm) {
    var ov = vm.overview || {};
    var governance = ov.governance || {};
    var frag = document.createDocumentFragment();
    frag.appendChild(screenHeader("overview", ov.state || vm.state));
    frag.appendChild(section("Overview metrics", {
      state: ov.state,
      subtitle: "Projects, acceptance, execution, code activity and resource usage. Activity counts are not quality proof."
    }, metricsGrid(ov.metrics, "Overview metrics", ov.state)));

    var projects = ov.projects || {};
    var projectItems = Array.isArray(projects.items) ? projects.items : [];
    var projectTable = projectItems.length === 0
      ? emptyState("No project rows in supplied snapshot (" + (projects.state || "UNKNOWN") + ").", projects.state || "UNKNOWN")
      : dataTable([
          { label: "Project", render: function (row) { return row.project_id || row.id; } },
          { label: "Origin", render: function (row) { return row.source_origin || "UNKNOWN"; } },
          { label: "Governance gates", render: function (row) {
              var gates = Array.isArray(row.governance_gates) ? row.governance_gates : [];
              if (gates.length === 0) { return el("span", { class: "cell-missing", text: "UNKNOWN" }); }
              var pass = gates.filter(function (g) { return g.status === "PASS" && g.current_candidate_pass === true; }).length;
              var fail = gates.filter(function (g) { return g.status === "FAIL"; }).length;
              var other = gates.length - pass - fail;
              return el("span", { class: "small", text: pass + " current PASS · " + fail + " FAIL · " + other + " other" });
            } },
          { label: "Coverage", render: function (row) {
              var cov = Array.isArray(row.coverage) ? row.coverage : [];
              if (cov.length === 0) { return el("span", { class: "cell-missing", text: "UNKNOWN" }); }
              return el("div", { class: "cell-stack" }, cov.map(function (c) {
                return el("span", { class: "small", text: (c.metric || "metric") + ": " + (c.percent === null || c.percent === undefined ? c.status || "UNKNOWN" : c.percent + "%") });
              }));
            } },
          { label: "Contracts / canons", render: function (row) {
              var contracts = row.contracts && typeof row.contracts === "object" ? row.contracts : {};
              var canons = row.canons && typeof row.canons === "object" ? row.canons : {};
              return el("div", { class: "cell-stack" }, [
                el("span", { class: "small", text: "contracts: " + (contracts.status || "UNKNOWN") + (contracts.unresolved_lineage ? " · unresolved " + contracts.unresolved_lineage : "") }),
                el("span", { class: "small", text: "canons: " + (canons.status || "UNKNOWN") })
              ]);
            } },
          { label: "Tasks / runtime", render: function (row) {
              var ts = row.task_snapshot && typeof row.task_snapshot === "object" ? row.task_snapshot : null;
              if (ts) {
                var counts = ts.counts && typeof ts.counts === "object" ? Object.keys(ts.counts).map(function (key) { return key + " " + ts.counts[key]; }).join(" · ") : "UNKNOWN";
                return el("span", { class: "cell-stack" }, [
                  el("span", { class: "small", text: (ts.total === null || ts.total === undefined ? "UNKNOWN" : String(ts.total)) + " board task(s): " + counts }),
                  el("span", { class: "small muted", text: "not verified acceptance" })
                ]);
              }
              if (row.runtime_status || row.qualification_verdict) {
                return el("span", { class: "cell-stack" }, [
                  el("span", { class: "small", text: "runtime: " }), badge(row.runtime_status || "UNKNOWN"),
                  el("span", { class: "small", text: "qualification: " }), badge(row.qualification_verdict || "UNKNOWN")
                ]);
              }
              return el("span", { class: "cell-missing", text: "UNKNOWN" });
            } },
          { label: "Last observed", className: "nowrap", render: function (row) { return el("code", { text: row.last_observed || "UNKNOWN" }); } },
          { label: "", render: function (row) { return inspectButton(row, "Project " + (row.project_id || row.id), renderProjectDetail); } }
        ], projectItems, { caption: "Projects", emptyLabel: "No project rows supplied.", state: projects.state });
    frag.appendChild(section("Projects", {
      state: projects.state,
      count: typeof projects.total_count === "number" ? projects.total_count + " project(s)" : "count UNKNOWN",
      subtitle: "Projects from governance telemetry and/or analytics snapshot; source origin is explicit.",
      notes: projects.notes
    }, projectTable));

    frag.appendChild(renderQualityBlock(ov.quality || vm.quality));

    var health = ov.engineering_health || {};
    frag.appendChild(section("Engineering health", {
      state: health.state,
      subtitle: "Data integrity, governance gates, schema drift and architecture checks. No readiness percentage is fabricated.",
      notes: health.notes
    }, metricsGrid(health.measurements, "Engineering health measurements", health.state)));

    frag.appendChild(renderServicesBlock(vm.services));

    var governanceChildren = [];
    var governanceSubblocks = [
      ["canons", "Canons", "Canonical document references"],
      ["contracts", "Contracts", "API/event contracts, revisions, consumers and Git lineage"],
      ["sql", "SQL schema & migrations", "Expected/reproduced/runtime schema observations, drift and migration checks"],
      ["architecture", "Architecture", "Architecture checks and rule findings (no SOLID compliance percentage)"],
      ["continuity", "Continuity", "Context retention/accuracy, knowledge reuse and engineering continuity"],
      ["independent_acceptance", "Independent acceptance", "Independent review, production authorization, exact SHA/evidence gates"],
      ["gates", "Governance gates", "All gate statuses, current candidate pass eligibility and freshness"]
    ];
    governanceSubblocks.forEach(function (entry, index) {
      var key = entry[0];
      var block = governance[key];
      if (!block) {
        governanceChildren.push(detailsDisclosure(entry[1], "UNKNOWN", emptyState(entry[2] + " not supplied (" + (governance.state || "UNKNOWN") + ").", "UNKNOWN"), false));
        return;
      }
      var content = renderGovernanceSubblock(key, block);
      governanceChildren.push(detailsDisclosure(entry[1] + " — " + entry[2], block.state || "UNKNOWN", content, key === "independent_acceptance" || key === "gates" || index === 0));
    });
    frag.appendChild(section("Governance", {
      state: governance.state,
      subtitle: "Cross-cutting governance summary: canon/contract/SQL/architecture/continuity/independent acceptance/gates.",
      notes: governance.notes
    }, governanceChildren));

    var agentExec = ov.agent_execution || {};
    var acceptance = ov.acceptance || {};
    var acceptanceRecords = Array.isArray(acceptance.records) ? acceptance.records : [];
    var acceptanceContent = [
      metricsGrid(acceptance.measurements, "Acceptance measurements", acceptance.state),
      acceptanceRecords.length === 0
        ? emptyState("No acceptance evidence records supplied (" + (acceptance.state || "UNKNOWN") + ").", acceptance.state || "UNKNOWN")
        : dataTable([
            { label: "Evidence", render: function (row) { return el("code", { text: row.id }); } },
            { label: "Task", render: function (row) { return row.task_id || "UNKNOWN"; } },
            { label: "Project", render: function (row) { return row.project_id || "UNKNOWN"; } },
            { label: "Kind / status", render: function (row) {
                return el("span", { class: "cell-stack" }, [el("span", { text: row.evidence_kind || "UNKNOWN" }), statusCell(row.status)]);
              } },
            { label: "Accepted", render: function (row) {
                return row.accepted === true ? badge("ACCEPT") : row.accepted === false ? badge("NOT_ACCEPTED") : badge("UNKNOWN");
              } },
            { label: "Candidate SHA", className: "nowrap", render: function (row) { return el("code", { text: row.candidate_sha || "UNKNOWN" }); } },
            { label: "", render: function (row) {
                return inspectButton(row, "Acceptance evidence " + row.id, function (item) {
                  return [extraSection("Acceptance evidence detail", [kvList([
                    ["Evidence ID", item.id],
                    ["Task", item.task_id || "UNKNOWN"],
                    ["Project", item.project_id || "UNKNOWN"],
                    ["Kind", item.evidence_kind || "UNKNOWN"],
                    ["Status", item.status || "UNKNOWN"],
                    ["Accepted", item.accepted === null || item.accepted === undefined ? "UNKNOWN" : String(item.accepted)],
                    ["Verdict", item.verdict || "UNKNOWN"],
                    ["Verdict detail", item.verdict_detail || "UNKNOWN"],
                    ["Source SHA", item.source_sha || "UNKNOWN"],
                    ["Candidate SHA", item.candidate_sha || "UNKNOWN"],
                    ["Candidate match", item.candidate_match === null || item.candidate_match === undefined ? "UNKNOWN" : String(item.candidate_match)],
                    ["Recorded at", item.recorded_at || "UNKNOWN"],
                    ["Evidence refs", Array.isArray(item.evidence_refs) && item.evidence_refs.length ? item.evidence_refs.join(" | ") : "none"],
                    ["Summary", item.summary && typeof item.summary === "object" ? JSON.stringify(item.summary) : "UNKNOWN"]
                  ])])];
                });
              } }
          ], acceptanceRecords, { caption: "Acceptance evidence records", emptyLabel: "No acceptance evidence supplied.", state: acceptance.state }),
      notesList(acceptance.notes)
    ];
    var combinedExecState = agentExec.state === "OK" && acceptance.state === "OK"
      ? "OK"
      : (acceptance.state === "DISCONNECTED" && agentExec.state === "DISCONNECTED" ? "DISCONNECTED" : "PARTIAL");
    frag.appendChild(section("Agent execution & acceptance", {
      state: combinedExecState,
      subtitle: "Unique agents, runs, sessions and verified accepted outcomes are tracked separately."
    }, [
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Agent execution" }), badge(agentExec.state || "UNKNOWN")]),
        metricsGrid(agentExec.measurements, "Agent execution measurements", agentExec.state),
        notesList(agentExec.notes)
      ]),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Acceptance" }), badge(acceptance.state || "UNKNOWN")]),
        acceptanceContent
      ])
    ]));

    var blockers = ov.blockers || {};
    var blockerItems = Array.isArray(blockers.items) ? blockers.items : [];
    var blockerTable = blockerItems.length === 0
      ? emptyState("No blockers observed in supplied snapshot (" + (blockers.status || blockers.state || "UNKNOWN") + "). Absence of items does not imply live clearance.", blockers.state || "UNKNOWN")
      : dataTable([
          { label: "Kind", render: function (row) { return row.kind || "UNKNOWN"; } },
          { label: "Severity", render: function (row) { return statusCell(row.severity || "UNKNOWN"); } },
          { label: "Blocker", render: function (row) { return row.title || row.id; } },
          { label: "Status", render: function (row) { return statusCell(row.status); } },
          { label: "Owner", render: function (row) { return row.owner || "UNKNOWN"; } },
          { label: "Evidence", render: function (row) { return pillList(row.evidence_refs, "none"); } },
          { label: "", render: function (row) {
              return inspectButton(row, "Blocker " + (row.id || ""), function (item) {
                return [extraSection("Blocker detail", [kvList([
                  ["Blocker ID", item.blocker_id || item.id],
                  ["Kind", item.kind || "UNKNOWN"],
                  ["Category", item.category || "UNKNOWN"],
                  ["Status", item.status || "UNKNOWN"],
                  ["Severity", item.severity || "UNKNOWN"],
                  ["Owner", item.owner || "UNKNOWN"],
                  ["Required action", item.required_action || "UNKNOWN"],
                  ["Detail", item.detail || "UNKNOWN"],
                  ["Observed at", item.observed_at || "UNKNOWN"],
                  ["Freshness", freshnessText(item.freshness)],
                  ["Evidence refs", Array.isArray(item.evidence_refs) && item.evidence_refs.length ? item.evidence_refs.join(" | ") : "none"]
                ])])];
              });
            } }
        ], blockerItems, { caption: "Blocker rows", emptyLabel: "No blockers observed in supplied snapshot.", state: blockers.state });
    frag.appendChild(section("Blockers & open issues", {
      state: blockers.state,
      count: blockers.total_count !== undefined && blockers.total_count !== null ? blockers.total_count + " item(s)" : "count UNKNOWN",
      subtitle: "Derived from failing/blocked governance gates, rejected results, data integrity issues and unavailable sources in the supplied snapshot.",
      notes: blockers.notes
    }, blockerTable));

    if (vm.execution_nodes) {
      frag.appendChild(renderExecutionNodesBlock(vm.execution_nodes, { title: "Execution nodes (Overview)" }));
    }
    frag.appendChild(renderCoverageBlock(ov.coverage_summary, { title: "Coverage summary" }));
    if (Array.isArray(ov.notes) && ov.notes.length > 0) {
      frag.appendChild(el("div", { class: "card" }, notesList(ov.notes)));
    }
    return frag;
  }

  function renderCode(vm) {
    var code = vm.code || {};
    var frag = document.createDocumentFragment();
    frag.appendChild(screenHeader("code", code.state || vm.state));
    frag.appendChild(section("Code metrics", {
      state: code.state,
      subtitle: "Repository/commit activity from supplied snapshots. LOC, commits and files are activity, not quality proof."
    }, metricsGrid(code.measurements, "Code metrics", code.state)));

    var rc = code.repositories_commits || {};
    var repos = Array.isArray(rc.repositories) ? rc.repositories : [];
    var commits = Array.isArray(rc.commits) ? rc.commits : [];
    frag.appendChild(section("Repositories & changed files / commits", {
      state: rc.state,
      count: typeof rc.total_commits === "number" ? rc.total_commits + " commit(s)" : "count UNKNOWN",
      subtitle: "Exact repository:sha commits with file/LOC category breakdowns and evidence references.",
      notes: rc.notes
    }, [
      metricsGrid(rc.measurements, "Repository/commit metrics", rc.state),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Repositories" }), el("span", { class: "section-count", text: repos.length + " row(s)" })]),
        repos.length === 0
          ? emptyState("No repository rows supplied (" + (rc.state || "UNKNOWN") + ").", rc.state || "UNKNOWN")
          : dataTable([
              { label: "Repository / project", render: function (row) {
                  if (row.kind === "bounded_context") { return el("code", { text: row.context_id || row.id }); }
                  if (row.kind === "repository_inventory") { return el("code", { text: row.repository || row.id }); }
                  return row.project_id || row.id;
                } },
              { label: "Name", render: function (row) { return row.name || "UNKNOWN"; } },
              { label: "Ownership / target repo", render: function (row) {
                  if (row.kind === "bounded_context") { return pillList([row.target_repo || "UNKNOWN"], "UNKNOWN"); }
                  return pillList(row.repositories, "UNKNOWN");
                } },
              { label: "Modules / layer / dirty", render: function (row) {
                  if (row.kind === "bounded_context") {
                    return el("span", { class: "cell-stack" }, [
                      el("span", { class: "small", text: (row.module_count === null || row.module_count === undefined ? "UNKNOWN" : String(row.module_count)) + " module(s) · " + (row.lines === null || row.lines === undefined ? "lines UNKNOWN" : String(row.lines) + " lines") }),
                      el("span", { class: "small muted", text: "layer " + (row.layer === null || row.layer === undefined ? "UNKNOWN" : String(row.layer)) })
                    ]);
                  }
                  if (row.kind === "repository_inventory") {
                    return el("span", { class: "cell-stack" }, [
                      el("span", { class: "small", text: (row.modules === null || row.modules === undefined ? "UNKNOWN" : String(row.modules)) + " modules · " + (row.bounded_contexts === null || row.bounded_contexts === undefined ? "UNKNOWN" : String(row.bounded_contexts)) + " contexts · " + (row.target_repositories_proposed === null || row.target_repositories_proposed === undefined ? "UNKNOWN" : String(row.target_repositories_proposed)) + " proposed target repos" }),
                      el("span", { class: "small muted", text: "HEAD " + String(row.commit_sha || "UNKNOWN").slice(0, 12) + " · " + (row.branch || "UNKNOWN") + " · " + (row.dirty === true ? "dirty" : row.dirty === false ? "clean" : "dirty UNKNOWN") })
                    ]);
                  }
                  return formatCell(null);
                } },
              { label: "Status", render: function (row) {
                  if (row.kind === "bounded_context") { return statusCell(row.status || "UNKNOWN"); }
                  if (row.kind === "repository_inventory") { return row.dirty === true ? badge("DIRTY") : row.dirty === false ? badge("CLEAN") : badge("UNKNOWN"); }
                  return badge("OBSERVED");
                } },
              { label: "", render: function (row) {
                  return inspectButton(row, "Repository/ownership " + (row.repository || row.context_id || row.project_id || row.id), function (item) {
                    var groups = Array.isArray(item.inventory_groups) ? item.inventory_groups : [];
                    var groupText = groups.length ? groups.map(function (group) { return (group.id || "group") + "=" + (group.files === null || group.files === undefined ? "UNKNOWN" : group.files) + " files"; }).join("; ") : "none";
                    var moduleNames = Array.isArray(item.module_names) ? item.module_names : [];
                    return [extraSection("Repository / module ownership", [kvList([
                      ["Kind", item.kind || "UNKNOWN"],
                      ["Repository", item.repository || item.project_id || item.context_id || "UNKNOWN"],
                      ["Name", item.name || "UNKNOWN"],
                      ["Branch", item.branch || "UNKNOWN"],
                      ["Commit SHA", item.commit_sha || "UNKNOWN"],
                      ["Dirty", item.dirty === null || item.dirty === undefined ? "UNKNOWN" : String(item.dirty) + (item.dirty_count === null || item.dirty_count === undefined ? "" : " (" + item.dirty_count + " entries)")],
                      ["Modules", item.modules === null || item.modules === undefined ? "UNKNOWN" : String(item.modules)],
                      ["Bounded contexts", item.bounded_contexts === null || item.bounded_contexts === undefined ? "UNKNOWN" : String(item.bounded_contexts)],
                      ["Internal edges", item.internal_edges === null || item.internal_edges === undefined ? "UNKNOWN" : String(item.internal_edges)],
                      ["Externals", item.external_dependencies === null || item.external_dependencies === undefined ? "UNKNOWN" : String(item.external_dependencies)],
                      ["Target repo / ownership", item.target_repo || item.ownership || "UNKNOWN"],
                      ["Layer", item.layer === null || item.layer === undefined ? "UNKNOWN" : String(item.layer)],
                      ["Lines", item.lines === null || item.lines === undefined ? "UNKNOWN" : String(item.lines)],
                      ["Proposed target repos", item.target_repositories_proposed === null || item.target_repositories_proposed === undefined ? "UNKNOWN" : String(item.target_repositories_proposed)],
                      ["Physical split performed", item.physical_split_performed === null || item.physical_split_performed === undefined ? "UNKNOWN" : String(item.physical_split_performed)],
                      ["Inventory groups", groupText],
                      ["Module names", moduleNames.length ? moduleNames.join(", ") : "UNKNOWN"]
                    ])])];
                  });
                } }
            ], repos, { caption: "Repositories and module ownership", emptyLabel: "No repositories supplied.", state: rc.state })
      ]),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Commits" }), el("span", { class: "section-count", text: commits.length + " row(s)" })]),
        commits.length === 0
          ? emptyState("No commit rows supplied (" + (rc.state || "UNKNOWN") + ").", rc.state || "UNKNOWN")
          : dataTable([
              { label: "SHA", render: function (row) { return el("code", { text: row.short_sha || row.sha || "UNKNOWN" }); } },
              { label: "Repository / branch", render: function (row) {
                  return el("span", { class: "cell-stack" }, [el("span", { text: row.repository || "UNKNOWN" }), el("span", { class: "small muted", text: row.branch || "UNKNOWN" })]);
                } },
              { label: "Subject", render: function (row) { return row.subject || "UNKNOWN"; } },
              { label: "Files", className: "numeric", render: function (row) {
                  var files = row.files || {};
                  return files.total === null || files.total === undefined ? "UNKNOWN" : String(files.total);
                } },
              { label: "LOC + / −", className: "numeric", render: function (row) {
                  var loc = row.loc || {};
                  return (loc.added === null || loc.added === undefined ? "UNKNOWN" : "+" + loc.added) + " / " + (loc.deleted === null || loc.deleted === undefined ? "UNKNOWN" : "−" + loc.deleted);
                } },
              { label: "Committed", className: "nowrap", render: function (row) { return el("code", { text: row.committed_at || "UNKNOWN" }); } },
              { label: "", render: function (row) {
                  return inspectButton(row, "Commit " + (row.short_sha || row.sha || ""), function (item) {
                    return [extraSection("Commit detail", [kvList([
                      ["Commit ID", item.id],
                      ["SHA", item.sha],
                      ["Repository", item.repository],
                      ["Branch", item.branch],
                      ["Files", JSON.stringify(item.files)],
                      ["LOC", JSON.stringify(item.loc)],
                      ["Categories", JSON.stringify(item.category_breakdown)],
                      ["Dirty worktrees", item.dirty_worktrees === null || item.dirty_worktrees === undefined ? "UNKNOWN" : String(item.dirty_worktrees)],
                      ["Tasks", Array.isArray(item.task_ids) && item.task_ids.length ? item.task_ids.join(", ") : "UNKNOWN"]
                    ])])];
                  });
                } }
            ], commits, { caption: "Commits", emptyLabel: "No commits supplied.", state: rc.state })
      ])
    ]));

    var contracts = code.contracts || {};
    frag.appendChild(section("API / event contracts registry", {
      state: contracts.state,
      subtitle: "Contracts, revisions, consumers and Git lineage resolution.",
      notes: contracts.notes
    }, renderGovernanceSubblock("contracts", contracts)));

    var sql = code.sql || {};
    frag.appendChild(section("SQL schema, migrations & drift", {
      state: sql.state,
      subtitle: "Expected, reproduced and runtime schema observations; migration forward/rollback checks.",
      notes: sql.notes
    }, renderGovernanceSubblock("sql", sql)));

    var arch = code.architecture_solid || {};
    var checks = Array.isArray(arch.items) ? arch.items : [];
    var findings = Array.isArray(arch.findings) ? arch.findings : [];
    frag.appendChild(section("Architecture & SOLID findings", {
      state: arch.state,
      subtitle: "Executable architecture checks and findings. SOLID review is qualitative; no compliance percentage is fabricated.",
      notes: arch.notes
    }, [
      metricsGrid(arch.measurements, "Architecture/SOLID measurements", arch.state),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Architecture checks" }), el("span", { class: "section-count", text: checks.length + " row(s)" })]),
        checks.length === 0
          ? emptyState("No architecture checks supplied (" + (arch.state || "UNKNOWN") + ").", arch.state || "UNKNOWN")
          : dataTable([
              { label: "Check", render: function (row) { return el("code", { text: row.check_id || row.id }); } },
              { label: "Type / subject", render: function (row) { return (row.check_type || "UNKNOWN") + " · " + (row.subject || "UNKNOWN"); } },
              { label: "Rule", render: function (row) { return el("code", { text: row.rule || "UNKNOWN" }); } },
              { label: "Verification", render: function (row) { return statusCell(row.verification_status); } },
              { label: "Findings", className: "numeric", render: function (row) { return formatCell(row.findings_count); } },
              { label: "Scope / profile", render: function (row) { return el("span", { class: "small muted", text: (row.profile || "UNKNOWN") + " · " + (row.check_scope || "scope UNKNOWN") }); } },
              { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
              { label: "", render: function (row) {
                  return inspectButton(row, "Architecture check " + (row.check_id || row.id), function (item) {
                    return [extraSection("Architecture / SOLID check", [kvList([
                      ["Check ID", item.check_id || item.id],
                      ["Check type", item.check_type || "UNKNOWN"],
                      ["Rule", item.rule || "UNKNOWN"],
                      ["Subject", item.subject || "UNKNOWN"],
                      ["Verification status", item.verification_status || "UNKNOWN"],
                      ["Violations count", item.violations_count === null || item.violations_count === undefined ? "UNKNOWN" : String(item.violations_count)],
                      ["Findings", item.findings_count === null || item.findings_count === undefined ? "UNKNOWN" : String(item.findings_count)],
                      ["Files checked", item.files_checked === null || item.files_checked === undefined ? "UNKNOWN" : String(item.files_checked)],
                      ["Profile", item.profile || "UNKNOWN"],
                      ["Scope", item.check_scope || "UNKNOWN"],
                      ["Current pass eligible", item.current_pass_eligible === null || item.current_pass_eligible === undefined ? "UNKNOWN" : String(item.current_pass_eligible)],
                      ["Notes", Array.isArray(item.notes) && item.notes.length ? item.notes.join(" | ") : "none"],
                      ["Freshness", freshnessText(item.freshness)]
                    ]), inspectChips(item)])];
                  });
                } }
            ], checks, { caption: "Architecture checks", emptyLabel: "No architecture checks supplied.", state: arch.state })
      ]),
      el("div", { class: "subsection" }, [
        el("div", { class: "subsection-title" }, [el("span", { text: "Findings" }), el("span", { class: "section-count", text: findings.length + " row(s)" })]),
        findings.length === 0
          ? emptyState("No architecture findings supplied; absence in snapshot is not proof of compliance.", arch.state || "UNKNOWN")
          : dataTable([
              { label: "Severity", render: function (row) { return statusCell(row.severity); } },
              { label: "Rule", render: function (row) { return el("code", { text: row.rule || "UNKNOWN" }); } },
              { label: "Message", render: function (row) { return row.message || "UNKNOWN"; } },
              { label: "Location", render: function (row) {
                  var loc = row.path ? row.path + (row.line !== null && row.line !== undefined ? ":" + row.line : "") : "UNKNOWN";
                  return el("code", { text: loc });
                } },
              { label: "Baseline / principle", render: function (row) {
                  return el("span", { class: "small muted", text: (row.baseline_status || "UNKNOWN") + " · " + (row.principle || "UNKNOWN") });
                } },
              { label: "", render: function (row) {
                  return inspectButton(row, "Finding " + (row.rule || row.id), function (item) {
                    return [extraSection("Architecture finding", [kvList([
                      ["Rule", item.rule || "UNKNOWN"],
                      ["Code", item.code || "UNKNOWN"],
                      ["Severity", item.severity || "UNKNOWN"],
                      ["Original severity", item.original_severity || "UNKNOWN"],
                      ["Baseline status", item.baseline_status || "UNKNOWN"],
                      ["Principle", item.principle || "UNKNOWN"],
                      ["Check", item.check_id || "UNKNOWN"],
                      ["Message", item.message || "UNKNOWN"],
                      ["Path", item.path || "UNKNOWN"],
                      ["Line", item.line === null || item.line === undefined ? "UNKNOWN" : String(item.line)],
                      ["Source", item.source || "UNKNOWN"],
                      ["Freshness", freshnessText(item.freshness)]
                    ])])];
                  });
                } }
            ], findings, { caption: "Architecture findings", emptyLabel: "No architecture findings supplied.", state: arch.state })
      ])
    ]));

    frag.appendChild(renderCoverageBlock(code.coverage, { title: "Test coverage (line / branch / changed-line / regression)" }));

    var ci = code.ci_mr_evidence || {};
    var mrs = Array.isArray(ci.merge_requests) ? ci.merge_requests : [];
    var pipelines = Array.isArray(ci.pipelines) ? ci.pipelines : [];
    var evidence = Array.isArray(ci.evidence) ? ci.evidence : [];
    var ciChildren = [metricsGrid(ci.measurements, "CI/MR measurements", ci.state)];
    ciChildren.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Merge requests" }), el("span", { class: "section-count", text: mrs.length + " row(s)" })]),
      mrs.length === 0
        ? emptyState("No merge request rows supplied (" + (ci.state || "UNKNOWN") + "). Live GitLab/GitHub APIs are not queried.", ci.state || "UNKNOWN")
        : dataTable([
            { label: "MR", render: function (row) { return el("code", { text: (row.repository || "UNKNOWN") + "!" + (row.iid === null || row.iid === undefined ? "?" : row.iid) }); } },
            { label: "State", render: function (row) { return statusCell(String(row.state || "UNKNOWN").toUpperCase()); } },
            { label: "Draft", render: function (row) { return row.draft === true ? "draft" : row.draft === false ? "ready" : "UNKNOWN"; } },
            { label: "Branches", render: function (row) { return el("code", { text: (row.source_branch || "UNKNOWN") + " → " + (row.target_branch || "UNKNOWN") }); } },
            { label: "Head SHA", className: "nowrap", render: function (row) { return el("code", { text: row.head_sha || "UNKNOWN" }); } },
            { label: "Updated", className: "nowrap", render: function (row) { return el("code", { text: row.updated_at || "UNKNOWN" }); } },
            { label: "", render: function (row) { return inspectButton(row, "Merge request !" + (row.iid === null || row.iid === undefined ? "?" : row.iid)); } }
          ], mrs, { caption: "Merge requests", emptyLabel: "No merge requests supplied.", state: ci.state })
    ]));
    ciChildren.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Pipelines / CI" }), el("span", { class: "section-count", text: pipelines.length + " row(s)" })]),
      pipelines.length === 0
        ? emptyState("No pipeline rows supplied (" + (ci.state || "UNKNOWN") + "). CI success is not production acceptance.", ci.state || "UNKNOWN")
        : dataTable([
            { label: "Pipeline", render: function (row) { return el("code", { text: String(row.pipeline_id || "UNKNOWN") }); } },
            { label: "Status", render: function (row) { return statusCell(String(row.status || "UNKNOWN").toUpperCase()); } },
            { label: "Project", render: function (row) { return row.project_id || "UNKNOWN"; } },
            { label: "Ref", render: function (row) { return el("code", { text: row.ref || "UNKNOWN" }); } },
            { label: "SHA", className: "nowrap", render: function (row) { return el("code", { text: row.sha || "UNKNOWN" }); } },
            { label: "Duration", className: "numeric", render: function (row) { return row.duration_seconds === null || row.duration_seconds === undefined ? "UNKNOWN" : String(row.duration_seconds) + "s"; } },
            { label: "", render: function (row) { return inspectButton(row, "Pipeline " + String(row.pipeline_id || "")); } }
          ], pipelines, { caption: "Pipelines", emptyLabel: "No pipelines supplied.", state: ci.state })
    ]));
    ciChildren.push(el("div", { class: "subsection" }, [
      el("div", { class: "subsection-title" }, [el("span", { text: "Evidence & artifact links" }), el("span", { class: "section-count", text: evidence.length + " row(s)" })]),
      evidence.length === 0
        ? emptyState("No evidence links supplied (" + (ci.state || "UNKNOWN") + ").", ci.state || "UNKNOWN")
        : dataTable([
            { label: "Kind", render: function (row) { return row.evidence_kind || "UNKNOWN"; } },
            { label: "Evidence / ID", render: function (row) {
                return el("span", { class: "cell-stack" }, [
                  el("span", { class: "small", text: row.evidence_id || row.id || "UNKNOWN" }),
                  row.project_id ? el("span", { class: "small muted", text: "project=" + row.project_id + (row.task_id ? " · task=" + row.task_id : "") }) : null
                ]);
              } },
            { label: "Reference", render: function (row) {
                var url = safeUrl(row.reference);
                return url ? el("a", { href: url, text: row.reference }) : el("code", { text: row.reference || "UNKNOWN" });
              } },
            { label: "Status", render: function (row) { return statusCell(row.entry_status || row.status); } },
            { label: "SHA-256", className: "nowrap", render: function (row) { return el("code", { text: row.sha256 ? String(row.sha256).slice(0, 16) + "…" : "UNKNOWN" }); } },
            { label: "", render: function (row) {
                return inspectButton(row, "Evidence " + (row.evidence_id || row.reference || row.id), function (item) {
                  return [extraSection("Evidence reference", [kvList([
                    ["Evidence ID", item.evidence_id || item.id],
                    ["Kind", item.evidence_kind || "UNKNOWN"],
                    ["Entry status", item.entry_status || "UNKNOWN"],
                    ["Path / reference", item.reference || "UNKNOWN"],
                    ["Path status", item.status || "UNKNOWN"],
                    ["Project", item.project_id || "UNKNOWN"],
                    ["Task", item.task_id || (Array.isArray(item.task_ids) && item.task_ids.length ? item.task_ids.join(", ") : "UNKNOWN")],
                    ["MR", item.mr || "UNKNOWN"],
                    ["Pipeline", item.pipeline || "UNKNOWN"],
                    ["URL", item.url || "UNKNOWN"],
                    ["Source SHA", item.source_sha || "UNKNOWN"],
                    ["Candidate SHA", item.candidate_sha || "UNKNOWN"],
                    ["Key files", Array.isArray(item.key_files) && item.key_files.length ? item.key_files.join(", ") : "UNKNOWN"],
                    ["Notes", item.notes || "UNKNOWN"]
                  ])])];
                });
              } }
          ], evidence, { caption: "Evidence links", emptyLabel: "No evidence links supplied.", state: ci.state })
    ]));
    frag.appendChild(section("CI, MRs & evidence links", {
      state: ci.state,
      subtitle: "Local evidence snapshots only; live GitLab/GitHub/CI/Railway state is not queried.",
      notes: ci.notes
    }, ciChildren));
    if (Array.isArray(code.notes) && code.notes.length > 0) {
      frag.appendChild(el("div", { class: "card" }, notesList(code.notes)));
    }
    return frag;
  }

  function linkStatusItems(label, block, key) {
    var item = block && typeof block === "object" ? block : {};
    var nodes = [];
    nodes.push(el("div", { class: "subsection-title" }, [el("span", { text: label }), badge(item.status || "UNKNOWN")]));
    if (item.note) {
      nodes.push(el("p", { class: "small muted", text: String(item.note) }));
    }
    var items = Array.isArray(item.items) ? item.items : [];
    if (items.length > 0) {
      nodes.push(el("ul", { class: "ref-list" }, items.map(function (entry) {
        var primary = entry.contract_id || entry.canon_id || entry.path || entry.id || "UNKNOWN";
        var detail = entry.relation || entry.status || entry.overall_verdict || entry.severity || entry.title || "";
        return el("li", {}, [
          badge(entry.kind || key || "record"),
          el("div", { class: "ref-main" }, [el("code", { text: String(primary) })]),
          el("div", { class: "ref-meta" }, [
            detail ? el("span", { class: "small muted", text: String(detail) }) : null,
            entry.path ? el("span", { class: "pill", text: "path=" + entry.path }) : null,
            entry.rule ? el("span", { class: "pill", text: "rule=" + entry.rule }) : null,
            entry.line !== null && entry.line !== undefined ? el("span", { class: "pill", text: "line=" + entry.line }) : null
          ])
        ]);
      })));
    }
    return nodes;
  }

  function renderAgentDetail(row) {
    var extras = [];
    extras.push(extraSection("Agent identity & task", [kvList([
      ["AgentID", row.agent_id],
      ["RoleID", row.role_id],
      ["Roles", Array.isArray(row.roles) && row.roles.length ? row.roles.join(", ") : "UNKNOWN"],
      ["TeamID", row.team_id || "UNKNOWN"],
      ["Project", row.project_id || "UNKNOWN"],
      ["Status", row.status || "UNKNOWN"],
      ["Current task", row.current_task || "UNKNOWN"],
      ["Task class", row.task_class || "UNKNOWN"],
      ["Runs", String(row.run_count) + " · " + (row.run_status_counts ? JSON.stringify(row.run_status_counts) : "UNKNOWN")],
      ["Sessions", String(row.session_count)],
      ["Model profiles", Array.isArray(row.model_profile_ids) && row.model_profile_ids.length ? row.model_profile_ids.join(", ") : "UNKNOWN"],
      ["Git branch", row.git && row.git.branch ? row.git.branch : "UNKNOWN (" + (row.git && row.git.branch_status ? row.git.branch_status : "UNKNOWN") + ")"],
      ["Git SHA", row.git && row.git.sha ? row.git.sha : "UNKNOWN"]
    ])]));
    var ctx = row.context || {};
    var fresh = ctx.freshness || {};
    extras.push(extraSection("Context freshness / checkpoint / compaction", [kvList([
      ["Freshness", String(fresh.status || "UNKNOWN") + " · " + freshnessText(fresh)],
      ["Checkpoint", ctx.checkpoint && ctx.checkpoint.status === "VALUE" ? String(ctx.checkpoint.value) : "UNKNOWN"],
      ["Compaction", ctx.compaction && ctx.compaction.status === "VALUE" ? String(ctx.compaction.value) : "UNKNOWN"]
    ])]));
    extras.push(extraSection("Contracts", []
      .concat(linkStatusItems("Owned contracts", row.contracts ? row.contracts.owned : null, "contract"))
      .concat(linkStatusItems("Consumed contracts", row.contracts ? row.contracts.consumed : null, "contract"))));
    extras.push(extraSection("Applicable canons", linkStatusItems("Project-scoped canons", row.canons, "canon")));
    extras.push(extraSection("Violations", linkStatusItems("Linked violations", row.violations, "rule")));
    extras.push(extraSection("Quality links", linkStatusItems("Linked quality results", row.quality_links, "record")));
    return extras;
  }

  function renderRoleDetail(row) {
    return [extraSection("Declared ownership role", [kvList([
      ["Role ID", row.role_id || "UNKNOWN"],
      ["Role / direction", row.role_name || "UNKNOWN"],
      ["Agent binding", row.agent_id || "UNKNOWN"],
      ["Team binding", row.team_id || "UNKNOWN"],
      ["Project", row.project_id || "UNKNOWN"],
      ["Task links", row.task_links || "UNKNOWN"],
      ["Source", row.source_path || "UNKNOWN"],
      ["Source line", row.source_line === null || row.source_line === undefined ? "UNKNOWN" : String(row.source_line)],
      ["Status", row.status || "UNKNOWN"]
    ])])];
  }

  function renderAgents(vm) {
    var agents = vm.agents || {};
    var frag = document.createDocumentFragment();
    frag.appendChild(screenHeader("agents", agents.state || vm.state));
    frag.appendChild(section("Agent execution metrics", {
      state: agents.state,
      subtitle: "Distinct unique agents, runs, sessions and accepted tasks; context/recovery stay UNKNOWN or NOT_RUN when unrecorded."
    }, metricsGrid(agents.measurements, "Agent metrics", agents.state)));

    var rows = Array.isArray(agents.rows) ? agents.rows : [];
    var agentRows = rows.filter(function (row) { return !row || row.kind !== "role_assignment"; });
    var roleRows = rows.filter(function (row) { return row && row.kind === "role_assignment"; });
    var tableNode = agentRows.length === 0
      ? emptyState("No persistent agent rows supplied (" + (agents.state || "UNKNOWN") + "). Agent identity requires an analytics snapshot or source-attributed records; UNKNOWN is not zero.", agents.state || "UNKNOWN")
      : dataTable([
          { label: "AgentID", render: function (row) { return el("code", { text: row.agent_id || row.id }); } },
          { label: "RoleID", render: function (row) { return row.role_id || "UNKNOWN"; } },
          { label: "TeamID", render: function (row) { return row.team_id || "UNKNOWN"; } },
          { label: "Status", render: function (row) { return statusCell(row.status); } },
          { label: "Current task", render: function (row) { return row.current_task || "UNKNOWN"; } },
          { label: "Task class", render: function (row) { return row.task_class || "UNKNOWN"; } },
          { label: "Runs / sessions", className: "numeric", render: function (row) { return slashCell(row.run_count, row.session_count); } },
          { label: "Git SHA", className: "nowrap", render: function (row) { return el("code", { text: row.git && row.git.sha ? row.git.sha : "UNKNOWN" }); } },
          { label: "Context", render: function (row) { return statusCell(row.context && row.context.freshness ? row.context.freshness.status : "UNKNOWN"); } },
          { label: "", render: function (row) { return inspectButton(row, "Agent " + (row.agent_id || row.id), renderAgentDetail); } }
        ], agentRows, { caption: "Persistent agents", emptyLabel: "No agent rows supplied.", state: agents.state });

    var countText = typeof agents.total_count === "number" ? agentRows.length + " shown of " + agents.total_count + " persistent agent key(s)" : "agent count " + (agents.state || "UNKNOWN");
    if (roleRows.length > 0) {
      countText += " · " + roleRows.length + " declared role row(s)";
    }
    frag.appendChild(section("Persistent agents", {
      state: agents.state,
      count: countText,
      subtitle: "Open an agent to inspect owned/consumed contracts, applicable canons, context continuity, violations and quality links. Teams/roles are UNKNOWN unless source-attributed.",
      notes: agents.notes
    }, tableNode));

    if (roleRows.length > 0) {
      frag.appendChild(section("Declared ownership roles & task links", {
        state: "PARTIAL",
        count: roleRows.length + " role row(s)",
        subtitle: "Source-attributed role declarations (AGENTS.md ownership directions); agent/team bindings and task links remain UNKNOWN unless explicitly attributed.",
        notes: ["Role declarations are ownership directions, not agent performance data, scoring or ranking."]
      }, dataTable([
        { label: "Role ID", render: function (row) { return el("code", { text: row.role_id || row.id }); } },
        { label: "Role / direction", render: function (row) { return row.role_name || "UNKNOWN"; } },
        { label: "Source", render: function (row) { return el("code", { text: (row.source_path || "UNKNOWN") + (row.source_line ? ":" + row.source_line : "") }); } },
        { label: "Agent / team binding", render: function (row) { return "agent=" + (row.agent_id || "UNKNOWN") + " · team=" + (row.team_id || "UNKNOWN"); } },
        { label: "Task links", render: function (row) { return row.task_links || "UNKNOWN"; } },
        { label: "Status", render: function (row) { return statusCell(row.status || "DECLARED"); } },
        { label: "", render: function (row) { return inspectButton(row, "Role " + (row.role_id || row.id), renderRoleDetail); } }
      ], roleRows, { caption: "Declared ownership roles", emptyLabel: "No role rows supplied.", state: "PARTIAL" })));
    }
    if (vm.execution_nodes) {
      frag.appendChild(renderExecutionNodesBlock(vm.execution_nodes, { title: "Execution nodes" }));
    }
    return frag;
  }

  function renderProfileDetail(row) {
    var extras = [];
    extras.push(extraSection("Provider / model profile", [kvList([
      ["Profile ID", row.profile_id || row.id],
      ["Provider", row.provider || "UNKNOWN"],
      ["Model ID", Array.isArray(row.model_ids) ? (row.model_ids.join(", ") || "UNKNOWN") : (row.model_id || "UNKNOWN")],
      ["Version", row.version || "UNKNOWN"],
      ["Reasoning profile", row.reasoning_profile || "UNKNOWN"],
      ["Variant", row.variant || "UNKNOWN"],
      ["Roles", Array.isArray(row.roles) && row.roles.length ? row.roles.join(", ") : "UNKNOWN"],
      ["Task classes", Array.isArray(row.task_classes) && row.task_classes.length ? row.task_classes.join(", ") : "UNKNOWN"]
    ])]));
    extras.push(extraSection("Usage & cost attribution", [
      el("p", { class: "small muted", text: "Per-profile usage/cost values are UNKNOWN unless explicitly attributed in the source snapshot. Global aggregate metrics are shown above and never assigned to a profile." }),
      metricsGrid(row.usage, "Profile usage", "UNKNOWN")
    ]));
    extras.push(extraSection("Outcomes & quality attribution", [
      metricsGrid(row.quality_attribution, "Profile quality attribution", "UNKNOWN")
    ]));
    return extras;
  }

  function metricTable(metrics) {
    return dataTable([
      { label: "Metric", render: function (row) { return row.label || row.id; } },
      { label: "Status", render: function (row) { return statusCell(row.status); } },
      { label: "Value", render: function (row) {
          if (row.value === null || row.value === undefined) { return el("span", { class: "cell-missing", text: "UNKNOWN" }); }
          return String(row.value) + (row.unit ? " " + row.unit : "");
        } },
      { label: "Definition", render: function (row) { return row.definition || "UNKNOWN"; } }
    ], metrics, { caption: "Benchmark arm metrics", emptyLabel: "No metrics recorded.", state: "UNKNOWN" });
  }

  function renderModels(vm) {
    var models = vm.models || {};
    var frag = document.createDocumentFragment();
    frag.appendChild(screenHeader("models", models.state || vm.state));
    frag.appendChild(section("Model, usage & cost metrics", {
      state: models.state,
      subtitle: "Tokens input/output/reasoning/cache and actual provider cost vs UNKNOWN. Quality and resource verdicts are separate; no scoring/ranking."
    }, metricsGrid(models.measurements, "Model metrics", models.state)));

    var profiles = Array.isArray(models.profiles) ? models.profiles : [];
    var profileTable = profiles.length === 0
      ? emptyState("No model profiles supplied (" + (models.state || "UNKNOWN") + ").", models.state || "UNKNOWN")
      : dataTable([
          { label: "Profile", render: function (row) { return el("code", { text: row.profile_id || row.id }); } },
          { label: "Provider", render: function (row) { return row.provider || "UNKNOWN"; } },
          { label: "Model / version", render: function (row) {
              var ids = Array.isArray(row.model_ids) && row.model_ids.length ? row.model_ids.join(", ") : (row.model_id || "UNKNOWN");
              return el("span", { class: "cell-stack" }, [el("span", { text: ids }), el("span", { class: "small muted", text: "version: " + (row.version || "UNKNOWN") })]);
            } },
          { label: "Reasoning profile", render: function (row) { return row.reasoning_profile || "UNKNOWN"; } },
          { label: "Roles", render: function (row) { return Array.isArray(row.roles) && row.roles.length ? row.roles.join(", ") : "UNKNOWN"; } },
          { label: "Task classes", render: function (row) { return Array.isArray(row.task_classes) && row.task_classes.length ? row.task_classes.join(", ") : "UNKNOWN"; } },
          { label: "Usage / cost", render: function (row) {
              var first = Array.isArray(row.usage) && row.usage.length ? row.usage[0] : null;
              return statusCell(first ? first.status : "UNKNOWN");
            } },
          { label: "", render: function (row) { return inspectButton(row, "Model profile " + (row.profile_id || row.id), renderProfileDetail); } }
        ], profiles, { caption: "Model profiles", emptyLabel: "No model profiles supplied.", state: models.state });

    frag.appendChild(section("Providers, models & reasoning profiles", {
      state: models.state,
      count: typeof models.total_profiles === "number" ? models.total_profiles + " profile(s)" : "count UNKNOWN",
      subtitle: "Persistent provider/model/version/reasoning profile rows with explicit per-profile attribution states.",
      notes: models.notes
    }, profileTable));

    var comparisons = Array.isArray(models.comparisons) ? models.comparisons : [];
    var comparisonChildren = [];
    if (comparisons.length === 0) {
      comparisonChildren.push(emptyState("No benchmark comparison datasets supplied (comparison state: " + (models.comparison_state || "NOT_RUN") + ").", models.comparison_state || "NOT_RUN"));
    } else {
      comparisons.forEach(function (comparison) {
        var arms = Array.isArray(comparison.arms) ? comparison.arms : [];
        var head = el("div", { class: "comparison-head" }, [
          el("strong", { text: comparison.dataset_id || comparison.id }),
          badge(comparison.status || "UNKNOWN"),
          badge(comparison.sufficient_evidence ? "SUFFICIENT_EVIDENCE" : "INSUFFICIENT_EVIDENCE"),
          el("span", { class: "small muted", text: "task class: " + (comparison.task_class || "UNKNOWN") + " · arms: " + String(comparison.arm_count) + " · n/arm min: " + (comparison.n_per_arm_min === null || comparison.n_per_arm_min === undefined ? "UNKNOWN" : String(comparison.n_per_arm_min)) })
        ]);
        var card = el("div", { class: "comparison-card" }, [
          head,
          el("p", { class: "comparison-reason", text: comparison.reason || "Comparison evidence state UNKNOWN." }),
          dataTable([
            { label: "Arm", render: function (row) { return el("code", { text: row.arm || row.id }); } },
            { label: "Context system", render: function (row) { return row.context_system || "UNKNOWN"; } },
            { label: "Model profile", render: function (row) { return el("code", { text: row.model_profile_id || "UNKNOWN" }); } },
            { label: "n/arm", className: "numeric", render: function (row) { return row.n_per_arm === null || row.n_per_arm === undefined ? "UNKNOWN" : String(row.n_per_arm); } },
            { label: "Oracle", render: function (row) { return row.oracle ? statusCell(row.oracle.status || "UNKNOWN") : badge("UNKNOWN"); } },
            { label: "Checks", render: function (row) {
                if (!row.oracle) { return "UNKNOWN"; }
                return slashCell(row.oracle.passed, row.oracle.total);
              } },
            { label: "Quality verdict", render: function (row) { return badge(row.quality_verdict || "UNKNOWN"); } },
            { label: "Resource verdict", render: function (row) { return badge(row.resource_verdict || "UNKNOWN"); } },
            { label: "Overall", render: function (row) { return badge(row.overall_verdict || "UNKNOWN"); } },
            { label: "Provider cost", render: function (row) { return badge(row.provider_cost_status || "UNKNOWN"); } },
            { label: "", render: function (row) {
                return inspectButton(row, "Benchmark arm " + (row.arm || ""), function (item) {
                  var metricRows = Array.isArray(item.metrics) ? item.metrics : [];
                  var nodes = [];
                  nodes.push(kvList([
                    ["Task class", item.task_class],
                    ["n per arm", item.n_per_arm === null || item.n_per_arm === undefined ? "UNKNOWN" : String(item.n_per_arm)],
                    ["Candidate SHA", item.candidate_sha || "UNKNOWN"],
                    ["Baseline SHA", item.baseline_sha || "UNKNOWN"],
                    ["Blind review", item.blind_review ? [item.blind_review.label, item.blind_review.verdict].filter(Boolean).join(" · ") : "UNKNOWN"],
                    ["Caveats", Array.isArray(item.caveats) && item.caveats.length ? item.caveats.join(" | ") : "none"]
                  ]));
                  if (metricRows.length > 0) {
                    nodes.push(metricTable(metricRows));
                  }
                  return [extraSection("Benchmark arm (no rank/score fields emitted)", nodes)];
                });
              } }
          ], arms, { caption: "Benchmark arms", emptyLabel: "No benchmark arms supplied.", state: comparison.status })
        ]);
        comparisonChildren.push(card);
      });
    }
    frag.appendChild(section("Model comparisons (evidence-bound, no ranking)", {
      state: models.comparison_state || "UNKNOWN",
      subtitle: "Conclusions require repeated comparable tasks. n=1 is screening only; no score, rank or model ordering is computed or displayed.",
      notes: ["Provider costs stay UNKNOWN when not reported; quality and resource verdicts are separate."]
    }, comparisonChildren));

    frag.appendChild(renderQualityBlock(models.quality || vm.quality, { title: "Cross-cutting quality (Q01–Q15)" }));
    return frag;
  }

  function renderSources(vm) {
    var panel = document.getElementById("sources-panel");
    var body = document.getElementById("sources-body");
    var countNode = document.getElementById("sources-count");
    if (!panel || !body) {
      return;
    }
    var sources = Array.isArray(vm.sources) ? vm.sources : [];
    panel.hidden = false;
    clear(body);
    if (countNode) {
      countNode.textContent = sources.length + " source input(s)";
    }
    var table = dataTable([
      { label: "Kind", render: function (row) { return row.kind || "UNKNOWN"; } },
      { label: "Path", render: function (row) { return el("code", { text: row.path || "UNKNOWN" }); } },
      { label: "Status", render: function (row) { return statusCell(row.status); } },
      { label: "Schema", render: function (row) { return el("code", { text: row.schema || "UNKNOWN" }); } },
      { label: "Observed", className: "nowrap", render: function (row) { return el("code", { text: row.observed_at || "UNKNOWN" }); } },
      { label: "Freshness", render: function (row) { return el("span", { class: "small", text: freshnessText(row.freshness) }); } },
      { label: "SHA status", render: function (row) {
          var known = (row.source_shas || []).filter(function (sha) { return sha && sha !== "UNKNOWN"; });
          return known.length ? badge("VALUE") : badge("UNKNOWN");
        } },
      { label: "Detail", render: function (row) { return row.detail || "UNKNOWN"; } },
      { label: "", render: function (row) {
          var known = (row.source_shas || []).some(function (sha) { return sha && sha !== "UNKNOWN"; });
          var pseudoRow = {
            provenance: {
              source_ids: [row.source_id],
              source_paths: [row.path],
              evidence_refs: row.evidence_refs || [],
              source_shas: row.source_shas || ["UNKNOWN"],
              candidate_shas: row.candidate_shas || ["UNKNOWN"],
              sha_status: known ? "VALUE" : "UNKNOWN",
              observed_at: row.observed_at,
              freshness: row.freshness,
              stale: row.freshness && row.freshness.status === "STALE",
              candidate_match: null,
              content_digests: row.content_digest ? [row.content_digest] : []
            },
            drilldown: {
              summary: row.detail || "Input source",
              references: [{
                kind: "source_file",
                ref: row.path || "UNKNOWN",
                status: row.status,
                path: row.path && row.path !== "(not provided)" ? row.path : undefined,
                evidence_ref: (row.evidence_refs || [])[0]
              }]
            }
          };
          return inspectButton(pseudoRow, "Source " + (row.source_id || row.kind || "input"));
        } }
    ], sources, { caption: "Input sources", emptyLabel: "No source rows supplied.", state: "UNKNOWN" });
    body.appendChild(table);
  }

  // ---------------------------------------------------------------------
  // header & render orchestration
  // ---------------------------------------------------------------------

  function updateHeader(vm) {
    var connectionBadge = document.querySelector("#connection-banner .badge");
    var connectionDetail = document.getElementById("connection-detail");
    var connection = vm.connection || {};
    if (connectionBadge) {
      connectionBadge.textContent = "CONNECTION: " + (connection.status || "UNKNOWN");
      connectionBadge.className = "badge status-" + statusTone(connection.status || "UNKNOWN");
    }
    if (connectionDetail) {
      connectionDetail.textContent = connection.detail || "Static read-only snapshot; live connections not queried.";
    }
    var meta = document.getElementById("topbar-meta");
    if (meta) {
      clear(meta);
      meta.appendChild(badge(vm.state || "UNKNOWN"));
      meta.appendChild(el("span", { class: "pill", text: "as_of=" + (vm.as_of || "UNKNOWN") }));
      if (vm.dataset_label) {
        meta.appendChild(el("span", { class: "pill", text: vm.dataset_label }));
      }
    }
    var summary = document.getElementById("header-summary");
    if (summary) {
      clear(summary);
      summary.hidden = false;
      var filters = vm.filters || {};
      var projects = Array.isArray(filters.project_ids) && filters.project_ids.length ? filters.project_ids.join(", ") : "UNKNOWN";
      summary.appendChild(el("span", { class: "small muted", text: "Snapshot filters:" }));
      summary.appendChild(el("span", { class: "pill", text: "projects=" + projects }));
      summary.appendChild(el("span", { class: "pill", text: "candidate_sha=" + (filters.candidate_sha || "UNKNOWN") }));
      summary.appendChild(el("span", { class: "pill", text: "max_age=" + (filters.max_age_seconds === null || filters.max_age_seconds === undefined ? "UNKNOWN" : filters.max_age_seconds + "s") }));
      if (filters.period && (filters.period.from_utc || filters.period.to_utc)) {
        summary.appendChild(el("span", { class: "pill", text: "period=" + (filters.period.from_utc || "…") + ".." + (filters.period.to_utc || "…") }));
      }
      if (filters.model) {
        summary.appendChild(el("span", { class: "pill", text: "model=" + filters.model }));
      }
      if (filters.role) {
        summary.appendChild(el("span", { class: "pill", text: "role=" + filters.role }));
      }
      if (filters.task_class) {
        summary.appendChild(el("span", { class: "pill", text: "task_class=" + filters.task_class }));
      }
      summary.appendChild(badge(filters.status || "UNKNOWN"));
    }
    var nav = Array.isArray(vm.navigation) ? vm.navigation : [];
    nav.forEach(function (item) {
      var target = document.querySelector('[data-nav-state="' + item.id + '"]');
      if (target) {
        target.textContent = item.state || "UNKNOWN";
        target.className = "nav-state state-" + statusTone(item.state || "UNKNOWN");
      }
    });
  }

  function renderScreen() {
    var root = document.getElementById("screen-root");
    if (!root) {
      return;
    }
    clear(root);
    var vm = appState.viewModel;
    if (!vm) {
      return;
    }
    var screen = appState.screen;
    var content;
    if (screen === "code") {
      content = renderCode(vm);
    } else if (screen === "agents") {
      content = renderAgents(vm);
    } else if (screen === "models") {
      content = renderModels(vm);
    } else {
      content = renderOverview(vm);
    }
    root.appendChild(content);
    var heading = root.querySelector(".screen-title");
    if (heading && typeof heading.focus === "function") {
      try {
        heading.focus({ preventScroll: true });
      } catch (err) {
        // ignore focus failure
      }
    }
  }

  function renderApp() {
    var vm = appState.viewModel;
    if (!vm) {
      return;
    }
    updateHeader(vm);
    renderSources(vm);
    renderScreen();
  }

  function loadViewModel() {
    showAppState("Loading console view model…", "loading");
    return fetch("/api/view-model", {
      method: "GET",
      cache: "no-store",
      headers: { "Accept": "application/json" },
      credentials: "same-origin"
    }).then(function (response) {
      if (!response.ok) {
        throw new Error("View model request failed with HTTP " + response.status);
      }
      appState.sourceLinksEnabled = Boolean(response.headers && response.headers.get("X-Console-Source-Links") === "enabled");
      return response.json();
    }).then(function (data) {
      if (!data || typeof data !== "object" || data.schema !== "alphadev.console-view-model/1") {
        throw new Error("Unexpected or invalid view model payload (schema mismatch).");
      }
      appState.viewModel = data;
      hideAppState();
      renderApp();
    }).catch(function (error) {
      appState.viewModel = null;
      appState.sourceLinksEnabled = false;
      var message = error && error.message ? error.message : "Unable to load the console view model.";
      showAppState("ERROR: " + message + " — no demo data is substituted. Serve a rendered view model with `alphadev_console.py serve`.", "error");
      var root = document.getElementById("screen-root");
      if (root) {
        clear(root);
      }
      document.querySelectorAll("[data-nav-state]").forEach(function (node) {
        node.textContent = "ERROR";
        node.className = "nav-state state-danger";
      });
    });
  }

  function init() {
    initTheme();
    initDrawer();
    initNavigation();
    loadViewModel();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
