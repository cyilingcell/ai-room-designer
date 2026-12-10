import { validateFurnitureLayout, validateRoomMeasurements } from "./layout-rules.js";

// 修改尺寸要验证完整布局；保存后重新载入，让墙体、相机、漫游使用同一份新数据。
export function enableRoomControls({ room, furniture, furnitureControls, budgetControls,
  reload = () => window.location.reload() }) {
  const panel = document.getElementById("room-panel");
  if (!panel) throw new Error("请先添加房间尺寸区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren();
  const details = element("details"), heading = element("summary", "修改房间尺寸（单位：米）");
  details.style.cssText = "margin:12px 0;padding:12px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  details.appendChild(heading);
  details.appendChild(element("p", "修改后会检查现有家具和门窗，保存成功后重新载入房间。"));
  const form = element("form"), inputs = new Map();
  form.className = "furniture-tools";
  for (const [field, name, max] of [["width_m", "宽度", 50], ["depth_m", "进深", 50], ["height_m", "层高", 10]]) {
    const label = element("label", name + "："), input = element("input");
    input.type = "number"; input.min = "0"; input.max = String(max); input.step = "any"; input.required = true;
    input.value = room[field] == null ? "" : String(room[field]);
    input.style.cssText = "width:90px;padding:6px;font:inherit;";
    input.setAttribute("aria-label", name + "（米）");
    label.appendChild(input); form.appendChild(label); inputs.set(field, input);
  }
  const saveButton = element("button", "保存尺寸并重新载入"); saveButton.type = "submit";
  form.appendChild(saveButton); details.appendChild(form);
  const message = element("p"); message.setAttribute("role", "status"); details.appendChild(message);
  const reloadButton = element("button", "重新载入房间"); reloadButton.type = "button"; reloadButton.hidden = true;
  details.appendChild(reloadButton); panel.appendChild(details);
  const restoreButton = element("button", "恢复已保存尺寸"); restoreButton.type = "button"; form.appendChild(restoreButton);
  let pending = false, frozen = false, externalBusy = false;
  function getDimensionDraft() {
    return Object.fromEntries([...inputs].map(([field, input]) => [field, input.value]));
  }
  function hasDimensionDraft() {
    try { const values = dimensions(); return Object.keys(values).some(field => values[field] !== room[field]); }
    catch { return true; }
  }
  function applyExtractedDimensions(values, expectedDraft) {
    if (pending || frozen || externalBusy) throw new Error("正在处理其他操作，请稍候再填写尺寸。");
    const fields = ["width_m", "depth_m", "height_m"];
    if (!expectedDraft || fields.some(field => expectedDraft[field] !== inputs.get(field).value) || hasDimensionDraft()) {
      throw new Error("尺寸表单已有修改，请先保存尺寸或点击“恢复已保存尺寸”，再重新提取。");
    }
    const measurements = validateRoomMeasurements(values);
    if (measurements.shape === "不规则") throw new Error("当前尺寸表单仅支持矩形房间；不规则房间还需要轮廓数据。");
    if (fields.every(field => measurements[field] === null)) throw new Error("没有可填写的尺寸，请先补充房间尺寸和单位。");
    for (const field of fields) inputs.get(field).value = measurements[field] === null ? "" : String(measurements[field]);
    details.open = true; refresh();
    const missing = fields.filter(field => measurements[field] === null);
    message.textContent = missing.length ? "提取结果已填入，缺失尺寸留空。请补充后点击“保存尺寸并重新载入”。"
      : "提取结果已填入，请核对后点击“保存尺寸并重新载入”。";
    details.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    return true;
  }
  function dimensions() {
    const result = {};
    for (const [field, name, max] of [["width_m", "宽度", 50], ["depth_m", "进深", 50], ["height_m", "层高", 10]]) {
      const text = inputs.get(field).value.trim(), value = Number(text);
      if (!text || !Number.isFinite(value) || value <= 0 || value > max) throw new Error(`${name}需要大于0且不超过${max}米。`);
      result[field] = value;
    }
    return result;
  }
  function refresh() {
    for (const input of inputs.values()) input.disabled = pending || frozen || externalBusy;
    saveButton.textContent = pending ? "正在检查并保存……" : "保存尺寸并重新载入";
    try {
      const values = dimensions();
      const unchanged = Object.keys(values).every(field => values[field] === room[field]);
      saveButton.disabled = pending || frozen || externalBusy || unchanged;
      restoreButton.disabled = pending || frozen || externalBusy || unchanged;
    } catch { saveButton.disabled = true; restoreButton.disabled = pending || frozen || externalBusy; }
  }
  class RejectedRequest extends Error {}
  async function saveDimensions(event) {
    event?.preventDefault();
    if (pending || frozen || externalBusy) return false;
    const releases = [];
    let timer, sent = false, timedOut = false;
    try {
      const values = dimensions();
      if (Object.keys(values).every(field => values[field] === room[field])) return true;
      releases.push(furnitureControls.lockForRoomUpdate());
      releases.push(budgetControls.lockForRoomUpdate());
      const candidate = { ...room, ...values };
      validateFurnitureLayout(candidate, furniture);
      pending = true; refresh(); message.textContent = "正在检查并保存房间尺寸……";
      const controller = new AbortController();
      timer = setTimeout(() => { timedOut = true; controller.abort(); }, 15000);
      sent = true;
      const response = await fetch("/api/room-dimensions", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...values, expected_room: room }), signal: controller.signal });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 下方处理无效回复。 */ }
      }
      if (!response.ok) {
        const detail = typeof result?.detail === "string" ? result.detail : `尺寸保存请求失败（HTTP ${response.status}）。`;
        throw new RejectedRequest(detail);
      }
      if (result?.status !== "saved" || !result.room ||
          Object.keys(values).some(field => result.room[field] !== values[field])) {
        throw new Error("后端没有返回预期的房间保存确认。");
      }
      frozen = true; reloadButton.hidden = false;
      message.textContent = "房间尺寸已保存，正在重新载入……";
      try { reload(); } catch { message.textContent = "房间尺寸已保存，请点击“重新载入房间”。"; }
      return true;
    } catch (error) {
      if (sent && !(error instanceof RejectedRequest)) {
        // 网络中断时可能已保存；保持页面锁定，重新载入后核对真实状态。
        frozen = true; reloadButton.hidden = false;
        message.textContent = "未能确认房间保存结果：" + (timedOut ? "请求超时。" : error.message) + "请点击“重新载入房间”核对尺寸。";
      } else {
        message.textContent = "房间尺寸未修改：" + error.message;
      }
      return false;
    } finally {
      clearTimeout(timer); pending = false;
      if (!frozen) for (const release of releases.reverse()) release();
      refresh();
    }
  }
  for (const input of inputs.values()) input.addEventListener("input", () => {
    refresh();
    try { dimensions(); message.textContent = "填写后点击保存，检查通过才会更新房间。"; }
    catch (error) { message.textContent = error.message; }
  });
  form.addEventListener("submit", saveDimensions);
  reloadButton.addEventListener("click", () => reload());
  restoreButton.addEventListener("click", () => {
    for (const [field, input] of inputs) input.value = room[field] == null ? "" : String(room[field]);
    refresh(); message.textContent = "已恢复已保存的房间尺寸。";
  });
  const unregisterGuard = furnitureControls.registerRoomUpdateGuard?.(({ action } = {}) => {
    if (!["furniture-add", "furniture-remove", "layout", "openings-update", "room-intake"].includes(action)) return;
    if (hasDimensionDraft()) throw new Error("房间尺寸输入尚未保存，请先保存尺寸或点击“恢复已保存尺寸”。");
  });
  const unsubscribeState = furnitureControls.subscribeState?.(state => { externalBusy = state.busy; refresh(); });
  refresh();
  return { saveDimensions, getDimensionDraft, applyExtractedDimensions,
    dispose: () => { unregisterGuard?.(); unsubscribeState?.(); } };
}
