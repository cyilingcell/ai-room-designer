import { proposalSnapshot, validateRoomMeasurements } from "./layout-rules.js";

export function enableRoomIntake({ room, roomControls, furnitureControls }) {
  const panel = document.getElementById("room-intake-panel");
  if (!panel) throw new Error("请先添加文字录入房间区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren(); panel.style.cssText = "margin:14px 0;padding:16px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  panel.appendChild(element("h2", "用一句话录入房间尺寸"));
  panel.appendChild(element("p", "可以分几轮补充宽、进深和层高，或更正其中一项；每次写明米或厘米。先补齐并核对记录，再填入尺寸表单。新房间请点击“新一轮尺寸录入”。"));
  const form = element("form"); form.className = "furniture-tools";
  const input = element("textarea"); input.rows = 2; input.maxLength = 1000; input.required = true;
  input.placeholder = "例如：这是模拟房间，矩形，宽400厘米、进深480厘米、层高280厘米。";
  input.setAttribute("aria-label", "房间尺寸描述"); input.style.cssText = "flex:1;min-width:220px;padding:10px;font:inherit;";
  const extract = element("button", "提取房间尺寸"); extract.type = "submit";
  const restart = element("button", "新一轮尺寸录入"); restart.type = "button";
  form.appendChild(input); form.appendChild(extract); form.appendChild(restart); panel.appendChild(form);
  const contextSummary = element("p", "本轮还没有尺寸记录。记录仅在本页暂存，刷新后重新开始。");
  contextSummary.setAttribute("aria-live", "polite"); panel.appendChild(contextSummary);
  const message = element("p", "输入描述后提取，核对无误再填写到尺寸表单。"); message.setAttribute("role", "status"); panel.appendChild(message);
  const resultPanel = element("div"); resultPanel.hidden = true;
  const table = element("table"); table.style.cssText = "width:100%;text-align:left;border-collapse:collapse;";
  resultPanel.appendChild(table);
  resultPanel.appendChild(element("p", "本次只填写宽、进深和层高。门窗、家具和预算继续使用各自的表单；是否能放入现有家具，会在保存房间时检查。"));
  const actions = element("div"); actions.className = "furniture-tools";
  const apply = element("button", "填入尺寸表单"), discard = element("button", "放弃提取结果"); apply.type = discard.type = "button";
  actions.appendChild(apply); actions.appendChild(discard); resultPanel.appendChild(actions); panel.appendChild(resultPanel);
  const fields = [["width_m", "房间宽度"], ["depth_m", "房间进深"], ["height_m", "净层高"], ["shape", "房间形状"]];
  let pending = false, externalBusy = false, result = null, sourceText = "", draft = null;
  let context = null, updatedFields = [];
  const dimensionFields = [["width_m", "宽度"], ["depth_m", "进深"], ["height_m", "净层高"]];
  function refresh() {
    input.disabled = extract.disabled = pending || externalBusy;
    extract.textContent = pending ? "正在提取……" : context ? "补充／更正尺寸" : "提取房间尺寸";
    restart.disabled = pending || externalBusy || (!context && !input.value.trim());
    contextSummary.textContent = context ? "本轮记录：" + dimensionFields.map(([field, name]) =>
      name + (context[field] === null ? "待补充" : context[field] + "米")).join("；") + "。记录仅在本页暂存。"
      : "本轮还没有尺寸记录。记录仅在本页暂存，刷新后重新开始。";
    const unsupported = result?.shape === "不规则";
    const empty = !result || ["width_m", "depth_m", "height_m"].every(field => result[field] === null);
    apply.disabled = pending || externalBusy || unsupported || empty;
    discard.disabled = pending || externalBusy || !result;
  }
  function clearResult() { result = null; draft = null; sourceText = ""; resultPanel.hidden = true; refresh(); }
  function showResult() {
    table.replaceChildren();
    for (const [field, label] of fields) {
      const row = element("tr"), name = element("th", label);
      const value = result[field] === null ? (field === "shape" ? "未说明（当前表单适用于矩形）" : "待补充")
        : field === "shape" ? result[field] : result[field] + " 米";
      const cell = element("td", value); cell.style.cssText = "padding:8px;border-bottom:1px solid #e4eae5;";
      const origin = element("td", updatedFields.includes(field) ? (result[field] === null ? "本轮标为未知" : "本轮记录")
        : result[field] === null ? "待确认" : "沿用上轮");
      origin.style.cssText = "padding:8px;color:#65746b;";
      row.appendChild(name); row.appendChild(cell); row.appendChild(origin); table.appendChild(row);
    }
    resultPanel.hidden = false;
    if (result.shape === "不规则") message.textContent = "描述中包含不规则房间；当前三维房间表单仅支持矩形，暂不能填入。";
    else if (["width_m", "depth_m", "height_m"].every(field => result[field] === null)) {
      message.textContent = "尚未提取到可填写的尺寸，请补充房间尺寸和单位。";
    } else {
      const missing = dimensionFields.filter(([field]) => result[field] === null).map(([, name]) => name);
      message.textContent = missing.length ? "已记录，还缺：" + missing.join("、") + "。请在上方继续补充，再点击“补充／更正尺寸”。"
        : "尺寸已完整。可以继续更正，或核对后点击“填入尺寸表单”，再确认保存。";
    }
    refresh();
  }
  async function extractMeasurements(event) {
    event?.preventDefault();
    if (pending || externalBusy) return false;
    const text = input.value.trim();
    if (!text || text.length > 1000) { message.textContent = "请输入 1～1000 个字符的房间尺寸描述。"; return false; }
    let locked = false, timer, timedOut = false;
    try {
      const startingDraft = roomControls.getDimensionDraft();
      const previous = context ? { ...context } : null;
      furnitureControls.beginAIRequest("room-intake"); locked = true;
      pending = true; clearResult(); message.textContent = "AI 正在提取本段描述中的房间尺寸……";
      const controller = new AbortController(); timer = setTimeout(() => { timedOut = true; controller.abort(); }, 60000);
      const response = await fetch("/api/room-measurements", { method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, expected_room: room,
          ...(previous ? { previous_measurements: previous } : {}) }) });
      let payload = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { payload = await response.json(); } catch { /* 下方统一处理异常回复。 */ }
      }
      if (!response.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : `尺寸提取请求失败（HTTP ${response.status}），请确认已重启后端。`);
      if (payload?.kind !== "room_measurements" || proposalSnapshot(payload.base_room, []) !== proposalSnapshot(room, [])) {
        throw new Error("后端未返回当前房间的尺寸提取结果，请重新提取。");
      }
      if (input.value.trim() !== text || JSON.stringify(roomControls.getDimensionDraft()) !== JSON.stringify(startingDraft)) {
        throw new Error("等待期间描述或尺寸表单已变化，请重新提取。");
      }
      const measurements = validateRoomMeasurements(payload.measurements);
      const updates = payload.updated_fields ?? Object.keys(measurements).filter(field => measurements[field] !== null);
      const allowed = ["width_m", "depth_m", "height_m", "shape"];
      if (!Array.isArray(updates) || new Set(updates).size !== updates.length || !updates.every(field => allowed.includes(field))) {
        throw new Error("后端没有返回有效的本轮更新字段，已有记录保持不变。");
      }
      result = measurements; context = { ...measurements }; updatedFields = [...updates]; sourceText = text; draft = startingDraft;
      showResult(); return true;
    } catch (error) {
      clearResult(); message.textContent = "尺寸提取未完成：" + (timedOut ? "请求超时，请稍后重试。" : error.message)
        + (context ? "已有尺寸记录仍保留，可继续补充。" : ""); return false;
    } finally {
      clearTimeout(timer); pending = false;
      if (locked) furnitureControls.endAIRequest();
      refresh();
    }
  }
  function applyMeasurements() {
    if (!result || pending || externalBusy || apply.disabled) return false;
    try {
      if (input.value.trim() !== sourceText) throw new Error("描述已变化，请重新提取。");
      roomControls.applyExtractedDimensions(result, draft);
      clearResult(); message.textContent = "已填入下方尺寸表单，请核对、补充后点击“保存尺寸并重新载入”。"; return true;
    } catch (error) { message.textContent = "未填写尺寸表单：" + error.message; return false; }
  }
  form.addEventListener("submit", extractMeasurements); apply.addEventListener("click", applyMeasurements);
  function startNewIntake() {
    if (pending || externalBusy) return false;
    context = null; updatedFields = []; input.value = ""; clearResult();
    message.textContent = "已清空本轮文字记录，可以描述下一个房间的尺寸。"; return true;
  }
  restart.addEventListener("click", startNewIntake);
  discard.addEventListener("click", startNewIntake);
  input.addEventListener("input", () => {
    if (pending) return;
    if (result) clearResult();
    message.textContent = context ? "已保留上轮记录，请输入本轮补充或更正，再点击“补充／更正尺寸”。" : "请输入房间尺寸和单位，再点击提取。";
    refresh();
  });
  const unsubscribe = furnitureControls.subscribeState(state => { externalBusy = state.busy; refresh(); });
  refresh();
  return { extractMeasurements, applyMeasurements, startNewIntake, dispose: unsubscribe };
}
