// 页面填写“元”，接口保存整数“分”；所有价格都由用户手动记录。
const MAX_SAFE_FEN = BigInt(Number.MAX_SAFE_INTEGER);

export function yuanToFen(value) {
  const text = value.trim();
  if (!text) return null;
  if (!/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(text)) {
    throw new Error("请填写非负金额，最多保留两位小数。");
  }
  const [whole, fraction = ""] = text.split(".");
  const fen = BigInt(whole || "0") * 100n + BigInt((fraction + "00").slice(0, 2));
  if (fen > MAX_SAFE_FEN) throw new Error("金额超出支持范围。");
  return Number(fen);
}

export function formatFen(value) {
  const amount = BigInt(value), absolute = amount < 0n ? -amount : amount;
  return `${amount < 0n ? "-" : ""}${absolute / 100n}.${String(absolute % 100n).padStart(2, "0")}`;
}

export function budgetSummary(budget) {
  const known = budget.items.filter(item => item.price_fen !== null);
  const total = known.reduce((sum, item) => sum + BigInt(item.price_fen), 0n);
  const pending = budget.items.length - known.length;
  let text = `已记录合计：¥${formatFen(total)}；价格待填：${pending} 件。`;
  if (budget.total_fen === null) return text + "尚未设置总预算。";
  const difference = BigInt(budget.total_fen) - total;
  if (difference < 0n) text += `已记录金额已超预算：¥${formatFen(-difference)}。`;
  else text += pending ? `按已记录金额计算可用预算：¥${formatFen(difference)}。`
    : `预算余额：¥${formatFen(difference)}。`;
  if (pending) text += "尚有未填价格，最终合计待确认。";
  return text;
}

function normalizeBudget(value, furniture) {
  const validMoney = money => money === null || (Number.isSafeInteger(money) && money >= 0);
  if (!value || value.currency !== "CNY" || !validMoney(value.total_fen) || !Array.isArray(value.items)) {
    throw new Error("预算回复的格式有误。");
  }
  const prices = new Map();
  for (const item of value.items) {
    if (!item || typeof item.furniture_id !== "string" || prices.has(item.furniture_id) || !validMoney(item.price_fen)) {
      throw new Error("家具价格的格式有误。");
    }
    prices.set(item.furniture_id, item.price_fen);
  }
  if (prices.size !== furniture.length || furniture.some(item => !prices.has(item.id))) {
    throw new Error("家具清单已变化，请刷新页面后重新填写预算。");
  }
  return { currency: "CNY", total_fen: value.total_fen,
    items: furniture.map(item => ({ furniture_id: item.id, price_fen: prices.get(item.id) })) };
}

export function enableBudgetControls(furniture) {
  const panel = document.getElementById("budget-panel");
  if (!panel) throw new Error("请先添加预算区域的 HTML 容器。");
  function element(tag, text = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }
  function moneyInput(label) {
    const input = element("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.setAttribute("aria-label", label);
    input.style.cssText = "font:inherit;padding:6px;width:150px;max-width:100%;box-sizing:border-box;";
    return input;
  }
  panel.replaceChildren();
  panel.style.cssText = "margin:20px 0;padding:16px;background:white;border:1px solid #c9d5cc;border-radius:8px;";
  panel.appendChild(element("h2", "家具预算"));
  panel.appendChild(element("p", "金额单位：元。留空表示待填，0 表示已确认0元。"));
  const form = element("form"), label = element("label", "总预算（元）：");
  const totalInput = moneyInput("总预算（元）");
  totalInput.placeholder = "未设置";
  label.appendChild(totalInput); form.appendChild(label);
  const table = element("table"), head = element("thead"), heading = element("tr");
  table.style.cssText = "width:100%;text-align:left;margin-top:12px;";
  heading.appendChild(element("th", "家具")); heading.appendChild(element("th", "记录价格（元）"));
  head.appendChild(heading); table.appendChild(head);
  const body = element("tbody"), priceInputs = new Map();
  for (const item of furniture) {
    const row = element("tr"), name = element("td", item.name || item.id), cell = element("td");
    const input = moneyInput((item.name || item.id) + "价格（元）");
    input.placeholder = "待填写";
    priceInputs.set(item.id, input);
    cell.appendChild(input); row.appendChild(name); row.appendChild(cell); body.appendChild(row);
  }
  table.appendChild(body); form.appendChild(table);
  const summary = element("p"), message = element("p"), saveButton = element("button", "保存预算");
  summary.setAttribute("role", "status"); message.setAttribute("role", "status");
  saveButton.type = "submit"; form.appendChild(summary); form.appendChild(saveButton);
  panel.appendChild(form); panel.appendChild(message);
  const retryButton = element("button", "重新读取预算");
  retryButton.type = "button"; retryButton.hidden = true; panel.appendChild(retryButton);
  let loading = false, saving = false, loaded = false, roomUpdating = false, savedSnapshot = null;

  function collect() {
    let total;
    try { total = yuanToFen(totalInput.value); } catch (error) { throw new Error("总预算：" + error.message); }
    return { currency: "CNY", total_fen: total, items: furniture.map(item => {
      try { return { furniture_id: item.id, price_fen: yuanToFen(priceInputs.get(item.id).value) }; }
      catch (error) { throw new Error((item.name || item.id) + "：" + error.message); }
    }) };
  }
  function refresh() {
    const busy = loading || saving || roomUpdating || !loaded;
    totalInput.disabled = busy;
    for (const input of priceInputs.values()) input.disabled = busy;
    retryButton.disabled = loading || saving || roomUpdating;
    saveButton.textContent = saving ? "保存中……" : "保存预算";
    if (!loaded) { saveButton.disabled = true; summary.textContent = "预算尚未加载。"; return null; }
    try {
      const budget = collect();
      summary.textContent = budgetSummary(budget);
      saveButton.disabled = busy || JSON.stringify(budget) === savedSnapshot;
      return budget;
    } catch (error) {
      summary.textContent = error.message;
      saveButton.disabled = true;
      return null;
    }
  }
  async function request(url, options = {}) {
    const controller = new AbortController(); let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 15000);
    try {
      const response = await fetch(url, { ...options, cache: "no-store", signal: controller.signal });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 统一在下方判断回复。 */ }
      }
      if (!response.ok) {
        const detail = typeof result?.detail === "string" ? result.detail : "";
        throw new Error(detail || `预算请求失败（HTTP ${response.status}），请确认已重启后端。`);
      }
      if (result === null) throw new Error("后端没有返回有效的预算数据。");
      return result;
    } catch (error) {
      if (timedOut) throw new Error("预算请求超时，请重试。");
      throw error;
    } finally { clearTimeout(timer); }
  }
  async function loadBudget() {
    if (loading || saving || roomUpdating) return false;
    if (loaded && (refresh() === null || JSON.stringify(collect()) !== savedSnapshot)) {
      message.textContent = "本区还有未保存的预算，请先保存。"; return false;
    }
    loading = true; refresh(); message.textContent = "正在读取预算……";
    try {
      const budget = normalizeBudget(await request("/api/budget"), furniture);
      totalInput.value = budget.total_fen === null ? "" : formatFen(budget.total_fen);
      for (const item of budget.items) priceInputs.get(item.furniture_id).value = item.price_fen === null ? "" : formatFen(item.price_fen);
      savedSnapshot = JSON.stringify(budget); loaded = true; retryButton.hidden = true;
      message.textContent = "预算已加载，填写价格后点击“保存预算”。";
      return true;
    } catch (error) {
      retryButton.hidden = false; message.textContent = "预算读取失败：" + error.message; return false;
    } finally { loading = false; refresh(); }
  }
  async function saveBudget(event) {
    event?.preventDefault();
    if (!loaded || loading || saving || roomUpdating) return false;
    const budget = refresh(); if (budget === null) return false;
    const snapshot = JSON.stringify(budget);
    if (snapshot === savedSnapshot) { message.textContent = "当前预算已经保存。"; return true; }
    saving = true; refresh(); message.textContent = "正在保存预算……";
    try {
      const result = await request("/api/budget", { method: "POST", headers: { "Content-Type": "application/json" }, body: snapshot });
      if (result.status !== "saved" || JSON.stringify(normalizeBudget(result.budget, furniture)) !== snapshot) {
        throw new Error("后端没有确认保存了本次填写的预算，请重试。");
      }
      savedSnapshot = snapshot;
      message.textContent = "预算保存成功，刷新后填写的金额会保留。";
      return true;
    } catch (error) {
      message.textContent = "未能确认预算保存成功：" + error.message + "当前填写仍在本页，可重试。";
      return false;
    } finally { saving = false; refresh(); }
  }
  form.addEventListener("submit", saveBudget);
  for (const input of [totalInput, ...priceInputs.values()]) input.addEventListener("input", () => {
    refresh(); message.textContent = "金额已更新，修改后请保存预算。";
  });
  retryButton.addEventListener("click", loadBudget);
  function lockForRoomUpdate() {
    if (loading || saving || roomUpdating) throw new Error("预算正在读取或保存，请稍候再修改房间。");
    if (loaded && (refresh() === null || JSON.stringify(collect()) !== savedSnapshot)) {
      throw new Error("预算还有未保存的修改，请先点击“保存预算”。");
    }
    roomUpdating = true; refresh();
    let released = false;
    return () => { if (!released) { roomUpdating = false; released = true; refresh(); } };
  }
  const ready = loadBudget();
  return { ready, loadBudget, saveBudget, lockForRoomUpdate };
}
