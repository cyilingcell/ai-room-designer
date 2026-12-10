import { TYPES, categoryLabel, FAMILIES } from "./furniture-definitions.js";
const $ = id => document.getElementById(id);
const state = { data: null, plan: null, style: "warm-contemporary", busy: false, job: null, poll: null, dirty: false, adopted: false, request: 0, answers: {}, context: null, clarification: null, designTask: null, designPoll: null, resumingDesign: false };
const node = (tag, text, cls) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (cls) el.className = cls; return el; };
const memory = { get(key) { try { return localStorage.getItem("room-studio-" + key); } catch { return null; } }, set(key, value) { try { if (value === null) localStorage.removeItem("room-studio-" + key); else localStorage.setItem("room-studio-" + key, value); } catch {} } };

async function api(path, body) {
  const response = await fetch("/api/studio" + path, { method: body ? "POST" : "GET", cache: "no-store",
    headers: body ? { "Content-Type": "application/json" } : {},
    ...(body ? { body: JSON.stringify(body) } : {}), signal: AbortSignal.timeout(65000) });
  let value;
  try { value = await response.json(); } catch { throw new Error("后端暂时没有返回有效结果，请稍后重试。"); }
  if (!response.ok) { const error = new Error(typeof value.detail === "string" ? value.detail : "输入内容未通过检查，请核对房间资料和设计选项。"); error.status = response.status; throw error; }
  return value;
}
function message(text, error = false) { $("studio-status").textContent = text; $("studio-status").classList.toggle("error", error); }
function showDiagnostics(result) {
  const valid = /^[a-f0-9]{32}$/.test(result.diagnostics_id || "");
  $("design-diagnostics").hidden = !valid;
  $("diagnostic-rounds").replaceChildren();
  if (!valid) { $("download-diagnostics").removeAttribute("href"); return; }
  $("download-diagnostics").href = "/api/studio/design-diagnostics/" + result.diagnostics_id;
  $("download-diagnostics").download = "layout-checks-" + result.diagnostics_id + ".json";
  const outcomes = {ready:"通过检查",geometry_failed:"发现布局冲突",repair_rejected:"修正改变了原定要求",invalid_structure:"回复结构不完整",
    invalid_layout_contract:"回复未符合布局约定",ai_timeout:"请求超时",ai_authentication:"连接验证失败",ai_rate_limit:"请求受限",
    ai_connection:"连接未完成",clarification_required:"需要补充信息",unsupported:"超出当前支持范围"};
  for (const round of result.diagnostic_rounds || []) {
    $("diagnostic-rounds").append(node("li",`第${round.attempt}次请求 · ${Number(round.request_elapsed_s || 0).toFixed(1)}秒 · ${outcomes[round.outcome] || "处理未完成"}`));
  }
}
function selected() { return state.plan?.candidates.find(c => c.candidate_id === $("candidate-select").value); }
function setBusy(value) {
  state.busy = value;
  for (const el of $("design-form").querySelectorAll("textarea,input,button")) el.disabled = value;
  $("create-design").disabled = value || !state.data || !state.data.ai_configured || Boolean(state.designTask);
  $("create-design").querySelector("span").textContent = value ? "DeepSeek正在设计……" : "生成我的设计方案";
  updateActions();
}
function updateActions() {
  const disabled = state.busy || !state.plan || state.dirty;
  $("render-design").disabled = disabled || !state.data?.renderer_configured || ["queued", "rendering", "submitting", "connection_error"].includes(state.job?.status) || Boolean(state.job?.connection_message);
  $("adopt-design").disabled = disabled || state.adopted;
  $("refine-design").disabled = disabled;
  for (const button of $("spatial-questions").querySelectorAll("button")) button.disabled = state.busy;
  $("candidate-select").disabled = state.busy || state.adopted;
  for (const button of $("concept-options").querySelectorAll("button")) button.disabled = state.busy || state.adopted;
}
function setStyle(styleId) {
  if (state.style !== styleId) markDirty();
  state.style = styleId;
}
function markDirty() {
  state.answers = {}; state.clarification = null; $("spatial-questions").hidden = true;
  if (!state.plan) return;
  state.dirty = true; updateActions();
  message("需求或风格已改变，请重新生成方案，之后再渲染或采用。");
}
function fillFacts() {
  const { room, furniture, budget } = state.data;
  $("room-summary").textContent = `${room.room_type || "当前房间"} · ${(room.width_m * room.depth_m).toFixed(1)} m²${state.data.data_status === "demo" ? " · 模拟数据" : ""}`;
  const known = budget.items.reduce((sum, item) => sum + (item.price_fen ?? 0), 0);
  const fields = [["房间尺寸", `${room.width_m} × ${room.depth_m} m`], ["层高", `${room.height_m} m`],
    ["已有家具", Object.entries(furniture.reduce((all,f) => { const label=categoryLabel(f); all[label]=(all[label]||0)+1; return all; },{})).map(([label,count])=>label+(count>1?"×"+count:"")).join("、") || "未配置"], ["手工总预算", budget.total_fen === null ? "待填写" : "¥" + (budget.total_fen / 100).toLocaleString("zh-CN")],
    ["已记录价格", "¥" + (known / 100).toLocaleString("zh-CN")]];
  $("room-facts").replaceChildren();
  for (const [label, value] of fields) $("room-facts").append(node("dt", label), node("dd", value));
  $("connection-tag").textContent = state.data.renderer_configured ? "GPU服务已配置" : "GPU渲染待连接";
  $("ai-status").textContent = state.data.ai_test_mode ? "开发验收模拟：当前回复为测试数据，未调用DeepSeek。" :
    (state.data.ai_configured ? "DeepSeek已连接 · 负责需求理解与布局生成" : "生成新方案需要DeepSeek：请重新打开启动窗口并输入API Key。历史和手动工具仍可使用。");
}
function styleOptions() {
  const target = $("style-options"); target.replaceChildren();
  for (const style of state.data.styles) {
    const label = node("label", undefined, "style-option"), input = document.createElement("input");
    input.type = "radio"; input.name = "style"; input.value = style.id; input.checked = style.id === state.style;
    input.addEventListener("change", () => setStyle(style.id));
    const preview = node("span", undefined, "style-preview");
    if (style.id === "warm-contemporary") { const img = document.createElement("img"); img.src = "/design-assets/warm-contemporary.png"; img.alt = ""; preview.append(img); }
    else for (const color of style.colors) { const swatch = node("span"); swatch.style.backgroundColor = color; preview.append(swatch); }
    const text = node("span"); text.append(node("span", style.name, "style-name"), node("span", style.subtitle, "style-subtitle"));
    label.append(input, preview, text, node("span", undefined, "style-tick")); target.append(label);
  }
}
function palette(style) { $("palette").replaceChildren(); for (const color of style.colors) { const swatch = node("span"); swatch.style.backgroundColor = color; swatch.setAttribute("aria-label", color); $("palette").append(swatch); } }
function referenceImage() {
  $("design-image").src = "/design-assets/warm-contemporary.png";
  $("design-image").alt = "温暖现代卧室风格参考，非当前房间渲染结果";
  $("image-badge").textContent = "温暖现代 · 风格参考，非当前方案";
  $("image-caption").hidden = false;
  $("image-caption").firstElementChild.textContent = state.plan ? "布局已准备好，接下来渲染你的房间" : "自然光、木质与柔软织物";
  $("image-caption").querySelector("p").textContent = state.plan ? "上方图片仅作风格参考。你可以先切换到布局核对。" : "先选定你喜欢的风格，再为你的房间生成专属效果图。";
  $("download-image").hidden = true;
}
function showPlan(plan) {
  stopPolling(); state.plan = plan; state.job = null; state.dirty = false; state.adopted = false;
  state.style = plan.style_id; styleOptions(); memory.set("plan", plan.id);
  state.context = null; $("context-banner").hidden = true; $("spatial-questions").hidden = true;
  state.answers = {}; state.clarification = null;
  $("design-brief").value = plan.brief;
  const style = state.data.styles.find(s => s.id === plan.style_id);
  $("stage-title").textContent = `${style.name} · ${plan.base_room.room_type || "房间"}`;
  $("stage-eyebrow").textContent = "你的设计方案";
  $("design-type").textContent = "DESIGNED AROUND YOUR LIFE";
  $("design-heading").textContent = style.name + "，属于你的空间";
  $("design-description").textContent = style.description;
  palette(style);
  $("candidate-select").replaceChildren();
  for (const candidate of plan.candidates) { const option = node("option", candidate.label); option.value = candidate.candidate_id; $("candidate-select").append(option); }
  $("candidate-select").value = plan.selected_candidate_id;
  conceptCards();
  $("proposal-controls").hidden = $("result-actions").hidden = $("design-details").hidden = false;
  $("layout-tab").disabled = false;
  $("adopt-design").textContent = "采用这套布局"; $("undo-adoption").hidden = true;
  $("design-notes").replaceChildren(node("li", plan.reason), ...plan.notes.map(text => node("li", text)));
  $("design-notes").prepend(node("li", plan.spatial_version === "deepseek-layout-v1" ?
    `本次理解与坐标由DeepSeek生成，本地完成几何核验；共${plan.ai_attempts}次模型请求、${plan.geometry_repairs}轮反馈修正。` : plan.mode === "deepseek" ?
    (plan.design_version === "home-v2" ? "历史版本：设计方向由DeepSeek构思，位置由本地算法搜索。" : "这份历史方案由 DeepSeek 从已有候选中选择。") :
    "本次使用本地多目标方案；DeepSeek 未参与本次方向构思。"));
  if (plan.spatial_version !== "deepseek-layout-v1") $("design-notes").prepend(node("li","这是旧流程保存的历史方案；重新生成才会使用DeepSeek直接布局。"));
  $("design-notes").append(node("li", "效果图由程序化家具与材质渲染，细节以实际商品和现场核对为准。"));
  if (plan.sources?.length) {
    $("design-notes").append(node("li", "本次检索参考（工程卡与模拟案例不是装修规范或现场结论）："));
    for (const source of plan.sources) $("design-notes").append(node("li", `${source.title} · 第${source.revision}版 · ${source.source_date}；${source.text.slice(0, 240)}`));
  }
  describeConcept(); showDiagnostics(plan);
  referenceImage(); drawPlan();
  message(state.data.renderer_configured ? "方案已准备好。选择布局和画质，然后渲染专属效果图。" : "方案已准备好。GPU服务器连接后即可渲染；目前可先查看布局核对，方案会保留在我的设计中。");
  updateActions();
}
function conceptCards() {
  const target = $("concept-options"); target.replaceChildren(); target.hidden = state.plan.candidates.length < 2 || !state.plan?.candidates.some(item => item.description);
  const room = state.plan.base_room;
  for (const item of state.plan.candidates) {
    const button = node("button", undefined, "concept-card"); button.type = "button";
    button.dataset.candidate = item.candidate_id;
    button.setAttribute("aria-pressed", String(item.candidate_id === $("candidate-select").value));
    const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `${-room.width_m / 2 - .1} ${-room.depth_m / 2 - .1} ${room.width_m + .2} ${room.depth_m + .2}`);
    svg.setAttribute("aria-hidden", "true");
    const outline = document.createElementNS(ns, "rect");
    for (const [key, value] of Object.entries({ x: -room.width_m / 2, y: -room.depth_m / 2, width: room.width_m, height: room.depth_m, fill: "#f5f3ed", stroke: "#9ba99f", "stroke-width": .045 })) outline.setAttribute(key, value);
    svg.append(outline);
    for (const furniture of item.furniture) {
      const rect = document.createElementNS(ns, "rect");
      for (const [key, value] of Object.entries({ x: -furniture.width_m / 2, y: -furniture.depth_m / 2, width: furniture.width_m, height: furniture.depth_m,
        transform: `translate(${furniture.x_m} ${furniture.z_m}) rotate(${-furniture.rotation_deg})`, fill: furniture.type === "bed" ? "#809888" : furniture.type === "desk" ? "#d0b391" : "#aca89c", rx: .04 })) rect.setAttribute(key, value);
      svg.append(rect);
      const front = document.createElementNS(ns, "line"), edge = (furniture.type === "bed" ? -1 : 1) * furniture.depth_m / 2;
      for (const [key, value] of Object.entries({ x1: -furniture.width_m * .35, y1: edge, x2: furniture.width_m * .35, y2: edge,
        transform: `translate(${furniture.x_m} ${furniture.z_m}) rotate(${-furniture.rotation_deg})`, stroke: "#31483b", "stroke-width": .045 })) front.setAttribute(key, value);
      svg.append(front);
    }
    button.append(svg, node("strong", item.label), node("span", item.description || "保留现有家具，核对布局后再渲染。"));
    button.onclick = () => { $("candidate-select").value = item.candidate_id; $("candidate-select").dispatchEvent(new Event("change")); };
    target.append(button);
  }
}
function describeConcept() {
  const choice = selected(); if (!choice) return;
  const style = state.data.styles.find(item => item.id === state.plan.style_id);
  $("design-heading").textContent = choice.description ? choice.label + " · " + style.name : style.name + "，属于你的空间";
  $("design-description").textContent = choice.description || style.description;
  for (const button of $("concept-options").querySelectorAll("button")) button.setAttribute("aria-pressed", String(button.dataset.candidate === choice.candidate_id));
  $("design-notes").querySelectorAll(".concept-note").forEach(item => item.remove());
  $("design-notes").querySelectorAll(".render-styling-note").forEach(item => item.remove());
  if (choice.styling?.length) $("design-notes").append(node("li", "搭配方向：" + choice.styling.join("、") + "；以实际可放置位置为准。", "concept-note"));
  for (const text of choice.tradeoffs || []) $("design-notes").append(node("li", text, "concept-note"));
  $("spatial-readback").hidden = !choice.instruction_checks?.length && !state.plan.understanding?.length;
  $("spatial-checks").replaceChildren();
  for (const check of choice.instruction_checks || []) {
    const li = node("li", undefined, check.passed ? "spatial-pass" : "spatial-unmet");
    li.append(node("strong", (check.passed ? "已满足 · " : "偏好未满足 · ") + check.requirement), node("span", check.detail));
    $("spatial-checks").append(li);
  }
  for (const requirement of state.plan.understanding || []) {
    if (requirement.verification !== "styling") continue;
    const li = node("li"); li.append(node("strong","搭配意图 · " + requirement.description),node("span","这是DeepSeek的搭配说明，尚不能由几何检查证明实际视觉效果。")); $("spatial-checks").append(li);
  }
  showInventory(choice);
}
function showInventory(choice) {
  const list=$("inventory-items"); list.replaceChildren();
  const before=state.plan.base_furniture, ids=new Set(choice.furniture.map(f=>f.id)), old=new Set(before.map(f=>f.id));
  const added=choice.furniture.filter(f=>!old.has(f.id)), removed=before.filter(f=>!ids.has(f.id));
  $("inventory-readback").hidden=false;
  $("inventory-summary").textContent=`采用后共${choice.furniture.length}件正式家具`+(added.length?`，新增${added.length}件`:"")+(removed.length?`，移除${removed.length}件`:"")+"。";
  if (removed.length) list.append(node("li","移除："+removed.map(f=>f.name).join("、")));
  for (const item of choice.furniture) {
    const estimated=new Set(item.estimated_dimensions || []);
    const sizes=[["width_m","宽"],["depth_m","深"],["height_m","高"]].map(([key,label])=>label+Number(item[key].toFixed(3))+"米"+(estimated.has(key)?"（暂定）":""));
    const li=node("li"); li.append(node("strong",(old.has(item.id)?"保留 · ":"新增 · ")+item.name),node("span",sizes.join("，"))); list.append(li);
    if (item.type === "custom") li.append(node("span", `简化示意模型 · ${categoryLabel(item)} · ${FAMILIES[item.model_spec.family].name}；非具体商品外观`));
  }
  if (!choice.furniture.length) list.append(node("li","本方案为空房间，未保留正式家具。"));
  const hidden=choice.suppressed_suggestions || [];
  if (hidden.length) list.append(node("li","不再自动补回："+hidden.map(k=>TYPES[k]).join("、")));
  if (added.length) list.append(node("li","新增家具价格待填；暂定尺寸为示意估算，可在家具工具中修改。"));
}
function tab(name) { const photo = name === "photo"; $("photo-panel").hidden = !photo; $("layout-panel").hidden = photo; $("photo-tab").setAttribute("aria-selected", String(photo)); $("layout-tab").setAttribute("aria-selected", String(!photo)); }

function clearProposal() {
  stopPolling(); state.plan = null; state.job = null; state.dirty = true;
  memory.set("plan",null); memory.set("job",null);
  for (const id of ["proposal-controls","result-actions","design-details","design-diagnostics","concept-options","spatial-readback","inventory-readback"]) $(id).hidden = true;
  $("layout-tab").disabled = true; referenceImage(); tab("photo");
}
function showQuestions(result) {
  clearProposal();
  showDiagnostics(result);
  const asking = result.status === "clarification_required";
  state.clarification = result.clarification_id || null; state.answers = {};
  $("stage-title").textContent = asking ? "先确认你的想法" : "本次尚未生成可用方案";
  $("stage-eyebrow").textContent = asking ? "DEEPSEEK 正在理解需求" : "等待继续设计";
  $("design-heading").textContent = asking ? "确认后，DeepSeek会继续设计" : "输入已保留，可以重试或补充说明";
  $("design-description").textContent = "只有通过检查的布局才会进入渲染和采用。";
  const panel = $("spatial-questions"); panel.replaceChildren(node("p",result.message)); panel.hidden = false;
  if (state.designTask) {
    const retry = node("button","重新查询这次设计进度","outline-button"); retry.type = "button";
    retry.onclick = () => { setBusy(true); pollDesignTask(state.designTask,state.request); }; panel.append(retry);
  }
  for (const text of result.issues || []) panel.append(node("p",text,"spatial-unmet"));
  for (const text of result.unhandled || []) panel.append(node("p", "待明确：“" + text + "”", "spatial-unmet"));
  for (const question of result.questions || []) {
    const field = node("fieldset"), legend = node("legend",question.question); field.append(legend);
    const answer = value => { state.answers[question.id] = value; generatePlan(); };
    for (const option of question.options || []) {
      const button = node("button",option.label,"outline-button"); button.type = "button";
      button.onclick = () => answer(option.value); field.append(button);
    }
    if (question.allow_free_text) {
      const input = document.createElement("input"); input.type = "text"; input.maxLength = 500;
      input.setAttribute("aria-label",question.question + "：文字回答"); input.placeholder = "输入你的补充说明";
      const button = node("button","提交回答","outline-button"); button.type = "button";
      button.onclick = () => { if (input.value.trim()) answer(input.value.trim()); };
      field.append(input,button);
    }
    panel.append(field);
  }
  message(result.message,result.status !== "clarification_required"); updateActions();
}
async function generatePlan() {
  if (!state.data || state.busy) return;
  const request = ++state.request;
  const taskId = crypto.randomUUID().replaceAll("-","");
  const body = {request_id:taskId,brief:$("design-brief").value.trim(),style_id:state.style,expected_room:state.data.room,
    expected_furniture:state.data.furniture,answers:state.answers,clarification_id:state.clarification,
    ...(state.data.inventory_state ? {expected_suppressed_suggestions:state.data.inventory_state.suppressed_suggestions} : {}),...(state.context || {})};
  clearProposal(); $("spatial-questions").hidden = true; setBusy(true);
  $("stage-title").textContent = "DeepSeek正在设计你的房间";
  $("design-heading").textContent = "正在理解需求与安排家具";
  $("design-description").textContent = "先集中生成一套完整布局；检查发现冲突后，反馈给DeepSeek修正。";
  message("正在把需求、尺寸与家具资料交给DeepSeek……");
  state.designTask = taskId; memory.set("design-task",taskId);
  try {
    const task = await api("/proposal-tasks",body);
    if (request !== state.request) return;
    state.designTask = task.id; memory.set("design-task",task.id); await pollDesignTask(task.id,request);
  } catch (error) {
    if (error.status) { state.designTask = null; memory.set("design-task",null); }
    showQuestions({status:"connection_error",message:error.message}); setBusy(false);
  }
}
async function pollDesignTask(taskId,request) {
  try {
    const task = await api("/proposal-tasks/" + taskId);
    if (request !== state.request || state.designTask !== taskId) return;
    if (state.resumingDesign && task.input) {
      $("design-brief").value = task.input.brief; state.style = task.input.style_id; styleOptions();
      state.context = task.input.context_plan_id ? {context_plan_id:task.input.context_plan_id,context_candidate_id:task.input.context_candidate_id} : null;
      state.answers = task.input.answers || {}; state.clarification = task.input.clarification_id || null;
      state.resumingDesign = false; setBusy(true);
    }
    if (task.status === "completed") {
      memory.set("design-task",null); state.designTask = null;
      const plan = task.result;
      if (plan.status === "ready") { showPlan(plan); tab("layout"); $("stage-title").scrollIntoView({behavior:"smooth",block:"start"}); }
      else showQuestions(plan);
      setBusy(false); return;
    }
    const phase = {queued:"等待DeepSeek设计任务",preparing:"正在准备房间与参考资料",ai_generating:"DeepSeek正在理解需求并提出具体布局",
      geometry_check:"正在核验坐标、重叠与需求目标",ai_repairing:"已将检查问题反馈给DeepSeek，正在修正布局"}[task.phase] || "正在处理设计";
    const elapsed = Math.max(0,Math.floor(Date.now()/1000-task.created_at));
    message(phase + (task.attempt ? ` · 第${task.attempt}次模型请求` : "") + ` · 已等待${elapsed}秒`);
    state.designPoll = setTimeout(() => pollDesignTask(taskId,request),1500);
  } catch (error) {
    if (error.status === 404) { state.designTask = null; memory.set("design-task",null); showQuestions({status:"missing",message:"这次设计任务已不存在，请重新生成。"}); setBusy(false); return; }
    showQuestions({status:"connection_error",message:"暂时无法查询设计进度。任务编号已保留，刷新页面可继续查询，避免重复生成。"});
    setBusy(false);
  }
}
$("design-form").addEventListener("submit", event => { event.preventDefault(); generatePlan(); });
$("refine-design").onclick = () => {
  if (!state.plan || state.busy || state.dirty) return;
  state.context = {context_plan_id:state.plan.id,context_candidate_id:selected().candidate_id};
  $("context-label").textContent = "正在继续调整：“" + selected().label + "”。只需输入这次要改的地方。";
  $("context-banner").hidden = false; $("design-brief").value = ""; markDirty();
  $("design-brief").placeholder = "例如：再把书桌向后移20厘米，床不动。";
  $("design-brief").focus();
  message("请输入这次的调整；它会从当前所选候选继续，不会先写入已有家具。 ");
};
$("context-reset").onclick = () => { state.context = null; $("context-banner").hidden = true; markDirty(); };
$("design-brief").addEventListener("input", markDirty);
document.querySelectorAll("[data-add]").forEach(button => button.addEventListener("click", () => {
  if (!$("design-brief").value.includes(button.dataset.add)) $("design-brief").value += " " + button.dataset.add;
  markDirty();
}));
$("candidate-select").addEventListener("change", () => { stopPolling(); state.job = null; referenceImage(); drawPlan(); describeConcept(); updateActions(); message("已切换设计方向。效果图需要按这套方案重新渲染。"); });
$("photo-tab").onclick = () => tab("photo"); $("layout-tab").onclick = () => tab("layout");

function stopPolling() { if (state.poll) clearTimeout(state.poll); state.poll = null; $("render-overlay").hidden = true; }
async function pollJob(jobId, planId) {
  try {
    const job = await api("/jobs/" + jobId);
    if (state.plan?.id !== planId || state.job?.id !== jobId) return;
    state.job = job;
    $("retry-job").hidden = !job.connection_message && job.status !== "connection_error";
    if (job.status === "ready") {
      stopPolling(); $("design-image").src = job.image_url; $("design-image").alt = "当前所选布局的Blender GPU渲染效果图";
      $("image-badge").textContent = job.report?.styling_items?.length ? "当前方案 · 含软装搭配建议" : "当前方案 · Blender GPU渲染"; $("image-caption").hidden = true;
      $("download-image").href = job.image_url + "?download=true"; $("download-image").hidden = false;
      const report = job.report;
      if (report?.styling_items?.length) {
        $("design-notes").querySelectorAll(".render-styling-note").forEach(item => item.remove());
        $("design-notes").append(node("li", "本图搭配示意：" + report.styling_items.join("、") + "。这些新增搭配不自动加入家具清单和预算。", "render-styling-note"));
      }
      message("效果图已完成并保存在我的设计中。" + (report?.elapsed_s ? ` 本次渲染 ${report.elapsed_s} 秒。` : ""));
      $("retry-job").hidden = true; tab("photo");
    } else if (["failed", "interrupted", "missing"].includes(job.status)) {
      stopPolling(); message(job.error || "本次渲染未完成，方案已保留，可重新渲染。", true);
    } else if (job.status === "connection_error" || job.connection_message) {
      stopPolling(); message((job.connection_message || job.error) + " 原任务编号已保留，请恢复连接后重新查询，避免重复提交。", true);
    } else {
      $("render-overlay").hidden = false;
      $("render-overlay-title").textContent = job.status === "queued" ? "已进入GPU渲染队列" : "正在渲染你的房间";
      message(job.status === "queued" ? "服务器已接收任务，正在等待GPU空闲。" : "GPU服务器正在计算材质与光线。你可以稍后从我的设计继续查看。");
      state.poll = setTimeout(() => pollJob(jobId, planId), 2500);
    }
    updateActions();
  } catch (error) { stopPolling(); $("retry-job").hidden = false; message("暂时无法查询进度。任务已保留，可稍后重新查询。", true); updateActions(); }
}
$("render-design").onclick = async () => {
  if (!state.plan || state.dirty) return;
  const planId = state.plan.id; $("render-design").disabled = true;
  try {
    const job = await api(`/proposals/${planId}/render`, { request_id: crypto.randomUUID().replaceAll("-", ""),
      candidate_id: selected().candidate_id, quality: $("render-quality").value, viewpoint: $("render-viewpoint").value });
    if (state.plan?.id !== planId) return;
    state.job = job; memory.set("job", job.id); tab("photo"); await pollJob(job.id, planId);
  } catch (error) { message(error.message, true); updateActions(); }
};
$("retry-job").onclick = () => { if (state.job) pollJob(state.job.id, state.plan.id); };
$("adopt-design").onclick = async () => {
  if (!state.plan || state.dirty) return;
  setBusy(true);
  try {
    const result = await api(`/proposals/${state.plan.id}/adopt`, { candidate_id: selected().candidate_id,
      expected_room: state.data.room, expected_furniture: state.data.furniture });
    state.data.room = result.room; state.data.furniture = result.furniture;
    if (result.budget) state.data.budget=result.budget;
    if (result.inventory_state) state.data.inventory_state=result.inventory_state;
    state.adopted = true;
    fillFacts(); message(result.message); $("adopt-design").textContent = "布局已采用并保存"; $("undo-adoption").hidden = false;
  } catch (error) { message(error.message, true); }
  finally { setBusy(false); }
};
$("undo-adoption").onclick = async () => {
  setBusy(true);
  try { const result = await api("/undo-adoption", { candidate_id: selected().candidate_id, expected_room: state.data.room, expected_furniture: state.data.furniture });
    state.data.room = result.room; state.data.furniture = result.furniture;
    if (result.budget) state.data.budget=result.budget;
    if (result.inventory_state) state.data.inventory_state=result.inventory_state;
    state.adopted = false; fillFacts(); message(result.message); $("undo-adoption").hidden = true; $("adopt-design").textContent = "采用这套布局";
  } catch (error) { message(error.message, true); } finally { setBusy(false); }
};

$("history-toggle").onclick = async () => {
  $("history-dialog").showModal(); $("design-history").textContent = "正在读取设计记录……";
  try {
    const result = await api("/history"); $("design-history").replaceChildren();
    if (!result.items.length) $("design-history").append(node("p", "还没有设计记录。生成第一套方案后会出现在这里。"));
    for (const plan of result.items) {
      const style = state.data.styles.find(s => s.id === plan.style_id), item = node("article", undefined, "history-card");
      item.append(node("h3", `${style.name} · ${plan.base_room.room_type || "房间"}`), node("p", plan.brief), node("p", new Date(plan.created_at * 1000).toLocaleString("zh-CN")));
      const button = node("button", "查看这套设计"); button.type = "button";
      button.onclick = async () => { showPlan(plan); $("design-brief").value = plan.brief; $("history-dialog").close(); tab("layout");
        try { const result = await api(`/plans/${plan.id}/jobs`); const latest = result.items[0]; if (latest) { state.job = latest; $("candidate-select").value = latest.candidate_id; drawPlan(); describeConcept(); await pollJob(latest.id, plan.id); } } catch (error) { message(error.message, true); }
      }; item.append(button); $("design-history").append(item);
    }
  } catch (error) { $("design-history").textContent = error.message; }
};
document.querySelectorAll("[data-close]").forEach(button => button.onclick = () => $(button.dataset.close).close());
$("enlarge-image").onclick = () => { $("large-image").src = $("design-image").src; $("large-image-caption").textContent = $("image-badge").textContent; $("image-dialog").showModal(); };
$("check-connection").onclick = async () => { message("正在检查GPU服务器连接……"); try { const result = await api("/connection"); message(result.connected ? result.note : result.message, !result.connected); if (result.connected) { state.data.renderer_configured = true; fillFacts(); updateActions(); } } catch (error) { message(error.message, true); } };

function drawPlan() {
  const chosen = selected(); if (!chosen) return;
  const room = state.plan.base_room, ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `${-room.width_m / 2 - .7} ${-room.depth_m / 2 - .6} ${room.width_m + 1.4} ${room.depth_m + 1.2}`);
  svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "所选方案的实际尺寸俯视布局");
  const shape = (tag, attributes, text) => { const el = document.createElementNS(ns, tag); for (const [key, value] of Object.entries(attributes)) el.setAttribute(key, value); if (text) el.textContent = text; svg.append(el); return el; };
  shape("rect", { x: -room.width_m / 2, y: -room.depth_m / 2, width: room.width_m, height: room.depth_m, fill: "#fff", stroke: "#a8b6a0", "stroke-width": .04 });
  for (const door of room.doors || []) {
    const horizontal = ["back", "front"].includes(door.wall), size = door.width_m;
    const x = horizontal ? -room.width_m / 2 + door.offset_m : (door.wall === "left" ? -room.width_m / 2 : room.width_m / 2 - size);
    const z = horizontal ? (door.wall === "back" ? -room.depth_m / 2 : room.depth_m / 2 - size) : -room.depth_m / 2 + door.offset_m;
    shape("rect", { x, y: z, width: size, height: size, fill: "#e4b97b", opacity: .45 });
  }
  for (const win of room.windows || []) {
    const horizontal = ["back", "front"].includes(win.wall);
    const x = horizontal ? -room.width_m / 2 + win.offset_m : (win.wall === "left" ? -room.width_m / 2 : room.width_m / 2);
    const z = horizontal ? (win.wall === "back" ? -room.depth_m / 2 : room.depth_m / 2) : -room.depth_m / 2 + win.offset_m;
    shape("line", { x1: x, y1: z, x2: horizontal ? x + win.width_m : x, y2: horizontal ? z : z + win.width_m, stroke: "#73a9ba", "stroke-width": .07 });
  }
  const style = state.data.styles.find(s => s.id === state.plan.style_id);
  for (const item of chosen.furniture) {
    shape("rect", { x: -item.width_m / 2, y: -item.depth_m / 2, width: item.width_m, height: item.depth_m, rx: .035,
      transform: `translate(${item.x_m} ${item.z_m}) rotate(${-item.rotation_deg})`, fill: style.colors[item.type === "bed" ? 2 : 0], stroke: "#8c9a81", "stroke-width": .015 });
    const edge = (item.type === "bed" ? -1 : 1) * item.depth_m / 2;
    shape("line", { x1: -item.width_m * .35, y1: edge, x2: item.width_m * .35, y2: edge,
      transform: `translate(${item.x_m} ${item.z_m}) rotate(${-item.rotation_deg})`, stroke: "#31483b", "stroke-width": .04 });
    shape("text", { x: item.x_m, y: item.z_m + .04, "text-anchor": "middle", "font-size": .13, fill: "#223829" }, categoryLabel(item));
  }
  shape("text", { x: 0, y: -room.depth_m / 2 - .2, "text-anchor": "middle", "font-size": .15, fill: "#7c8972" }, `A 后墙 · 宽 ${room.width_m} m`);
  shape("text", { x: 0, y: room.depth_m / 2 + .3, "text-anchor": "middle", "font-size": .15, fill: "#7c8972" }, `C 前墙 · 进深 ${room.depth_m} m`);
  $("layout-map").replaceChildren(svg);
}

async function initialize() {
  setBusy(true);
  try {
    state.data = await api("/bootstrap"); fillFacts(); styleOptions(); palette(state.data.styles[0]);
    const previous = memory.get("plan");
    if (previous && /^[a-f0-9]{32}$/.test(previous)) {
      try { const plan = await api("/proposals/" + previous); showPlan(plan); $("design-brief").value = plan.brief;
        const result = await api(`/plans/${plan.id}/jobs`); if (result.items[0]) { const latest = result.items[0]; state.job = latest; $("candidate-select").value = latest.candidate_id; drawPlan(); describeConcept(); pollJob(latest.id, plan.id); }
      } catch { message("已载入当前房间，可以开始新的设计。"); }
    }
    const pendingTask = memory.get("design-task");
    if (pendingTask && /^[a-f0-9]{32}$/.test(pendingTask)) {
      clearProposal(); state.designTask = pendingTask; state.resumingDesign = true; setBusy(true);
      await pollDesignTask(pendingTask,++state.request);
      return;
    }
  } catch (error) { $("load-error").hidden = false; $("load-error").textContent = error.message + " 若刚更新项目，请重启后端后刷新页面。"; }
  finally { if (!state.designTask) setBusy(false); }
}
initialize();
