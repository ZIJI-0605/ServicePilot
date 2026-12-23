/* ServicePilot SPA — no build step, no external dependencies. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const state = {
  meta: null,
  user: null,
  conversations: [],
  conversation: null,
  currentConversationId: null,
  messages: [],
  currentApprovals: new Map(),
  inbox: [],
  inboxPendingCount: 0,
  overview: null,
  sending: false,
  view: "chat",
};
const citationStore = new Map();
const DEMO_PASSWORD = "Pilot-Demo-2027!";
const ROLE_LABELS = { agent: "售后坐席", supervisor: "售后主管 · 可审批" };
const PRIORITY_LABELS = { normal: "普通", high: "高", urgent: "紧急" };
const DOC_TYPE_LABELS = { manual: "设备手册", policy: "售后政策", sop: "坐席 SOP", resolved_case: "已解决案例" };
const NODE_LABELS = {
  analyze_request: "理解请求与抽取槽位",
  plan_tool_calls: "Agent 规划工具调用",
  merge_slots: "合并多轮上下文",
  clarify: "生成澄清问题",
  direct_response: "直接回复",
  call_read_tools: "调用业务查询工具",
  retrieve_evidence: "检索知识库证据",
  compose_answer: "生成结构化回答",
  review_answer: "Critic 核验回答依据",
  validate_answer: "校验结构与引用",
  propose_approval: "生成受控建单提案",
  finalize_approval: "执行审批结果",
  persist_normal: "保存响应与结果",
};
const SPAN_LABELS = { node: "流程节点", llm: "模型调用", tool: "业务工具", retrieval: "知识检索", guardrail: "安全校验" };

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}
function fmtTime(iso) {
  if (!iso) return "";
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + "Z");
  if (Number.isNaN(date.getTime())) return String(iso).slice(0, 16).replace("T", " ");
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}
function fmtMs(ms) {
  if (ms === null || ms === undefined) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}
function makeTurnId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
  return `turn-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
function icon(name, cls = "") {
  const paths = {
    spark: '<path d="M12 2c1.4 5.5 4 8.1 9.5 9.5-5.5 1.4-8.1 4-9.5 9.5-1.4-5.5-4-8.1-9.5-9.5C8 10.1 10.6 7.5 12 2Z"/>',
    shield: '<path d="M12 3 19 5.5V11c0 4.4-2.7 7.8-7 9.5-4.3-1.7-7-5.1-7-9.5V5.5L12 3Z"/><path d="m8.7 11.7 2.1 2.1 4.4-4.7"/>',
    trace: '<path d="M3.5 14.5h3l2.3-8 3.4 11 2.4-8 1.7 5h3.2"/>',
    check: '<path d="m5 10.5 3.2 3.2L15 6.8"/>',
    x: '<path d="m5.5 5.5 9 9M14.5 5.5l-9 9"/>',
    alert: '<path d="M10 3.2 17.5 16h-15L10 3.2ZM10 7.5v4M10 14.2v.2"/>',
    lock: '<rect x="4.5" y="8.5" width="11" height="8" rx="1.8"/><path d="M6.8 8.5V6.3a3.2 3.2 0 0 1 6.4 0v2.2M10 11.8v1.7"/>',
    empty: '<path d="M4 6.5h12v9H4zM7 4h6M7.5 10h5"/><path d="m12.8 14.7 1.7 1.7 3.2-3.6"/>',
    arrow: '<path d="M4 10h11M11 5.5l4.5 4.5-4.5 4.5"/>',
    info: '<circle cx="10" cy="10" r="7"/><path d="M10 9v4M10 6.8v.1"/>',
  };
  return `<svg class="${cls}" viewBox="0 0 20 20" aria-hidden="true">${paths[name] || paths.info}</svg>`;
}
function assistantAvatar() {
  return `<span class="assistant-avatar" aria-hidden="true"><svg viewBox="0 0 40 40"><path d="M20 4c2.3 9.2 6.8 13.7 16 16-9.2 2.3-13.7 6.8-16 16-2.3-9.2-6.8-13.7-16-16 9.2-2.3 13.7-6.8 16-16Z"/></svg></span>`;
}

async function api(path, { method = "GET", body, skipAuthRedirect = false } = {}) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try { response = await fetch(`/api/v1${path}`, options); }
  catch (_) { throw Object.assign(new Error("无法连接服务，请确认本地服务已启动。"), { code: "NETWORK_ERROR", status: 0 }); }
  let data = {};
  try { data = await response.json(); } catch (_) { data = {}; }
  if (!response.ok) {
    const errInfo = data.error || {};
    const error = new Error(errInfo.message || `请求失败（${response.status}）`);
    error.code = errInfo.code || "HTTP_ERROR";
    error.status = response.status;
    error.requestId = errInfo.request_id;
    if (response.status === 401 && !skipAuthRedirect && path !== "/auth/login") showLogin("登录状态已失效，请重新登录。");
    throw error;
  }
  return data;
}

/* ───────────────────────────── Boot & auth ───────────────────────────── */
async function init() {
  bindEvents();
  try {
    state.meta = await api("/meta", { skipAuthRedirect: true });
    applyMeta();
  } catch (error) {
    showLogin("无法连接后端服务：" + error.message);
    return;
  }
  try {
    const data = await api("/auth/me", { skipAuthRedirect: true });
    await enterApp(data.user);
  } catch (_) { showLogin(); }
}
function applyMeta() {
  if (!state.meta) return;
  const label = state.meta.engine?.label || "演示引擎";
  $("#engine-badge-title").textContent = label;
  $("#engine-badge-sub").textContent = state.meta.engine?.mode === "remote" ? "OpenAI-compatible · 真实模型" : "无需 API Key · 可复现演示";
  $("#top-engine").textContent = label;
}
function showLogin(message = "") {
  state.user = null; state.sending = false; state.messages = [];
  $("#app-view").classList.add("hidden");
  $("#login-view").classList.remove("hidden");
  const errorEl = $("#login-error");
  if (message) { errorEl.textContent = message; errorEl.classList.remove("hidden"); }
  else errorEl.classList.add("hidden");
  $("#login-submit").disabled = false;
  $("#login-submit").innerHTML = '进入工作台 <span>→</span>';
  setTimeout(() => $("#login-username")?.focus(), 40);
}
async function submitLogin(username, password) {
  const errorEl = $("#login-error"); const button = $("#login-submit");
  errorEl.classList.add("hidden"); button.disabled = true; button.textContent = "正在验证身份…";
  try {
    const data = await api("/auth/login", { method: "POST", body: { username: username.trim(), password }, skipAuthRedirect: true });
    await enterApp(data.user);
  } catch (error) {
    errorEl.textContent = error.message; errorEl.classList.remove("hidden");
    button.disabled = false; button.innerHTML = '进入工作台 <span>→</span>';
  }
}
async function enterApp(user) {
  Object.assign(state, { user, inbox: [], inboxPendingCount: 0, overview: null, conversations: [], currentConversationId: null, currentConversation: null, messages: [], currentApprovals: new Map(), view: "chat", sending: false });
  $("#login-view").classList.add("hidden"); $("#app-view").classList.remove("hidden");
  $("#user-name").textContent = user.display_name;
  $("#user-role-label").textContent = ROLE_LABELS[user.role] || user.role;
  $("#user-avatar").textContent = user.display_name.slice(0, 1);
  $("#user-avatar").className = `avatar ${user.role === "supervisor" ? "avatar-sup" : "avatar-agent"}`;
  $("#nav-approvals").classList.toggle("hidden", user.role !== "supervisor");
  $("#nav-overview").classList.toggle("hidden", user.role !== "supervisor");
  $("#composer-input").value = ""; autoGrowComposer(); updateView(); renderMessages();
  await loadConversations();
  if (user.role === "supervisor") await loadApprovals();
  $("#composer-input").focus();
}

/* ───────────────────────────── Conversations ───────────────────────────── */
async function loadConversations() {
  try {
    const data = await api("/conversations");
    state.conversations = data.conversations || [];
    if (state.currentConversationId) {
      const current = state.conversations.find((item) => item.id === state.currentConversationId);
      if (current) state.conversation = current;
    }
    renderConversations();
    if (!state.view || state.view === "chat") updateHeader();
  } catch (error) { if (error.status !== 401) showToast(error.message, "error"); }
}
function renderConversations() {
  const list = $("#conversation-list");
  $("#conversation-count").textContent = String(state.conversations.length);
  if (!state.conversations.length) {
    list.innerHTML = '<div class="conv-empty">还没有会话。<br>从右侧示例开始你的第一次售后咨询。</div>'; return;
  }
  list.innerHTML = state.conversations.map((conversation) => `
    <button class="conv-item ${conversation.id === state.currentConversationId ? "active" : ""}" type="button" data-conversation-id="${esc(conversation.id)}" role="listitem">
      <span class="conv-dot"></span>
      <span class="conv-text"><span class="conv-title">${esc(conversation.title)}</span><span class="conv-date">${esc(fmtTime(conversation.updated_at))}</span></span>
    </button>`).join("");
}
async function loadConversation(id) {
  const data = await api(`/conversations/${encodeURIComponent(id)}`);
  state.conversation = data.conversation; state.currentConversationId = data.conversation.id;
  state.messages = data.messages || [];
  state.currentApprovals = new Map((data.approvals || []).map((approval) => [approval.id, approval]));
  renderConversations(); renderMessages(); updateHeader();
}
async function selectConversation(id) {
  if (state.sending) { showToast("正在处理上一条消息，请稍候。"); return; }
  try {
    state.view = "chat"; await loadConversation(id); updateView(); closeMobileSidebar(); scrollToBottom(false);
  } catch (error) { showToast(error.message, "error"); }
}
function newChat() {
  if (state.sending) { showToast("正在处理上一条消息，请稍候。"); return; }
  state.currentConversationId = null; state.currentConversation = null; state.messages = [];
  state.currentApprovals = new Map(); state.view = "chat";
  renderConversations(); renderMessages(); updateView(); closeMobileSidebar(); $("#composer-input").focus();
}
function updateHeader() {
  if (state.view === "approvals") {
    $("#page-title").textContent = "审批中心"; $("#page-subtitle").textContent = "人工把关每一次写操作，批准前不会生成工单"; return;
  }
  if (state.view === "overview") {
    $("#page-title").textContent = "运营总览"; $("#page-subtitle").textContent = "数据库、Agent 运行与审计实时运营视图"; return;
  }
  $("#page-title").textContent = state.conversation?.title || "对话工作台";
  $("#page-subtitle").textContent = state.currentConversationId ? "所有回答均可回看证据与运行轨迹" : "描述设备现象，获得有出处的排查建议";
}
function updateView() {
  const approvals = state.view === "approvals" && state.user?.role === "supervisor";
  const overview = state.view === "overview" && state.user?.role === "supervisor";
  $("#chat-view").classList.toggle("hidden", approvals || overview);
  $("#approvals-view").classList.toggle("hidden", !approvals);
  $("#overview-view").classList.toggle("hidden", !overview);
  $("#nav-chat").classList.toggle("active", !approvals && !overview);
  $("#nav-approvals").classList.toggle("active", approvals);
  $("#nav-overview").classList.toggle("active", overview);
  updateHeader();
  if (approvals) renderApprovals();
  if (overview) renderOverview();
}
function scrollToBottom(smooth = true) {
  requestAnimationFrame(() => { const scroller = $("#chat-scroll"); scroller.scrollTo({ top: scroller.scrollHeight, behavior: smooth ? "smooth" : "auto" }); });
}
function closeMobileSidebar() { $("#app-view").classList.remove("sidebar-open"); }

/* ───────────────────────────── Send message ───────────────────────────── */
function autoGrowComposer() {
  const input = $("#composer-input"); input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 150) + "px"; updateComposerState();
}
function updateComposerState() { $("#send-btn").disabled = state.sending || !$("#composer-input").value.trim(); }
async function sendMessage(text) {
  const message = (text || "").trim(); if (!message || state.sending) return;
  state.view = "chat"; updateView(); $("#composer-input").value = ""; autoGrowComposer();
  let cid = state.currentConversationId;
  if (!cid) {
    try {
      const created = await api("/conversations", { method: "POST", body: {} });
      cid = created.conversation.id; state.currentConversationId = cid; state.conversation = created.conversation;
      state.currentApprovals = new Map(); await loadConversations();
    } catch (error) { showToast(error.message, "error"); $("#composer-input").value = message; autoGrowComposer(); return; }
  }
  state.sending = true;
  state.messages.push({ id: `local-${Date.now()}`, role: "user", content: message, created_at: new Date().toISOString() });
  renderMessages(); updateHeader(); scrollToBottom();
  try {
    const data = await api(`/conversations/${encodeURIComponent(cid)}/turns`, { method: "POST", body: { message, client_turn_id: makeTurnId() } });
    state.sending = false; state.messages.push(data.assistant_message);
    if (data.approval) state.currentApprovals.set(data.approval.id, data.approval);
    renderMessages(); scrollToBottom(); loadConversations();
    if (state.user?.role === "supervisor") loadApprovals();
  } catch (error) {
    state.sending = false; showToast(error.message + (error.requestId ? `（${error.requestId}）` : ""), "error");
    try { await loadConversation(cid); } catch (_) { renderMessages(); }
    $("#composer-input").value = message; autoGrowComposer();
  }
  updateComposerState(); if (window.innerWidth > 640) $("#composer-input").focus();
}

/* ───────────────────────────── Render messages ───────────────────────────── */
function renderMessages() {
  const list = $("#message-list"); const welcome = $("#welcome");
  welcome.classList.toggle("hidden", state.messages.length > 0 || state.sending);
  list.innerHTML = state.messages.map((message) => message.role === "user" ? renderUserMessage(message) : renderAssistantMessage(message)).join("") + (state.sending ? renderTyping() : "");
}
function renderUserMessage(message) { return `<div class="message-row user"><div class="user-bubble">${esc(message.content)}</div></div>`; }
function renderTyping() {
  return `<div class="message-row assistant">${assistantAvatar()}<div class="assistant-wrap"><div class="assistant-name"><strong>ServicePilot</strong><span>正在处理</span></div><div class="typing-card"><span class="typing-dots"><i></i><i></i><i></i></span><span>正在理解问题、检索证据并核对演示数据…</span></div></div></div>`;
}
function renderAssistantMessage(message) {
  const payload = message.structured_payload || {};
  if (payload.kind === "approval_outcome") return renderOutcome(message, payload);
  if (payload.kind === "answer") return renderAnswer(message, payload);
  return `<div class="message-row assistant">${assistantAvatar()}<div class="assistant-wrap"><div class="assistant-card"><p class="answer-summary">${esc(message.content || "暂无内容")}</p></div></div></div>`;
}
function citeButtons(ids, runId, citations) {
  if (!Array.isArray(ids)) return "";
  return ids.map((id) => {
    const citation = (citations || []).find((item) => item.label === id);
    const title = citation ? `查看《${citation.title}》原文` : `查看证据 ${id}`;
    return `<button class="cite-chip" type="button" data-run-id="${esc(runId)}" data-cite-label="${esc(id)}" title="${esc(title)}">${esc(id)}</button>`;
  }).join("");
}
function citationsForPayload(payload) {
  const citations = Array.isArray(payload.citations) ? payload.citations : []; const runId = payload.run_id || "";
  for (const citation of citations) citationStore.set(`${runId}::${citation.label}`, citation);
  return citations;
}
function renderAnswer(message, payload) {
  const runId = payload.run_id || message.run_id || ""; const citations = citationsForPayload(payload); const sections = [];
  if (Array.isArray(payload.findings) && payload.findings.length) sections.push(`
      <div class="answer-section"><h4 class="section-label">${icon("spark")}判断与依据</h4>
        <ol class="claim-list">${payload.findings.map((claim, index) => `<li class="claim-item"><span class="claim-index">${index + 1}</span><div class="claim-body">${esc(claim.text)}${citeButtons(claim.evidence_ids, runId, citations)}</div></li>`).join("")}</ol></div>`);
  if (Array.isArray(payload.steps) && payload.steps.length) sections.push(`
      <div class="answer-section"><h4 class="section-label">${icon("shield")}建议排查步骤</h4>
        <ol class="claim-list">${payload.steps.map((claim, index) => `<li class="claim-item step"><span class="claim-index">${index + 1}</span><div class="claim-body">${esc(claim.text)}${citeButtons(claim.evidence_ids, runId, citations)}</div></li>`).join("")}</ol></div>`);
  if (Array.isArray(payload.business_facts) && payload.business_facts.length) sections.push(`
      <div class="answer-section"><h4 class="section-label">${icon("trace")}演示业务系统查询结果</h4>
        ${payload.business_facts.map((fact) => `<div class="business-fact ${fact.status === "error" ? "error" : ""}"><span class="fact-tag">${fact.status === "error" ? "查询异常" : "业务数据"}</span>${esc(fact.text)}</div>`).join("")}</div>`);
  let approvalHtml = "";
  if (payload.approval) {
    const current = state.currentApprovals.get(payload.approval.id) || payload.approval;
    approvalHtml = renderApprovalCard(current, { runId });
  }
  const limitations = payload.limitations ? `<div class="limitations-box">${icon("info")}<span>${esc(payload.limitations)}</span></div>` : "";
  const nextAction = payload.next_action ? `<div class="next-action">${icon("arrow")}<div><strong>下一步：</strong>${esc(payload.next_action)}</div></div>` : "";
  const engineLabel = payload.engine?.label || state.meta?.engine?.label || "演示引擎";
  return `
    <div class="message-row assistant" data-message-id="${esc(message.id)}">
      ${assistantAvatar()}
      <div class="assistant-wrap">
        <div class="assistant-name"><strong>ServicePilot</strong><span>·</span><span>${esc(fmtTime(message.created_at))}</span></div>
        <div class="assistant-card">
          <div class="answer-top"><span class="intent-pill">${esc(payload.intent_label || "售后助手")}</span><span class="meta-pill">${esc(engineLabel)}</span></div>
          <p class="answer-summary">${esc(payload.summary || message.content)}</p>
          ${sections.join("")}${limitations}${nextAction}${approvalHtml}
          <div class="answer-footer"><button class="trace-button" type="button" data-trace-run="${esc(runId)}">${icon("trace")}查看运行轨迹</button><span class="answer-id">RUN ${esc(String(runId).slice(0, 10).toUpperCase())}</span></div>
        </div>
      </div>
    </div>`;
}
function renderOutcome(message, payload) {
  const status = payload.status || "executed"; const isGood = status === "executed";
  const title = isGood ? "草稿工单已创建" : status === "rejected" ? "建单提案未通过" : "工单执行未完成";
  const wo = payload.work_order;
  const ticket = isGood && wo ? `<div class="work-order-ticket"><span class="wo-no">${esc(wo.work_order_no)}</span><span>状态 <b>${esc(wo.status_label || wo.status)}</b>（${esc(wo.status)}）</span><span>优先级 <b>${esc(wo.priority_label || wo.priority || "普通")}</b></span><span>设备 <b>${esc(wo.device_serial)}</b></span></div>` : "";
  return `
    <div class="message-row assistant">${assistantAvatar()}<div class="assistant-wrap">
      <div class="assistant-name"><strong>审批结果</strong><span>·</span><span>${esc(fmtTime(message.created_at))}</span></div>
      <div class="outcome-card ${isGood ? "" : status}">
        <div class="outcome-top"><span class="outcome-icon">${icon(isGood ? "check" : "x")}</span><div class="outcome-text"><strong>${title}</strong><p>${esc(payload.summary || message.content)}</p></div></div>
        ${ticket}
        <div class="outcome-foot"><button class="trace-button" type="button" data-trace-run="${esc(payload.run_id || message.run_id)}">${icon("trace")}查看运行轨迹</button><span class="answer-id">APPROVAL ${esc(String(payload.approval_id || "").slice(0, 8).toUpperCase())}</span></div>
      </div>
    </div></div>`;
}

/* ───────────────────────────── Approvals ───────────────────────────── */
function setApprovalForDisplay(approval) {
  state.currentApprovals.set(approval.id, approval);
  const index = state.inbox.findIndex((item) => item.id === approval.id); if (index >= 0) state.inbox[index] = approval;
}
function renderApprovalCard(approval, options = {}) {
  const args = approval.args || {}; const status = approval.status || "pending"; const runId = approval.run_id || options.runId || "";
  const evidence = Array.isArray(approval.evidence) ? approval.evidence : [];
  for (const item of evidence) if (item.label) citationStore.set(`${runId}::${item.label}`, { ...item, run_id: runId });
  const evidenceButtons = evidence.length ? evidence.map((item) => `<button class="cite-chip" type="button" data-run-id="${esc(runId)}" data-cite-label="${esc(item.label)}" title="${esc(item.title || "查看证据")}">${esc(item.label)}</button>`).join("") : '<span style="color:#a59883;font-size:10px">无引用证据</span>';
  const isPending = status === "pending"; const isSupervisor = state.user?.role === "supervisor"; let actions = "";
  if (isPending) {
    if (isSupervisor) actions = `<input class="approval-comment" type="text" maxlength="500" data-approval-comment="${esc(approval.id)}" placeholder="审批意见（可选），例如：信息已核对，同意创建草稿" aria-label="审批意见">
        <div class="approval-actions"><button class="btn btn-approve" type="button" data-approval-id="${esc(approval.id)}" data-approval-action="approve">${icon("check")}批准并创建草稿</button><button class="btn btn-reject" type="button" data-approval-id="${esc(approval.id)}" data-approval-action="reject">${icon("x")}拒绝</button></div>`;
    else actions = `<div class="lock-note">${icon("lock")}提案已冻结，等待售后主管审批。坐席不能批准，也不会自动派单。</div>`;
  }
  let resultLine = "";
  if (status === "executed" && approval.result?.work_order) {
    const order = approval.result.work_order;
    resultLine = `<div class="approval-result-line"><span>草稿工单 <b>${esc(order.work_order_no)}</b></span><span>状态 <b>${esc(order.status_label || "草稿")}</b></span><span>仅写入演示库</span></div>`;
  } else if (status === "rejected") resultLine = `<div class="approval-result-line"><span>未写入任何工单${approval.decision_comment ? "：" + esc(approval.decision_comment) : "。"}</span></div>`;
  else if (status === "failed") resultLine = `<div class="approval-result-line"><span>${esc(approval.result?.error?.message || "执行失败，未创建工单。")}</span></div>`;
  const metaLine = [];
  if (approval.requested_by_name) metaLine.push(`申请人 ${esc(approval.requested_by_name)}`);
  if (approval.created_at) metaLine.push(esc(fmtTime(approval.created_at)));
  if (approval.decided_by_name) metaLine.push(`审批人 ${esc(approval.decided_by_name)}`);
  if (approval.decided_at) metaLine.push(esc(fmtTime(approval.decided_at)));
  return `
    <section class="approval-card ${status}" data-approval-card="${esc(approval.id)}" aria-label="建单提案审批">
      <div class="approval-head"><span class="approval-icon">${icon(isPending ? "shield" : status === "executed" ? "check" : "x")}</span>
        <div class="approval-title-wrap"><p class="approval-kicker">HUMAN APPROVAL · 写操作前必须人工确认</p><h3 class="approval-title">创建维修工单草稿</h3></div>
        <span class="approval-status">${esc(approval.status_label || status)}</span></div>
      <dl class="approval-grid">
        <div class="approval-row"><dt>门店</dt><dd>${esc(args.store_name || args.store_code || "—")}${args.store_name && args.store_code ? `（${esc(args.store_code)}）` : ""}</dd></div>
        <div class="approval-row"><dt>设备序列号</dt><dd>${esc(args.device_serial || "—")}${args.device_model ? ` · ${esc(args.device_model)}` : ""}</dd></div>
        <div class="approval-row"><dt>标题</dt><dd>${esc(args.title || "—")}</dd></div>
        <div class="approval-row"><dt>故障摘要</dt><dd>${esc(args.issue_summary || "—")}</dd></div>
        <div class="approval-row"><dt>建议优先级</dt><dd>${esc(PRIORITY_LABELS[args.priority] || args.priority || "普通")}（${esc(args.priority || "normal")}）</dd></div>
      </dl>
      <p class="approval-reason">${esc(approval.reason_summary || "")}</p>
      <div class="approval-evidence"><span class="approval-evidence-label">引用依据</span>${evidenceButtons}</div>
      ${actions}${resultLine}
      ${metaLine.length ? `<div class="approval-meta-line">${metaLine.map((item) => `<span>${item}</span>`).join("")}</div>` : ""}
    </section>`;
}
async function loadApprovals() {
  if (state.user?.role !== "supervisor") return;
  try {
    const data = await api("/approvals"); state.inbox = data.approvals || []; state.inboxPendingCount = data.pending_count || 0;
    updateApprovalBadge(); if (state.view === "approvals") renderApprovals();
  } catch (error) { if (error.status !== 401) showToast(error.message, "error"); }
}
function updateApprovalBadge() {
  const badge = $("#approval-badge"); badge.textContent = String(state.inboxPendingCount);
  badge.classList.toggle("hidden", state.inboxPendingCount === 0); $("#approval-stat-number").textContent = String(state.inboxPendingCount);
}
function showApprovals() {
  if (state.user?.role !== "supervisor") return;
  if (state.sending) { showToast("正在处理消息，请稍候。"); return; }
  state.view = "approvals"; updateView(); renderApprovals(); loadApprovals(); closeMobileSidebar();
}
function renderApprovals() {
  const list = $("#approvals-list"); updateApprovalBadge();
  if (!state.inbox.length) {
    list.innerHTML = `<div class="approvals-empty"><div class="empty-icon">${icon("empty")}</div><h3>暂时没有建单提案</h3><p>坐席发起建单并提交提案后，会出现在这里等待你的决定。</p></div>`;
    return;
  }
  list.innerHTML = state.inbox.map((approval) => {
    const args = approval.args || {}; const evidence = approval.evidence || [];
    for (const item of evidence) if (item.label) citationStore.set(`${approval.run_id}::${item.label}`, { ...item, run_id: approval.run_id });
    const evidenceHtml = evidence.length
      ? evidence.map((item) => `<div class="evidence-mini-item"><b>${esc(item.label)} · ${esc(item.title)}</b><small>${esc(item.section || "")} · ${esc((item.excerpt || "").slice(0, 120))}</small></div>`).join("")
      : '<div class="evidence-mini-item"><small>此提案未引用知识库证据。</small></div>';
    return `<article class="inbox-card ${esc(approval.status)}">
      <div class="inbox-head"><div class="inbox-head-left"><span class="avatar ${approval.status === "pending" ? "avatar-sup" : "avatar-agent"}">${esc((approval.requested_by_name || "提").slice(0, 1))}</span>
        <div><h3>${esc(args.device_serial || "建单提案")} · ${esc(args.title || "待审批提案")}</h3><p class="inbox-meta">来自 ${esc(approval.requested_by_name || "坐席")} 的建单提案 · ${esc(fmtTime(approval.created_at))}</p></div></div></div>
      <div class="inbox-body"><div>${renderApprovalCard(approval)}</div><aside class="evidence-mini"><h4>引用依据速览</h4>${evidenceHtml}</aside></div>
    </article>`;
  }).join("");
}
async function decideApproval(approvalId, decision, button) {
  const card = button.closest("[data-approval-card]");
  const commentInput = card?.querySelector(`[data-approval-comment="${CSS.escape(approvalId)}"]`);
  const cardButtons = card ? Array.from(card.querySelectorAll("button")) : [button];
  cardButtons.forEach((btn) => { btn.disabled = true; });
  try {
    const data = await api(`/approvals/${encodeURIComponent(approvalId)}/decision`, { method: "POST", body: { decision, comment: commentInput?.value?.trim() || null } });
    if (data.approval) setApprovalForDisplay(data.approval);
    if (data.approval?.status === "executed") showToast("已批准并创建草稿工单，写入仅发生在演示库。");
    else if (data.approval?.status === "rejected") showToast("已拒绝该提案，没有写入工单。");
    else if (data.approval?.status === "failed") showToast("审批已记录，但服务端执行失败，未创建工单。", "error");
    else showToast("审批决定已记录。");
    if (state.view === "approvals") { await loadApprovals(); renderApprovals(); }
    else if (state.currentConversationId) { await loadConversation(state.currentConversationId); scrollToBottom(); }
  } catch (error) { showToast(error.message, "error"); cardButtons.forEach((btn) => { btn.disabled = false; }); }
}

/* ───────────────────────────── Drawer: evidence / trace ───────────────────────────── */
function openDrawer(eyebrow, title, bodyHtml) {
  $("#drawer-eyebrow").textContent = eyebrow; $("#drawer-title").textContent = title; $("#drawer-body").innerHTML = bodyHtml;
  $("#drawer").classList.remove("hidden"); $("#drawer-backdrop").classList.remove("hidden");
  $("#drawer").setAttribute("aria-hidden", "false"); $("#drawer-body").scrollTop = 0;
}
function closeDrawer() {
  $("#drawer").classList.add("hidden"); $("#drawer-backdrop").classList.add("hidden");
  $("#drawer").setAttribute("aria-hidden", "true");
}
function openEvidence(runId, label) {
  const citation = citationStore.get(`${runId}::${label}`);
  if (!citation) { showToast("这条证据不在当前会话缓存中，请重新打开该会话。", "error"); return; }
  const body = `
    <div class="evidence-source-head"><span class="source-tag">${esc(citation.label || label)} · 检索证据</span><span class="source-tag neutral">${esc(DOC_TYPE_LABELS[citation.doc_type] || citation.doc_type || "知识库")}</span><span class="source-tag neutral">v${esc(citation.version || "—")}</span></div>
    <h4 class="evidence-doc-title">${esc(citation.title || "未命名文档")}</h4>
    <div class="evidence-source-head"><span class="source-tag neutral">${esc(citation.section || citation.section_path || "正文")}</span><span class="source-tag neutral">生效 ${esc(citation.effective_date || "—")}</span></div>
    <p class="evidence-excerpt-label">命中的原文片段（证据内容按纯文本展示）</p>
    <div class="evidence-content">${esc(citation.content || citation.excerpt || "")}</div>
    <div class="drawer-section-label">TRACEABLE SOURCE</div>
    <div class="evidence-meta">
      <div class="evidence-meta-item"><small>文档 ID</small><b>${esc(citation.doc_id || "—")}</b></div>
      <div class="evidence-meta-item"><small>CHUNK ID</small><b>${esc(citation.chunk_id || "—")}</b></div>
      <div class="evidence-meta-item"><small>检索路径</small><b>${esc(citation.retrieval_route || "—")}</b></div>
      <div class="evidence-meta-item"><small>融合得分</small><b>${esc(citation.score ?? "—")}</b></div>
      <div class="evidence-meta-item"><small>向量相似度</small><b>${esc(citation.vector_score ?? "—")}</b></div>
      <div class="evidence-meta-item"><small>关键词得分</small><b>${esc(citation.lexical_score ?? "—")}</b></div>
    </div>
    <div class="drawer-note">${icon("info")}<span>这是合成演示资料。回答校验只接受本次检索返回的证据编号；引用存在只保证“有出处”，结论是否适用于现场仍需人工判断。</span></div>`;
  openDrawer("EVIDENCE / SOURCE", "证据详情", body);
}
function traceItemsHtml(spans, maxDuration) {
  return spans.map((span) => {
    const kind = span.status === "error" ? "error" : span.span_type;
    const width = Math.max(4, Math.min(100, (Number(span.duration_ms) / maxDuration) * 100));
    const metaBits = [];
    if (span.tool_name) metaBits.push(`工具 ${span.tool_name}`);
    if (span.input_tokens || span.output_tokens) metaBits.push(`Token ${span.input_tokens} → ${span.output_tokens}`);
    const meta = span.metadata || {};
    if (span.span_type === "retrieval") metaBits.push(`命中 ${meta.hit_count ?? "—"} 条 · ${meta.mode || ""}`);
    if (span.span_type === "guardrail") {
      if (span.node_name === "review_answer") metaBits.push(`Critic 审核${meta.passed ? "通过" : "需修订"}${meta.unsupported_claim_count ? ` · 无依据 ${meta.unsupported_claim_count} 条` : ""}`);
      else metaBits.push(`引用 ${meta.citation_count ?? 0} 条`);
    }
    if (span.span_type === "tool" && meta.arguments) metaBits.push(`参数 ${Object.entries(meta.arguments).map(([k, v]) => `${k}=${v}`).join(", ")}`);
    if (span.status === "error") metaBits.push(`状态 error${meta.error_code ? " · " + meta.error_code : ""}`);
    return `<div class="trace-item ${span.status === "error" ? "error" : ""}">
      <div class="trace-top"><span class="trace-dot ${kind}"></span><span class="trace-name">${esc(SPAN_LABELS[span.span_type] || span.span_type)} · ${esc(NODE_LABELS[span.node_name] || span.node_name)}</span><span class="trace-ms">${fmtMs(span.duration_ms)}</span></div>
      <div class="trace-track"><div class="trace-bar ${kind}" style="width:${width.toFixed(1)}%"></div></div>
      ${metaBits.length ? `<div class="trace-meta">${esc(metaBits.join(" · "))}</div>` : ""}
    </div>`;
  }).join("");
}
async function openTrace(runId) {
  if (!runId) return;
  openDrawer("TRACE / OBSERVABILITY", "运行轨迹", '<div class="typing-card"><span class="typing-dots"><i></i><i></i><i></i></span><span>正在读取脱敏后的运行轨迹…</span></div>');
  try {
    const trace = await api(`/runs/${encodeURIComponent(runId)}/trace`);
    const spans = trace.spans || []; const maxDuration = Math.max(1, ...spans.map((span) => Number(span.duration_ms) || 0));
    const typeOrder = ["node", "llm", "retrieval", "tool", "guardrail"];
    const grouped = spans.slice().sort((a, b) => (typeOrder.indexOf(a.span_type) - typeOrder.indexOf(b.span_type)) || (b.duration_ms - a.duration_ms));
    const body = `
      <div class="trace-summary">
        <div class="trace-metric"><small>总耗时（含人工等待）</small><b>${fmtMs(trace.latency_ms)}</b></div>
        <div class="trace-metric"><small>Token 用量</small><b>${(trace.input_tokens || 0) + (trace.output_tokens || 0)}<span>in ${trace.input_tokens || 0} / out ${trace.output_tokens || 0}</span></b></div>
        <div class="trace-metric"><small>运行状态</small><b>${esc(trace.status === "completed" ? "已完成" : trace.status === "awaiting_approval" ? "待审批" : trace.status === "failed" ? "失败" : trace.status)}</b></div>
      </div>
      <p class="trace-id">RUN ${esc(trace.run_id)} · ${esc(trace.intent_label || "未分类")} · ${esc(state.meta?.engine?.mode === "remote" ? "远程模型" : "离线确定性引擎")}</p>
      <div class="trace-toolbar"><div class="drawer-section-label">SPAN TIMELINE · ${spans.length} 个事件</div><button class="trace-button" id="reorder-trace" type="button">${icon("trace")}按类型分组查看</button></div>
      <div id="trace-items" class="trace-list">${traceItemsHtml(spans, maxDuration)}</div>
      <div class="drawer-note">${icon("info")}<span>这里只展示节点、耗时、Token 与脱敏参数摘要，不展示模型隐藏思维链。离线引擎的 Token 为字符估算值；未调用外部模型时成本为 0。</span></div>`;
    openDrawer("TRACE / OBSERVABILITY", "运行轨迹", body);
    let groupedView = false;
    $("#reorder-trace")?.addEventListener("click", () => {
      groupedView = !groupedView; const source = groupedView ? grouped : spans;
      $("#reorder-trace").innerHTML = `${icon("trace")}${groupedView ? "按原始顺序查看" : "按类型分组查看"}`;
      $("#trace-items").innerHTML = traceItemsHtml(source, maxDuration);
    });
  } catch (error) { $("#drawer-body").innerHTML = `<div class="limitations-box">${icon("info")}<span>${esc(error.message)}</span></div>`; }
}

/* ───────────────────────────── Operations overview ───────────────────────────── */
function showOverview() {
  if (state.user?.role !== "supervisor") return;
  state.view = "overview";
  updateView();
  closeMobileSidebar();
  loadOverview();
}
async function loadOverview() {
  try {
    state.overview = await api("/admin/overview");
    if (state.view === "overview") renderOverview();
  } catch (error) {
    if (error.status !== 401) showToast(error.message, "error");
  }
}
function renderOverview() {
  const root = $("#overview-content");
  const data = state.overview;
  if (!data) {
    root.innerHTML = `<div class="typing-card"><span class="typing-dots"><i></i><i></i><i></i></span><span>正在读取运营数据…</span></div>`;
    return;
  }
  const counts = data.counts || {};
  const run = data.runs || {};
  const runtime = data.runtime || {};
  const pending = Number(data.approvals_by_status?.pending || 0);
  const executed = Number(data.approvals_by_status?.executed || 0);
  const workOrders = data.work_orders_by_status || {};
  const runsStatus = data.runs_by_status || {};
  const docsTypes = data.knowledge?.documents_by_type || {};
  const docLabel = { manual: "设备手册", policy: "售后政策", sop: "坐席 SOP", resolved_case: "已解决案例" };
  const runLabel = { completed: "已完成", failed: "失败", awaiting_approval: "待审批", running: "运行中" };
  const workLabel = { draft: "草稿", in_progress: "处理中", pending_acceptance: "待受理", waiting_parts: "等待配件", completed: "已完成", closed: "已关闭", cancelled: "已取消" };
  const bars = (obj, labels) => {
    const entries = Object.entries(obj || {});
    const max = Math.max(1, ...entries.map(([, value]) => Number(value)));
    if (!entries.length) return '<div class="audit-empty">暂无数据</div>';
    return `<div class="bar-list">${entries.map(([key, value]) => `<div class="bar-row"><span>${esc(labels[key] || key)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.max(4, Number(value) / max * 100).toFixed(1)}%"></div></div><b>${esc(value)}</b></div>`).join("")}</div>`;
  };
  const actionLabel = (action) => ({
    "auth.login": "登录成功", "approval.created": "创建建单提案", "approval.approved": "主管批准",
    "approval.rejected": "主管拒绝", "approval.executed": "工单草稿已执行", "work_order.created_draft": "创建草稿工单",
    "approval.execution_failed": "执行失败",
  }[action] || action);
  const actionClass = (action) => action === "approval.rejected" || action.includes("failed") ? "amber" : action.includes("executed") || action.includes("created_draft") ? "green" : "";
  const audit = Array.isArray(data.audit) ? data.audit : [];
  const auditHtml = audit.length ? `<table class="audit-table"><thead><tr><th>事件</th><th>角色</th><th>资源</th><th>时间</th></tr></thead><tbody>${audit.map((item) => `<tr><td><span class="audit-action ${actionClass(item.action)}">${esc(actionLabel(item.action))}</span></td><td>${esc(item.actor_role || "—")}</td><td>${esc(item.resource_type || "—")} · ${esc(String(item.resource_id || "").slice(0, 16))}</td><td>${esc(fmtTime(item.created_at))}</td></tr>`).join("")}</tbody></table>` : '<div class="audit-empty">还没有审计事件。登录并发起一次对话后会显示。</div>';
  root.innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card primary"><small>当前模型引擎</small><b style="font-size:19px;letter-spacing:0">${esc(runtime.llm_model || "—")}</b><em>${runtime.llm_mode === "remote" ? "真实 LLM 调用 · 工具规划 · Critic 审核" : "离线确定性引擎"}</em></div>
      <div class="kpi-card"><small>知识库文档 / Chunks</small><b>${esc(counts.documents ?? 0)}<span style="font:400 12px var(--font);color:#8aa09c"> / ${esc(counts.chunks ?? 0)}</span></b><em>${esc(data.knowledge?.embedding_model || "—")}</em></div>
      <div class="kpi-card"><small>演示工单 / 已执行草稿</small><b>${esc(counts.work_orders ?? 0)}<span style="font:400 12px var(--font);color:#8aa09c"> / ${executed}</span></b><em>工单数据在 PostgreSQL，写操作须主管审批</em></div>
      <div class="kpi-card"><small>Agent 运行 / 待审批</small><b>${esc(run.total ?? 0)}<span style="font:400 12px var(--font);color:#8aa09c"> / ${pending}</span></b><em>Avg ${fmtMs(run.avg_latency_ms)} · 输入 ${run.input_tokens || 0} / 输出 ${run.output_tokens || 0} tokens</em></div>
    </div>
    <div class="overview-panels">
      <section class="panel"><div class="panel-head"><h3>数据库与 Agent 运行时</h3><span><span class="status-dot"></span>LIVE</span></div>
        <div class="runtime-list">
          <div class="runtime-row"><span>数据库方言</span><b>${esc(runtime.database_dialect || "—")}</b></div>
          <div class="runtime-row"><span>向量检索后端</span><b>${esc(runtime.vector_backend || "—")} (pgvector extension)</b></div>
          <div class="runtime-row"><span>LLM Provider</span><b>${esc(runtime.llm_provider || "—")} · ${esc(runtime.llm_model || "—")}</b></div>
          <div class="runtime-row"><span>工作流</span><b>LangGraph · Human-in-the-loop · Idempotent Executor</b></div>
          <div class="runtime-row"><span>数据边界</span><b>全合成演示数据 · 不对接真实业务系统</b></div>
          <div class="runtime-row"><span>快照时间</span><b>${esc(fmtTime(data.generated_at))}</b></div>
        </div>
      </section>
      <section class="panel"><div class="panel-head"><h3>Agent 运行状态分布</h3><span>RUN TELEMETRY</span></div>${bars(runsStatus, runLabel)}
        <div class="panel-head" style="margin-top:16px"><h3>工单状态分布</h3><span>WORK ORDERS</span></div>${bars(workOrders, workLabel)}
      </section>
      <section class="panel"><div class="panel-head"><h3>知识库文档构成</h3><span>${esc(counts.documents ?? 0)} DOCUMENTS</span></div>${bars(docsTypes, docLabel)}</section>
      <section class="panel"><div class="panel-head"><h3>治理与业务规模</h3><span>GOVERNANCE</span></div>
        <div class="runtime-list">
          <div class="runtime-row"><span>演示用户 / 门店 / 设备</span><b>${esc(counts.users ?? 0)} / ${esc(counts.stores ?? 0)} / ${esc(counts.devices ?? 0)}</b></div>
          <div class="runtime-row"><span>会话 / 消息</span><b>${esc(counts.conversations ?? 0)} / ${esc(counts.messages ?? 0)}</b></div>
          <div class="runtime-row"><span>已执行审批 / 待审批</span><b>${executed} / ${pending}</b></div>
          <div class="runtime-row"><span>审计事件总数</span><b>${esc(counts.audit_events ?? 0)}</b></div>
        </div>
      </section>
      <section class="panel wide"><div class="panel-head"><h3>最近审计事件</h3><span>APPEND-ONLY AUDIT TRAIL</span></div>${auditHtml}</section>
    </div>
    <p class="overview-footnote">所有数字直接来自当前 PostgreSQL 连接；Token 为模型返回的真实用量（离线模式为估算）。未配置真实付费计费单位时不展示金额，避免把估算当实际成本。</p>`;
}

/* ───────────────────────────── Toast ───────────────────────────── */
function showToast(message, type = "success") {
  const node = document.createElement("div"); node.className = `toast ${type === "error" ? "error" : ""}`;
  node.innerHTML = `${icon(type === "error" ? "alert" : "check")}<span>${esc(message)}</span>`;
  $("#toast-root").appendChild(node);
  setTimeout(() => { node.classList.add("fade-out"); setTimeout(() => node.remove(), 200); }, 3800);
}

/* ───────────────────────────── Events ───────────────────────────── */
function bindEvents() {
  $("#login-form").addEventListener("submit", (event) => { event.preventDefault(); submitLogin($("#login-username").value, $("#login-password").value); });
  $$("[data-quick-login]").forEach((button) => button.addEventListener("click", () => {
    const username = button.dataset.quickLogin; $("#login-username").value = username; $("#login-password").value = DEMO_PASSWORD; submitLogin(username, DEMO_PASSWORD);
  }));
  $("#logout-btn").addEventListener("click", async () => { try { await api("/auth/logout", { method: "POST" }); } catch (_) {} window.location.reload(); });
  $("#new-chat-btn").addEventListener("click", newChat);
  $("#brand-home").addEventListener("click", (event) => { event.preventDefault(); newChat(); });
  $("#nav-chat").addEventListener("click", () => { state.view = "chat"; updateView(); closeMobileSidebar(); scrollToBottom(false); });
  $("#nav-approvals").addEventListener("click", showApprovals);
  $("#nav-overview").addEventListener("click", showOverview);
  $("#overview-refresh").addEventListener("click", loadOverview);
  $("#conversation-list").addEventListener("click", (event) => { const item = event.target.closest("[data-conversation-id]"); if (item) selectConversation(item.dataset.conversationId); });
  $("#menu-btn").addEventListener("click", () => $("#app-view").classList.add("sidebar-open"));
  $("#sidebar-scrim").addEventListener("click", closeMobileSidebar);
  $("#composer-form").addEventListener("submit", (event) => { event.preventDefault(); sendMessage($("#composer-input").value); });
  $("#composer-input").addEventListener("input", autoGrowComposer);
  $("#composer-input").addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!$("#send-btn").disabled) $("#composer-form").requestSubmit(); } });
  $("#welcome").addEventListener("click", (event) => { const card = event.target.closest("[data-suggestion]"); if (card) sendMessage(card.dataset.suggestion); });
  $("#message-list").addEventListener("click", (event) => {
    const cite = event.target.closest("[data-cite-label]"); if (cite) { openEvidence(cite.dataset.runId, cite.dataset.citeLabel); return; }
    const trace = event.target.closest("[data-trace-run]"); if (trace) { openTrace(trace.dataset.traceRun); return; }
    const button = event.target.closest("[data-approval-action]"); if (button) decideApproval(button.dataset.approvalId, button.dataset.approvalAction, button);
  });
  $("#approvals-list").addEventListener("click", (event) => {
    const cite = event.target.closest("[data-cite-label]"); if (cite) { openEvidence(cite.dataset.runId, cite.dataset.citeLabel); return; }
    const button = event.target.closest("[data-approval-action]"); if (button) decideApproval(button.dataset.approvalId, button.dataset.approvalAction, button);
  });
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") { closeDrawer(); closeMobileSidebar(); } });
}

document.addEventListener("DOMContentLoaded", init);
