import { proposalSnapshot, validateLayoutProposal } from "./layout-rules.js";

export function enableLayoutControls({ room, furniture, furnitureControls }) {
  const panel = document.getElementById("layout-panel");
  if (!panel) throw new Error("请先添加布局建议区域的 HTML 容器。");
  function element(tag, text = "") { const node = document.createElement(tag); node.textContent = text; return node; }
  panel.replaceChildren();
  panel.style.cssText = "margin:16px 0;padding:16px;border:1px solid #c9d5cc;border-radius:8px;background:white;";
  panel.appendChild(element("h2", "AI 布局建议"));
  if (furniture.length !== 3 || new Set(furniture.map(item=>item.type)).size !== 3 ||
      furniture.some(item=>!["bed","wardrobe","desk"].includes(item.type))) {
    panel.appendChild(element("p", "当前清单包含多件或扩展家具，请在设计工作台生成整间布局；本页仍可逐件移动、修改尺寸和保存。"));
    const link=element("a", "前往设计工作台"); link.href="/studio.html"; panel.appendChild(link);
    return;
  }
  panel.appendChild(element("p", "这里保留床、衣柜、书桌各一件的布局工具；多件或自定义家具请使用设计工作台。"));
  const form = element("form"); form.className = "furniture-tools";
  const input = element("textarea"); input.rows = 2; input.maxLength = 1000; input.required = true;
  input.value = "请重新安排床、衣柜和书桌，尽量让书桌靠近窗户，门口保持空出来，家具尺寸保持不变。";
  input.setAttribute("aria-label", "整间房的布局需求");
  input.style.cssText = "flex:1;min-width:220px;padding:10px;font:inherit;";
  const generate = element("button", "生成布局建议"); generate.type = "submit";
  form.appendChild(input); form.appendChild(generate); panel.appendChild(form);
  const message = element("p", "填写需求后生成建议，再查看推荐理由和每件家具的位置变化。");
  message.setAttribute("role", "status"); panel.appendChild(message);
  const resultPanel = element("div"); resultPanel.hidden = true;
  const title = element("h3"), reason = element("p"), changes = element("div"), unmet = element("ul");
  changes.style.overflowX = "auto";
  const scope = element("p", "已检查：边界、家具占地重叠、已录入的门窗预留区。待确认：通道、椅子活动空间、柜门开启和采光。");
  const actions = element("div"); actions.className = "furniture-tools";
  const apply = element("button", "应用提案"), discard = element("button", "放弃提案");
  apply.type = discard.type = "button";
  actions.appendChild(apply); actions.appendChild(discard);
  for (const node of [title, reason, changes, unmet, scope, actions]) resultPanel.appendChild(node);
  panel.appendChild(resultPanel);
  let pending = false, externalBusy = false, proposal = null, baseSnapshot = null;

  function stale() { return proposal !== null && proposalSnapshot(room, furniture) !== baseSnapshot; }
  function refresh() {
    input.disabled = generate.disabled = pending || externalBusy;
    generate.textContent = pending ? "正在生成建议……" : "生成布局建议";
    apply.disabled = !proposal || pending || externalBusy || stale();
    discard.disabled = !proposal || pending || externalBusy;
  }
  function clearProposal() { proposal = null; baseSnapshot = null; resultPanel.hidden = true; refresh(); }
  function pose(item) {
    const yaw = ((item.rotation_deg % 360) + 360) % 360;
    return `X ${item.x_m.toFixed(2)}米，Z ${item.z_m.toFixed(2)}米，朝向 ${Number(yaw.toFixed(2))}°`;
  }
  function showProposal() {
    title.textContent = "推荐：" + proposal.candidate.label;
    reason.textContent = "AI 的理由：" + proposal.reason;
    changes.replaceChildren(); unmet.replaceChildren();
    const table = element("table"); table.style.cssText = "width:100%;border-collapse:collapse;text-align:left;";
    const header = element("tr");
    for (const text of ["家具", "当前位置", "建议位置"]) header.appendChild(element("th", text));
    table.appendChild(header);
    const originals = new Map(proposal.base_furniture.map(item => [item.id, item]));
    for (const item of proposal.candidate.furniture) {
      const row = element("tr");
      for (const text of [item.name, pose(originals.get(item.id)), pose(item)]) {
        const cell = element("td", text); cell.style.cssText = "padding:8px 12px 8px 0;border-top:1px solid #e4eae5;";
        row.appendChild(cell);
      }
      table.appendChild(row);
    }
    changes.appendChild(table);
    for (const text of proposal.unmet_requests) unmet.appendChild(element("li", "未满足或待确认：" + text));
    unmet.hidden = proposal.unmet_requests.length === 0;
    resultPanel.hidden = false;
    message.textContent = `已比较 ${proposal.candidate_count} 份候选。提案待应用，查看后可点击“应用提案”。`;
    refresh();
  }

  async function generateProposal(event) {
    event?.preventDefault();
    if (pending || externalBusy) return false;
    const text = input.value.trim();
    if (!text || text.length > 1000) { message.textContent = "请输入 1～1000 个字符的布局需求。"; return false; }
    let locked = false, timer, timedOut = false;
    try {
      const context = furnitureControls.beginAIRequest("layout"); locked = true;
      pending = true; clearProposal(); message.textContent = "正在寻找有效候选，并请 AI 比较……";
      const controller = new AbortController();
      timer = setTimeout(() => { timedOut = true; controller.abort(); }, 60000);
      const response = await fetch("/api/layout-proposal", { method: "POST",
        headers: { "Content-Type": "application/json" }, signal: controller.signal,
        body: JSON.stringify({ text, expected_room: room, furniture: context.furniture }) });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 下方统一处理异常回复。 */ }
      }
      if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : `布局请求失败（HTTP ${response.status}），请确认已重启后端。`);
      validateLayoutProposal(room, furniture, result);
      if (proposalSnapshot(room, furniture) !== proposalSnapshot(room, context.furniture)) {
        throw new Error("等待期间家具已变化，请重新生成建议。");
      }
      proposal = JSON.parse(JSON.stringify(result));
      baseSnapshot = proposalSnapshot(room, context.furniture);
      showProposal(); return true;
    } catch (error) {
      clearProposal(); message.textContent = "布局建议未完成：" + (timedOut ? "请求超时，请稍后重试。" : error.message);
      return false;
    } finally {
      clearTimeout(timer); pending = false;
      if (locked) furnitureControls.endAIRequest();
      refresh();
    }
  }

  function applyProposal() {
    if (!proposal || pending || externalBusy) return false;
    try {
      if (stale()) throw new Error("方案已变化，请重新生成布局建议。");
      furnitureControls.applyLayoutProposal(proposal);
      clearProposal();
      message.textContent = furnitureControls.hasUnsavedChanges()
        ? "布局提案已应用到三维房间，点击“保存方案”保留调整。" : "提案已应用，当前与已保存的布局一致。";
      return true;
    } catch (error) { message.textContent = "提案未应用：" + error.message; refresh(); return false; }
  }
  function discardProposal() {
    if (pending || externalBusy) return;
    clearProposal(); message.textContent = "已放弃提案，可重新填写需求生成建议。";
  }
  form.addEventListener("submit", generateProposal);
  apply.addEventListener("click", applyProposal);
  discard.addEventListener("click", discardProposal);
  const unsubscribe = furnitureControls.subscribeState(state => {
    externalBusy = state.busy;
    if (proposal && !pending) {
      message.textContent = stale() ? "家具方案已变化，这份提案已失效，请重新生成。"
        : `已比较 ${proposal.candidate_count} 份候选。提案待应用，查看后可点击“应用提案”。`;
    }
    refresh();
  });
  refresh();
  return { generateProposal, applyProposal, discardProposal, dispose: unsubscribe };
}
