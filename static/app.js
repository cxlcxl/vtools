const elements = {
  form: document.querySelector("#download-form"),
  input: document.querySelector("#url-input"),
  inputCount: document.querySelector("#input-count"),
  inputErrors: document.querySelector("#input-errors"),
  submit: document.querySelector("#submit-button"),
  paste: document.querySelector("#paste-button"),
  list: document.querySelector("#task-list"),
  summary: document.querySelector("#task-summary"),
  filters: document.querySelector("#filters"),
  refresh: document.querySelector("#refresh-button"),
  lastUpdated: document.querySelector("#last-updated"),
  serviceState: document.querySelector("#service-state"),
  connectionBanner: document.querySelector("#connection-banner"),
  retryConnection: document.querySelector("#retry-connection"),
  openFolder: document.querySelector("#open-folder"),
  toastRegion: document.querySelector("#toast-region"),
};

const ACTIVE_STATUSES = new Set(["queued", "parsing", "downloading"]);
const STATUS_META = {
  queued: { label: "排队中", icon: "clock" },
  parsing: { label: "正在解析", icon: "loader" },
  downloading: { label: "下载中", icon: "loader" },
  completed: { label: "已完成", icon: "check" },
  failed: { label: "下载失败", icon: "alert" },
  cancelled: { label: "已取消", icon: "x" },
};

const SOURCE_NAMES = {
  DouyinVideoClient: "抖音",
  RedNoteVideoClient: "小红书",
  KuaishouVideoClient: "快手",
  BilibiliVideoClient: "哔哩哔哩",
  YouTubeVideoClient: "YouTube",
  SnapAnyVideoClient: "SnapAny",
  TikTokVideoClient: "TikTok",
  WebMediaGrabber: "直链视频",
};

const state = {
  downloads: [],
  filter: "all",
  connected: true,
  canReveal: false,
  loaded: false,
  submitting: false,
  refreshing: false,
  signature: "",
  lastRefreshAt: null,
  pollTimer: null,
  refreshPromise: null,
};

function createIcon(name, className = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#icon-${name}`);
  svg.append(use);
  svg.setAttribute("aria-hidden", "true");
  if (className) svg.setAttribute("class", className);
  return svg;
}

function makeElement(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

async function request(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, {
    cache: "no-store",
    credentials: "same-origin",
    ...options,
    headers,
  });
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    throw new Error(payload.error || `请求失败 (${response.status})`);
  }
  return payload;
}

function setConnected(connected) {
  state.connected = connected;
  elements.connectionBanner.hidden = connected;
  elements.serviceState.classList.toggle("is-offline", !connected);
  const label = elements.serviceState.querySelector("span:last-child");
  if (label) label.textContent = connected ? "服务正常" : "连接中断";
}

function taskSignature(downloads) {
  return JSON.stringify(
    downloads.map((task) => [
      task.id,
      task.status,
      task.updated_at,
      task.title,
      task.error,
      (task.files || []).map((file) => [file.id, file.exists, file.size_bytes]),
    ]),
  );
}

async function loadHealth() {
  try {
    const health = await request("/api/health");
    state.canReveal = Boolean(health.can_reveal);
    elements.openFolder.disabled = !state.canReveal;
    if (health.output_dir) elements.openFolder.title = health.output_dir;
    setConnected(true);
  } catch {
    setConnected(false);
  }
}

async function refreshDownloads({ manual = false, force = false } = {}) {
  if (state.refreshPromise) {
    if (!force) return state.refreshPromise;
    await state.refreshPromise;
    return refreshDownloads({ manual });
  }
  state.refreshing = true;
  elements.refresh.classList.add("is-loading");
  elements.refresh.disabled = true;

  state.refreshPromise = request("/api/downloads")
    .then((payload) => {
      const nextDownloads = Array.isArray(payload.downloads) ? payload.downloads : [];
      announceTransitions(state.downloads, nextDownloads);
      const nextSignature = taskSignature(nextDownloads);
      state.downloads = nextDownloads;
      state.lastRefreshAt = new Date();
      setConnected(true);
      if (!state.loaded || nextSignature !== state.signature) {
        state.signature = nextSignature;
        renderDownloads();
      } else {
        updateSummary();
      }
      state.loaded = true;
      elements.list.setAttribute("aria-busy", "false");
      if (manual) showToast("任务列表已刷新");
    })
    .catch((error) => {
      setConnected(false);
      if (manual) showToast(error.message, true);
      if (!state.loaded) {
        renderServiceUnavailable();
        state.loaded = true;
        elements.list.setAttribute("aria-busy", "false");
      }
    })
    .finally(() => {
      state.refreshing = false;
      state.refreshPromise = null;
      elements.refresh.classList.remove("is-loading");
      elements.refresh.disabled = false;
      updateLastRefreshed();
      schedulePoll();
    });

  return state.refreshPromise;
}

function schedulePoll() {
  window.clearTimeout(state.pollTimer);
  if (document.hidden) return;
  const hasActive = state.downloads.some((task) => ACTIVE_STATUSES.has(task.status));
  const delay = state.connected ? (hasActive ? 2200 : 12000) : 4000;
  state.pollTimer = window.setTimeout(() => refreshDownloads(), delay);
}

function announceTransitions(previous, next) {
  if (!previous.length) return;
  const previousById = new Map(previous.map((task) => [task.id, task.status]));
  const changes = next.filter(
    (task) => previousById.has(task.id) && previousById.get(task.id) !== task.status,
  ).filter((task) => ["completed", "failed", "cancelled"].includes(task.status));
  if (!changes.length) return;
  const latest = changes[0];
  const meta = STATUS_META[latest.status] || { label: latest.status };
  const title = latest.title || friendlyUrl(latest.url) || "下载任务";
  showToast(`${truncate(title, 32)}：${meta.label}`, latest.status === "failed");
}

function filteredDownloads() {
  switch (state.filter) {
    case "active":
      return state.downloads.filter((task) => ACTIVE_STATUSES.has(task.status));
    case "completed":
      return state.downloads.filter((task) => task.status === "completed");
    case "failed":
      return state.downloads.filter((task) => task.status === "failed");
    default:
      return state.downloads;
  }
}

function renderDownloads() {
  const focusedKey = document.activeElement?.dataset?.focusKey || "";
  const downloads = filteredDownloads();
  elements.list.replaceChildren();

  if (!downloads.length) {
    elements.list.append(createEmptyState());
  } else {
    const fragment = document.createDocumentFragment();
    downloads.forEach((task) => fragment.append(createTaskRow(task)));
    elements.list.append(fragment);
  }

  updateSummary();
  if (focusedKey) {
    const restored = elements.list.querySelector(`[data-focus-key="${CSS.escape(focusedKey)}"]`);
    restored?.focus({ preventScroll: true });
  }
}

function createEmptyState() {
  const wrapper = makeElement("div", "empty-state");
  const icon = makeElement("span", "empty-icon");
  icon.append(createIcon("video"));
  const title = makeElement("strong", "", state.downloads.length ? "当前筛选没有任务" : "还没有下载任务");
  const copy = makeElement(
    "p",
    "",
    state.downloads.length ? "切换筛选查看其他任务" : "等待新的下载任务",
  );
  wrapper.append(icon, title, copy);
  return wrapper;
}

function createTaskRow(task) {
  const row = makeElement("article", `task-row task-${task.status}`);
  row.dataset.taskId = task.id;
  const main = makeElement("div", "task-row-main");
  main.append(
    createVideoCell(task),
    createStatusCell(task),
    createFileCell(task),
    createActions(task),
  );
  row.append(main);

  if (task.status === "failed" && task.error) {
    const error = makeElement("div", "task-error");
    error.append(createIcon("alert"), makeElement("span", "", task.error));
    row.append(error);
  }

  const existingFiles = (task.files || []).filter((file) => file.exists);
  if (existingFiles.length > 1) row.append(createFileDetails(task, existingFiles));
  return row;
}

function createVideoCell(task) {
  const cell = makeElement("div", "video-cell");
  const thumb = makeElement("div", "video-thumb");
  thumb.append(createIcon("video"));
  const info = makeElement("div", "video-info");
  const titleText = task.title || friendlyUrl(task.url) || "本地视频";
  const title = makeElement("div", "video-title", titleText);
  title.title = titleText;
  const meta = makeElement("div", "video-meta");
  const source = makeElement("span", "", friendlySource(task.source, task.url));
  const date = makeElement("span", "", formatDate(task.created_at));
  date.title = formatFullDate(task.created_at);
  meta.append(source, date);
  info.append(title, meta);
  cell.append(thumb, info);
  return cell;
}

function createStatusCell(task) {
  const cell = makeElement("div", "status-cell");
  const meta = STATUS_META[task.status] || { label: task.status, icon: "clock" };
  const label = makeElement("div", `status-label status-${task.status}`);
  const icon = createIcon(meta.icon, "status-icon");
  if (task.status === "parsing" || task.status === "downloading") {
    icon.classList.add("is-spinning");
  }
  label.append(icon, makeElement("span", "", meta.label));
  cell.append(label);
  if (task.status === "parsing" || task.status === "downloading") {
    const progress = makeElement("div", "indeterminate-track");
    progress.setAttribute("role", "progressbar");
    progress.setAttribute("aria-label", meta.label);
    cell.append(progress);
  }
  return cell;
}

function createFileCell(task) {
  const cell = makeElement("div", "file-cell");
  const files = task.files || [];
  const existing = files.filter((file) => file.exists);
  if (task.status !== "completed") {
    cell.append(makeElement("span", "file-facts", "—"));
    return cell;
  }
  if (!existing.length) {
    cell.append(makeElement("span", "file-facts is-missing", "文件已不存在"));
    return cell;
  }
  const facts = makeElement("div", "file-facts");
  const ext = existing[0].file_name.split(".").pop() || "file";
  facts.append(makeElement("span", "file-ext", ext));
  const totalSize = existing.reduce((total, file) => total + Number(file.size_bytes || 0), 0);
  const detail = existing.length > 1 ? `${existing.length} 个 · ${formatBytes(totalSize)}` : formatBytes(totalSize);
  facts.append(makeElement("span", "", detail));
  cell.append(facts);
  return cell;
}

function createActions(task) {
  const actions = makeElement("div", "row-actions");
  const existingFiles = (task.files || []).filter((file) => file.exists);

  if (task.status === "completed") {
    const primaryFile = existingFiles[0];
    if (primaryFile) {
      const download = makeElement("a", "button button-primary button-compact");
      download.href = fileDownloadUrl(task.id, primaryFile.id);
      download.dataset.focusKey = `${task.id}:download`;
      download.append(createIcon("file-down"), makeElement("span", "", existingFiles.length > 1 ? "下载首个文件" : "下载文件"));
      actions.append(download);
      if (state.canReveal) {
        const reveal = actionButton({
          label: "在访达中显示",
          icon: "folder-open",
          focusKey: `${task.id}:reveal`,
          className: "icon-button action-icon",
        });
        reveal.title = "在访达中显示";
        reveal.addEventListener("click", () => revealTaskFile(task, primaryFile, reveal));
        actions.append(reveal);
      }
    }
    return actions;
  }

  if (task.status === "failed" || task.status === "cancelled") {
    const retry = actionButton({
      label: "重新下载",
      icon: "rotate",
      focusKey: `${task.id}:retry`,
      className: "button button-secondary button-compact",
    });
    retry.addEventListener("click", () => retryTask(task, retry));
    actions.append(retry);
    return actions;
  }

  if (ACTIVE_STATUSES.has(task.status)) {
    const cancel = actionButton({
      label: "取消",
      icon: "x",
      focusKey: `${task.id}:cancel`,
      className: "button button-danger button-compact",
    });
    cancel.addEventListener("click", () => cancelTask(task, cancel));
    actions.append(cancel);
  }
  return actions;
}

function actionButton({ label, icon, focusKey, className }) {
  const button = makeElement("button", className);
  button.type = "button";
  button.dataset.focusKey = focusKey;
  button.append(createIcon(icon), makeElement("span", "", label));
  button.setAttribute("aria-label", label);
  return button;
}

function createFileDetails(task, files) {
  const details = makeElement("details", "file-details");
  const summary = makeElement("summary", "", `查看全部 ${files.length} 个文件`);
  summary.append(createIcon("chevron"));
  const list = makeElement("ul", "file-list");
  files.forEach((file) => {
    const item = makeElement("li");
    const link = makeElement("a", "", file.file_name);
    link.href = fileDownloadUrl(task.id, file.id);
    link.title = file.file_name;
    item.append(link, makeElement("span", "", formatBytes(file.size_bytes)));
    list.append(item);
  });
  details.append(summary, list);
  return details;
}

function fileDownloadUrl(taskId, fileId) {
  return `/api/downloads/${encodeURIComponent(taskId)}/file?file=${encodeURIComponent(fileId)}`;
}

async function cancelTask(task, button) {
  await runAction(button, async () => {
    await request(`/api/downloads/${encodeURIComponent(task.id)}/cancel`, { method: "POST" });
    showToast("任务已取消");
    await refreshDownloads({ force: true });
  });
}

async function retryTask(task, button) {
  await runAction(button, async () => {
    await request(`/api/downloads/${encodeURIComponent(task.id)}/retry`, { method: "POST" });
    showToast("任务已重新加入队列");
    await refreshDownloads({ force: true });
  });
}

async function revealTaskFile(task, file, button) {
  await runAction(button, async () => {
    await request(`/api/downloads/${encodeURIComponent(task.id)}/reveal`, {
      method: "POST",
      body: JSON.stringify({ file_id: file.id }),
    });
    showToast("已在访达中定位文件");
  });
}

async function runAction(button, callback) {
  button.disabled = true;
  try {
    await callback();
  } catch (error) {
    showToast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function updateSummary() {
  const counts = {
    all: state.downloads.length,
    active: state.downloads.filter((task) => ACTIVE_STATUSES.has(task.status)).length,
    completed: state.downloads.filter((task) => task.status === "completed").length,
    failed: state.downloads.filter((task) => task.status === "failed").length,
  };
  elements.summary.textContent = counts.active
    ? `${counts.active} 个进行中 · ${counts.completed} 个已完成`
    : `${counts.completed} 个已完成`;
  elements.filters.querySelectorAll("[data-filter]").forEach((button) => {
    const count = button.querySelector("span");
    if (count) count.textContent = counts[button.dataset.filter] || 0;
  });
  document.title = counts.active ? `(${counts.active}) VideoDL` : "VideoDL";
  updateLastRefreshed();
}

function updateLastRefreshed() {
  if (!state.lastRefreshAt) {
    elements.lastUpdated.textContent = "";
    return;
  }
  const elapsed = Math.floor((Date.now() - state.lastRefreshAt.getTime()) / 1000);
  if (elapsed < 10) elements.lastUpdated.textContent = "刚刚更新";
  else if (elapsed < 60) elements.lastUpdated.textContent = `${elapsed} 秒前更新`;
  else elements.lastUpdated.textContent = `${Math.floor(elapsed / 60)} 分钟前更新`;
}

function renderServiceUnavailable() {
  elements.list.replaceChildren();
  const wrapper = makeElement("div", "empty-state");
  const icon = makeElement("span", "empty-icon");
  icon.append(createIcon("wifi-off"));
  wrapper.append(
    icon,
    makeElement("strong", "", "下载服务暂时不可用"),
    makeElement("p", "", "正在重新连接"),
  );
  elements.list.append(wrapper);
  updateSummary();
}

function parseInput(value) {
  const lines = value.split(/\r?\n/);
  const urls = [];
  const errors = [];
  const remainingValues = [];
  const seen = new Set();
  const pattern = /https?:\/\/[^\s<>"']+/giu;

  lines.forEach((rawLine, index) => {
    const line = rawLine.trim();
    if (!line) return;
    const matches = line.match(pattern) || [];
    if (!matches.length) {
      errors.push(`第 ${index + 1} 行没有有效链接`);
      remainingValues.push(rawLine);
      return;
    }
    matches.forEach((match) => {
      const cleaned = match.replace(/[\])}>，。！？；、]+$/gu, "");
      try {
        const parsed = new URL(cleaned);
        if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname) {
          throw new Error("invalid");
        }
      } catch {
        errors.push(`第 ${index + 1} 行链接格式不正确`);
        remainingValues.push(cleaned);
        return;
      }
      if (seen.has(cleaned)) {
        errors.push(`第 ${index + 1} 行链接重复`);
        return;
      }
      seen.add(cleaned);
      urls.push(cleaned);
    });
  });

  if (urls.length > 20) {
    errors.push("每次最多提交 20 个链接");
    remainingValues.push(...urls.slice(20));
    urls.splice(20);
  }
  return { urls, errors, remainingValues };
}

function updateInputState() {
  const { urls, errors } = parseInput(elements.input.value);
  elements.inputCount.textContent = urls.length ? `${urls.length} 个链接` : "";
  elements.inputCount.classList.toggle("is-error", Boolean(errors.length));
  elements.submit.disabled = state.submitting || urls.length === 0;
  if (!elements.input.value.trim()) renderInputErrors([]);
}

function renderInputErrors(errors) {
  elements.inputErrors.replaceChildren();
  elements.input.classList.toggle("is-invalid", Boolean(errors.length));
  elements.input.setAttribute("aria-invalid", String(Boolean(errors.length)));
  errors.slice(0, 3).forEach((message) => {
    elements.inputErrors.append(makeElement("p", "", message));
  });
  if (errors.length > 3) {
    elements.inputErrors.append(makeElement("p", "", `另有 ${errors.length - 3} 条未显示`));
  }
}

async function submitDownloads(event) {
  event.preventDefault();
  if (state.submitting) return;
  const parsed = parseInput(elements.input.value);
  renderInputErrors(parsed.errors);
  if (!parsed.urls.length) {
    elements.input.focus();
    return;
  }

  state.submitting = true;
  setSubmitLoading(true);
  try {
    const result = await request("/api/downloads", {
      method: "POST",
      body: JSON.stringify({ urls: parsed.urls }),
    });
    const created = result.created || [];
    const duplicates = result.duplicates || [];
    const serverErrors = (result.errors || []).map((item) => item.message);
    const serverInvalidValues = (result.errors || [])
      .map((item) => item.value)
      .filter(Boolean);
    renderInputErrors([...parsed.errors, ...serverErrors]);

    if (created.length) {
      const remaining = [...parsed.remainingValues, ...serverInvalidValues];
      elements.input.value = [...new Set(remaining)].join("\n");
      state.downloads = [...created, ...state.downloads];
      state.signature = "";
      renderDownloads();
      showToast(`已加入 ${created.length} 个下载任务`);
    }
    if (duplicates.length) {
      showToast(`${duplicates.length} 个链接已在下载队列中`, true);
    }
    if (!created.length && !duplicates.length && serverErrors.length) {
      showToast(serverErrors[0], true);
    }
    await refreshDownloads({ force: true });
  } catch (error) {
    setConnected(false);
    showToast(error.message, true);
  } finally {
    state.submitting = false;
    setSubmitLoading(false);
    updateInputState();
  }
}

function setSubmitLoading(loading) {
  elements.submit.classList.toggle("is-loading", loading);
  const iconUse = elements.submit.querySelector("use");
  const label = elements.submit.querySelector("span");
  if (iconUse) iconUse.setAttribute("href", loading ? "#icon-loader" : "#icon-download");
  if (label) label.textContent = loading ? "正在加入" : "开始下载";
  elements.submit.disabled = loading || parseInput(elements.input.value).urls.length === 0;
}

async function pasteFromClipboard() {
  try {
    const text = await navigator.clipboard.readText();
    if (!text.trim()) {
      showToast("剪贴板中没有文本", true);
      return;
    }
    const separator = elements.input.value.trim() ? "\n" : "";
    elements.input.value += separator + text.trim();
    elements.input.focus();
    updateInputState();
  } catch {
    elements.input.focus();
    showToast("无法读取剪贴板，请直接粘贴", true);
  }
}

async function openOutputFolder() {
  await runAction(elements.openFolder, async () => {
    await request("/api/folder/reveal", { method: "POST" });
    showToast("已打开下载目录");
  });
}

function showToast(message, isError = false) {
  const toast = makeElement("div", `toast${isError ? " is-error" : ""}`);
  toast.append(createIcon(isError ? "alert" : "check"), makeElement("span", "", message));
  elements.toastRegion.append(toast);
  window.setTimeout(() => toast.remove(), isError ? 4800 : 3200);
}

function friendlySource(source, url) {
  if (source) {
    if (SOURCE_NAMES[source]) return SOURCE_NAMES[source];
    return source.replace(/VideoClient$/u, "").replace(/Client$/u, "") || source;
  }
  try {
    return new URL(url).hostname.replace(/^www\./u, "");
  } catch {
    return "本地文件";
  }
}

function friendlyUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.hostname.replace(/^www\./u, "") + parsed.pathname;
  } catch {
    return "";
  }
}

function formatDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  if (date.toDateString() === now.toDateString()) {
    return new Intl.DateTimeFormat("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(date);
  }
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

function formatFullDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const amount = bytes / 1024 ** index;
  return `${amount >= 10 || index === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[index]}`;
}

function truncate(value, length) {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

elements.form.addEventListener("submit", submitDownloads);
elements.input.addEventListener("input", updateInputState);
elements.input.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    elements.form.requestSubmit();
  }
});
elements.paste.addEventListener("click", pasteFromClipboard);
elements.refresh.addEventListener("click", () => refreshDownloads({ manual: true }));
elements.retryConnection.addEventListener("click", () => refreshDownloads({ manual: true }));
elements.openFolder.addEventListener("click", openOutputFolder);
elements.filters.addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter]");
  if (!button || button.dataset.filter === state.filter) return;
  state.filter = button.dataset.filter;
  elements.filters.querySelectorAll("[data-filter]").forEach((item) => {
    const active = item === button;
    item.classList.toggle("is-active", active);
    item.setAttribute("aria-pressed", String(active));
  });
  renderDownloads();
});
document.addEventListener("visibilitychange", () => {
  window.clearTimeout(state.pollTimer);
  if (!document.hidden) refreshDownloads();
});
window.setInterval(updateLastRefreshed, 30000);

async function initialize() {
  updateInputState();
  await loadHealth();
  await refreshDownloads();
}

initialize();
