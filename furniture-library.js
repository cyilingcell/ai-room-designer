import { validateFurnitureLayout } from "./layout-rules.js";
import { validateCatalogResponse } from "./furniture-definitions.js";

export function enableFurnitureLibrary({ room, furniture, furnitureControls, budgetControls,
  reload = () => window.location.reload() }) {
  const panel = document.getElementById("furniture-library");
  if (!panel) throw new Error("请先添加家具目录区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren();
  const details = element("details"); details.style.cssText = "margin:12px 0;padding:12px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  details.appendChild(element("summary", "家具清单：添加与移除"));
  details.appendChild(element("p", "目录提供15类落地家具，本页每类可手动添加一件；多件同类或自定义家具请在设计工作台用文字添加。填写外部总尺寸后仍可调整位置、尺寸和价格。"));
  const form = element("form"); form.className = "furniture-tools";
  const typeLabel = element("label", "添加类型："), type = element("select"); type.setAttribute("aria-label", "添加家具类型");
  typeLabel.appendChild(type); form.appendChild(typeLabel);
  const inputs = new Map();
  for (const [field, label, max] of [["width_m", "外部宽度", 50], ["depth_m", "外部进深", 50], ["height_m", "整体高度", 10]]) {
    const wrapper = element("label", label + "（米）："), input = element("input");
    input.type = "number"; input.min = "0"; input.max = String(max); input.step = "any"; input.required = true;
    input.style.cssText = "width:85px;padding:6px;font:inherit;"; input.setAttribute("aria-label", "添加家具" + label + "（米）");
    wrapper.appendChild(input); form.appendChild(wrapper); inputs.set(field, input);
  }
  const add = element("button", "添加并重新载入"); add.type = "submit"; form.appendChild(add); details.appendChild(form);
  const restoreDefaults = element("button", "恢复默认添加尺寸"); restoreDefaults.type = "button"; form.appendChild(restoreDefaults);
  const selected = element("p"); details.appendChild(selected);
  const remove = element("button", "移除所选家具并重新载入"); remove.type = "button"; details.appendChild(remove);
  details.appendChild(element("p", "增删前请保存家具方案和预算。增删会保存并重新载入，开始新的撤销历史；当前最多12件正式家具，整间设计请使用设计工作台。"));
  const message = element("p"); message.setAttribute("role", "status"); details.appendChild(message);
  const retry = element("button", "重新读取家具目录"); retry.type = "button"; retry.hidden = true; details.appendChild(retry);
  const reloadButton = element("button", "重新载入方案"); reloadButton.type = "button"; reloadButton.hidden = true; details.appendChild(reloadButton);
  panel.appendChild(details);
  let templates = [], loading = false, pending = false, frozen = false, externalBusy = false;
  function unavailable() { return loading || pending || frozen || externalBusy; }
  function sizes() {
    const values = {};
    for (const [field, max] of [["width_m", 50], ["depth_m", 50], ["height_m", 10]]) {
      const text = inputs.get(field).value.trim(), value = Number(text);
      if (!text || !Number.isFinite(value) || value <= 0 || value > max) throw new Error("添加尺寸需要填写范围内的大于0的米数。");
      values[field] = value;
    }
    return values;
  }
  function refresh() {
    const exists = furniture.some(item => item.type === type.value);
    type.disabled = unavailable() || !templates.length;
    for (const input of inputs.values()) input.disabled = unavailable() || exists || !templates.length;
    try { sizes(); add.disabled = unavailable() || exists || furniture.length >= 12 || !templates.some(item => item.type === type.value); }
    catch { add.disabled = true; }
    const current = furnitureControls.getSelectedFurniture();
    selected.textContent = current ? "当前选中：" + current.name + "。可在页面的“家具”列表中切换。" : "当前没有选中的家具。";
    remove.disabled = unavailable() || !templates.length || !current;
    retry.disabled = unavailable();
    restoreDefaults.disabled = unavailable() || !hasAddDraft();
  }
  function hasAddDraft() {
    const template = templates.find(item => item.type === type.value);
    if (!template || furniture.some(item => item.type === type.value)) return false;
    try { const values = sizes(); return Object.keys(values).some(field => values[field] !== template[field]); }
    catch { return true; }
  }
  function fillDefaults() {
    const template = templates.find(item => item.type === type.value);
    for (const [field, input] of inputs) input.value = template ? String(template[field]) : "";
    refresh();
  }
  class RejectedRequest extends Error {}
  async function request(path, options = {}) {
    const controller = new AbortController(); let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 15000);
    try {
      const response = await fetch(path, { ...options, cache: "no-store", signal: controller.signal });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 下方统一处理异常回复。 */ }
      }
      if (!response.ok) throw new RejectedRequest(typeof result?.detail === "string" ? result.detail : `家具请求失败（HTTP ${response.status}），请确认已重启后端。`);
      return result;
    } catch (error) { if (timedOut) throw new Error("家具请求超时。"); throw error; }
    finally { clearTimeout(timer); }
  }
  async function loadCatalog() {
    if (unavailable()) return false;
    loading = true; refresh(); message.textContent = "正在读取家具目录……";
    try {
      const data = await request("/api/furniture-catalog?extended=true");
      templates = validateCatalogResponse(data); type.replaceChildren();
      for (const template of templates) {
        const option = element("option", template.name + (furniture.some(item => item.type === template.type) ? "（已添加）" : ""));
        option.value = template.type; type.appendChild(option);
      }
      type.value = (templates.find(template => !furniture.some(item => item.type === template.type)) || templates[0]).type;
      fillDefaults(); retry.hidden = true;
      message.textContent = "目录已加载。新家具价格由你填写；已有家具可在“家具”列表中选择后编辑或移除。"; return true;
    } catch (error) { retry.hidden = false; message.textContent = "目录读取失败：" + error.message; return false; }
    finally { loading = false; refresh(); }
  }
  async function changeFurniture(action, event) {
    event?.preventDefault();
    if (unavailable() || !templates.length) return false;
    const releases = []; let sent = false;
    const current = furnitureControls.getSelectedFurniture();
    try {
      let fields;
      if (action === "add") {
        if (!templates.some(item => item.type === type.value)) throw new Error("请选择家具类型。");
        if (furniture.some(item => item.type === type.value)) throw new Error("这类家具已经存在，请在“家具”列表中选择它编辑。");
        fields = { type: type.value, ...sizes() };
      } else {
        if (!current) throw new Error("请先在“家具”列表中选择要移除的家具。");
        fields = { furniture_id: current.id };
      }
      releases.push(furnitureControls.lockForRoomUpdate(action === "add" ? "furniture-add" : "furniture-remove"));
      releases.push(budgetControls.lockForRoomUpdate());
      pending = true; refresh(); message.textContent = action === "add" ? "正在寻找位置并保存新家具……" : "正在保存移除后的家具清单……";
      sent = true;
      const result = await request("/api/furniture/" + action, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...fields, expected_room: room, expected_furniture: furniture }) });
      if (result?.status !== "saved" || result.backup_saved !== true || result.count !== furniture.length + (action === "add" ? 1 : -1)) {
        throw new Error("后端没有返回预期的家具清单保存确认。");
      }
      if (action === "add") {
        if (result.item?.type !== fields.type || furniture.some(item => item.id === result.item.id) ||
            ["width_m", "depth_m", "height_m"].some(field => result.item[field] !== fields[field])) throw new Error("新增家具与提交内容不一致。");
        validateFurnitureLayout(room, [...furniture, result.item]);
      } else if (result.removed_id !== current.id) throw new Error("后端确认移除的家具与所选家具不一致。");
      frozen = true; reloadButton.hidden = false; message.textContent = "家具清单已保存，正在重新载入……";
      try { reload(); } catch { message.textContent = "家具清单已保存，请点击“重新载入方案”。"; }
      return true;
    } catch (error) {
      if (sent && !(error instanceof RejectedRequest)) {
        frozen = true; reloadButton.hidden = false;
        message.textContent = "未能确认家具清单保存结果：" + error.message + "请重新载入方案核对，避免重复提交。";
      } else message.textContent = "家具清单未修改：" + error.message;
      return false;
    } finally {
      pending = false;
      if (!frozen) for (const release of releases.reverse()) release();
      refresh();
    }
  }
  form.addEventListener("submit", event => changeFurniture("add", event));
  remove.addEventListener("click", () => changeFurniture("remove"));
  type.addEventListener("change", fillDefaults);
  restoreDefaults.addEventListener("click", () => { if (!unavailable()) fillDefaults(); });
  for (const input of inputs.values()) input.addEventListener("input", refresh);
  retry.addEventListener("click", loadCatalog); reloadButton.addEventListener("click", () => reload());
  const unsubscribe = furnitureControls.subscribeState(state => { externalBusy = state.busy; refresh(); });
  const unregisterGuard = furnitureControls.registerRoomUpdateGuard(({ action } = {}) => {
    if (["room-update", "openings-update", "furniture-remove"].includes(action) && hasAddDraft()) {
      throw new Error("添加家具的尺寸输入尚未提交，请先添加家具或点击“恢复默认添加尺寸”。");
    }
  });
  const ready = loadCatalog();
  return { ready, loadCatalog, addFurniture: event => changeFurniture("add", event),
    removeSelected: () => changeFurniture("remove"), dispose: () => { unregisterGuard(); unsubscribe(); } };
}
