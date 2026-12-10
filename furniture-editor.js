import { FAMILIES } from "./furniture-definitions.js";
// 先编辑输入，再应用到三维模型；选择变化和后台忙碌状态由家具控制器通知。
export function enableFurnitureEditor(furnitureControls) {
  const panel = document.getElementById("furniture-size-panel");
  if (!panel) throw new Error("请先添加家具尺寸编辑区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren();
  const details = element("details"), heading = element("summary", "修改所选家具的外部尺寸");
  details.style.cssText = "margin:12px 0;padding:12px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  details.appendChild(heading);
  const selectedName = element("p"); details.appendChild(selectedName);
  details.appendChild(element("p", "单位：米。填写家具外部总尺寸，整体高度包含床头等最高部分；修改后点击应用。"));
  const form = element("form"); form.className = "furniture-tools";
  const fields = [["width_m", "外部宽度"], ["depth_m", "外部进深"], ["height_m", "整体高度"]];
  const inputs = new Map();
  for (const [field, name] of fields) {
    const label = element("label", name + "："), input = element("input");
    input.type = "number"; input.min = "0"; input.step = "any"; input.required = true;
    input.style.cssText = "width:90px;padding:6px;font:inherit;"; input.setAttribute("aria-label", name + "（米）");
    label.appendChild(input); form.appendChild(label); inputs.set(field, input);
  }
  const applyButton = element("button", "应用尺寸"), resetButton = element("button", "恢复当前尺寸");
  applyButton.type = "submit"; resetButton.type = "button";
  form.appendChild(applyButton); form.appendChild(resetButton); details.appendChild(form);
  const message = element("p"); message.setAttribute("role", "status"); details.appendChild(message); panel.appendChild(details);
  let state = { busy: false, selected: null }, version;

  function readDimensions() {
    const sizes = {};
    for (const [field, name] of fields) {
      const text = inputs.get(field).value.trim(), value = Number(text);
      if (!text || !Number.isFinite(value) || value <= 0) throw new Error(name + "必须是大于0的数值。");
      sizes[field] = value;
    }
    return sizes;
  }
  function hasDraft() {
    if (!state.selected) return false;
    try { const sizes = readDimensions(); return fields.some(([field]) => sizes[field] !== state.selected[field]); }
    catch { return true; }
  }
  function populate() {
    for (const [field] of fields) inputs.get(field).value = state.selected ? String(state.selected[field]) : "";
  }
  function refresh() {
    const unavailable = state.busy || !state.selected;
    for (const input of inputs.values()) input.disabled = unavailable;
    resetButton.disabled = unavailable || !hasDraft();
    try { readDimensions(); applyButton.disabled = unavailable || !hasDraft(); }
    catch { applyButton.disabled = true; }
  }
  const unsubscribe = furnitureControls.subscribeState(next => {
    state = next;
    const nextVersion = next.selected ? JSON.stringify([next.selected.id, ...fields.map(([field]) => next.selected[field])]) : null;
    if (nextVersion !== version) {
      version = nextVersion; populate();
      selectedName.textContent = next.selected ? "当前家具：" + (next.selected.name || next.selected.id) +
        (next.selected.type === "custom" ? `；简化示意模型：${next.selected.category}（${FAMILIES[next.selected.model_spec.family].name}），非具体商品外观` : "") +
        ((next.selected.estimated_dimensions || []).length ? "；暂定尺寸："+fields.filter(([field])=>next.selected.estimated_dimensions.includes(field)).map(([,name])=>name).join("、") : "") : "尚未选择家具。";
      message.textContent = "填写后点击“应用尺寸”，再点击“保存方案”保留修改。";
    }
    refresh();
  });
  const unregisterGuard = furnitureControls.registerRoomUpdateGuard(() => {
    if (hasDraft()) throw new Error("家具尺寸输入尚未应用，请先应用尺寸或点击“恢复当前尺寸”。");
  });
  function applySizes(event) {
    event?.preventDefault();
    if (state.busy || !state.selected) return false;
    try {
      const result = furnitureControls.resizeSelected(readDimensions());
      message.textContent = result.message; refresh(); return result.ok;
    } catch (error) { message.textContent = "尺寸未应用：" + error.message; refresh(); return false; }
  }
  form.addEventListener("submit", applySizes);
  resetButton.addEventListener("click", () => { populate(); refresh(); message.textContent = "已恢复当前三维模型的尺寸。"; });
  for (const input of inputs.values()) input.addEventListener("input", () => {
    refresh();
    try { readDimensions(); message.textContent = "输入尚未应用，点击“应用尺寸”后检查并更新模型。"; }
    catch (error) { message.textContent = error.message; }
  });
  return { applySizes, dispose: () => { unsubscribe(); unregisterGuard(); } };
}
