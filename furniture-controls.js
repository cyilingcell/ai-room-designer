import { Box3, MathUtils } from "three";
import { validateFurnitureLayout, validateLayoutProposal as checkLayoutProposal } from "./layout-rules.js";

// 计算家具的实际占据范围，检查它是否仍在房间内。
function isInsideRoom(object, room) {
  object.updateWorldMatrix(true, true);
  const bounds = new Box3().setFromObject(object, true);
  const eps = 0.0001;
  return !bounds.isEmpty() &&
    bounds.min.x >= -room.width_m / 2 - eps &&
    bounds.max.x <= room.width_m / 2 + eps &&
    bounds.min.z >= -room.depth_m / 2 - eps &&
    bounds.max.z <= room.depth_m / 2 + eps &&
    bounds.min.y >= -eps &&
    bounds.max.y <= room.height_m + eps;
}

// 将一份位置数据应用到三维对象上。
function applyPose(object, item) {
  object.position.set(item.x_m, 0, item.z_m);
  object.rotation.y = MathUtils.degToRad(item.rotation_deg % 360);
  object.updateWorldMatrix(true, true);
}

export function enableFurnitureControls(scene, room, furniture, { createModel } = {}) {
  // 首次加载同样检查布局，避免错误数据直接进入编辑状态。
  validateFurnitureLayout(room, furniture);
  const panel = document.getElementById("furniture-tools");
  const select = document.getElementById("furniture-select");
  const message = document.getElementById("edit-message");
  const saveButton = document.getElementById("save-plan");
  const undoButton = document.getElementById("undo-plan");
  const redoButton = document.getElementById("redo-plan");
  if (!panel || !select || !message) {
    throw new Error("未找到家具操作区，请先添加按钮 HTML。");
  }

  // 用家具 ID，将清单里的记录与三维对象对应起来。
  const models = new Map();
  scene.traverse(object => {
    const id = object.userData.furnitureId;
    if (typeof id === "string" && id) {
      if (models.has(id)) throw new Error("三维对象存在重复的家具 ID");
      models.set(id, object);
    }
  });

  select.replaceChildren();
  const ids = new Set();
  for (const item of furniture) {
    if (typeof item.id !== "string" || !item.id || ids.has(item.id)) {
      throw new Error("家具清单的 ID 必须非空且唯一");
    }
    ids.add(item.id);
    if (!models.has(item.id)) throw new Error("找不到家具的三维对象：" + item.id);
    if (!isInsideRoom(models.get(item.id), room)) {
      throw new Error((item.name || "家具") + "的三维模型超出房间边界。");
    }
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = item.name || item.id;
    select.appendChild(option);
  }

  if (furniture.length) select.value = furniture[0].id;

  // 保存按钮与调整按钮分别绑定，避免将“保存”误当作一次移动。
  const moveButtons = Array.from(panel.querySelectorAll("button")).filter(
    button => ["dx", "dz", "turn"].some(key => key in button.dataset),
  );
  let savedSnapshot = JSON.stringify(furniture);
  let saving = false;
  let roomUpdating = false;
  let aiSnapshot = null;
  let aiSelectedId = null;
  const undoStack = [], redoStack = [];
  const HISTORY_LIMIT = 30;
  const subscribers = new Set();
  const roomUpdateGuards = new Set();

  function getSelectedFurniture() {
    const item = furniture.find(value => value.id === select.value);
    return item ? { ...item } : null;
  }

  function notifyState() {
    for (const listener of subscribers) listener({ busy: isBusy(), selected: getSelectedFurniture() });
  }

  function subscribeState(listener) {
    subscribers.add(listener);
    listener({ busy: isBusy(), selected: getSelectedFurniture() });
    return () => subscribers.delete(listener);
  }

  function registerRoomUpdateGuard(guard) {
    roomUpdateGuards.add(guard);
    return () => roomUpdateGuards.delete(guard);
  }

  function isBusy() {
    return saving || roomUpdating || aiSnapshot !== null;
  }

  function hasUnsavedChanges() {
    return JSON.stringify(furniture) !== savedSnapshot;
  }

  function rememberChange(before) {
    if (before === JSON.stringify(furniture)) return;
    undoStack.push(before);
    if (undoStack.length > HISTORY_LIMIT) undoStack.shift();
    // 撤销后开始新的修改，会形成一条新历史，旧的重做分支失效。
    redoStack.length = 0;
  }

  function updateButtons() {
    select.disabled = isBusy() || furniture.length === 0;
    for (const button of moveButtons) {
      button.disabled = isBusy() || furniture.length === 0;
    }
    if (saveButton) {
      saveButton.disabled = isBusy() || !hasUnsavedChanges();
      saveButton.textContent = saving ? "保存中……" : "保存方案";
    }
    if (undoButton) undoButton.disabled = isBusy() || undoStack.length === 0;
    if (redoButton) redoButton.disabled = isBusy() || redoStack.length === 0;
    notifyState();
  }

  function showSelection() {
    const item = furniture.find(value => value.id === select.value);
    message.textContent = item
      ? `已选择 ${item.name || item.id}，朝向 ${item.rotation_deg}°。${hasUnsavedChanges() ? "有未保存的调整。" : "方案已加载，可调整后保存。"}`
      : "请先添加家具。";
    notifyState();
  }
  select.addEventListener("change", showSelection);

  function moveSelected(dx = 0, dz = 0, turn = 0) {
    if (isBusy()) {
      message.textContent = "正在保存或处理 AI 指令，请稍候再调整。";
      return false;
    }
    return moveFurniture(select.value, dx, dz, turn, true);
  }

  function moveFurniture(id, dx, dz, turn, roundSteps = false) {
    const item = furniture.find(value => value.id === id);
    const model = models.get(id);
    if (!item || !model) {
      message.textContent = "请先选择家具。";
      return false;
    }
    if (![dx, dz, turn].every(Number.isFinite)) {
      message.textContent = "移动参数必须是数值。";
      return false;
    }

    // 先提出一个候选位置，校验后才更新当前方案。
    const candidate = {
      ...item,
      x_m: dx === 0 ? item.x_m : roundSteps ? Number((item.x_m + dx).toFixed(3)) : item.x_m + dx,
      z_m: dz === 0 ? item.z_m : roundSteps ? Number((item.z_m + dz).toFixed(3)) : item.z_m + dz,
      rotation_deg: (((item.rotation_deg % 360) + (turn % 360)) % 360 + 360) % 360,
    };
    if (![candidate.x_m, candidate.z_m, candidate.rotation_deg].every(Number.isFinite)) {
      message.textContent = "候选位置无效，本次调整已取消。";
      return false;
    }

    // 用候选记录替换清单中的这一件，检查它与其他家具是否重叠。
    try {
      validateFurnitureLayout(room, furniture.map(value => value === item ? candidate : value));
    } catch (error) {
      message.textContent = error.message + "本次调整已取消。";
      return false;
    }

    const before = JSON.stringify(furniture);
    applyPose(model, candidate);
    if (!isInsideRoom(model, room)) {
      applyPose(model, item);
      message.textContent = "会超出房间边界，本次调整已取消。";
      return false;
    }

    Object.assign(item, candidate);
    rememberChange(before);
    message.textContent = `调整成功，朝向 ${item.rotation_deg}°。${hasUnsavedChanges() ? "点击“保存方案”保留调整。" : "已回到上次保存的方案。"}`;
    updateButtons();
    return true;
  }

  function disposeModel(model) {
    const geometries = new Set(), materials = new Set();
    model.traverse?.(object => {
      if (object.userData?.sharedSofaMesh) return;
      if (object.geometry) geometries.add(object.geometry);
      for (const material of Array.isArray(object.material) ? object.material : [object.material]) {
        if (material) materials.add(material);
      }
    });
    for (const geometry of geometries) geometry.dispose();
    for (const material of materials) material.dispose();
  }

  function resizeSelected(sizes) {
    if (isBusy()) {
      const text = "正在保存或处理其他指令，请稍候再修改尺寸。";
      message.textContent = text; return { ok: false, message: text };
    }
    return resizeFurniture(select.value, sizes);
  }

  function resizeFurniture(id, sizes) {
    function reject(text) { message.textContent = text; return { ok: false, message: text }; }
    const item = furniture.find(value => value.id === id), previous = models.get(id);
    if (!item || !previous) return reject("请先选择家具。");
    const fields = ["width_m", "depth_m", "height_m"];
    if (!sizes || Object.keys(sizes).length !== fields.length ||
        !fields.every(field => Object.hasOwn(sizes, field) && Number.isFinite(sizes[field]) && sizes[field] > 0)) {
      return reject("家具外部宽度、进深和整体高度必须是大于0的数值。");
    }
    if (fields.every(field => sizes[field] === item[field])) return { ok: true, message: "尺寸与当前模型一致。" };
    const candidate = { ...item, ...sizes };
    if (Array.isArray(item.estimated_dimensions)) candidate.estimated_dimensions = item.estimated_dimensions.filter(field => sizes[field] === item[field]);
    try { validateFurnitureLayout(room, furniture.map(value => value === item ? candidate : value)); }
    catch (error) { return reject(error.message + "尺寸修改已取消。"); }
    if (typeof createModel !== "function") return reject("尚未连接家具模型工厂，请检查 createModel 参数。");
    let replacement;
    try {
      replacement = createModel(candidate);
      if (!replacement || replacement.userData?.furnitureId !== item.id || !isInsideRoom(replacement, room)) {
        throw new Error("新家具模型的编号或实际范围无效。");
      }
    } catch (error) {
      if (replacement) disposeModel(replacement);
      return reject("新模型创建失败，尺寸修改已取消：" + error.message);
    }
    // 校验完成后才同时替换模型和记录，并释放旧模型的资源。
    const before = JSON.stringify(furniture);
    scene.add(replacement); scene.remove(previous); models.set(item.id, replacement);
    Object.assign(item, candidate); disposeModel(previous);
    rememberChange(before);
    const text = "尺寸已应用到三维房间，点击“保存方案”保留修改。";
    message.textContent = text; updateButtons();
    return { ok: true, message: text };
  }

  function restoreHistorySnapshot(snapshot) {
    const target = JSON.parse(snapshot);
    validateFurnitureLayout(room, target);
    const current = new Map(furniture.map(item => [item.id, { ...item }]));
    const identityFields = ["id", "name", "type"];
    if (target.length !== furniture.length || target.some(item => {
      const previous = current.get(item.id);
      return !previous || identityFields.some(field => item[field] !== previous[field]);
    })) throw new Error("家具清单已变化，请重新载入方案。");

    const replacements = new Map();
    try {
      // 尺寸有变化的模型先在场景外重建，全部通过后才替换。
      for (const item of target) {
        const previous = current.get(item.id);
        if (!["width_m", "depth_m", "height_m"].some(field => item[field] !== previous[field])) continue;
        if (typeof createModel !== "function") throw new Error("尚未连接家具模型工厂。");
        const replacement = createModel({ ...item });
        if (!replacement || [...models.values()].includes(replacement) ||
            [...replacements.values()].includes(replacement)) throw new Error("恢复家具时未获得独立的新模型。");
        replacements.set(item.id, replacement);
        if (replacement.userData?.furnitureId !== item.id || !isInsideRoom(replacement, room)) {
          throw new Error("恢复后的家具模型编号或实际范围无效。");
        }
      }
      for (const item of target) {
        const model = replacements.get(item.id) || models.get(item.id);
        if (!model) throw new Error("找不到家具模型：" + item.id);
        applyPose(model, item);
      }
      for (const item of target) {
        if (!isInsideRoom(replacements.get(item.id) || models.get(item.id), room)) {
          throw new Error(item.name + "的实际三维模型超出房间边界。");
        }
      }
    } catch (error) {
      for (const [id, previous] of current) {
        const model = models.get(id);
        if (model) applyPose(model, previous);
      }
      for (const replacement of replacements.values()) disposeModel(replacement);
      throw error;
    }

    const previousModels = [];
    for (const [id, replacement] of replacements) {
      const previous = models.get(id);
      scene.add(replacement); scene.remove(previous); models.set(id, replacement);
      previousModels.push(previous);
    }
    const byId = new Map(target.map(item => [item.id, item]));
    for (const item of furniture) Object.assign(item, byId.get(item.id));
    for (const model of previousModels) disposeModel(model);
  }

  function navigateHistory(direction) {
    const label = direction === "undo" ? "撤销" : "重做";
    if (isBusy()) { message.textContent = `正在保存或处理 AI 指令，请稍候再${label}。`; return false; }
    const source = direction === "undo" ? undoStack : redoStack;
    const destination = direction === "undo" ? redoStack : undoStack;
    if (!source.length) { message.textContent = `当前没有可${label}的操作。`; return false; }
    try {
      for (const guard of roomUpdateGuards) guard({ action: "history" });
      const current = JSON.stringify(furniture);
      // 恢复失败时两侧历史都保持原状，用户可以解决问题后重试。
      restoreHistorySnapshot(source[source.length - 1]);
      source.pop(); destination.push(current);
      if (destination.length > HISTORY_LIMIT) destination.shift();
      message.textContent = `已${label}上一步。` + (hasUnsavedChanges()
        ? "点击“保存方案”保留当前布局。" : "当前与已保存的方案一致。");
      updateButtons(); return true;
    } catch (error) {
      message.textContent = `${label}未完成：` + error.message;
      updateButtons(); return false;
    }
  }

  function undo() { return navigateHistory("undo"); }
  function redo() { return navigateHistory("redo"); }

  // 将当前清单发送给 Python；收到成功响应后，才标记为已保存。
  async function savePlan() {
    if (isBusy()) return false;
    if (!hasUnsavedChanges()) {
      message.textContent = "当前方案已经保存。";
      return true;
    }

    const snapshot = JSON.stringify(furniture);
    const sentCount = furniture.length;
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 15000);
    saving = true;
    updateButtons();
    message.textContent = "正在保存方案……";

    try {
      const response = await fetch("/api/furniture", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: snapshot,
        signal: controller.signal,
      });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 由下方统一处理异常回复。 */ }
      }
      if (!response.ok) {
        let detail = typeof result?.detail === "string" ? result.detail : "";
        if (Array.isArray(result?.detail)) {
          detail = result.detail.map(issue => {
            const field = Array.isArray(issue.loc) ? issue.loc.slice(1).join(".") : "数据";
            return `${field}: ${issue.msg || "格式有误"}`;
          }).join("；");
        }
        throw new Error(detail || `保存请求失败（HTTP ${response.status}），请确认新后端正在运行。`);
      }
      if (result?.status !== "saved" || result.count !== sentCount) {
        throw new Error("后端没有返回预期的保存确认，请重试。");
      }

      savedSnapshot = snapshot;
      message.textContent = hasUnsavedChanges()
        ? "提交时的方案已保存，当前还有未保存的修改。"
        : "保存成功，刷新页面后家具尺寸、位置和角度会保留。";
      return true;
    } catch (error) {
      const detail = timedOut ? "请求超时" : error.message;
      message.textContent = `未能确认保存成功：${detail}。当前调整仍在本页，可重试。`;
      return false;
    } finally {
      clearTimeout(timer);
      saving = false;
      updateButtons();
    }
  }

  // 一次性取得页面当前状态，并锁定调整，直到 AI 请求结束。
  function beginAIRequest(action = "ai") {
    if (isBusy()) throw new Error("正在保存或处理其他指令，请稍候。 ");
    if (action !== "room-intake" && !furniture.some(item => item.id === select.value)) {
      throw new Error("请先选择一件家具。 ");
    }
    // 先处理表单里的未应用尺寸，避免 AI 尺寸修改覆盖手动草稿。
    for (const guard of roomUpdateGuards) guard({ action });
    aiSnapshot = JSON.stringify(furniture);
    aiSelectedId = select.value;
    updateButtons();
    return { furniture: JSON.parse(aiSnapshot), selected_id: aiSelectedId };
  }

  function applyAICommand(command, toolName = "move_furniture") {
    if (aiSnapshot === null) throw new Error("当前没有等待应用的 AI 指令。 ");
    if (JSON.stringify(furniture) !== aiSnapshot || select.value !== aiSelectedId) {
      throw new Error("等待期间方案发生了变化，请重新发送指令。 ");
    }
    if (!["move_furniture", "resize_furniture"].includes(toolName)) throw new Error("AI 提出了不支持的操作。");
    const fields = toolName === "move_furniture"
      ? ["furniture_id", "dx_m", "dz_m", "turn_deg"] : ["furniture_id", "width_m", "depth_m", "height_m"];
    if (!command || Object.keys(command).length !== fields.length ||
        !fields.every(field => Object.hasOwn(command, field)) ||
        typeof command.furniture_id !== "string") {
      throw new Error("AI 操作的参数格式有误。 ");
    }
    if (toolName === "move_furniture") {
      if (![command.dx_m, command.dz_m, command.turn_deg].every(Number.isFinite)) throw new Error("AI 位移或旋转参数无效。");
      if (!moveFurniture(command.furniture_id, command.dx_m, command.dz_m, command.turn_deg)) throw new Error(message.textContent);
    } else {
      const dimensions = ["width_m", "depth_m", "height_m"];
      if (!dimensions.every(field => command[field] === null || (Number.isFinite(command[field]) && command[field] > 0)) ||
          dimensions.every(field => command[field] === null)) throw new Error("AI 尺寸参数无效。");
      const item = furniture.find(value => value.id === command.furniture_id);
      if (!item) throw new Error("AI 指定的家具不存在。");
      const sizes = Object.fromEntries(dimensions.map(field => [field, command[field] ?? item[field]]));
      const result = resizeFurniture(item.id, sizes);
      if (!result.ok) throw new Error(result.message);
    }
    return true;
  }

  function endAIRequest() {
    aiSnapshot = null;
    aiSelectedId = null;
    updateButtons();
  }

  function applyLayoutProposal(proposal) {
    if (isBusy()) throw new Error("正在保存或处理其他指令，请稍候再应用布局。");
    for (const guard of roomUpdateGuards) guard({ action: "layout" });
    const proposed = checkLayoutProposal(room, furniture, proposal);
    const historyBefore = JSON.stringify(furniture);
    const before = new Map(furniture.map(item => [item.id, { ...item }]));
    // 先摆放所有模型，再验证最终状态；不能逐件调用移动，避免临时占位冲突。
    try {
      for (const item of proposed) {
        const model = models.get(item.id);
        if (!model) throw new Error("找不到家具模型：" + item.id);
        applyPose(model, item);
      }
      for (const item of proposed) {
        if (!isInsideRoom(models.get(item.id), room)) {
          throw new Error(item.name + "的实际三维模型超出房间边界。");
        }
      }
    } catch (error) {
      for (const [id, previous] of before) {
        const model = models.get(id);
        if (model) applyPose(model, previous);
      }
      throw new Error("布局未应用：" + error.message);
    }
    const byId = new Map(proposed.map(item => [item.id, item]));
    for (const item of furniture) Object.assign(item, byId.get(item.id));
    rememberChange(historyBefore);
    message.textContent = hasUnsavedChanges()
      ? "布局提案已应用，点击“保存方案”保留调整。" : "提案与已保存的布局一致。";
    updateButtons();
    return true;
  }

  function lockForRoomUpdate(action = "room-update") {
    if (isBusy()) throw new Error("正在保存或处理家具指令，请稍候再修改房间。");
    if (hasUnsavedChanges()) throw new Error("家具方案还有未保存的调整，请先点击“保存方案”。");
    for (const guard of roomUpdateGuards) guard({ action });
    roomUpdating = true; updateButtons();
    let released = false;
    return () => { if (!released) { roomUpdating = false; released = true; updateButtons(); } };
  }

  for (const button of moveButtons) {
    button.addEventListener("click", () => {
      moveSelected(
        Number(button.dataset.dx || 0),
        Number(button.dataset.dz || 0),
        Number(button.dataset.turn || 0),
      );
    });
  }

  saveButton?.addEventListener("click", savePlan);
  undoButton?.addEventListener("click", undo);
  redoButton?.addEventListener("click", redo);
  showSelection();
  updateButtons();
  return { moveSelected, savePlan, hasUnsavedChanges, beginAIRequest, applyAICommand, endAIRequest,
    lockForRoomUpdate, getSelectedFurniture, subscribeState, registerRoomUpdateGuard, resizeSelected,
    applyLayoutProposal, undo, redo };
}
