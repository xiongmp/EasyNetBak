window.NB.ready(function initGraphPage() {
  "use strict";

  const root = document.getElementById("graph-app");
  const chartElement = document.getElementById("graph-chart");
  if (!root || !chartElement || typeof echarts === "undefined") return;

  const endpoint = root.dataset.endpoint || "/api/graph";
  const DENSE_GRAPH_NODE_THRESHOLD = 120;
  const SERVER_SEARCH_DELAY = 420;
  // Canvas keeps the force graph responsive when a resource scope contains
  // hundreds of nodes. Labels and the accessible list remain DOM-based.
  const chart = echarts.init(chartElement, null, { renderer: "canvas", useDirtyRect: true });
  const state = {
    mode: "resource",
    days: 7,
    view: "graph",
    anomalyFocus: false,
    payload: null,
    nodes: [],
    nodeMap: new Map(),
    filters: new Set(),
    search: "",
    searchContext: true,
    selectedId: "",
    selectedEdgeId: "",
    scope: { runId: "", groupId: "", platform: "", detail: false, query: "" },
    positionCache: new Map(),
    searchRequestTimer: null,
    requestId: 0,
  };

  const els = {
    loading: root.querySelector("[data-graph-loading]"),
    empty: root.querySelector("[data-graph-empty]"),
    status: root.querySelector("[data-graph-status]"),
    search: root.querySelector("[data-graph-search]"),
    searchMeta: root.querySelector("[data-search-meta]"),
    searchSummary: root.querySelector("[data-search-summary]"),
    searchContext: root.querySelector("[data-search-context]"),
    searchContextLabel: root.querySelector("[data-search-context-label]"),
    days: root.querySelector("[data-graph-days]"),
    daysLabel: root.querySelector("[data-window-label]"),
    filters: root.querySelector("[data-graph-filters]"),
    inspectorEmpty: root.querySelector("[data-inspector-empty]"),
    inspectorContent: root.querySelector("[data-inspector-content]"),
    inspectorType: root.querySelector("[data-inspector-type]"),
    inspectorIcon: root.querySelector("[data-inspector-icon]"),
    inspectorTitle: root.querySelector("[data-inspector-title]"),
    inspectorStatus: root.querySelector("[data-inspector-status]"),
    inspectorDetails: root.querySelector("[data-inspector-details]"),
    inspectorEvents: root.querySelector("[data-inspector-events]"),
    inspectorEventList: root.querySelector("[data-inspector-event-list]"),
    inspectorLink: root.querySelector("[data-inspector-link]"),
    inspectorExpand: root.querySelector("[data-inspector-expand]"),
    legendTypes: root.querySelector("[data-graph-legend-types]"),
    anomalyFocus: root.querySelector("[data-anomaly-focus]"),
    anomalyCount: root.querySelector("[data-anomaly-count]"),
    list: root.querySelector("[data-graph-list]"),
    listSummary: root.querySelector("[data-graph-list-summary]"),
    listBody: root.querySelector("[data-graph-list-body]"),
    stageOverline: root.querySelector("[data-stage-overline]"),
    stageTitle: root.querySelector("[data-stage-title]"),
    stageDescription: root.querySelector("[data-stage-description]"),
    truncation: root.querySelector("[data-graph-truncation]"),
    a11ySummary: root.querySelector("[data-graph-a11y-summary]"),
    graphViewButton: root.querySelector('[data-view-mode="graph"]'),
    overview: root.querySelector("[data-graph-overview]"),
  };

  const nodeTypes = ["group", "device", "template", "schedule", "run", "backup", "platform", "scope", "cluster"];
  const colors = {
    group: "#8667d6",
    device: "#356df3",
    template: "#0d9a91",
    schedule: "#d99018",
    run: "#b05ca6",
    backup: "#6b7d93",
    platform: "#5c8dae",
    scope: "#64748b",
    cluster: "#e06c3b",
  };
  const relationStyles = {
    contains: { color: "#8667d6", type: "solid" },
    targets: { color: "#d99018", type: "dotted" },
    starts_run: { color: "#b05ca6", type: "solid" },
    runs_on: { color: "#356df3", type: "solid" },
    produces_backup: { color: "#6b7d93", type: "solid" },
    contains_backup: { color: "#b05ca6", type: "dashed" },
    default_template: { color: "#8996a8", type: "dotted" },
    uses_template: { color: "#0d9a91", type: "solid" },
    aggregates: { color: "#e06c3b", type: "dashed" },
    includes_device: { color: "#e06c3b", type: "dotted" },
  };
  const icons = {
    group: "bi-folder2-open",
    device: "bi-hdd-network",
    template: "bi-terminal",
    schedule: "bi-clock-history",
    run: "bi-play-circle",
    backup: "bi-archive",
    platform: "bi-cpu",
    scope: "bi-collection",
    cluster: "bi-layers",
  };
  const typeLabels = {
    group: "js.graph.type.group",
    device: "js.graph.type.device",
    template: "js.graph.type.template",
    schedule: "js.graph.type.schedule",
    run: "js.graph.type.run",
    backup: "js.graph.type.backup",
    platform: "js.graph.type.platform",
    scope: "js.graph.type.scope",
    cluster: "js.graph.type.cluster",
  };
  const modeCopy = {
    resource: {
      label: "js.graph.mode.resource",
      title: "js.graph.mode.resource.title",
      description: "js.graph.mode.resource.description",
    },
    trace: {
      label: "js.graph.mode.trace",
      title: "js.graph.mode.trace.title",
      description: "js.graph.mode.trace.description",
    },
  };

  const t = (key, params) => (window.NB && typeof window.NB.t === "function" ? window.NB.t(key, params) : key);
  const isDark = () => document.documentElement.getAttribute("data-bs-theme") === "dark";
  const motionEnabled = () => !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const cssColor = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>'"]/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  }[char]));
  const formatDate = (value) => {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat(document.documentElement.lang || undefined, {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    }).format(date);
  };

  function updateModeCopy() {
    const copy = modeCopy[state.mode];
    if (!copy) return;
    root.querySelectorAll("[data-trace-control]").forEach((element) => {
      element.hidden = state.mode !== "trace";
    });
    if (els.stageOverline) els.stageOverline.textContent = t(copy.label);
    if (els.stageTitle) els.stageTitle.textContent = t(copy.title);
    if (els.stageDescription) els.stageDescription.textContent = t(copy.description);
  }

  function updateDaysLabel() {
    if (els.daysLabel) els.daysLabel.textContent = t("js.graph.last_days", { value0: state.days });
  }

  function updateScopeControl() {
    const scoped = Boolean(
      state.scope.runId || state.scope.groupId || state.scope.platform,
    );
    if (els.overview) els.overview.hidden = !scoped;
  }

  function showLoading(show) {
    if (els.loading) els.loading.hidden = !show;
    if (show && els.empty) els.empty.hidden = true;
  }

  function setStatus(message, tone) {
    if (!els.status) return;
    els.status.classList.toggle("is-error", tone === "error");
    els.status.classList.toggle("is-ready", tone === "ready");
    els.status.innerHTML = `<i class="bi bi-dot"></i>${escapeHtml(message)}`;
  }

  function updateSummary() {
    if (!state.payload) return;
    const allNodes = state.payload.nodes || [];
    const allEdges = state.payload.edges || [];
    const visibleIds = visibleNodeSet();
    const nodes = allNodes.filter((node) => visibleIds.has(node.id));
    const edges = allEdges.filter((edge) => visibleIds.has(edge.source) && visibleIds.has(edge.target));
    const values = {
      primary: nodes.length,
      secondary: edges.length,
      devices: nodes.filter((node) => node.type === "device").length,
      failures: nodes.filter((node) => nodeStatusKind(node) === "failure").length,
    };
    const filtersUnchanged = nodeTypes.every((type) => {
      const hasType = state.nodes.some((node) => node.type === type);
      return !hasType || state.filters.has(type);
    });
    if (
      !state.search.trim()
      && !state.anomalyFocus
      && filtersUnchanged
      && Number.isFinite(Number(state.payload.summary?.total_devices))
      && (state.mode === "trace" || state.payload.meta?.aggregated)
    ) {
      values.devices = Number(state.payload.summary.total_devices);
    }
    if (
      !state.search.trim()
      && !state.anomalyFocus
      && filtersUnchanged
      && state.payload.meta?.aggregated
      && Number.isFinite(Number(state.payload.summary?.anomaly_devices))
    ) {
      values.failures = Number(state.payload.summary.anomaly_devices);
    }
    Object.entries(values).forEach(([key, value]) => {
      const element = root.querySelector(`[data-summary-value="${key}"]`);
      if (element) element.textContent = String(value);
    });
    if (els.a11ySummary) {
      els.a11ySummary.textContent = t("js.graph.accessibility_summary", {
        value0: values.primary,
        value1: values.secondary,
        value2: values.devices,
        value3: values.failures,
      });
    }
  }

  function visibleAnomalyCount() {
    if (!state.payload) return null;
    const filtersUnchanged = nodeTypes.every((type) => {
      const hasType = state.nodes.some((node) => node.type === type);
      return !hasType || state.filters.has(type);
    });
    if (
      !state.search.trim()
      && !state.anomalyFocus
      && filtersUnchanged
      && state.payload.meta?.aggregated
      && Number.isFinite(Number(state.payload.summary?.anomaly_devices))
    ) {
      return Number(state.payload.summary.anomaly_devices);
    }
    const visibleIds = visibleNodeSet();
    return state.nodes.filter((node) => (
      visibleIds.has(node.id) && nodeStatusKind(node) === "failure"
    )).length;
  }

  function updateAnomalyControl() {
    if (els.anomalyFocus) {
      els.anomalyFocus.classList.toggle("is-active", state.anomalyFocus);
      els.anomalyFocus.setAttribute("aria-pressed", state.anomalyFocus ? "true" : "false");
    }
    if (els.anomalyCount) {
      const failures = visibleAnomalyCount();
      els.anomalyCount.textContent = failures == null ? "—" : String(failures);
    }
  }

  function makeFilterList() {
    if (!els.filters) return;
    const types = nodeTypes.filter((type) => state.nodes.some((node) => node.type === type));
    if (!types.length) {
      els.filters.textContent = t("js.graph.no_node_types");
      return;
    }
    if (!state.filters.size) types.forEach((type) => state.filters.add(type));
    els.filters.replaceChildren();
    types.forEach((type) => {
      const label = document.createElement("label");
      label.className = "graph-filter-item";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = state.filters.has(type);
      checkbox.dataset.filterType = type;
      const dot = document.createElement("i");
      dot.className = "graph-filter-dot";
      dot.style.backgroundColor = colors[type];
      const text = document.createElement("span");
      text.textContent = t(typeLabels[type]);
      label.append(checkbox, dot, text);
      els.filters.appendChild(label);
    });
  }

  const failureStatuses = new Set(["failed", "partial_failed", "cancelled", "aborted", "revoked", "error"]);
  const successStatuses = new Set(["succeeded", "success", "completed"]);

  function nodeStatusKind(node) {
    const meta = node.meta || {};
    const status = String(node.status || meta.status || "").toLowerCase();
    const hasFailureDetail = Boolean(String(meta.failure_type || "").trim());
    const hasFailureCount = Number(meta.fail_count || 0) > 0 || Number(meta.offline_count || 0) > 0;
    if (status === "offline" || failureStatuses.has(status)) return "failure";
    if (hasFailureDetail || hasFailureCount) return "failure";
    if (successStatuses.has(status)) return "success";
    return "neutral";
  }

  function nodeVisual(node) {
    const dark = isDark();
    const fill = colors[node.type] || colors.scope;
    const statusKind = nodeStatusKind(node);
    const status = String(node.status || "").toLowerCase();
    if (statusKind === "failure") {
      const accent = cssColor("--graph-failure-ring", dark ? "#ffb38e" : "#7f1d1d");
      const glow = cssColor("--graph-red", dark ? "#ff7777" : "#e35353");
      return {
        fill,
        borderColor: accent,
        borderWidth: 2,
        borderType: status === "offline" ? "dashed" : "solid",
        shadowBlur: 7,
        shadowColor: `${glow}44`,
      };
    }
    if (statusKind === "success") {
      const accent = cssColor("--graph-teal", dark ? "#48c9be" : "#0d9a91");
      return {
        fill,
        borderColor: accent,
        borderWidth: 2,
        borderType: "solid",
        shadowBlur: 12,
        shadowColor: `${accent}55`,
      };
    }
    return {
      fill,
      borderColor: dark ? "#0e1827" : "#fff",
      borderWidth: 2,
      borderType: "solid",
      shadowBlur: 10,
      shadowColor: `${fill}55`,
    };
  }

  function renderLegend() {
    if (!els.legendTypes) return;
    const fragment = document.createDocumentFragment();
    nodeTypes.forEach((type) => {
      const item = document.createElement("span");
      const dot = document.createElement("i");
      dot.className = "legend-dot";
      dot.style.backgroundColor = colors[type];
      item.append(dot, document.createTextNode(t(typeLabels[type])));
      fragment.appendChild(item);
    });
    els.legendTypes.replaceChildren(fragment);
  }

  function nodeSize(node) {
    if (node.type === "device") return 20;
    if (node.type === "run" || node.type === "backup") return 17;
    if (node.type === "group" || node.type === "schedule") return 24;
    if (node.type === "cluster") return 28;
    return 18;
  }

  function nodeMatchesSearch(node, query) {
    if (!query) return true;
    const metaText = Object.values(node.meta || {})
      .filter((value) => typeof value === "string" || typeof value === "number")
      .join(" ");
    return `${node.label || ""} ${metaText}`.toLowerCase().includes(query);
  }

  function getNodeVisibility() {
    const query = state.search.trim().toLowerCase();
    const matchedIds = new Set(
      state.nodes
        .filter((node) => state.filters.has(node.type) && nodeMatchesSearch(node, query))
        .map((node) => node.id),
    );
    const failureIds = new Set(
      state.nodes
        .filter((node) => state.filters.has(node.type) && nodeStatusKind(node) === "failure")
        .map((node) => node.id),
    );
    const anomalyIds = new Set(failureIds);
    if (state.anomalyFocus) {
      (state.payload?.edges || []).forEach((edge) => {
        if (failureIds.has(edge.source)) anomalyIds.add(edge.target);
        if (failureIds.has(edge.target)) anomalyIds.add(edge.source);
      });
    }
    const eligible = (node) => node
      && state.filters.has(node.type)
      && (!state.anomalyFocus || anomalyIds.has(node.id));
    const filteredMatches = new Set([...matchedIds].filter((id) => {
      const node = state.nodeMap.get(id);
      return eligible(node);
    }));
    const contextIds = new Set();
    if (query && state.searchContext) {
      (state.payload?.edges || []).forEach((edge) => {
        if (filteredMatches.has(edge.source)) {
          const target = state.nodeMap.get(edge.target);
          if (eligible(target) && !filteredMatches.has(target.id)) contextIds.add(target.id);
        }
        if (filteredMatches.has(edge.target)) {
          const source = state.nodeMap.get(edge.source);
          if (eligible(source) && !filteredMatches.has(source.id)) contextIds.add(source.id);
        }
      });
    }
    const visibleIds = new Set(filteredMatches);
    contextIds.forEach((id) => visibleIds.add(id));
    return { query, matchedIds: filteredMatches, contextIds, visibleIds };
  }

  function visibleNodeSet() {
    return getNodeVisibility().visibleIds;
  }

  function updateSearchControl() {
    const query = state.search.trim();
    const hasQuery = Boolean(query);
    if (els.searchMeta) els.searchMeta.hidden = !hasQuery;
    if (!els.searchContext || !els.searchSummary) return;
    els.searchContext.hidden = !hasQuery;
    if (!hasQuery) {
      els.searchSummary.textContent = "";
      return;
    }
    const visibility = getNodeVisibility();
    els.searchContext.setAttribute("aria-pressed", state.searchContext ? "true" : "false");
    els.searchContextLabel.textContent = state.searchContext
      ? (els.searchContext.dataset.labelMatches || "")
      : (els.searchContext.dataset.labelContext || "");
    els.searchSummary.textContent = visibility.matchedIds.size
      ? t("js.graph.search.summary", {
        value0: visibility.matchedIds.size,
        value1: visibility.contextIds.size,
      })
      : t("js.graph.search.no_matches");
  }

  function nodeDegree(nodeId, visibleIds) {
    return (state.payload?.edges || []).filter((edge) => {
      return (edge.source === nodeId || edge.target === nodeId)
        && visibleIds.has(edge.source)
        && visibleIds.has(edge.target);
    }).length;
  }

  function listMeta(node) {
    const meta = node.meta || {};
    if (node.type === "device") return meta.platform || meta.host || "—";
    if (node.type === "group") return meta.path || "—";
    if (node.type === "schedule") return meta.crontab || "—";
    if (node.type === "run") {
      const total = meta.total_devices || 0;
      const schedule = meta.schedule_name || t("js.graph.manual_run");
      return `${schedule} · ${meta.success_count == null ? "—" : meta.success_count}/${total} · ${formatDate(meta.started_at)}`;
    }
    if (node.type === "backup") {
      const device = meta.device_name || t("js.graph.unknown_device");
      return `${device} · ${meta.failure_type || formatDate(meta.finished_at || meta.started_at)}`;
    }
    if (node.type === "platform") return meta.platform || "—";
    if (node.type === "scope") return meta.scope || "—";
    if (node.type === "cluster") {
      const total = Number(meta.total_devices || 0);
      const failed = Number(meta.fail_count || 0);
      const offline = Number(meta.offline_count || 0);
      return t("js.graph.cluster_summary", { value0: total, value1: failed, value2: offline });
    }
    return meta.platform || "—";
  }

  function nodeTimestamp(node) {
    const meta = node.meta || {};
    const value = meta.finished_at || meta.started_at || meta.run_started_at;
    if (!value) return 0;
    const timestamp = Date.parse(value);
    return Number.isFinite(timestamp) ? timestamp : 0;
  }

  function nodeTypeOrder(node) {
    if (state.mode !== "trace") return 0;
    return ({ run: 0, cluster: 1, backup: 2, device: 3, schedule: 4, scope: 5, template: 6 })[node.type] ?? 7;
  }

  function renderList() {
    if (!els.listBody || !els.listSummary || !state.payload) return;
    const visibility = getNodeVisibility();
    const visibleIds = visibility.visibleIds;
    const visibleNodes = state.nodes
      .filter((node) => visibleIds.has(node.id))
      .sort((left, right) => {
        const failureOrder = Number(nodeStatusKind(right) === "failure") - Number(nodeStatusKind(left) === "failure");
        if (failureOrder) return failureOrder;
        if (state.mode === "trace") {
          const timestampOrder = nodeTimestamp(right) - nodeTimestamp(left);
          if (timestampOrder) return timestampOrder;
          const typeOrder = nodeTypeOrder(left) - nodeTypeOrder(right);
          if (typeOrder) return typeOrder;
        }
        return String(left.label || "").localeCompare(String(right.label || ""));
      });
    const visibleEdges = (state.payload.edges || []).filter((edge) => visibleIds.has(edge.source) && visibleIds.has(edge.target));
    els.listSummary.textContent = t("js.graph.list.summary", {
      value0: visibleNodes.length,
      value1: visibleEdges.length,
    });
    els.listBody.replaceChildren();
    const fragment = document.createDocumentFragment();
    visibleNodes.forEach((node) => {
      const button = document.createElement("button");
      button.type = "button";
      const searchClass = visibility.query
        ? (visibility.matchedIds.has(node.id) ? " is-search-match" : " is-search-context")
        : "";
      button.className = `graph-list-row${state.selectedId === node.id ? " is-selected" : ""}${searchClass}`;
      button.dataset.listNodeId = node.id;
      button.setAttribute("aria-label", `${node.label || "—"} · ${t(typeLabels[node.type] || "js.graph.type.node")}`);
      const visual = nodeVisual(node);
      const icon = document.createElement("span");
      icon.className = `graph-list-icon graph-list-icon-${node.type}`;
      icon.style.setProperty("--list-node-color", visual.fill);
      icon.innerHTML = `<i class="bi ${icons[node.type] || "bi-circle"}" aria-hidden="true"></i>`;
      const content = document.createElement("span");
      content.className = "graph-list-content";
      const title = document.createElement("span");
      title.className = "graph-list-title";
      const name = document.createElement("strong");
      name.textContent = node.label || "—";
      const type = document.createElement("small");
      type.textContent = t(typeLabels[node.type] || "js.graph.type.node");
      title.append(name, type);
      if (visibility.query) {
        const matchKind = document.createElement("small");
        matchKind.className = "graph-list-match-kind";
        matchKind.textContent = t(
          visibility.matchedIds.has(node.id) ? "js.graph.search.match" : "js.graph.search.context",
        );
        title.append(matchKind);
      }
      const meta = document.createElement("span");
      meta.className = "graph-list-meta";
      meta.textContent = listMeta(node);
      content.append(title, meta);
      const aside = document.createElement("span");
      aside.className = "graph-list-aside";
      const status = document.createElement("span");
      status.className = `graph-list-status graph-list-status-${nodeStatusKind(node)}`;
      status.textContent = displayStatus(node);
      const relations = document.createElement("small");
      relations.textContent = `${nodeDegree(node.id, visibleIds)} ${t("js.graph.relation")}`;
      aside.append(status, relations);
      button.append(icon, content, aside);
      fragment.appendChild(button);
    });
    els.listBody.appendChild(fragment);
  }

  function updateViewMode() {
    const isList = state.view === "list";
    if (els.graphViewButton) {
      els.graphViewButton.disabled = false;
      els.graphViewButton.setAttribute("aria-disabled", "false");
      els.graphViewButton.removeAttribute("title");
    }
    chartElement.hidden = isList;
    root.querySelector(".graph-canvas-grid")?.toggleAttribute("hidden", isList);
    if (els.list) els.list.hidden = !isList;
    root.querySelectorAll("[data-view-mode]").forEach((button) => {
      const active = button.dataset.viewMode === state.view;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const recenter = root.querySelector("[data-graph-recenter]");
    if (recenter) recenter.hidden = isList;
    if (isList) renderList();
    else requestAnimationFrame(() => chart.resize());
  }

  function forceLayoutForNodeCount(nodeCount) {
    // Keep small graphs readable while giving larger graphs enough room for labels.
    const density = Math.min(1, Math.max(0, (nodeCount - 20) / 80));
    const interpolate = (start, end) => start + (end - start) * density;
    return {
      repulsion: Math.round(interpolate(100, 185)),
      gravity: Number(interpolate(.14, .07).toFixed(2)),
      edgeLength: [Math.round(interpolate(55, 90)), Math.round(interpolate(110, 165))],
      friction: .18,
      layoutAnimation: motionEnabled() && nodeCount <= DENSE_GRAPH_NODE_THRESHOLD,
    };
  }

  function rememberChartPositions() {
    const option = typeof chart.getOption === "function" ? chart.getOption() : null;
    const data = option?.series?.[0]?.data;
    if (!Array.isArray(data)) return;
    data.forEach((item) => {
      const x = Number(item?.x);
      const y = Number(item?.y);
      if (item?.id && Number.isFinite(x) && Number.isFinite(y)) {
        state.positionCache.set(String(item.id), { x, y });
      }
    });
  }

  function renderChart() {
    if (!state.payload) return;
    updateSearchControl();
    updateSummary();
    updateAnomalyControl();
    const visibility = getNodeVisibility();
    const visibleIds = visibility.visibleIds;
    if (state.view === "list") {
      if (els.empty) els.empty.hidden = visibleIds.size > 0;
      updateViewMode();
      renderList();
      return;
    }
    const dense = visibleIds.size > DENSE_GRAPH_NODE_THRESHOLD;
    rememberChartPositions();
    const categories = nodeTypes.map((type) => ({ name: type }));
    const nodes = state.nodes
      .filter((node) => visibleIds.has(node.id))
      .map((node) => {
        const visual = nodeVisual(node);
        const isSearchContext = visibility.contextIds.has(node.id);
        const isFailure = nodeStatusKind(node) === "failure";
        const showLabel = !dense
          || node.type === "cluster"
          || isFailure
          || visibility.matchedIds.has(node.id)
          || node.id === state.selectedId;
        const cachedPosition = state.positionCache.get(node.id);
        return {
          ...node,
          name: node.label,
          ...(cachedPosition || {}),
          symbolSize: nodeSize(node),
          category: nodeTypes.indexOf(node.type),
          itemStyle: {
            color: visual.fill,
            borderColor: visual.borderColor,
            borderWidth: visual.borderWidth,
            borderType: visual.borderType,
            shadowBlur: dense ? Math.min(visual.shadowBlur, 3) : visual.shadowBlur,
            shadowColor: visual.shadowColor,
            opacity: isSearchContext ? .58 : 1,
          },
          label: {
            show: showLabel,
            color: isDark() ? "#e8eef8" : "#344963",
            fontSize: node.type === "device" ? 11 : node.type === "cluster" ? 11 : 10,
            fontWeight: visibility.matchedIds.has(node.id) && visibility.query ? 700 : 400,
            position: "bottom",
            distance: 6,
          },
        };
      });
    const nodeIds = new Set(nodes.map((node) => node.id));
    const links = (state.payload.edges || [])
      .filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target))
      .map((edge) => {
        const edgeFailed = failureStatuses.has(String(edge.status || "").toLowerCase());
        const relation = relationStyles[edge.type] || { color: isDark() ? "#536882" : "#a6b6c9", type: "solid" };
        const relationLabel = String(edge.label || t("js.graph.relation"));
        return {
          ...edge,
          // Keep the API's string label intact for tooltips; ECharts uses the
          // `label` field itself for visual label configuration.
          edgeLabel: relationLabel,
          label: {
            show: false,
            formatter: (params) => params.data?.edgeLabel || relationLabel,
          },
          lineStyle: {
            color: edgeFailed ? (isDark() ? "#c97b7b" : "#c06d6d") : relation.color,
            type: relation.type,
            width: edgeFailed ? 1.25 : 1.05,
            opacity: edgeFailed ? .58 : .62,
            curveness: .08,
          },
          emphasis: {
            label: { show: true },
            lineStyle: { width: 2.4, opacity: .95 },
          },
        };
      });
    const force = forceLayoutForNodeCount(nodes.length);
    const graphSeries = {
      type: "graph",
      layout: "force",
      categories,
      data: nodes,
      links,
      roam: true,
      draggable: true,
      focusNodeAdjacency: true,
      edgeSymbol: ["none", "arrow"],
      edgeSymbolSize: 5,
      emphasis: {
        focus: "adjacency",
        lineStyle: { width: 2.4, opacity: .85 },
        label: { show: true, fontWeight: 700 },
      },
    // Keep the original force presentation; dense graphs only reduce label and
    // animation work, never switch to another layout.
      labelLayout: { hideOverlap: false, moveOverlap: "shiftY" },
      lineStyle: { color: isDark() ? "#536882" : "#a6b6c9", opacity: .5, width: 1.15 },
      scaleLimit: { min: .55, max: 2.4 },
    };
    graphSeries.force = force;

    if (els.empty) els.empty.hidden = nodes.length > 0;
    chart.setOption({
      animation: motionEnabled() && !dense,
      animationDuration: motionEnabled() && !dense ? 420 : 0,
      animationEasing: "cubicOut",
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        confine: true,
        backgroundColor: isDark() ? "#162234" : "#ffffff",
        borderColor: isDark() ? "#293a50" : "#dfe7f1",
        textStyle: { color: isDark() ? "#e8eef8" : "#10233d", fontSize: 12 },
        formatter: (params) => {
          if (params.dataType === "edge") {
            return escapeHtml(params.data.edgeLabel || params.data.label || t("js.graph.relation"));
          }
          const data = params.data || {};
          return `<strong>${escapeHtml(data.name || "")}</strong><br><span>${escapeHtml(t(typeLabels[data.type] || "js.graph.type.node"))}</span>`;
        },
      },
      legend: { show: false },
      series: [graphSeries],
    }, true);
    // 数据切换、筛选和字体加载都可能改变容器尺寸，确保力导向布局拿到最新尺寸。
    requestAnimationFrame(() => chart.resize());
    renderList();
  }

  function detailRow(label, value) {
    const row = document.createElement("div");
    row.className = "graph-detail-row";
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
    row.append(dt, dd);
    return row;
  }

  function displayStatus(node) {
    const meta = node.meta || {};
    if (meta.status_label) return meta.status_label;
    if (node.type === "device") {
      if (node.status === "online") return t("status.device.online");
      if (node.status === "offline") return t("status.device.offline");
      return t("status.unknown");
    }
    if (node.status === "enabled") return t("js.graph.enabled");
    if (node.status === "disabled") return t("js.graph.disabled");
    if (node.status === "failed") return t("status.backup.failed");
    if (node.status === "succeeded") return t("status.backup.succeeded");
    if (node.status === "offline") return t("status.device.offline");
    return node.status || t("status.unknown");
  }

  function renderInspector(node) {
    root.classList.toggle("has-inspector", Boolean(node));
    if (!node) {
      state.selectedId = "";
      state.selectedEdgeId = "";
      els.inspectorEmpty.hidden = false;
      els.inspectorContent.hidden = true;
      renderList();
      requestAnimationFrame(() => chart.resize());
      return;
    }
    state.selectedId = node.id;
    state.selectedEdgeId = "";
    const meta = node.meta || {};
    els.inspectorEmpty.hidden = true;
    els.inspectorContent.hidden = false;
    els.inspectorType.textContent = t(typeLabels[node.type] || "js.graph.type.node");
    els.inspectorTitle.textContent = node.label || "—";
    els.inspectorStatus.textContent = displayStatus(node);
    els.inspectorIcon.className = `graph-inspector-node-icon graph-inspector-icon-${node.type}`;
    els.inspectorIcon.removeAttribute("style");
    els.inspectorIcon.innerHTML = `<i class="bi ${icons[node.type] || "bi-circle"}"></i>`;
    els.inspectorDetails.replaceChildren();

    const rows = [];
    if (node.type === "device") {
      rows.push([t("js.graph.detail.host"), meta.host ? `${meta.host}:${meta.port || ""}` : "—"]);
      rows.push([t("js.graph.detail.platform"), meta.platform]);
      rows.push([t("js.graph.detail.login_method"), meta.login_method]);
      if (meta.reachability_error) rows.push([t("js.graph.detail.reachability_error"), meta.reachability_error]);
    } else if (node.type === "group") {
      rows.push([t("js.graph.detail.depth"), meta.depth ?? "0"]);
      rows.push([t("js.graph.detail.path"), meta.path]);
    } else if (node.type === "template") {
      rows.push([t("js.graph.detail.platform"), meta.platform]);
    } else if (node.type === "schedule") {
      rows.push([t("js.graph.detail.crontab"), meta.crontab]);
      rows.push([t("js.graph.detail.enabled"), meta.enabled ? t("js.graph.enabled") : t("js.graph.disabled")]);
      if (meta.targets) rows.push([t("js.graph.detail.targets"), meta.targets.split("\n").join(", ")]);
    } else if (node.type === "run") {
      if (meta.schedule_name) rows.push([t("js.graph.detail.schedule"), meta.schedule_name]);
      if (meta.trigger) rows.push([t("js.graph.detail.trigger"), meta.trigger]);
      rows.push([t("js.graph.detail.started_at"), formatDate(meta.started_at)]);
      rows.push([t("js.graph.detail.finished_at"), formatDate(meta.finished_at)]);
      const successCount = meta.success_count == null
        ? "—"
        : `${meta.success_count} / ${meta.total_devices || 0}`;
      const failCount = meta.fail_count == null ? "—" : meta.fail_count;
      rows.push([t("js.graph.detail.success_count"), successCount]);
      rows.push([t("js.graph.detail.fail_count"), failCount]);
      if (meta.error_message) rows.push([t("js.graph.detail.reason"), meta.error_message]);
    } else if (node.type === "backup") {
      if (meta.device_name) rows.push([t("js.graph.detail.device"), meta.device_name]);
      rows.push([t("js.graph.detail.started_at"), formatDate(meta.started_at)]);
      rows.push([t("js.graph.detail.finished_at"), formatDate(meta.finished_at)]);
      rows.push([t("js.graph.detail.failure_type"), meta.failure_type || "—"]);
      if (meta.duration_seconds != null) rows.push([t("js.graph.detail.duration"), `${meta.duration_seconds}s`]);
      if (meta.error_message) rows.push([t("js.graph.detail.reason"), meta.error_message]);
    } else if (node.type === "platform") {
      rows.push([t("js.graph.detail.platform"), meta.platform]);
    } else if (node.type === "scope") {
      rows.push([
        t("js.graph.detail.scope"),
        node.meta?.scope === "manual" ? t("js.graph.scope_manual") : t("js.graph.scope_all_devices"),
      ]);
    } else if (node.type === "cluster") {
      rows.push([t("js.graph.inspector.aggregate"), t(typeLabels[node.meta?.aggregate_kind] || "js.graph.type.cluster")]);
      rows.push([t("js.graph.inspector.total_devices"), meta.total_devices]);
      rows.push([t("js.graph.inspector.success_count"), meta.success_count]);
      rows.push([t("js.graph.inspector.failure_count"), meta.fail_count]);
      rows.push([t("js.graph.inspector.offline_count"), meta.offline_count]);
    }
    rows.forEach(([label, value]) => els.inspectorDetails.appendChild(detailRow(label, value)));

    const events = Array.isArray(meta.events) ? meta.events : [];
    els.inspectorEvents.hidden = !events.length;
    els.inspectorEventList.replaceChildren();
    events.forEach((event) => {
      const row = document.createElement("div");
      row.className = "graph-event-row";
      const title = document.createElement("strong");
      title.textContent = event.event || t("js.graph.event");
      const timestamp = document.createElement("span");
      timestamp.textContent = formatDate(event.created_at);
      row.append(title, timestamp);
      els.inspectorEventList.appendChild(row);
    });

    if (node.href) {
      els.inspectorLink.hidden = false;
      els.inspectorLink.href = node.href;
    } else {
      els.inspectorLink.hidden = true;
      els.inspectorLink.removeAttribute("href");
    }
    const expandable = node.type === "cluster" && (
      Boolean(node.meta?.run_id) || Boolean(node.meta?.resource_scope)
    );
    if (els.inspectorExpand) {
      els.inspectorExpand.hidden = !expandable;
      els.inspectorExpand.disabled = !expandable;
    }
    renderList();
    requestAnimationFrame(() => chart.resize());
  }

  function renderEdgeInspector(edge) {
    const source = state.nodeMap.get(edge.source);
    const target = state.nodeMap.get(edge.target);
    const label = edge.edgeLabel || (typeof edge.label === "string" ? edge.label : t("js.graph.relation"));
    state.selectedId = "";
    state.selectedEdgeId = edge.id || `${edge.source}:${edge.target}`;
    root.classList.add("has-inspector");
    els.inspectorEmpty.hidden = true;
    els.inspectorContent.hidden = false;
    els.inspectorType.textContent = t("js.graph.inspector.relation");
    els.inspectorTitle.textContent = label;
    els.inspectorStatus.textContent = displayStatus({ status: edge.status, meta: {} });
    els.inspectorIcon.className = "graph-inspector-node-icon graph-inspector-icon-edge";
    els.inspectorIcon.removeAttribute("style");
    els.inspectorIcon.innerHTML = '<i class="bi bi-arrow-left-right"></i>';
    els.inspectorDetails.replaceChildren(
      detailRow(t("js.graph.detail.relation_type"), edge.type || "—"),
      detailRow(t("js.graph.detail.source"), source?.label || edge.source || "—"),
      detailRow(t("js.graph.detail.target"), target?.label || edge.target || "—"),
    );
    els.inspectorEvents.hidden = true;
    els.inspectorEventList.replaceChildren();
    els.inspectorLink.hidden = true;
    els.inspectorLink.removeAttribute("href");
    if (els.inspectorExpand) {
      els.inspectorExpand.hidden = true;
      els.inspectorExpand.disabled = true;
    }
    renderList();
    requestAnimationFrame(() => chart.resize());
  }

  function selectNode(node) {
    renderInspector(node);
    const visibleIds = visibleNodeSet();
    const visibleNodes = state.nodes.filter((item) => visibleIds.has(item.id));
    const dataIndex = visibleNodes.findIndex((item) => item.id === node.id);
    if (dataIndex >= 0 && state.view !== "list") {
      chart.dispatchAction({ type: "focusNodeAdjacency", seriesIndex: 0, dataIndex });
    }
  }

  async function loadGraph(mode = state.mode, scope = state.scope) {
    const requestId = ++state.requestId;
    state.mode = mode;
    state.scope = {
      runId: String(scope?.runId || ""),
      groupId: scope?.groupId == null || scope.groupId === "" ? "" : String(scope.groupId),
      platform: String(scope?.platform || ""),
      detail: Boolean(scope?.detail),
      query: String(scope?.query || ""),
    };
    state.payload = null;
    state.nodes = [];
    state.nodeMap.clear();
    state.filters.clear();
    if (els.truncation) els.truncation.hidden = true;
    // 先清掉上一种模式的筛选项，避免时间范围控件显示时短暂撑出滚动条。
    if (els.filters) els.filters.textContent = t("js.graph.loading");
    updateModeCopy();
    updateDaysLabel();
    updateScopeControl();
    showLoading(true);
    setStatus(t("js.graph.loading"));
    document.querySelectorAll("[data-mode]").forEach((button) => {
      const active = button.dataset.mode === state.mode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    const activeModeButton = root.querySelector(`[data-mode="${state.mode}"]`);
    root.querySelector("[role=tabpanel]")?.setAttribute("aria-labelledby", activeModeButton?.id || "");

    const query = new URLSearchParams({ mode: state.mode, days: String(state.days) });
    if (state.scope.runId) query.set("run_id", state.scope.runId);
    if (state.scope.groupId) query.set("group_id", state.scope.groupId);
    if (state.scope.platform) query.set("platform", state.scope.platform);
    if (state.scope.detail) query.set("detail", "true");
    if (state.scope.query) query.set("query", state.scope.query);
    const result = await window.NB.api.request(`${endpoint}?${query.toString()}`);
    if (requestId !== state.requestId) return;
    if (!result.ok || !result.data || result.data.error) {
      showLoading(false);
      if (els.empty) {
        els.empty.hidden = false;
        els.empty.querySelector("strong").textContent = t("js.graph.load_failed");
        const detail = await window.NB.api.extractErrorDetail(result.response, t("js.graph.load_failed_hint"));
        if (requestId !== state.requestId) return;
        els.empty.querySelector("span").textContent = detail;
      }
      setStatus(t("js.graph.load_failed"), "error");
      return;
    }
    state.payload = result.data;
    state.nodes = Array.isArray(result.data.nodes) ? result.data.nodes : [];
    state.nodes.forEach((node) => state.nodeMap.set(node.id, node));
    makeFilterList();
    updateTruncation();
    updateAnomalyControl();
    showLoading(false);
    setStatus(t("js.graph.ready"), "ready");
    renderChart();
    renderInspector(null);
    updateViewMode();
  }

  function updateTruncation() {
    if (!els.truncation) return;
    const meta = state.payload?.meta || {};
    const aggregated = Boolean(meta.aggregated);
    const truncated = Boolean(meta.truncated);
    els.truncation.hidden = !aggregated && !truncated;
    if (aggregated && truncated) {
      els.truncation.textContent = t("js.graph.aggregated_truncated", {
        value0: meta.aggregated_device_count || 0,
        value1: meta.displayed_anomaly_device_count || 0,
        value2: meta.aggregated_run_count || 0,
      });
    } else if (aggregated) {
      els.truncation.textContent = t("js.graph.aggregated", {
        value0: meta.aggregated_device_count || 0,
        value1: meta.displayed_anomaly_device_count || 0,
      });
    } else if (truncated) {
      if (meta.focus_run_id || meta.focus_group_id || meta.focus_platform) {
        els.truncation.textContent = t("js.graph.detail_limited", {
          value0: state.payload?.summary?.total_devices || 0,
          value1: state.payload?.summary?.displayed_devices || 0,
        });
        return;
      }
      els.truncation.textContent = t("js.graph.truncated", {
        value0: meta.max_runs || 240,
        value1: meta.max_items_per_run || 160,
      });
    }
  }

  els.search?.addEventListener("input", (event) => {
    state.search = String(event.target.value || "");
    renderChart();
    window.clearTimeout(state.searchRequestTimer);
    if (state.mode !== "resource" || !state.payload?.meta?.aggregated) return;
    if (state.search.trim().length < 2) {
      if (state.scope.query) {
        state.searchRequestTimer = window.setTimeout(() => {
          loadGraph("resource", { ...state.scope, query: "" });
        }, SERVER_SEARCH_DELAY);
      }
      return;
    }
    state.searchRequestTimer = window.setTimeout(() => {
      const query = state.search.trim();
      if (query === state.scope.query) return;
      loadGraph("resource", { ...state.scope, query });
    }, SERVER_SEARCH_DELAY);
  });
  els.searchContext?.addEventListener("click", () => {
    state.searchContext = !state.searchContext;
    updateSearchControl();
    renderChart();
  });
  els.anomalyFocus?.addEventListener("click", () => {
    state.anomalyFocus = !state.anomalyFocus;
    updateAnomalyControl();
    renderChart();
  });
  els.days?.addEventListener("input", (event) => {
    state.days = Number(event.target.value || 7);
    updateDaysLabel();
  });
  els.days?.addEventListener("change", () => loadGraph(state.mode, state.scope));
  els.filters?.addEventListener("change", (event) => {
    const checkbox = event.target.closest("input[data-filter-type]");
    if (!checkbox) return;
    if (checkbox.checked) state.filters.add(checkbox.dataset.filterType);
    else state.filters.delete(checkbox.dataset.filterType);
    renderChart();
  });
  root.querySelector("[data-filter-all]")?.addEventListener("click", () => {
    state.nodes.forEach((node) => state.filters.add(node.type));
    makeFilterList();
    renderChart();
  });
  root.querySelector("[data-graph-reset]")?.addEventListener("click", () => {
    state.search = "";
    state.searchContext = true;
    state.anomalyFocus = false;
    window.clearTimeout(state.searchRequestTimer);
    state.scope = { runId: "", groupId: "", platform: "", detail: false, query: "" };
    if (els.search) els.search.value = "";
    state.filters.clear();
    makeFilterList();
    updateAnomalyControl();
    updateScopeControl();
    renderInspector(null);
    renderChart();
  });
  els.overview?.addEventListener("click", () => {
    loadGraph(state.mode, { runId: "", groupId: "", platform: "", detail: false, query: "" });
  });
  root.querySelector("[data-graph-recenter]")?.addEventListener("click", () => {
    if (state.view === "list") return;
    chart.dispatchAction({ type: "restore" });
    requestAnimationFrame(() => chart.resize());
  });
  root.querySelector("[data-inspector-close]")?.addEventListener("click", () => {
    renderInspector(null);
    renderChart();
  });
  els.inspectorExpand?.addEventListener("click", () => {
    const node = state.nodeMap.get(state.selectedId);
    if (!node || node.type !== "cluster") return;
    if (node.meta?.resource_scope) {
      loadGraph("resource", {
        runId: "",
        groupId: node.meta.group_id ?? "",
        platform: node.meta.platform ?? "",
        detail: true,
        query: "",
      });
      return;
    }
    if (!node.meta?.run_id) return;
    loadGraph("trace", {
      runId: node.meta.run_id,
      groupId: node.meta.group_id ?? "",
      platform: node.meta.platform ?? "",
      detail: node.meta.aggregate_kind === "platform",
      query: "",
    });
  });
    root.querySelectorAll("[data-view-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        state.view = button.dataset.viewMode === "list" ? "list" : "graph";
      renderChart();
      updateViewMode();
    });
  });
  els.listBody?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-list-node-id]");
    if (!button) return;
    const node = state.nodeMap.get(button.dataset.listNodeId);
    if (node) selectNode(node);
  });
  document.querySelectorAll("[data-mode]").forEach((button) => {
    button.addEventListener("click", () => loadGraph(button.dataset.mode || "resource", {}));
  });
  chart.on("click", (params) => {
    if (params.dataType === "edge" && params.data?.source && params.data?.target) {
      renderEdgeInspector(params.data);
      return;
    }
    if (params.dataType !== "node" || !params.data?.id) return;
    const node = state.nodeMap.get(params.data.id);
    if (node) selectNode(node);
  });
  if (typeof ResizeObserver === "function") {
    const resizeObserver = new ResizeObserver(() => chart.resize());
    const stage = root.querySelector(".graph-stage");
    if (stage) resizeObserver.observe(stage);
  }
  window.addEventListener("resize", () => chart.resize());
  window.addEventListener("themeChanged", () => renderChart());
  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && document.activeElement?.tagName !== "INPUT") {
      event.preventDefault();
      els.search?.focus();
    }
    if (event.key === "Escape") renderInspector(null);
  });

  updateModeCopy();
  renderLegend();
  updateDaysLabel();
  loadGraph();
}, { name: "graph-page" });
