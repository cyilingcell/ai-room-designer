import { proposalSnapshot, validateFurnitureLayout } from "./layout-rules.js";

const WALLS = [["back", "A 后墙（图上）"], ["right", "B 右墙（图右）"],
  ["front", "C 前墙（图下）"], ["left", "D 左墙（图左）"]];
const MAX_OPENINGS = 16;

export function enableOpeningsControls({ room, furniture, furnitureControls, budgetControls,
  reload = () => window.location.reload() }) {
  const panel = document.getElementById("openings-panel");
  if (!panel) throw new Error("请先添加门窗设置区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren();
  const details = element("details");
  details.style.cssText = "margin:12px 0;padding:12px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  details.appendChild(element("summary", "设置门窗位置与尺寸（单位：米）"));
  details.appendChild(element("p", "固定俯视方向：A 在图上，C 在图下；这些字母不代表东南西北，也不随三维视角旋转。"));
  const diagram = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  diagram.setAttribute("viewBox", "0 0 360 240"); diagram.setAttribute("role", "img");
  diagram.setAttribute("aria-label", "固定俯视方位图：上为A后墙，右为B右墙，下为C前墙，左为D左墙。前后墙向右量，左右墙向下量。");
  diagram.style.cssText = "display:block;width:360px;max-width:100%;height:auto;margin:8px auto;";
  const outline = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  for (const [key, value] of Object.entries({ x: 105, y: 45, width: 150, height: 145, fill: "#eaf0eb", stroke: "#315b45", "stroke-width": 3 })) outline.setAttribute(key, value);
  diagram.appendChild(outline);
  for (const [text, x, y] of [["A 后墙 →", 180, 27], ["B 右墙 ↓", 307, 120],
    ["C 前墙 →", 180, 222], ["D 左墙 ↓", 52, 120], ["方位示意", 180, 123]]) {
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.textContent = text;
    label.setAttribute("x", x); label.setAttribute("y", y); label.setAttribute("text-anchor", "middle");
    label.setAttribute("fill", "#315b45"); label.setAttribute("font-size", "15"); diagram.appendChild(label);
  }
  details.appendChild(diagram);
  details.appendChild(element("p", "A/C 墙：从图左向右量；B/D 墙：从图上向下量。起边距离量到门洞或窗洞的起边，不是中心。窗台高度从地面量到窗洞底边。"));
  details.appendChild(element("p", "房门沿用向内开门的演示规则。修改后会检查门窗洞口和现有家具，保存成功后重新载入房间。"));
  const form = element("form"), groups = [];
  let pending = false, frozen = false, externalBusy = false;
  for (const [key, title] of [["doors", "房门"], ["windows", "窗户"]]) {
    const group = { key, title, rows: [] };
    const fieldset = element("fieldset"); fieldset.style.cssText = "margin:12px 0;border:1px solid #d6dfd8;border-radius:6px;";
    fieldset.appendChild(element("legend", title));
    const statusLabel = element("label", "信息状态："), status = element("select");
    status.setAttribute("aria-label", title + "信息状态");
    for (const [value, text] of [["unknown", "尚未确认"], ["known", "已确认，按下方清单保存"]]) {
      const option = element("option", text); option.value = value; status.appendChild(option);
    }
    statusLabel.appendChild(status); fieldset.appendChild(statusLabel);
    fieldset.appendChild(element("p", "尚未确认会保留为未知；已确认但清单为空，表示确认没有" + title + "。"));
    const list = element("div"), add = element("button", "添加" + title); add.type = "button";
    fieldset.appendChild(list); fieldset.appendChild(add); form.appendChild(fieldset);
    Object.assign(group, { status, list, add }); groups.push(group);
    status.addEventListener("change", edited);
    add.addEventListener("click", () => {
      if (unavailable() || status.value !== "known" || group.rows.length >= MAX_OPENINGS) return;
      addRow(group, { id: (key === "doors" ? "door-" : "window-") + crypto.randomUUID() });
      renderRows(group); edited();
    });
  }
  const actions = element("div"); actions.className = "furniture-tools";
  const save = element("button", "检查并保存门窗"), restore = element("button", "恢复已保存门窗");
  save.type = "submit"; restore.type = "button";
  actions.appendChild(save); actions.appendChild(restore); form.appendChild(actions); details.appendChild(form);
  const message = element("p"); message.setAttribute("role", "status"); details.appendChild(message);
  const reloadButton = element("button", "重新载入房间"); reloadButton.type = "button"; reloadButton.hidden = true;
  details.appendChild(reloadButton); panel.appendChild(details);

  function unavailable() { return pending || frozen || externalBusy; }
  function addRow(group, data) {
    const card = element("div"); card.style.cssText = "margin:10px 0;padding:10px;background:#f3f6f4;border-radius:6px;";
    const heading = element("strong"); card.appendChild(heading);
    const fields = element("div"); fields.className = "furniture-tools";
    const wallLabel = element("label", "所在墙面："), wall = element("select");
    const empty = element("option", "请选择墙面"); empty.value = ""; wall.appendChild(empty);
    for (const [value, text] of WALLS) { const option = element("option", text); option.value = value; wall.appendChild(option); }
    wall.value = data.wall ?? ""; wall.required = true; wallLabel.appendChild(wall); fields.appendChild(wallLabel);
    const inputs = new Map();
    const definitions = [["offset_m", "起边距离", true], ["width_m", "洞口宽度", false], ["height_m", "洞口高度", false]];
    if (group.key === "windows") definitions.push(["sill_height_m", "窗台高度", true]);
    for (const [key, text, allowZero] of definitions) {
      const label = element("label", text + "："), input = element("input");
      input.type = "number"; input.step = "any"; input.min = "0"; input.required = true;
      input.value = data[key] == null ? "" : String(data[key]);
      input.style.cssText = "width:85px;padding:6px;font:inherit;";
      input.addEventListener("input", edited); label.appendChild(input); fields.appendChild(label);
      inputs.set(key, { input, text, allowZero });
    }
    const remove = element("button", "移除这项"); remove.type = "button";
    fields.appendChild(remove); card.appendChild(fields);
    const row = { id: data.id, card, heading, wall, inputs, remove }; group.rows.push(row);
    wall.addEventListener("change", edited);
    remove.addEventListener("click", () => {
      if (unavailable()) return;
      group.rows.splice(group.rows.indexOf(row), 1); renderRows(group); edited();
    });
  }
  function renderRows(group) {
    group.list.replaceChildren();
    group.rows.forEach((row, index) => {
      const name = group.title + (index + 1); row.heading.textContent = name;
      row.wall.setAttribute("aria-label", name + "所在墙面");
      for (const { input, text } of row.inputs.values()) input.setAttribute("aria-label", name + text + "（米）");
      row.remove.setAttribute("aria-label", "移除" + name); group.list.appendChild(row.card);
    });
  }
  function populate() {
    for (const group of groups) {
      group.status.value = room[group.key] === null ? "unknown" : "known";
      group.rows.length = 0;
      for (const item of room[group.key] || []) addRow(group, item);
      renderRows(group);
    }
  }
  function collect() {
    return Object.fromEntries(groups.map(group => [group.key, group.status.value !== "known" ? null : group.rows.map((row, index) => {
      if (!WALLS.some(([key]) => key === row.wall.value)) throw new Error(group.title + (index + 1) + "请选择所在墙面。");
      const item = { id: row.id, wall: row.wall.value };
      for (const [key, { input, text, allowZero }] of row.inputs) {
        const value = Number(input.value.trim());
        if (!input.value.trim() || !Number.isFinite(value) || (allowZero ? value < 0 : value <= 0)) {
          throw new Error(group.title + (index + 1) + text + (allowZero ? "需要填写不小于0的米数。" : "需要填写大于0的米数。"));
        }
        item[key] = value;
      }
      return item;
    })]));
  }
  function humanMessage(text) {
    const names = groups.flatMap(group => group.rows.map((row, index) => [row.id, group.title + (index + 1)]));
    for (const [id, name] of names.sort((a, b) => b[0].length - a[0].length)) {
      text = text.replaceAll("房门 " + id, name).replaceAll("窗户 " + id, name).replaceAll(id, name);
    }
    return text;
  }
  populate();
  const baseline = JSON.stringify(collect());
  function hasDraft() { try { return JSON.stringify(collect()) !== baseline; } catch { return true; } }
  function refresh() {
    for (const group of groups) {
      const unknown = group.status.value !== "known";
      group.status.disabled = unavailable(); group.list.hidden = unknown;
      group.add.disabled = unavailable() || unknown || group.rows.length >= MAX_OPENINGS;
      for (const row of group.rows) {
        row.wall.disabled = row.remove.disabled = unavailable() || unknown;
        for (const { input } of row.inputs.values()) input.disabled = unavailable() || unknown;
      }
    }
    save.textContent = pending ? "正在检查并保存……" : "检查并保存门窗";
    restore.disabled = unavailable() || !hasDraft();
    try { collect(); save.disabled = unavailable() || !hasDraft(); }
    catch { save.disabled = true; }
  }
  function edited() {
    refresh();
    try { collect(); message.textContent = "门窗输入尚未保存；点击“检查并保存门窗”后检查并更新房间。"; }
    catch (error) { message.textContent = error.message; }
  }
  class RejectedRequest extends Error {}
  async function saveOpenings(event) {
    event?.preventDefault();
    if (unavailable()) return false;
    const releases = []; let sent = false, timer, timedOut = false;
    try {
      const values = collect();
      if (JSON.stringify(values) === baseline) return true;
      const candidate = { ...room, ...values };
      validateFurnitureLayout(candidate, furniture);
      releases.push(furnitureControls.lockForRoomUpdate("openings-update"));
      releases.push(budgetControls.lockForRoomUpdate());
      pending = true; refresh(); message.textContent = "正在检查并保存门窗……";
      const controller = new AbortController();
      timer = setTimeout(() => { timedOut = true; controller.abort(); }, 15000);
      sent = true;
      const response = await fetch("/api/room-openings", { method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...values, expected_room: room, expected_furniture: furniture }) });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 下方统一处理异常回复。 */ }
      }
      if (!response.ok) throw new RejectedRequest(typeof result?.detail === "string" ? result.detail : `门窗保存请求失败（HTTP ${response.status}）。`);
      if (result?.status !== "saved" || !result.room ||
          proposalSnapshot(result.room, []) !== proposalSnapshot(candidate, [])) throw new Error("后端没有返回预期的门窗保存确认。");
      frozen = true; reloadButton.hidden = false; message.textContent = "门窗已保存，正在重新载入房间……";
      try { reload(); } catch { message.textContent = "门窗已保存，请点击“重新载入房间”。"; }
      return true;
    } catch (error) {
      if (sent && !(error instanceof RejectedRequest)) {
        frozen = true; reloadButton.hidden = false;
        message.textContent = "未能确认门窗保存结果：" + (timedOut ? "请求超时。" : humanMessage(error.message)) + "请点击“重新载入房间”核对。";
      } else message.textContent = "门窗未修改：" + humanMessage(error.message);
      return false;
    } finally {
      clearTimeout(timer); pending = false;
      if (!frozen) for (const release of releases.reverse()) release();
      refresh();
    }
  }
  form.addEventListener("submit", saveOpenings);
  restore.addEventListener("click", () => { if (unavailable()) return; populate(); refresh(); message.textContent = "已恢复已保存的门窗信息。"; });
  reloadButton.addEventListener("click", () => reload());
  const unregisterGuard = furnitureControls.registerRoomUpdateGuard(({ action } = {}) => {
    if (action !== "openings-update" && hasDraft()) throw new Error("门窗输入尚未保存，请先保存门窗或点击“恢复已保存门窗”。");
  });
  const unsubscribe = furnitureControls.subscribeState(state => { externalBusy = state.busy; refresh(); });
  message.textContent = "先保存家具方案和预算，再修改门窗；清单中的修改会在确认保存后生效。";
  refresh();
  return { saveOpenings, dispose: () => { unregisterGuard(); unsubscribe(); } };
}
