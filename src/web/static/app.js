/* 前端全部逻辑：轮询事件、渲染三类东西（消息 / 确认卡 / 计划与流水）。
   没有框架、没有构建，改完刷新页面即可。 */

const POLL_MS = 700;

const el = (id) => document.getElementById(id);
const stream = el("stream");
const trace = el("trace");
const planList = el("plan-list");
const input = el("input");
const sendBtn = el("btn-send");
const resumeBtn = el("btn-resume");
const resetBtn = el("btn-reset");
const badge = el("phase-badge");
const budgetEl = el("budget");
const banner = el("banner");
const connDot = el("conn-dot");

let lastSeq = 0;
let instance = null;              // 服务实例标识：变了说明服务重启过
let lastPlanSig = "";             // 计划快照指纹：没变就不重绘（否则按钮会被反复替换）
let lastBannerKey = "";
let state = { phase: "idle", running: false, can_resume: false, awaiting_confirm: false };
let hasKey = true;
let connected = true;
let bannerNote = "";              // 服务端或网络给的一句话
let pendingCards = new Map();     // id -> element
let mode = "task";                // "task" | "chat"，由 /api/state 决定

const PHASE_TEXT = {
  idle: "空闲",
  planning: "规划中",
  awaiting_approval: "待批准",
  executing: "执行中",
  done: "已完成",
  rejected: "已拒绝",
  error: "出错",
  chatting: "对话中",
};

// ── 小工具 ──────────────────────────────────────────────

function esc(s) {
  return String(s == null ? "" : s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function nearBottom() {
  return stream.scrollHeight - stream.scrollTop - stream.clientHeight < 120;
}

function scrollIfNear(wasNear) {
  if (wasNear) stream.scrollTop = stream.scrollHeight;
}

function showEmpty() {
  const empty = el("empty");
  if (empty) empty.classList.add("hidden");
}

function addNode(node) {
  showEmpty();
  const wasNear = nearBottom();
  stream.appendChild(node);
  scrollIfNear(wasNear);
  return node;
}

function shortArgs(args) {
  if (!args || !Object.keys(args).length) return "";
  return Object.entries(args)
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join("  ");
}

// ── 三类渲染 ────────────────────────────────────────────

function renderMessage(ev) {
  const div = document.createElement("div");
  div.className = "msg " + (ev.role === "user" ? "user" : "assistant");
  if (ev.restored) {
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = "上次的记录";
    div.appendChild(tag);
  }
  div.appendChild(document.createTextNode(ev.text || ""));
  addNode(div);
}

function renderError(msg) {
  const div = document.createElement("div");
  div.className = "msg error";
  div.textContent = msg;
  addNode(div);
}

function renderToolCall(ev) {
  const d = document.createElement("details");
  d.className = "tool";
  d.innerHTML = `
    <summary>
      <span class="name">${esc(ev.name)}</span>
      <span class="args">${esc(shortArgs(ev.args))}</span>
    </summary>
    <div class="body">${esc(JSON.stringify(ev.args || {}, null, 2))}</div>`;
  addNode(d);
  addTrace(`◦ ${ev.name}`, "");
}

function renderToolResult(ev) {
  const cls = ev.ok ? "ok" : "fail";
  const label = ev.ok ? "ok" : "失败";
  // 结果优先挂到最近一条同名工具调用里；找不到就单独成行。
  const calls = stream.querySelectorAll("details.tool");
  let host = null;
  for (let i = calls.length - 1; i >= 0; i--) {
    const name = calls[i].querySelector(".name")?.textContent;
    if (name === ev.name && !calls[i].dataset.filled) {
      host = calls[i];
      break;
    }
  }
  const text = ev.preview || "";
  if (host) {
    host.dataset.filled = "1";
    const body = host.querySelector(".body");
    body.innerHTML += `\n<span class="${cls}">← ${label}</span>\n${esc(text)}`;
  } else {
    const d = document.createElement("details");
    d.className = "tool";
    d.innerHTML = `<summary><span class="name">${esc(ev.name)}</span>
      <span class="${cls}">${label}</span></summary>
      <div class="body">${esc(text)}</div>`;
    addNode(d);
  }
  addTrace(`${ev.name} ${label}`, cls);
}

function renderPending(ev) {
  if (pendingCards.has(ev.id)) return;
  const card = document.createElement("div");
  card.className = "confirm";
  const isPlan = ev.kind === "plan";
  card.innerHTML = `
    <h3>${esc(ev.title || (isPlan ? "批准这个计划？" : "要执行一个写操作"))}</h3>
    <pre>${esc(ev.body || "")}</pre>
    <div class="actions">
      <button class="btn primary" data-d="yes">${isPlan ? "批准" : "允许"}</button>
      <button class="btn danger" data-d="no">${isPlan ? "放弃" : "拒绝"}</button>
    </div>`;
  card.querySelectorAll("button").forEach((b) => {
    b.addEventListener("click", () => answer(ev.id, b.dataset.d, card));
  });
  pendingCards.set(ev.id, card);
  addNode(card);
  syncComposer();
}

function answer(id, decision, card) {
  card.querySelectorAll("button").forEach((b) => (b.disabled = true));
  fetch("/api/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, decision }),
  })
    .then(async (res) => {
      if (res.ok) return;
      // 409 一般是「已经超时 / 另一个标签页先点了」。
      // 不处理的话按钮会永久灰着，卡片也不收起。
      const data = await res.json().catch(() => ({}));
      pendingCards.delete(id);
      card.classList.add("resolved");
      const h = card.querySelector("h3");
      if (h) h.textContent = data.error || "这条确认已失效";
      bannerNote = data.error || "这条确认已失效";
      renderBanner();
      syncComposer();
    })
    .catch(() => {
      card.querySelectorAll("button").forEach((b) => (b.disabled = false));
    });
}

function renderPendingClear(ev) {
  const card = pendingCards.get(ev.id);
  if (!card) return;
  pendingCards.delete(ev.id);
  card.classList.add("resolved");
  const word = ev.decision === "yes" ? "已批准" : ev.decision === "timeout" ? "已超时（按拒绝处理）" : "已拒绝";
  const h = card.querySelector("h3");
  if (h) h.textContent = word;
  addTrace(word, ev.decision === "yes" ? "ok" : "fail");
  syncComposer();
}

function iconFor(status) {
  return { done: "✓", in_progress: "●", failed: "✗", skipped: "–" }[status] || "○";
}

function renderPlan(ev) {
  const tasks = ev.tasks || [];
  // 状态轮询每 700ms 也会带一份计划。内容没变就不重绘，
  // 否则「跳过 / 重试」按钮会一直被替换，点击可能落空。
  const sig = tasks.map((t) => `${t.id}:${t.status}:${t.title}`).join("|");
  if (sig === lastPlanSig) return;
  lastPlanSig = sig;

  planList.innerHTML = "";
  const finished = tasks.filter((t) => t.status === "done" || t.status === "skipped").length;
  el("plan-progress").textContent =
    ev.progress || (tasks.length ? `${finished}/${tasks.length} 完成` : "");

  if (!tasks.length) {
    planList.innerHTML = '<li class="muted">还没有计划</li>';
    el("plan-bar").style.width = "0%";
    return;
  }

  el("plan-bar").style.width = `${Math.round((finished / tasks.length) * 100)}%`;

  for (const t of tasks) {
    const li = document.createElement("li");
    li.className = t.status || "pending";
    li.innerHTML = `
      <span class="icon">${iconFor(t.status)}</span>
      <span class="title">${esc(t.title)}</span>
      <span class="acts"></span>`;
    const acts = li.querySelector(".acts");
    if (t.status === "pending" || t.status === "in_progress") {
      acts.appendChild(planButton("跳过", "skip", t.id));
    } else if (t.status === "failed" || t.status === "skipped") {
      acts.appendChild(planButton("重试", "retry", t.id));
    }
    planList.appendChild(li);
  }
}

function planButton(label, action, id) {
  const b = document.createElement("button");
  b.className = "btn small ghost";
  b.textContent = label;
  b.addEventListener("click", () => {
    b.disabled = true;
    fetch("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, task_id: id }),
    })
      .then(async (res) => {
        if (res.ok) return;
        const data = await res.json().catch(() => ({}));
        bannerNote = data.error || "改计划失败";
        renderBanner();
        b.disabled = false;
      })
      .catch(() => (b.disabled = false));
  });
  return b;
}

function addTrace(text, cls) {
  const d = document.createElement("div");
  d.className = cls || "";
  d.textContent = text;
  trace.appendChild(d);
  trace.scrollTop = trace.scrollHeight;
}

// ── 顶部与状态 ──────────────────────────────────────────

function syncComposer() {
  const busy = state.running || state.awaiting_confirm || pendingCards.size > 0;
  input.disabled = busy;
  sendBtn.disabled = busy;
  if (busy) input.placeholder = state.awaiting_confirm || pendingCards.size ? "先处理上面的确认…" : "正在执行…";
  else if (mode === "chat") input.placeholder = "随便问…（Enter 发送，Shift+Enter 换行）";
  else input.placeholder = "说点什么…（Enter 发送，Shift+Enter 换行）";
}

// 切换界面上的模式痕迹：开关高亮、空状态文案、转成任务按钮、右栏计划面板。
// 只改界面，不碰服务端——服务端的状态由 /api/state 的 mode 决定。
function applyMode(m) {
  mode = m === "chat" ? "chat" : "task";
  document.body.classList.toggle("mode-chat", mode === "chat");
  document.querySelectorAll("#modeswitch .mode").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });
  el("empty-task").classList.toggle("hidden", mode === "chat");
  el("empty-chat").classList.toggle("hidden", mode !== "chat");
  el("btn-promote").classList.toggle("hidden", mode !== "chat");
  syncComposer();
}

async function switchMode(next) {
  if (next === mode) return;
  try {
    const res = await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: next }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      bannerNote = data.error || "切模式失败";
      renderBanner();
      return;
    }
    applyMode(next);
  } catch (_) {
    bannerNote = "切模式失败：连接不上服务";
    renderBanner();
  }
}

function renderBanner() {
  const lines = [];
  if (!connected) lines.push("已断开，重连中…");
  if (!hasKey) lines.push("没有读到 ARK_API_KEY 环境变量：可以看历史，但不能对话。");
  if (state.can_resume && state.phase === "executing") {
    lines.push("上次在执行中被中断。确认没问题再点「继续」。");
  } else if (state.can_resume && state.phase === "awaiting_approval") {
    lines.push("上次停在等你批准计划。点「重新批准计划」继续。");
  } else if (state.can_resume && state.phase === "error") {
    lines.push("上次执行出错了。可以点「重试上次」再跑一轮。");
  }
  if (bannerNote) lines.push(bannerNote);

  // 700ms 轮询会反复调到这里。内容没变就不重建，
  // 否则里面的按钮会被不停替换，点击可能丢失。
  const key = JSON.stringify([connected, hasKey, state.can_resume, state.phase, state.running, bannerNote]);
  if (key === lastBannerKey) return;
  lastBannerKey = key;

  if (!lines.length) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
    return;
  }
  banner.classList.remove("hidden");
  banner.classList.toggle("error", !connected || !hasKey);
  banner.innerHTML = `<span>${esc(lines[lines.length - 1])}</span><span class="spacer"></span>`;
  if (state.can_resume && !state.running) {
    const b = document.createElement("button");
    b.className = "btn small";
    b.textContent = state.phase === "error" ? "重试上次" : "继续";
    b.addEventListener("click", () => {
      b.disabled = true;
      fetch("/api/resume", { method: "POST" })
        .then(async (res) => {
          if (res.ok) return;
          const data = await res.json().catch(() => ({}));
          bannerNote = data.error || "继续失败";
          renderBanner();
        })
        .catch(() => (b.disabled = false));
    });
    banner.appendChild(b);
  }
  if (bannerNote) {
    const b = document.createElement("button");
    b.className = "btn small ghost";
    b.textContent = "知道了";
    b.addEventListener("click", () => { bannerNote = ""; renderBanner(); });
    banner.appendChild(b);
  }
}

function applyState(s) {
  // 服务重启后 EventBus 的 seq 从 1 重新开始。页面若还拿着旧 lastSeq，
  // 会一直拉到空列表——看起来就是「页面不动了，确认卡也不出现」。
  // 发现实例变了就整页重载一次，最省事也最不容易漏状态。
  if (instance === null) {
    instance = s.instance || null;
  } else if (s.instance && s.instance !== instance) {
    instance = s.instance;
    location.reload();
    return;
  }

  state = s;
  applyMode(s.mode);
  // 跑着的时候不允许切：切过去历史会被压平，正在跑的那一轮就断了。
  document.querySelectorAll("#modeswitch .mode").forEach((b) => {
    b.disabled = !!s.running;
  });
  badge.dataset.phase = s.phase;
  badge.textContent = PHASE_TEXT[s.phase] || s.phase;
  const b = s.budget || {};
  budgetEl.textContent = b.max ? `预算 ${(b.used / 1000).toFixed(1)}k / ${(b.max / 1000).toFixed(0)}k` : "预算 —";
  resumeBtn.classList.toggle("hidden", !(s.can_resume && !s.running));
  if (s.can_resume) {
    resumeBtn.textContent =
      s.phase === "awaiting_approval" ? "重新批准计划"
      : s.phase === "error" ? "重试上次"
      : "继续上次";
  }

  // 事件可能被裁剪、也可能在新标签页里从中间开始。
  // 用 state 里的全量快照兜底，保证计划面板和确认卡不会空白。
  if (Array.isArray(s.tasks)) renderPlan({ tasks: s.tasks });
  if (s.pending && !pendingCards.has(s.pending.id)) renderPending(s.pending);
  if (!s.awaiting_confirm && !s.pending && pendingCards.size) {
    for (const [id, card] of pendingCards) {
      card.classList.add("resolved");
      const h = card.querySelector("h3");
      if (h) h.textContent = "已失效";
      pendingCards.delete(id);
    }
  }

  syncComposer();
  renderBanner();
}

// ── 事件分发 ────────────────────────────────────────────

function handle(ev) {
  switch (ev.type) {
    case "message":
      renderMessage(ev);
      break;
    case "tool_call":
      renderToolCall(ev);
      break;
    case "tool_result":
      renderToolResult(ev);
      break;
    case "pending":
      renderPending(ev);
      break;
    case "pending_clear":
      renderPendingClear(ev);
      break;
    case "plan":
      renderPlan(ev);
      break;
    case "budget":
      if (ev.max) budgetEl.textContent = `预算 ${(ev.used / 1000).toFixed(1)}k / ${(ev.max / 1000).toFixed(0)}k`;
      break;
    case "phase":
      badge.dataset.phase = ev.phase;
      badge.textContent = PHASE_TEXT[ev.phase] || ev.phase;
      break;
    case "mode":
      applyMode(ev.mode);
      break;
    case "error":
      renderError(ev.message || "出错了");
      addTrace("错误：" + (ev.message || ""), "fail");
      bannerNote = ev.message || "";
      break;
    case "turn_end":
      break;
    default:
      break;
  }
}

// ── 轮询 ────────────────────────────────────────────────

async function tick() {
  try {
    const [evRes, stRes] = await Promise.all([
      fetch(`/api/events?after=${lastSeq}`),
      fetch("/api/state"),
    ]);
    if (!evRes.ok || !stRes.ok) throw new Error("bad status");
    const data = await evRes.json();
    for (const ev of data.events || []) {
      // 只处理新事件：服务重启/实例切换时，旧 seq 之后可能收到重叠数据。
      if (ev.seq <= lastSeq) continue;
      lastSeq = ev.seq;
      handle(ev);
    }
    applyState(await stRes.json());
    if (!connected) {
      connected = true;
      connDot.classList.remove("down");
      renderBanner();
    }
  } catch (_) {
    connected = false;
    connDot.classList.add("down");
    renderBanner();
  } finally {
    setTimeout(tick, POLL_MS);
  }
}

// ── 输入 ────────────────────────────────────────────────

async function submit() {
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  autoGrow();
  try {
    const res = await fetch("/api/message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      bannerNote = data.error || "发送失败";
      renderBanner();
      input.value = text;
      syncComposer();
    }
  } catch (_) {
    bannerNote = "发送失败：连接不上服务";
    renderBanner();
    input.value = text;
  }
}

function autoGrow() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 160) + "px";
}

el("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  submit();
});

input.addEventListener("keydown", (e) => {
  // isComposing：中文输入法选词时按回车不算发送，否则会发出去半截拼音。
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    submit();
  }
});
input.addEventListener("input", autoGrow);

// 模式开关：只在空闲时能点（运行中按钮会被 disable）。
document.querySelectorAll("#modeswitch .mode").forEach((btn) => {
  btn.addEventListener("click", () => switchMode(btn.dataset.mode));
});

// 「转成任务」：把最后一句用户消息填进输入框，不自动发送。
// 自动发出去等于替用户决定「这句话是个任务」，很容易误触发计划。
el("btn-promote").addEventListener("click", async () => {
  const users = stream.querySelectorAll(".msg.user");
  const last = users[users.length - 1];
  // 重启后回放的消息带「上次的记录」标签；复制一份去掉标签再取文字，
  // 否则标签文字会被一起塞进输入框。
  let text = "";
  if (last) {
    const copy = last.cloneNode(true);
    copy.querySelectorAll(".tag").forEach((n) => n.remove());
    text = copy.textContent.trim();
  }
  await switchMode("task");
  if (mode !== "task") return;   // 切失败了（有未收口的计划），别改输入框
  if (text) {
    input.value = text;
    autoGrow();
  }
  input.focus();
});

resumeBtn.addEventListener("click", () => {
  resumeBtn.disabled = true;
  fetch("/api/resume", { method: "POST" })
    .then(async (res) => {
      if (res.ok) return;
      const data = await res.json().catch(() => ({}));
      bannerNote = data.error || "继续失败";
      renderBanner();
    })
    .catch(() => {})
    .finally(() => { resumeBtn.disabled = false; });
});

resetBtn.addEventListener("click", () => {
  if (!confirm("新建一轮？当前对话和计划会从界面上清空（存档仍在磁盘上）。")) return;
  fetch("/api/reset", { method: "POST" }).then((res) => {
    if (!res.ok) throw new Error("busy");
    location.reload();
  }).catch(() => {
    bannerNote = "正在执行，等它结束再新建。";
    renderBanner();
  });
});

// ── 启动 ────────────────────────────────────────────────

(async function start() {
  try {
    const cfg = await (await fetch("/api/config")).json();
    hasKey = !!cfg.has_key;
    if (cfg.model) {
      el("hint").textContent = `可写范围：D:\\ 与 E:\\ · 模型 ${cfg.model}`;
    }
  } catch (_) {
    hasKey = false;
  }
  syncComposer();
  tick();
})();
