(() => {
  "use strict";

  const view = {
    model: JSON.parse(document.getElementById("snapshot").textContent || "{}"),
    visible: [],
    selected: null,
    selectedEdge: null,
    activePanel: 0,
    token: decodeURIComponent(location.hash.slice(1)),
    live: location.protocol !== "file:",
    locked: false,
    dragging: null,
    shiftLink: null,
    debounce: null,
    pendingUndo: null,
    polling: null,
    tooltipTimer: null,
    lastVisit: Number(localStorage.getItem("careerseer.lastVisit") || 0),
    tableSort: { key: "rank", direction: 1 },
    zoom: 1,
    fitBox: null,
    viewBox: null,
    pan: null,
    pulsePending: true,
    showRemoved: false,
    previewEdge: null,
    previewStrength: null,
    lastEdgeAffected: null,
    hovered: null,
  };

  const viewPanels = ["network", "leads", "market", "runs"];
  const viewColors = ["var(--cluster-other)", "var(--cluster-1)", "var(--cluster-2)", "var(--cluster-3)",
    "var(--cluster-4)", "var(--cluster-5)", "var(--cluster-6)", "var(--cluster-7)", "var(--cluster-8)"];
  const viewSvgNs = "http://www.w3.org/2000/svg";
  const viewSnapshotBanner = document.getElementById("snapshot-banner");
  const viewStateBanner = document.getElementById("state-banner");
  const viewSvg = document.getElementById("network-svg");
  const viewDrawer = document.getElementById("detail-drawer");
  const viewTooltip = document.getElementById("tooltip");
  const viewToast = document.getElementById("toast");
  const viewTheme = document.getElementById("theme-select");

  function viewText(value, fallback = "—") {
    return value === null || value === undefined || value === "" ? fallback : String(value);
  }

  function viewNumber(value, fallback = 0) {
    const number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function viewBool(value) {
    if (typeof value === "boolean") return value;
    return ["true", "1", "yes"].includes(String(value ?? "").toLowerCase());
  }

  function viewLeads() { return Array.isArray(view.model.leads) ? view.model.leads : []; }
  function viewEdges() { return Array.isArray(view.model.edges) ? view.model.edges : []; }
  function viewClusters() { return Array.isArray(view.model.clusters) ? view.model.clusters : []; }
  function viewLead(id) { return viewLeads().find((lead) => lead.posting_id === id); }
  function viewColor(slot) { return viewColors[Math.min(8, Math.max(0, Number(slot) || 0))]; }
  function viewSlotClass(slot) {
    const value = Math.trunc(Number(slot) || 0);
    return value >= 1 && value <= 8 ? `slot-${value}` : "slot-other";
  }
  function viewNodeRadius(lead) { return 4 + 10 * Math.sqrt(Math.max(0, Math.min(1, viewNumber(lead.final_score)))); }

  function viewSetBanner(message, target = viewStateBanner) {
    target.textContent = message;
    target.hidden = !message;
  }

  function viewApplyTheme(theme) {
    const resolved = theme === "system" ? "" : theme;
    if (resolved) document.documentElement.setAttribute("data-theme", resolved);
    else document.documentElement.removeAttribute("data-theme");
    viewTheme.value = theme;
    localStorage.setItem("careerseer.theme", theme);
  }

  function viewFilters() {
    const clusterIds = [...document.querySelectorAll("#cluster-options input:checked")].map((input) => input.value);
    return {
      newOnly: document.getElementById("filter-new").checked,
      openOnly: document.getElementById("filter-open").checked,
      clusterIds,
      minimumScore: Number(document.getElementById("filter-score").value),
      query: document.getElementById("filter-search").value,
    };
  }

  function viewUpdateClusters() {
    const options = document.getElementById("cluster-options");
    const prior = new Set([...options.querySelectorAll("input:checked")].map((input) => input.value));
    options.replaceChildren();
    for (const cluster of viewClusters()) {
      const label = document.createElement("label"); label.className = "cluster-option";
      const input = document.createElement("input"); input.type = "checkbox";
      input.value = viewText(cluster.cluster_id, ""); input.checked = prior.has(input.value);
      const swatch = document.createElement("span"); swatch.className = `cluster-swatch ${viewSlotClass(cluster.slot)}`;
      const name = document.createElement("span"); name.textContent = viewText(cluster.name, "Other");
      label.append(input, swatch, name); options.append(label);
    }
  }

  function viewSetPanel(index) {
    view.activePanel = (index + viewPanels.length) % viewPanels.length;
    document.querySelectorAll(".panel[data-panel]").forEach((panel) => {
      const active = panel.dataset.panel === viewPanels[view.activePanel];
      panel.classList.toggle("active", active);
      panel.setAttribute("aria-hidden", String(!active));
    });
    document.getElementById("panel-counter").textContent = `${view.activePanel + 1} / ${viewPanels.length}`;
    view.selectedEdge = null;
  }

  function viewVisibleLeads() {
    return filterLeads(viewLeads(), viewFilters());
  }

  function viewBounds(leads) {
    const positioned = leads.filter((lead) => Number.isFinite(Number(lead.x)) && Number.isFinite(Number(lead.y)));
    if (!positioned.length) return null;
    const minX = Math.min(...positioned.map((lead) => Number(lead.x)));
    const maxX = Math.max(...positioned.map((lead) => Number(lead.x)));
    const minY = Math.min(...positioned.map((lead) => Number(lead.y)));
    const maxY = Math.max(...positioned.map((lead) => Number(lead.y)));
    const pad = Math.max(50, ...positioned.map(viewNodeRadius)) + 32;
    return { x: minX - pad, y: minY - pad, width: Math.max(1, maxX - minX + 2 * pad), height: Math.max(1, maxY - minY + 2 * pad) };
  }

  function viewSvgElement(tag, attributes = {}, text = undefined) {
    const element = document.createElementNS(viewSvgNs, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
    if (text !== undefined) element.textContent = String(text);
    return element;
  }

  function viewConvexHull(points) {
    const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
    if (sorted.length <= 2) return sorted;
    const cross = (o, a, b) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
    const lower = [];
    for (const point of sorted) {
      while (lower.length >= 2 && cross(lower.at(-2), lower.at(-1), point) <= 0) lower.pop();
      lower.push(point);
    }
    const upper = [];
    for (const point of [...sorted].reverse()) {
      while (upper.length >= 2 && cross(upper.at(-2), upper.at(-1), point) <= 0) upper.pop();
      upper.push(point);
    }
    lower.pop(); upper.pop();
    return [...lower, ...upper];
  }

  function viewHullPath(points, padding = 18, radius = 12) {
    if (!points.length) return "";
    if (points.length === 1) {
      const point = points[0];
      return `M ${point.x - padding} ${point.y} a ${padding} ${padding} 0 1 0 ${padding * 2} 0 a ${padding} ${padding} 0 1 0 ${-padding * 2} 0`;
    }
    const center = points.reduce((sum, point) => ({ x: sum.x + point.x / points.length, y: sum.y + point.y / points.length }), { x: 0, y: 0 });
    const expanded = points.map((point) => {
      const dx = point.x - center.x, dy = point.y - center.y;
      const length = Math.max(1, Math.hypot(dx, dy));
      return { x: point.x + dx / length * (padding + viewNodeRadius(point.lead)), y: point.y + dy / length * (padding + viewNodeRadius(point.lead)) };
    });
    return expanded.map((point, index) => {
      const next = expanded[(index + 1) % expanded.length];
      const vx = next.x - point.x, vy = next.y - point.y;
      const length = Math.max(1, Math.hypot(vx, vy));
      const inset = Math.min(radius, length / 3);
      const from = { x: point.x + vx / length * inset, y: point.y + vy / length * inset };
      const to = { x: next.x - vx / length * inset, y: next.y - vy / length * inset };
      return `${index === 0 ? `M ${to.x} ${to.y}` : `L ${to.x} ${to.y}`} Q ${next.x} ${next.y} ${from.x} ${from.y}`;
    }).join(" ") + " Z";
  }

  function viewRenderGraph() {
    const all = viewLeads();
    const visible = viewVisibleLeads();
    const positions = all.filter((lead) => Number.isFinite(Number(lead.x)) && Number.isFinite(Number(lead.y)));
    view.visible = visible;
    viewSvg.replaceChildren();
    const emptyHeading = document.querySelector("#empty-network strong");
    const clearButton = document.querySelector("#empty-network button");
    const noWorkbook = Boolean(view.model.meta?.no_workbook);
    const loadError = viewText(view.model.meta?.load_error, "");
    emptyHeading.textContent = loadError
      ? "CareerSeer could not load the lead book."
      : noWorkbook ? "No lead book found. Run CareerSeer to create one." : "No leads match these filters.";
    clearButton.hidden = noWorkbook || Boolean(loadError);
    const bounds = viewBounds(positions);
    if (!positions.length) {
      document.getElementById("empty-network").hidden = false;
      viewSvg.setAttribute("viewBox", "0 0 1200 760");
      document.getElementById("graph-legend").textContent = loadError
        ? `Load error: ${loadError}` : "Layout coordinates are not available yet.";
      return;
    }
    document.getElementById("empty-network").hidden = visible.length > 0;
    view.fitBox ??= { ...bounds };
    const currentBox = view.viewBox ?? view.fitBox;
    viewSvg.setAttribute("viewBox", `${currentBox.x} ${currentBox.y} ${currentBox.width} ${currentBox.height}`);
    const zoomMode = semanticZoom(view.zoom);

    const visibleIds = new Set(visible.map((lead) => lead.posting_id));
    const allEdges = viewEdges();
    const removedEdges = allEdges.filter((edge) => viewNumber(edge.strength, viewNumber(edge.computed_strength)) <= 0);
    const activeEdges = allEdges.filter((edge) => !removedEdges.includes(edge));
    const visibleEdges = activeEdges.filter((edge) => visibleIds.has(edge.a) && visibleIds.has(edge.b));
    const filteredEdges = activeEdges.filter((edge) => !visibleIds.has(edge.a) || !visibleIds.has(edge.b));
    const lod = edgeLevelOfDetail(visibleEdges, view.zoom, visibleEdges.length);
    const edges = [...lod.edges, ...filteredEdges, ...(view.showRemoved ? removedEdges : [])];
    const clusterNodes = new Map();
    for (const lead of positions) {
      const key = String(lead.cluster_id ?? "other");
      if (!clusterNodes.has(key)) clusterNodes.set(key, []);
      clusterNodes.get(key).push({ x: Number(lead.x), y: Number(lead.y), lead });
    }
    for (const cluster of viewClusters()) {
      const members = clusterNodes.get(String(cluster.cluster_id)) ?? [];
      if (!members.length) continue;
      const path = viewSvgElement("path", { d: viewHullPath(viewConvexHull(members), 18, 12), fill: viewColor(cluster.slot), class: "territory" });
      viewSvg.append(path);
      const minY = Math.min(...members.map((item) => item.y));
      const centerX = members.reduce((sum, item) => sum + item.x / members.length, 0);
      if (zoomMode.clusterNames) viewSvg.append(viewSvgElement("text", { x: centerX, y: minY - 24, "text-anchor": "middle", class: "territory-label" }, viewText(cluster.name, "Cluster")));
    }
    const leadById = new Map(all.map((lead) => [lead.posting_id, lead]));
    for (const edge of edges) {
      const a = leadById.get(edge.a), b = leadById.get(edge.b);
      if (!a || !b) continue;
      const edgeKey = `${edge.a}|${edge.b}`;
      const removed = removedEdges.includes(edge);
      const effective = view.previewEdge === edgeKey && view.previewStrength !== null
        ? view.previewStrength : viewNumber(edge.strength, viewNumber(edge.computed_strength));
      const dx = Number(b.x) - Number(a.x), dy = Number(b.y) - Number(a.y);
      const distance = Math.max(1, Math.hypot(dx, dy));
      const startRadius = viewNodeRadius(a), endRadius = viewNodeRadius(b);
      const x1 = Number(a.x) + dx / distance * startRadius;
      const y1 = Number(a.y) + dy / distance * startRadius;
      const x2 = Number(b.x) - dx / distance * endRadius;
      const y2 = Number(b.y) - dy / distance * endRadius;
      const intra = a.cluster_id === b.cluster_id;
      const filtered = !visibleIds.has(edge.a) || !visibleIds.has(edge.b);
      const selected = view.selectedEdge === edgeKey;
      const edgeDimmed = Boolean(view.selectedEdge && !selected);
      const selectedRelated = view.selected && (edge.a === view.selected || edge.b === view.selected);
      const classes = ["edge-line", intra ? "intra" : "bridge", filtered ? "filtered" : "", removed ? "removed" : "", edgeDimmed || (view.selected && !selectedRelated) ? "dimmed" : "", selectedRelated ? "selected-related" : "", viewBool(edge.edited) ? "edited" : "", selected ? "selected" : ""].filter(Boolean).join(" ");
      const color = intra ? viewColor(a.cluster_slot) : "var(--ink)";
      const path = viewSvgElement("path", {
        d: `M ${x1} ${y1} L ${x2} ${y2}`, class: classes, stroke: color,
        "stroke-width": .75 + 2.75 * Math.max(0, Math.min(1, effective)), "data-edge": `${edge.a}|${edge.b}`,
        "data-strength": effective, "data-computed": viewNumber(edge.computed_strength),
      });
      if (!filtered) {
        path.addEventListener("pointerenter", (event) => { viewToggleEdgeHover(edge, path, true); viewShowEdgeTooltip(edge, event); });
        path.addEventListener("pointerleave", () => { viewToggleEdgeHover(edge, path, false); viewHideTooltip(); });
        path.addEventListener("click", (event) => { event.stopPropagation(); viewSelectEdge(edge); });
      }
      viewSvg.append(path);
      if (viewBool(edge.edited)) {
        viewSvg.append(viewSvgElement("circle", { cx: (x1 + x2) / 2, cy: (y1 + y2) / 2, r: 2.5, class: "edge-handle", "data-edge": `${edge.a}|${edge.b}` }));
      }
    }
    const ordered = [...positions].sort((a, b) => viewNumber(a.rank, Infinity) - viewNumber(b.rank, Infinity)
      || String(a.posting_id).localeCompare(String(b.posting_id)));
    const neighbors = new Set();
    if (view.selected) for (const edge of viewEdges()) {
      if (edge.a === view.selected) neighbors.add(edge.b);
      if (edge.b === view.selected) neighbors.add(edge.a);
    }
    const labels = placeLabels(ordered.map((lead) => ({ ...lead, x: Number(lead.x) - currentBox.x, y: Number(lead.y) - currentBox.y, radius: viewNodeRadius(lead), selected: view.selected === lead.posting_id, neighbor: neighbors.has(lead.posting_id) })), { width: currentBox.width, height: currentBox.height, zoom: view.zoom });
    const labelById = new Map(labels.map((label) => [label.posting_id, label]));
    for (const lead of positions) {
      const nodeDimmed = (view.selected && view.selected !== lead.posting_id && !neighbors.has(lead.posting_id)) || (view.selectedEdge && !view.selectedEdge.split("|").includes(lead.posting_id));
      const group = viewSvgElement("g", { class: `node-group${visibleIds.has(lead.posting_id) ? "" : " filtered"}${nodeDimmed ? " dimmed" : ""}`, tabindex: 0, role: "button", "aria-label": tooltipText(lead), "data-id": lead.posting_id });
      const radius = viewNodeRadius(lead);
      const color = viewColor(lead.cluster_slot);
      group.append(viewSvgElement("circle", { cx: lead.x, cy: lead.y, r: radius + 2, class: "rescore-ring" }));
      group.append(viewSvgElement("circle", { cx: lead.x, cy: lead.y, r: radius, fill: color, class: `node-core${String(lead.status ?? "open").toLowerCase() === "open" ? "" : " closed"}` }));
      if (viewBool(lead.new)) group.append(viewSvgElement("circle", { cx: lead.x, cy: lead.y, r: radius + 3, class: "node-ring" }));
      if (viewBool(lead.pinned)) group.append(viewSvgElement("text", { x: Number(lead.x) + radius, y: Number(lead.y) - radius, class: "node-pin" }, "⌖"));
      if (lead.my_score !== null && lead.my_score !== "" && lead.my_score !== undefined) group.append(viewSvgElement("circle", { cx: lead.x, cy: lead.y, r: 2.5, class: "node-rated-dot" }));
      const selectedPair = view.selectedEdge?.split("|") ?? [];
      const edgeEndpoint = selectedPair.includes(lead.posting_id);
      if (view.selected === lead.posting_id || edgeEndpoint) group.append(viewSvgElement("circle", { cx: lead.x, cy: lead.y, r: radius + 6, class: "node-selection" }));
      if (edgeEndpoint) group.classList.add("edge-endpoint");
      const label = labelById.get(lead.posting_id);
      if (label) {
        const labelX = label.side === "left" ? Number(lead.x) - radius - 7 : Number(lead.x) + radius + 7;
        group.append(viewSvgElement("text", { x: labelX, y: Number(lead.y) + 4, class: "node-label", "text-anchor": label.side === "left" ? "end" : "start" }, label.text));
      }
      group.addEventListener("pointerenter", (event) => { view.hovered = lead.posting_id; viewRenderLabels(); viewShowLeadTooltip(lead, event); });
      group.addEventListener("pointermove", viewMoveTooltip);
      group.addEventListener("pointerleave", () => { view.hovered = null; viewRenderLabels(); viewHideTooltip(); });
      group.addEventListener("click", () => { if (!view.shiftLink) viewSelectLead(lead.posting_id); });
      group.addEventListener("keydown", (event) => { if (event.key === "Enter") viewSelectLead(lead.posting_id); });
      group.addEventListener("pointerdown", (event) => viewNodePointerDown(event, lead, group));
      group.addEventListener("pointerup", (event) => viewNodePointerUp(event, lead));
      group.addEventListener("dblclick", (event) => { event.stopPropagation(); if (viewBool(lead.pinned)) viewSendEdit({ kind: "pin", posting_id: lead.posting_id, x: null, y: null }); });
      viewSvg.append(group);
    }
    if (view.pulsePending) viewPulseNewNodes();
    viewRenderLegend(lod.hidden, visible.length, edges.length, removedEdges.length);
    viewRenderTable();
    viewRenderMarket();
    viewRenderRuns();
  }

  function viewRenderLabels() {
    const box = view.viewBox ?? view.fitBox;
    if (!box) return;
    const leads = viewLeads().filter((lead) => Number.isFinite(Number(lead.x)) && Number.isFinite(Number(lead.y)))
      .sort((a, b) => viewNumber(a.rank, Infinity) - viewNumber(b.rank, Infinity) || String(a.posting_id).localeCompare(String(b.posting_id)));
    const neighbors = new Set();
    if (view.selected) for (const edge of viewEdges()) {
      if (edge.a === view.selected) neighbors.add(edge.b);
      if (edge.b === view.selected) neighbors.add(edge.a);
    }
    const labels = placeLabels(leads.map((lead) => ({
      ...lead,
      x: Number(lead.x) - box.x,
      y: Number(lead.y) - box.y,
      radius: viewNodeRadius(lead),
      selected: view.selected === lead.posting_id,
      hovered: view.hovered === lead.posting_id,
      neighbor: neighbors.has(lead.posting_id),
    })), { width: box.width, height: box.height, zoom: view.zoom });
    const byId = new Map(labels.map((label) => [label.posting_id, label]));
    for (const lead of leads) {
      const group = viewSvg.querySelector(`[data-id="${CSS.escape(lead.posting_id)}"]`);
      if (!group) continue;
      group.querySelector(".node-label")?.remove();
      const label = byId.get(lead.posting_id);
      if (!label) continue;
      const radius = viewNodeRadius(lead);
      const labelX = label.side === "left" ? Number(lead.x) - radius - 7 : Number(lead.x) + radius + 7;
      group.append(viewSvgElement("text", { x: labelX, y: Number(lead.y) + 4, class: "node-label", "text-anchor": label.side === "left" ? "end" : "start" }, label.text));
    }
  }

  function viewPulseNewNodes() {
    view.pulsePending = false;
    const runId = viewText(view.model.meta?.run_id, "");
    if (!runId || localStorage.getItem("careerseer.pulsedRun") === runId) return;
    const fresh = [...viewSvg.querySelectorAll(".node-ring")]
      .map((ring) => ring.closest(".node-group"))
      .filter((group) => group && !group.classList.contains("filtered"))
      .sort((a, b) => viewNumber(viewLead(a.dataset.id)?.rank, Infinity) - viewNumber(viewLead(b.dataset.id)?.rank, Infinity));
    fresh.forEach((group, index) => setTimeout(() => group.classList.add("new-pulse"), index * 60));
    localStorage.setItem("careerseer.pulsedRun", runId);
  }

  function viewRenderLegend(hidden, leadCount, edgeCount, removedCount) {
    const legend = document.getElementById("graph-legend");
    legend.replaceChildren();
    const summary = document.createElement("span");
    summary.textContent = hidden ? `${hidden} weak links hidden` : `${leadCount} leads · ${edgeCount} links`;
    legend.append(summary);
    if (removedCount) {
      const label = document.createElement("label");
      const toggle = document.createElement("input"); toggle.type = "checkbox"; toggle.checked = view.showRemoved;
      toggle.addEventListener("change", () => { view.showRemoved = toggle.checked; viewRenderGraph(); });
      label.append(toggle, document.createTextNode(` Show ${removedCount} removed links`));
      legend.append(label);
    }
  }

  function viewToggleEdgeHover(edge, path, active) {
    const strength = viewNumber(edge.strength, viewNumber(edge.computed_strength));
    path.setAttribute("stroke-width", String(.75 + 2.75 * strength + (active ? 1 : 0)));
    for (const id of [edge.a, edge.b]) {
      viewSvg.querySelector(`[data-id="${CSS.escape(id)}"]`)?.classList.toggle("edge-end-hover", active);
    }
  }

  function viewRenderTable() {
    const body = document.getElementById("lead-rows");
    body.replaceChildren();
    document.getElementById("lead-count").textContent = `${view.visible.length} leads`;
    const tableLeads = [...view.visible].sort((a, b) => {
      const key = view.tableSort.key;
      const av = key === "rank" ? viewNumber(a.rank, Infinity) : a[key];
      const bv = key === "rank" ? viewNumber(b.rank, Infinity) : b[key];
      const comparison = typeof av === "number" && typeof bv === "number"
        ? av - bv : String(av ?? "").localeCompare(String(bv ?? ""), undefined, { sensitivity: "base" });
      return comparison * view.tableSort.direction || String(a.posting_id).localeCompare(String(b.posting_id));
    });
    for (const [index, lead] of tableLeads.entries()) {
      const row = document.createElement("tr");
      row.dataset.id = lead.posting_id;
      const cells = [String(index + 1), "", viewText(lead.company), viewText(lead.location), viewText(lead.cluster_name), viewNumber(lead.final_score).toFixed(2), viewText(lead.status, "open"), ""];
      for (let i = 0; i < cells.length; i += 1) {
        const cell = document.createElement("td");
        if (i === 1) {
          const name = document.createElement("span"); name.className = "lead-name"; name.textContent = viewText(lead.title, "Untitled role");
          if (viewBool(lead.new)) { const pill = document.createElement("span"); pill.className = "new-pill"; pill.textContent = "NEW"; name.append(pill); }
          cell.append(name);
        } else if (i === 7) {
          const input = document.createElement("input"); input.type = "number"; input.min = "0"; input.max = "1"; input.step = "0.01";
          input.value = lead.my_score === null || lead.my_score === "" ? "" : String(lead.my_score);
          input.disabled = !view.live || !view.token; input.title = viewEditReason(); input.setAttribute("aria-label", `My score for ${viewText(lead.title)}`);
          input.addEventListener("click", (event) => event.stopPropagation());
          input.addEventListener("change", (event) => { event.stopPropagation(); viewSendEdit({ kind: "rescore", posting_id: lead.posting_id, score: input.value === "" ? null : Number(input.value) }); });
          cell.append(input);
        } else {
          cell.textContent = cells[i];
          if (i === 5) cell.className = "score-cell";
        }
        row.append(cell);
      }
      row.addEventListener("click", () => { viewSetPanel(0); viewSelectLead(lead.posting_id); });
      body.append(row);
    }
  }

  function viewRenderMarket() {
    const root = document.getElementById("cluster-cards");
    root.replaceChildren();
    for (const cluster of viewClusters()) {
      const members = view.visible.filter((lead) => lead.cluster_id === cluster.cluster_id);
      if (!members.length) continue;
      const card = document.createElement("article"); card.className = "cluster-card";
      const swatch = document.createElement("span"); swatch.className = `cluster-swatch ${viewSlotClass(cluster.slot)}`;
      const name = document.createElement("strong"); name.className = "cluster-name"; name.textContent = viewText(cluster.name, "Other");
      const count = document.createElement("span"); count.className = "cluster-meta"; count.textContent = `${members.length} roles`;
      const newCount = members.filter((lead) => viewBool(lead.new)).length;
      const remoteShare = members.filter((lead) => viewBool(lead.remote)).length / members.length;
      const stats = document.createElement("span"); stats.className = "cluster-meta"; stats.textContent = `${newCount} NEW · ${Math.round(remoteShare * 100)}% remote`;
      const medianScore = [...members].map((lead) => viewNumber(lead.final_score)).sort((a, b) => a - b)[Math.floor(members.length / 2)];
      const bar = document.createElement("span"); bar.className = "median-bar";
      const fill = document.createElement("progress"); fill.max = 1; fill.value = Math.max(0, Math.min(1, medianScore)); bar.append(fill);
      const companyNames = [...new Set(members.map((lead) => viewText(lead.company, "")).filter(Boolean))].slice(0, 3);
      const companies = document.createElement("span"); companies.className = "company-list"; companies.textContent = companyNames.join(", ") || "No company data";
      card.append(swatch, name, count, bar, stats, companies); root.append(card);
    }
  }

  function viewRenderRuns() {
    const body = document.getElementById("run-rows"); body.replaceChildren();
    const runs = [...(view.model.runs ?? [])].reverse();
    const newRuns = runs.filter((run) => Date.parse(String(run.as_of ?? "")) > view.lastVisit);
    document.getElementById("new-since").textContent = newRuns.length ? `${newRuns.length} new run${newRuns.length === 1 ? "" : "s"} since your last visit` : "No new runs since your last visit";
    for (const run of runs) {
      const row = document.createElement("tr");
      for (const value of [run.as_of, run.mode, run.status, run.new, run.closed, run.sources, run.budget_spent]) {
        const cell = document.createElement("td");
        cell.textContent = typeof value === "object" && value !== null ? JSON.stringify(value) : viewText(value);
        row.append(cell);
      }
      body.append(row);
    }
  }

  function viewSelectLead(id) {
    view.selected = id; view.selectedEdge = null;
    viewRenderGraph();
    const lead = viewLead(id);
    if (!lead) return;
    viewDrawer.hidden = false;
    viewRenderLeadDrawer(lead);
  }

  function viewRenderLeadDrawer(lead) {
    viewDrawer.replaceChildren();
    const close = document.createElement("button"); close.className = "quiet-button drawer-close"; close.type = "button"; close.textContent = "×"; close.setAttribute("aria-label", "Close details");
    close.addEventListener("click", () => { view.selected = null; viewDrawer.hidden = true; viewRenderGraph(); });
    const title = document.createElement("h2");
    const link = document.createElement("a");
    const safeUrl = safeExternalUrl(lead.url ?? "");
    if (safeUrl) { link.href = safeUrl; link.target = "_blank"; link.rel = "noopener noreferrer"; }
    else { link.setAttribute("aria-disabled", "true"); link.title = "No safe posting URL is available."; }
    link.textContent = viewText(lead.title, "Untitled role");
    title.append(link);
    const company = document.createElement("p"); company.className = "company-line"; company.textContent = `${viewText(lead.company, "Unknown company")} · ${viewText(lead.location)}`;
    const intro = document.createElement("div"); intro.className = "eyebrow"; intro.textContent = viewBool(lead.new) ? "NEW LEAD" : String(lead.status ?? "open").toUpperCase();
    viewDrawer.append(close, intro, title, company);
    const score = document.createElement("div"); score.className = "hero-score"; score.textContent = viewNumber(lead.final_score).toFixed(2);
    const explain = document.createElement("div"); explain.className = "score-explainer"; explain.textContent = `base ${viewNumber(lead.base_score).toFixed(2)} + network ${viewNumber(lead.network_adjustment) >= 0 ? "+" : ""}${viewNumber(lead.network_adjustment).toFixed(2)}`;
    viewDrawer.append(score, explain);
    const inputSection = viewSection("Your input");
    const scoreWrap = document.createElement("div"); scoreWrap.className = "edit-row";
    const number = document.createElement("input"); number.type = "number"; number.min = "0"; number.max = "1"; number.step = "0.01"; number.value = lead.my_score === null || lead.my_score === "" ? "" : String(lead.my_score); number.disabled = !view.live || !view.token; number.title = viewEditReason(); number.setAttribute("aria-label", "My score");
    const range = document.createElement("input"); range.type = "range"; range.min = "0"; range.max = "1"; range.step = "0.01"; range.value = number.value || viewNumber(lead.final_score).toFixed(2); range.disabled = number.disabled; range.title = number.title; range.setAttribute("aria-label", "My score slider");
    const sendScore = () => viewDebouncedEdit({ kind: "rescore", posting_id: lead.posting_id, score: number.value === "" ? null : Number(number.value) });
    number.addEventListener("change", sendScore); range.addEventListener("input", () => { number.value = range.value; sendScore(); });
    scoreWrap.append(number, range); inputSection.append(viewLabel("My score", scoreWrap));
    const status = document.createElement("select"); status.disabled = number.disabled; status.title = number.title;
    for (const value of ["", "interested", "applied", "interviewing", "rejected", "not_for_me"]) {
      const option = document.createElement("option"); option.value = value; option.textContent = value ? value.replaceAll("_", " ") : "No status"; status.append(option);
    }
    status.value = viewText(lead.my_status, ""); status.addEventListener("change", () => viewSendEdit({ kind: "status", posting_id: lead.posting_id, status: status.value || null }));
    inputSection.append(viewLabel("Status", status));
    const notes = document.createElement("textarea"); notes.value = viewText(lead.notes, ""); notes.disabled = number.disabled; notes.title = number.title;
    notes.addEventListener("change", () => viewSendEdit({ kind: "notes", posting_id: lead.posting_id, notes: notes.value }));
    inputSection.append(viewLabel("Notes", notes));
    viewDrawer.append(inputSection);
    const breakdown = viewSection("Why this score");
    const contributions = [...(lead.breakdown ?? [])].sort((a, b) => Math.abs(viewNumber(b.contribution)) - Math.abs(viewNumber(a.contribution)));
    for (const item of contributions) {
      const row = document.createElement("div"); row.className = "contribution";
      const name = document.createElement("span"); name.className = "contribution-name"; name.textContent = viewText(item.name);
      const value = document.createElement("span"); value.className = "contribution-value"; value.textContent = `${viewNumber(item.contribution) >= 0 ? "+" : ""}${viewNumber(item.contribution).toFixed(2)}`;
      const track = document.createElement("span"); track.className = "bar-track";
      const fill = document.createElement("progress"); fill.className = `bar-fill${viewNumber(item.contribution) >= 0 ? " positive" : " negative"}`;
      fill.max = 1; fill.value = Math.min(1, Math.abs(viewNumber(item.contribution))); track.append(fill);
      row.append(name, value, track); breakdown.append(row);
    }
    viewDrawer.append(breakdown);
    const bridges = (lead.breakdown ?? []).filter((item) => item.kind === "bridge");
    if (bridges.length) {
      const section = viewSection("Bridges");
      const chips = document.createElement("div"); chips.className = "chip-row";
      for (const item of bridges) {
        const chip = document.createElement("span"); chip.className = "chip";
        chip.textContent = `${viewText(item.name)} · ${viewNumber(item.value).toFixed(2)}`;
        chips.append(chip);
      }
      section.append(chips); viewDrawer.append(section);
    }
    const propagation = (lead.breakdown ?? []).filter((item) => item.kind === "propagation");
    if (propagation.length) {
      const section = viewSection("Network adjustment");
      for (const item of propagation) {
        const row = document.createElement("div"); row.className = "contribution";
        const name = document.createElement("span"); name.className = "contribution-name"; name.textContent = viewText(item.detail || item.name);
        const value = document.createElement("span"); value.className = "contribution-value"; value.textContent = `${viewNumber(item.contribution) >= 0 ? "+" : ""}${viewNumber(item.contribution).toFixed(3)}`;
        row.append(name, value); section.append(row);
      }
      viewDrawer.append(section);
    }
    const evidence = viewSection("Network and evidence");
    const cluster = document.createElement("span"); cluster.className = "chip"; cluster.textContent = viewText(lead.cluster_name, "Other cluster");
    const location = document.createElement("span"); location.className = "chip"; location.textContent = viewText(lead.location, "Location unknown");
    const pins = document.createElement("span"); pins.className = "chip"; pins.textContent = viewBool(lead.pinned) ? "Pinned position" : "Computed position";
    const row = document.createElement("div"); row.className = "chip-row"; row.append(cluster, location, pins); evidence.append(row);
    for (const item of (lead.breakdown ?? []).filter((entry) => entry.kind === "evidence")) {
      const line = document.createElement("p"); line.className = "evidence-line"; line.textContent = viewText(item.detail || item.name);
      evidence.append(line);
    }
    viewDrawer.append(evidence);
  }

  function viewSelectEdge(edge) {
    view.selected = null;
    view.selectedEdge = `${edge.a}|${edge.b}`;
    viewDrawer.hidden = false;
    viewRenderGraph();
    viewRenderEdgeDrawer(edge);
  }

  function viewRenderEdgeDrawer(edge) {
    viewDrawer.replaceChildren();
    const close = document.createElement("button"); close.className = "quiet-button drawer-close"; close.type = "button"; close.textContent = "×"; close.setAttribute("aria-label", "Close edge details");
    close.addEventListener("click", () => { view.selectedEdge = null; viewDrawer.hidden = true; viewRenderGraph(); });
    viewDrawer.append(close);
    const heading = document.createElement("span"); heading.className = "eyebrow"; heading.textContent = "NETWORK LINK"; viewDrawer.append(heading);
    for (const id of [edge.a, edge.b]) {
      const lead = viewLead(id); const title = document.createElement("div"); title.className = "edge-title";
      const swatch = document.createElement("span"); swatch.className = `cluster-swatch ${viewSlotClass(lead?.cluster_slot)}`;
      const text = document.createElement("span"); text.textContent = viewText(lead?.title, "Unknown job"); title.append(swatch, text); viewDrawer.append(title);
    }
    const edit = viewSection("Link strength");
    const computed = viewNumber(edge.computed_strength); const existing = edge.my_strength === "" || edge.my_strength === null ? viewNumber(edge.strength, computed) : viewNumber(edge.my_strength);
    const value = document.createElement("div"); value.className = "hero-score"; value.textContent = existing.toFixed(2); edit.append(value);
    const detail = document.createElement("div"); detail.className = "score-explainer"; detail.textContent = `computed ${computed.toFixed(2)}`; edit.append(detail);
    const slider = document.createElement("input"); slider.type = "range"; slider.min = "0"; slider.max = "1"; slider.step = "0.01"; slider.value = String(existing); slider.disabled = !view.live || !view.token; slider.title = viewEditReason(); slider.setAttribute("aria-label", "Link strength");
    slider.addEventListener("input", () => { value.textContent = Number(slider.value).toFixed(2); viewDebouncedEdit({ kind: "edge", a: edge.a, b: edge.b, op: Number(slider.value) === 0 ? "remove" : "set", strength: Number(slider.value) || null }); });
    edit.append(viewLabel("Strength", slider));
    const affectedKey = `${edge.a}|${edge.b}`;
    const affected = view.lastEdgeAffected?.key === affectedKey ? view.lastEdgeAffected.leads : [];
    const affectedSection = viewSection("Jobs affected by this link");
    if (!affected.length) {
      const note = document.createElement("p"); note.className = "evidence-line"; note.textContent = "No rescored jobs reported for this link."; affectedSection.append(note);
    } else {
      for (const [id, delta] of affected) {
        const note = document.createElement("p"); note.className = "evidence-line";
        note.textContent = `${viewText(viewLead(id)?.title, id)} · ${delta >= 0 ? "+" : ""}${Number(delta).toFixed(2)}`;
        affectedSection.append(note);
      }
    }
    viewDrawer.append(affectedSection);
    const actions = document.createElement("div"); actions.className = "edge-actions";
    const reset = document.createElement("button"); reset.type = "button"; reset.className = "quiet-button"; reset.textContent = "Reset to computed"; reset.disabled = slider.disabled;
    reset.addEventListener("click", () => viewSendEdit({ kind: "edge", a: edge.a, b: edge.b, op: "reset", strength: null }));
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "quiet-button danger"; remove.textContent = "Remove link"; remove.disabled = slider.disabled;
    remove.addEventListener("click", () => viewSendEdit({ kind: "edge", a: edge.a, b: edge.b, op: "remove", strength: null }));
    actions.append(reset, remove); edit.append(actions); viewDrawer.append(edit);
  }

  function viewSection(title) {
    const section = document.createElement("section"); section.className = "drawer-section";
    const heading = document.createElement("h3"); heading.textContent = title; section.append(heading); return section;
  }

  function viewLabel(name, control) {
    const label = document.createElement("label"); label.className = "field-label"; label.append(document.createTextNode(name), control); return label;
  }

  function viewEditReason() {
    if (!view.live) return "Snapshot mode: open with the CareerSeer launcher to edit.";
    if (!view.token) return "No session token: start CareerSeer with the launcher to edit.";
    if (view.locked) return "Your edits are saved; close the workbook in Excel to refresh it.";
    return "";
  }

  function viewShowLeadTooltip(lead, event) {
    clearTimeout(view.tooltipTimer);
    view.tooltipTimer = setTimeout(() => {
      viewTooltip.replaceChildren();
      const score = document.createElement("strong"); score.textContent = viewNumber(lead.final_score).toFixed(2);
      const rest = document.createElement("span");
      const state = viewBool(lead.new) ? "NEW" : String(lead.status ?? "open").toLowerCase() === "open" ? "" : "closed";
      rest.textContent = `${viewText(lead.title)} · ${viewText(lead.company)} · ${viewText(lead.location)} · ${viewText(lead.cluster_name, "Other")}${state ? ` · ${state}` : ""}${viewBool(lead.pinned) ? " · pinned" : ""}`;
      viewTooltip.append(score, rest); viewTooltip.hidden = false; viewMoveTooltip(event);
    }, 80);
  }

  function viewShowEdgeTooltip(edge, event) {
    clearTimeout(view.tooltipTimer);
    view.tooltipTimer = setTimeout(() => {
      viewTooltip.textContent = `link ${viewNumber(edge.strength).toFixed(2)} · computed ${viewNumber(edge.computed_strength).toFixed(2)}${viewBool(edge.edited) ? " · set by you" : ""}`;
      viewTooltip.hidden = false; viewMoveTooltip(event);
    }, 80);
  }

  function viewMoveTooltip(event) {
    if (viewTooltip.hidden) return;
    const offset = 12;
    const rect = viewTooltip.getBoundingClientRect();
    const x = Math.min(window.innerWidth - rect.width - 8, Math.max(8, event.clientX + offset));
    const y = Math.min(window.innerHeight - rect.height - 8, Math.max(8, event.clientY + offset));
    const horizontal = x < window.innerWidth / 3 ? "left" : x < window.innerWidth * 2 / 3 ? "center" : "right";
    const vertical = y < window.innerHeight / 3 ? "top" : y < window.innerHeight * 2 / 3 ? "middle" : "bottom";
    viewTooltip.dataset.position = `${vertical}-${horizontal}`;
  }

  function viewHideTooltip() { clearTimeout(view.tooltipTimer); viewTooltip.hidden = true; }

  function viewPoint(event) {
    const svgPoint = viewSvg.createSVGPoint(); svgPoint.x = event.clientX; svgPoint.y = event.clientY;
    const matrix = viewSvg.getScreenCTM();
    return matrix ? svgPoint.matrixTransform(matrix.inverse()) : { x: event.clientX, y: event.clientY };
  }

  function viewNodePointerDown(event, lead, group) {
    if (!view.live || !view.token) return;
    if (event.button !== 0) return;
    const point = viewPoint(event);
    if (event.shiftKey && view.live && view.token) {
      view.shiftLink = { from: lead.posting_id, x: point.x, y: point.y };
      const line = viewSvgElement("path", { d: `M ${lead.x} ${lead.y} L ${point.x} ${point.y}`, class: "edge-line bridge", id: "link-preview" });
      viewSvg.prepend(line); group.setPointerCapture?.(event.pointerId); event.preventDefault(); return;
    }
    view.dragging = { id: lead.posting_id, start: point, last: point, moved: false, old: { x: Number(lead.x), y: Number(lead.y) } };
    group.setPointerCapture?.(event.pointerId);
  }

  function viewNodePointerUp(event, lead) {
    if (view.shiftLink) {
      const source = view.shiftLink.from;
      const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(".node-group")?.dataset.id;
      view.shiftLink = null; document.getElementById("link-preview")?.remove();
      viewSvg.querySelectorAll(".link-target").forEach((node) => node.classList.remove("link-target"));
      if (target && source !== target) viewSendEdit({ kind: "edge", a: source < target ? source : target, b: source < target ? target : source, op: "add", strength: 0.5 });
      return;
    }
    if (view.dragging?.id === lead.posting_id) {
      const drag = view.dragging; view.dragging = null;
      if (drag.moved) viewSendEdit({ kind: "pin", posting_id: lead.posting_id, x: drag.last.x, y: drag.last.y });
    }
  }

  function viewGlobalPointerMove(event) {
    if (view.pan) {
      const rect = viewSvg.getBoundingClientRect();
      const dx = (event.clientX - view.pan.clientX) * view.pan.box.width / Math.max(1, rect.width);
      const dy = (event.clientY - view.pan.clientY) * view.pan.box.height / Math.max(1, rect.height);
      view.viewBox = { ...view.pan.box, x: view.pan.box.x - dx, y: view.pan.box.y - dy };
      viewRenderGraph();
      return;
    }
    const point = viewPoint(event);
    if (view.shiftLink) {
      const start = viewLead(view.shiftLink.from);
      const preview = document.getElementById("link-preview");
      if (start && preview) preview.setAttribute("d", `M ${start.x} ${start.y} L ${point.x} ${point.y}`);
      const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(".node-group");
      viewSvg.querySelectorAll(".link-target").forEach((node) => node.classList.toggle("link-target", node === target));
      return;
    }
    if (!view.dragging) return;
    const drag = view.dragging;
    if (Math.hypot(point.x - drag.start.x, point.y - drag.start.y) >= 4) drag.moved = true;
    if (!drag.moved) return;
    drag.last = point;
    const group = viewSvg.querySelector(`[data-id="${CSS.escape(drag.id)}"]`);
    if (group) group.setAttribute("transform", `translate(${point.x - drag.old.x} ${point.y - drag.old.y})`);
  }

  function viewDebouncedEdit(edit) {
    if (!view.live || !view.token) return;
    clearTimeout(view.debounce);
    if (edit.kind === "edge") {
      view.previewEdge = `${edit.a}|${edit.b}`;
      const edge = viewEdges().find((item) => `${item.a}|${item.b}` === view.previewEdge);
      view.previewStrength = edit.op === "remove" ? 0 : edit.op === "reset"
        ? viewNumber(edge?.computed_strength) : edit.strength;
      viewRenderGraph();
    }
    viewSetBanner("Saved — recomputing.");
    view.debounce = setTimeout(() => viewSendEdit(edit), 400);
  }

  function viewInverseEdit(edit) {
    if (edit.kind === "edge") {
      const edge = viewEdges().find((item) => item.a === edit.a && item.b === edit.b);
      if (!edge) return { ...edit, op: "remove", strength: null };
      const strength = viewNumber(edge.strength, viewNumber(edge.computed_strength));
      if (strength <= 0) return { ...edit, op: "remove", strength: null };
      if (edge.my_strength === null || edge.my_strength === "") return { ...edit, op: "reset", strength: null };
      return { ...edit, op: "set", strength: viewNumber(edge.my_strength) };
    }
    const lead = viewLead(edit.posting_id);
    if (!lead) return null;
    if (edit.kind === "rescore") return { ...edit, score: lead.my_score === "" ? null : lead.my_score };
    if (edit.kind === "status") return { ...edit, status: lead.my_status || null };
    if (edit.kind === "notes") return { ...edit, notes: lead.notes || "" };
    if (edit.kind === "pin") return viewBool(lead.pinned)
      ? { ...edit, x: Number(lead.x), y: Number(lead.y) }
      : { ...edit, x: null, y: null };
    return null;
  }

  async function viewSendEdit(edit) {
    if (!view.live || !view.token) return;
    const inverse = viewInverseEdit(edit);
    if (edit.kind === "edge") {
      view.previewEdge = `${edit.a}|${edit.b}`;
      const edge = viewEdges().find((item) => `${item.a}|${item.b}` === view.previewEdge);
      view.previewStrength = edit.op === "remove" ? 0 : edit.op === "reset"
        ? viewNumber(edge?.computed_strength) : edit.strength;
      viewRenderGraph();
    }
    try {
      viewSetBanner("Saved — recomputing.");
      const response = await fetch("/api/edits", { method: "POST", headers: { "Content-Type": "application/json", "X-CareerSeer-Token": view.token }, body: JSON.stringify([edit]) });
      if (!response.ok) throw new Error(`Edit rejected (${response.status})`);
      const result = await response.json();
      view.previewEdge = null; view.previewStrength = null;
      await viewRefresh(true);
      viewShowEditResult(edit, result, inverse);
      viewSetBanner(view.locked ? "Your edits are saved — close the workbook in Excel to refresh it." : "");
    } catch (error) {
      view.previewEdge = null; view.previewStrength = null; viewRenderGraph();
      viewSetBanner(`Could not save this edit: ${error.message}`);
    }
  }

  function viewShowEditResult(edit, result, inverse) {
    if (edit.kind === "edge") view.lastEdgeAffected = { key: `${edit.a}|${edit.b}`, leads: result.adjusted ?? [] };
    if (Array.isArray(result.moved)) {
      for (const [id, oldPoint, newPoint] of result.moved) {
        const lead = viewLead(id);
        if (lead) { lead.x = newPoint[0]; lead.y = newPoint[1]; }
        const old = oldPoint ?? [0, 0];
        const node = viewSvg.querySelector(`[data-id="${CSS.escape(id)}"]`);
        if (node) {
          const rect = viewSvg.getBoundingClientRect();
          const box = view.viewBox ?? view.fitBox;
          const dx = (old[0] - newPoint[0]) * rect.width / Math.max(1, box?.width ?? rect.width);
          const dy = (old[1] - newPoint[1]) * rect.height / Math.max(1, box?.height ?? rect.height);
          node.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "translate(0px, 0px)" }], { duration: 600, easing: "cubic-bezier(.2,.7,.2,1)" });
        }
      }
    }
    if (edit.kind === "rescore") {
      const events = scheduleRipple(edit.posting_id, result.adjusted ?? [], viewEdges());
      for (const event of events) {
        const node = viewSvg.querySelector(`[data-id="${CSS.escape(event.posting_id)}"]`);
        if (!node) continue;
        setTimeout(() => node.classList.add("ripple"), event.at_ms);
        if (event.hop > 0) {
          const lead = viewLead(event.posting_id);
          if (lead) {
            const label = viewSvgElement("text", { x: lead.x, y: Number(lead.y) - viewNodeRadius(lead) - 8, class: "delta-label" }, `${event.delta >= 0 ? "+" : ""}${event.delta.toFixed(2)}`);
            setTimeout(() => { label.classList.add("delta-rise"); viewSvg.append(label); }, event.at_ms);
          }
        }
      }
    }
    const adjustments = result.adjusted ?? [];
    const largest = [...adjustments].sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))[0];
    const largestLead = largest ? viewLead(largest[0]) : null;
    const largestText = largest ? ` · largest ${largest[1] >= 0 ? "+" : ""}${Number(largest[1]).toFixed(2)} ${viewText(largestLead?.title, "job")}` : "";
    const text = edit.kind === "edge" ? "Link updated. The network has been recomputed." : `${adjustments.length} jobs adjusted${largestText}`;
    viewToast.replaceChildren(document.createTextNode(text));
    const undo = document.createElement("button"); undo.type = "button"; undo.textContent = "Undo"; undo.addEventListener("click", () => viewUndo(edit)); viewToast.append(undo); viewToast.hidden = false;
    clearTimeout(view.pendingUndo?.timer);
    view.pendingUndo = { edit, inverse, timer: setTimeout(() => { viewToast.hidden = true; view.pendingUndo = null; }, 30000) };
  }

  async function viewUndo(edit) {
    const inverse = view.pendingUndo?.edit === edit ? view.pendingUndo.inverse : viewInverseEdit(edit);
    if (inverse) await viewSendEdit(inverse);
    viewToast.hidden = true; view.pendingUndo = null;
  }

  async function viewRefresh(force = false) {
    if (!view.live) return;
    try {
      const stateResponse = await fetch("/api/state", { cache: "no-store" });
      if (!stateResponse.ok) throw new Error(`State request failed (${stateResponse.status})`);
      const state = await stateResponse.json();
      view.locked = Boolean(state.locked);
      document.getElementById("live-status").textContent = "Live";
      if (state.workbook_mtime === null) {
        view.model.meta = { ...view.model.meta, no_workbook: true };
        viewSetBanner("");
        viewRenderGraph();
        return;
      }
      if (state.last_run_status === "degraded") viewSetBanner("The last run was degraded; some sources were unavailable.");
      else if (view.locked) viewSetBanner("Your edits are saved — close the workbook in Excel to refresh it.");
      else if (viewStateBanner.textContent.includes("Could not save")) viewSetBanner("");
      const mtime = state.workbook_mtime;
      if (force || mtime !== view.model.workbook_mtime) {
        const workbookResponse = await fetch("/CareerSeer-leads.xlsx", { cache: "no-store" });
        if (!workbookResponse.ok) throw new Error(`Could not read leads/CareerSeer-leads.xlsx (${workbookResponse.status})`);
        const workbook = await readCareerSeerWorkbook(await workbookResponse.arrayBuffer());
        view.model = workbookToModel(workbook); view.model.workbook_mtime = mtime;
        view.fitBox = null; view.viewBox = null; view.zoom = 1; view.pulsePending = true;
        document.getElementById("data-meta").textContent = viewText(view.model.meta?.generated_at ?? state.workbook_mtime, "Live data");
        viewUpdateClusters(); viewRenderGraph();
      }
    } catch {
      const loadError = view.model.meta?.load_error;
      viewSetBanner(loadError || `Load error: Could not read leads/CareerSeer-leads.xlsx. Check the workbook and try again.`);
    }
  }

  function viewFilterChanged() {
    document.getElementById("score-output").textContent = Number(document.getElementById("filter-score").value).toFixed(2);
    const selectedClusters = document.querySelectorAll("#cluster-options input:checked").length;
    document.getElementById("cluster-count").textContent = selectedClusters ? `(${selectedClusters})` : "";
    viewRenderGraph();
  }

  function viewMoveFocus(direction) {
    const nodes = [...viewSvg.querySelectorAll(".node-group:not(.filtered)")];
    if (!nodes.length) return;
    const current = nodes.findIndex((node) => node.dataset.id === view.selected);
    const next = (current + direction + nodes.length) % nodes.length;
    nodes[next].focus();
    viewSelectLead(nodes[next].dataset.id);
  }

  function viewKeyboard(event) {
    const target = event.target;
    const editing = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement;
    if (event.key === "Escape") {
      if (!document.getElementById("help-modal").hidden) document.getElementById("help-modal").hidden = true;
      else if (view.selected || view.selectedEdge) { view.selected = null; view.selectedEdge = null; viewDrawer.hidden = true; viewRenderGraph(); }
      return;
    }
    if (editing) return;
    if (event.key === "ArrowRight") { event.preventDefault(); if (!view.selectedEdge) viewSetPanel(view.activePanel + 1); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); if (!view.selectedEdge) viewSetPanel(view.activePanel - 1); }
    else if (event.key === "Tab") { event.preventDefault(); viewMoveFocus(event.shiftKey ? -1 : 1); }
    else if (event.key === "Enter" && view.selected) viewSelectLead(view.selected);
    else if (event.key === "/") { event.preventDefault(); document.getElementById("filter-search").focus(); }
    else if (event.key === "?") viewToggleHelp(true);
    else if (["[", "]"].includes(event.key) && view.selectedEdge) {
      const edge = viewEdges().find((item) => `${item.a}|${item.b}` === view.selectedEdge);
      if (edge) { event.preventDefault(); const current = viewNumber(edge.strength, viewNumber(edge.computed_strength)); const next = Math.max(0, Math.min(1, current + (event.key === "]" ? 0.05 : -0.05))); viewDebouncedEdit({ kind: "edge", a: edge.a, b: edge.b, op: next ? "set" : "remove", strength: next || null }); }
    } else if (event.key === "Delete" && view.selectedEdge) {
      const [a, b] = view.selectedEdge.split("|"); viewSendEdit({ kind: "edge", a, b, op: "remove", strength: null });
    }
  }

  function viewToggleHelp(open) {
    const modal = document.getElementById("help-modal"); modal.hidden = !open;
    if (open) document.getElementById("close-help").focus();
  }

  function viewClearFilters() {
    document.getElementById("filter-new").checked = false;
    document.getElementById("filter-open").checked = true;
    document.querySelectorAll("#cluster-options input").forEach((input) => { input.checked = false; });
    document.getElementById("filter-score").value = "0";
    document.getElementById("filter-search").value = "";
    viewFilterChanged();
  }

  document.getElementById("previous-panel").addEventListener("click", () => viewSetPanel(view.activePanel - 1));
  document.getElementById("next-panel").addEventListener("click", () => viewSetPanel(view.activePanel + 1));
  document.getElementById("fit-button").addEventListener("click", () => {
    view.zoom = 1; view.viewBox = null; view.fitBox = null; viewRenderGraph();
  });
  for (const id of ["filter-new", "filter-open", "filter-score", "filter-search"]) {
    document.getElementById(id).addEventListener(id === "filter-search" ? "input" : "change", viewFilterChanged);
  }
  document.getElementById("cluster-options").addEventListener("change", viewFilterChanged);
  document.querySelectorAll("[data-clear-filters]").forEach((button) => button.addEventListener("click", viewClearFilters));
  viewTheme.value = localStorage.getItem("careerseer.theme") || "system";
  viewTheme.addEventListener("change", () => viewApplyTheme(viewTheme.value));
  viewApplyTheme(viewTheme.value);
  document.getElementById("help-button").addEventListener("click", () => viewToggleHelp(true));
  document.getElementById("close-help").addEventListener("click", () => viewToggleHelp(false));
  document.getElementById("help-modal").addEventListener("click", (event) => { if (event.target.id === "help-modal") viewToggleHelp(false); });
  document.addEventListener("keydown", viewKeyboard);
  document.addEventListener("pointermove", viewGlobalPointerMove);
  document.addEventListener("pointerup", () => { if (view.dragging?.moved) view.dragging = null; view.pan = null; });
  viewSvg.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.shiftKey || event.target.closest?.(".node-group, .edge-line, .edge-handle")) return;
    const box = view.viewBox ?? view.fitBox;
    if (box) view.pan = { clientX: event.clientX, clientY: event.clientY, box: { ...box } };
  });
  viewSvg.addEventListener("click", (event) => { if (event.target === viewSvg) { view.selected = null; view.selectedEdge = null; viewDrawer.hidden = true; viewRenderGraph(); } });
  viewSvg.addEventListener("wheel", (event) => {
    if (!view.selectedEdge) {
      event.preventDefault();
      const box = view.viewBox ?? view.fitBox;
      if (!box || !view.fitBox) return;
      const point = viewPoint(event);
      const factor = event.deltaY < 0 ? 0.85 : 1.18;
      const width = Math.max(view.fitBox.width / 6, Math.min(view.fitBox.width * 4, box.width * factor));
      const height = width * box.height / box.width;
      view.viewBox = {
        x: point.x - (point.x - box.x) * width / box.width,
        y: point.y - (point.y - box.y) * height / box.height,
        width,
        height,
      };
      view.zoom = view.fitBox.width / width;
      viewRenderGraph();
      return;
    }
    const edgeTarget = event.target.closest?.("[data-edge]");
    if (!edgeTarget || edgeTarget.getAttribute("data-edge") !== view.selectedEdge) return;
    const edge = viewEdges().find((item) => `${item.a}|${item.b}` === view.selectedEdge);
    if (!edge) return;
    event.preventDefault(); const current = viewNumber(edge.strength, viewNumber(edge.computed_strength));
    const next = Math.max(0, Math.min(1, current + (event.deltaY < 0 ? 0.02 : -0.02)));
    viewDebouncedEdit({ kind: "edge", a: edge.a, b: edge.b, op: next ? "set" : "remove", strength: next || null });
  }, { passive: false });

  document.querySelectorAll(".lead-table thead th").forEach((header, index) => {
    if (index >= 8) return;
    header.tabIndex = 0;
    header.setAttribute("role", "button");
    const keys = ["rank", "title", "company", "location", "cluster_name", "final_score", "status", "my_score"];
    const sort = () => {
      const key = keys[index];
      view.tableSort = { key, direction: view.tableSort.key === key ? -view.tableSort.direction : 1 };
      viewRenderTable();
    };
    header.addEventListener("click", sort);
    header.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); sort(); } });
  });

  viewUpdateClusters();
  viewRenderGraph();
  if (!view.live) {
    document.getElementById("live-status").textContent = "Snapshot";
    viewSetBanner(`Snapshot from ${viewText(view.model.meta?.generated_at, "the last workbook build")} · open with “Open CareerSeer” for live data and editing.`, viewSnapshotBanner);
  } else {
    document.getElementById("live-status").textContent = "Live";
    viewRefresh(true);
    view.polling = setInterval(() => viewRefresh(false), 5000);
  }
  viewRenderRuns();
  localStorage.setItem("careerseer.lastVisit", String(Date.now()));
})();
