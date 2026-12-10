const DOMAINS = { layout: "布局与使用空间", handover: "精装房交付资料", style: "风格与材质搭配", furniture: "家具选型资料", cases: "相似房间案例" };
const EXAMPLES = {
  layout: "当前衣柜的柜门能否开启，还缺哪些参数？",
  handover: "我家的地板是什么材料，如何保养？",
  style: "已有浅木地板，希望温暖简单，卧室怎么搭配？",
  furniture: "MALM书桌尺寸是多少，椅子能否拉出？",
  cases: "有没有4.2米乘4.8米、左门右窗的主卧案例？"
};

async function api(path, body, method) {
  const response = await fetch("/api/knowledge" + path, { cache: "no-store",
    method: method || (body ? "POST" : "GET"),
    headers: body ? { "Content-Type": "application/json" } : {},
    ...(body ? { body: JSON.stringify(body) } : {}) });
  let result;
  try { result = await response.json(); } catch { throw new Error("后端没有返回可读取的结果。"); }
  if (!response.ok) {
    const detail = result.detail;
    throw new Error(typeof detail === "string" ? detail : "输入格式不正确，请检查必填字段、单位与结构化数据。");
  }
  return result;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function link(parent, label, url) {
  if (!url) return;
  const parsed = new URL(url, window.location.origin);
  if (!["http:", "https:"].includes(parsed.protocol)) return;
  const a = element("a", label); a.href = parsed.href;
  a.target = "_blank"; a.rel = "noopener noreferrer"; parent.append(a);
}
function card(parent, title) {
  const node = element("article", undefined, "knowledge-card");
  node.append(element("h3", title)); parent.append(node); return node;
}
function options(all = false) {
  return (all ? '<option value="">全部知识域</option>' : "") +
    Object.entries(DOMAINS).map(([key, label]) => `<option value="${key}">${label}</option>`).join("");
}

export function enableKnowledgeControls({ room, furniture, furnitureControls }) {
  const panel = document.getElementById("knowledge-panel");
  if (!panel) return;
  panel.className = "knowledge-panel";
  // 这里只包含工程静态模板；资料和模型返回内容统一使用 textContent。
  panel.innerHTML = `
    <h2>设计资料助手</h2>
    <p>查依据、核对规格，再结合房间试算。公共资料与当前项目资料一起检索，只有已审核内容参与回答。</p>
    <form id="knowledge-ask">
      <div class="knowledge-row"><label>知识域<select name="domain">${options(true)}</select></label>
        <label class="knowledge-checkbox"><input name="use_ai" type="checkbox">让 DeepSeek 选择证据（需本次服务已输入密钥）</label></div>
      <p class="knowledge-help">默认仅在本机检索。勾选 DeepSeek 后，问题与检索到的片段会发给 DeepSeek，可能包含你的私有资料。</p>
      <label>你的问题<textarea name="question" maxlength="1000" required placeholder="例如：当前衣柜的柜门能否开启，还缺哪些参数？"></textarea></label>
      <div class="knowledge-row"><button type="submit">查资料与依据</button><button type="button" id="knowledge-example">填入示例问题</button></div>
    </form>
    <p id="knowledge-status" class="knowledge-status" role="status" aria-live="polite"></p>
    <div id="knowledge-answer"></div>
    <details><summary>检查家具使用面的活动空间</summary>
      <p class="knowledge-help">使用当前网页家具位置。正面指模型局部 +Z；实际柜门或椅子可能在其他侧。距离需来自实际说明或你的需求。</p>
      <form id="knowledge-space"><div class="knowledge-row">
        <label>家具<select name="furniture_id"></select></label>
        <label>使用面<select name="side"><option value="front">正面（局部 +Z）</option><option value="back">背面（局部 −Z）</option><option value="left">左侧（局部 −X）</option><option value="right">右侧（局部 +X）</option></select></label>
        <label>需要距离（米）<input name="required_m" type="number" min="0.001" max="10" step="any" required></label>
      </div><label>距离依据<input name="basis" maxlength="500" required placeholder="如：说明书第几页；或注明是自己的使用需求"></label>
      <button type="submit">计算并查看俯视示意</button></form><div id="knowledge-space-result" role="status"></div>
    </details>
    <details><summary>按结构化规格筛选家具</summary>
      <p class="knowledge-help">按已保存方案试算替换同类家具，不改当前模型和手工价格。先保存调整可获得最新结果。</p>
      <form id="knowledge-products"><div class="knowledge-row">
      <label>类型<select name="type"><option value="">全部</option><option value="bed">床</option><option value="wardrobe">衣柜</option><option value="desk">书桌</option></select></label>
      <label>最大宽度（米）<input name="max_width_m" type="number" min="0.001" max="50" step="any"></label>
      <label>最大进深（米）<input name="max_depth_m" type="number" min="0.001" max="50" step="any"></label>
      <label>最大高度（米）<input name="max_height_m" type="number" min="0.001" max="10" step="any"></label>
      </div><button type="submit">筛选与试算</button></form><div id="knowledge-product-results" role="status"></div>
    </details>
    <details><summary>相似房间案例与迁移检查</summary>
      <p class="knowledge-help">按已保存房间排序，再重算案例家具。案例不会替换当前清单；模拟与现场反馈分别标注。</p>
      <button id="knowledge-cases" type="button">查找相似案例</button><div id="knowledge-case-results" role="status"></div>
    </details>
    <details id="knowledge-library"><summary>我的资料：导入、审核与版本</summary>
      <p class="knowledge-help">支持粘贴文字或读取 UTF-8 TXT / Markdown / 本项目 JSON。PDF 请先提取为文字；扫描件需要 OCR。导入后核对来源与适用条件，再审核用于检索。</p>
      <p class="knowledge-help">这里的审核表示已核对资料来源与适用范围，不代表已经完成专业设计复核。</p>
      <div class="knowledge-row"><label>从文件读取<input id="knowledge-file" type="file" accept=".txt,.md,.json"></label>
        <button id="knowledge-demo" type="button">填入模拟交付资料</button></div>
      <form id="knowledge-import"><div class="knowledge-row">
        <label>标题<input name="title" maxlength="200" required></label><label>知识域<select name="domain">${options()}</select></label></div>
        <label>来源与原文位置<input name="source" maxlength="500" required placeholder="交付说明文件名、章节或页码"></label>
        <div class="knowledge-row"><label>来源链接（可选）<input name="source_url" type="url" maxlength="1800"></label>
        <label>版本／日期<input name="source_date" maxlength="80" required placeholder="未知请填写未知，不推测日期"></label></div>
        <label>适用条件<input name="applicable_to" maxlength="1000" required placeholder="楼栋／房号／型号／配置／模拟或真实"></label>
        <label>资料使用范围<input name="usage_rights" maxlength="500" required placeholder="如：本人持有，仅本机项目使用"></label>
        <label>正文<textarea name="text" maxlength="80000" required rows="7"></textarea></label>
        <details><summary>可选：结构化家具或案例 JSON</summary><label>仅填写 product / case 两个字段<textarea name="structured" placeholder='{"product": null, "case": null}'></textarea></label>
        <p class="knowledge-help">字段示例见项目 RAG_GUIDE.md，尺寸统一为米。模拟案例不能标为真人反馈。</p></details>
        <p id="knowledge-editing" class="knowledge-help">新资料将保存为当前项目私有草稿。</p>
        <div class="knowledge-row"><button type="submit">保存资料草稿</button><button id="knowledge-new" type="button">开始新资料</button></div>
      </form>
      <p id="knowledge-library-status" class="knowledge-status" role="status"></p>
      <button id="knowledge-refresh" type="button">刷新资料列表</button><div id="knowledge-documents"></div>
    </details>`;

  const askForm = panel.querySelector("#knowledge-ask"), importForm = panel.querySelector("#knowledge-import");
  const spaceForm = panel.querySelector("#knowledge-space");
  const status = panel.querySelector("#knowledge-status"), libraryStatus = panel.querySelector("#knowledge-library-status");
  let editing = null, lastSnapshot = null, requestSequence = 0;
  const planSnapshot = () => JSON.stringify({ room, furniture });
  const formValue = (form, key) => form.elements.namedItem(key).value.trim();
  const setValue = (form, key, value) => { form.elements.namedItem(key).value = value ?? ""; };
  const snapshotBody = () => ({ expected_room: structuredClone(room), furniture: structuredClone(furniture) });

  function fillDocument(doc, record = null) {
    for (const field of ["title", "domain", "source", "source_url", "source_date", "applicable_to", "usage_rights", "text"]) setValue(importForm, field, doc[field]);
    setValue(importForm, "structured", doc.product || doc.case ? JSON.stringify({ product: doc.product ?? null, case: doc.case ?? null }, null, 2) : "");
    editing = record && record.visibility === "private" ? record : null;
    panel.querySelector("#knowledge-editing").textContent = editing ? `正在编辑版本 ${editing.revision}；保存后重新审核，旧版保留。` : "新资料将保存为当前项目私有草稿。";
  }
  panel.querySelector("#knowledge-new").onclick = () => { importForm.reset(); editing = null; panel.querySelector("#knowledge-editing").textContent = "新资料将保存为当前项目私有草稿。"; };
  panel.querySelector("#knowledge-example").onclick = () => { setValue(askForm, "question", EXAMPLES[formValue(askForm, "domain") || "layout"]); };
  askForm.elements.domain.onchange = () => { setValue(askForm, "question", EXAMPLES[formValue(askForm, "domain") || "layout"]); };

  askForm.onsubmit = async event => {
    event.preventDefault(); const sequence = ++requestSequence, before = planSnapshot();
    const button = askForm.querySelector('[type="submit"]'); button.disabled = true;
    status.textContent = "正在检索已审核资料……"; const answer = panel.querySelector("#knowledge-answer"); answer.replaceChildren();
    try {
      const result = await api("/ask", { ...snapshotBody(), question: formValue(askForm, "question"),
        domain: formValue(askForm, "domain") || null, use_ai: askForm.elements.use_ai.checked });
      if (sequence !== requestSequence) return;
      if (before !== planSnapshot()) { status.textContent = "查询期间方案已改变，请重新查询。"; return; }
      lastSnapshot = before;
      status.textContent = (result.status === "insufficient_evidence" ? "依据不足。" : "找到相关资料。") + result.notice;
      for (const item of result.evidence) {
        const source = result.sources.find(s => s.citation_id === item.citation_id);
        if (!source) continue;
        const node = card(answer, source.title);
        node.append(element("blockquote", item.quote));
        node.append(element("p", `${DOMAINS[source.domain]} · ${source.visibility === "public" ? "公共" : "当前项目私有"} · 版本 ${source.revision} · 第 ${source.line}–${source.end_line} 行 · 字符 ${source.start}–${source.end}`, "knowledge-help"));
        node.append(element("p", "适用条件：" + source.applicable_to, "knowledge-help"));
        node.append(element("p", source.source + "；" + source.source_date, "knowledge-help"));
        link(node, "查看外部来源", source.source_url);
        const original = element("button", "查看入库原文"); original.type = "button";
        original.onclick = async () => {
          try {
            const history = await api(`/documents/${encodeURIComponent(source.document_id)}/history`);
            const record = history.items.find(r => r.revision === source.revision);
            if (!record) throw new Error("引用版本已不可读取。");
            let details = node.querySelector("details");
            if (!details) { details = element("details"); details.append(element("summary", `入库原文 v${source.revision}`), element("blockquote", record.document.text)); node.append(details); }
            details.open = true;
          } catch (error) { status.textContent = error.message; }
        };
        node.append(original);
      }
      for (const missing of result.missing) answer.append(element("p", missing, "knowledge-warning"));
      answer.append(element("p", result.limitations, "knowledge-help"));
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  };

  spaceForm.onsubmit = async event => {
    event.preventDefault(); const target = panel.querySelector("#knowledge-space-result"); target.textContent = "正在计算……";
    const before = planSnapshot(), button = spaceForm.querySelector("button"); button.disabled = true;
    try {
      const result = await api("/space-check", { ...snapshotBody(), furniture_id: formValue(spaceForm, "furniture_id"),
        side: formValue(spaceForm, "side"), required_m: Number(formValue(spaceForm, "required_m")), basis: formValue(spaceForm, "basis") });
      if (before !== planSnapshot()) throw new Error("计算期间方案已改变，请重新检查。");
      lastSnapshot = before; target.replaceChildren();
      target.append(element("p", result.status === "clear" ? "指定矩形区域未发现阻挡。" : "活动区域受阻：" + result.obstacles.join("、")));
      target.append(element("p", `距离 ${result.required_m} 米；依据：${result.basis}`));
      drawMap(target, room, furniture, result.zone, result.status);
      for (const note of result.limitations) target.append(element("p", note, "knowledge-help"));
    } catch (error) { target.textContent = error.message; }
    finally { button.disabled = false; }
  };

  panel.querySelector("#knowledge-products").onsubmit = async event => {
    event.preventDefault(); const form = event.currentTarget, target = panel.querySelector("#knowledge-product-results");
    target.textContent = "正在筛选与试算……"; const body = { type: formValue(form, "type") || null };
    for (const field of ["max_width_m", "max_depth_m", "max_height_m"]) body[field] = formValue(form, field) ? Number(formValue(form, field)) : null;
    try {
      const result = await api("/products", body); target.replaceChildren(element("p", result.basis, "knowledge-help"));
      for (const item of result.items) {
        const node = card(target, item.title);
        node.append(element("p", `${item.spec.width_m} × ${item.spec.depth_m} × ${item.spec.height_m} 米（外部宽×深×高）`));
        node.append(element("p", item.status === "candidate" ? "找到基础规则可用位置，仍需核对安装与使用条件。" : "已排除：" + item.reasons.join("；")));
        node.append(element("p", item.spec.configuration + " " + item.applicable_to, "knowledge-help"));
        node.append(element("p", item.note, "knowledge-help")); link(node, "厂商规格来源", item.source_url);
      }
      if (!result.items.length) target.append(element("p", "尚无已审核的对应规格卡。可在资料中导入结构化 product 字段。"));
    } catch (error) { target.textContent = error.message; }
  };
  panel.querySelector("#knowledge-cases").onclick = async event => {
    const button = event.currentTarget, target = panel.querySelector("#knowledge-case-results"); button.disabled = true; target.textContent = "正在匹配与重算……";
    try {
      const result = await api("/cases"); target.replaceChildren(element("p", result.basis, "knowledge-help"));
      for (const item of result.items) {
        const node = card(target, item.title);
        node.append(element("p", `${item.simulated ? "模拟案例" : "真实案例（导入者标注）"} · ${item.feedback} · 排序距离 ${item.distance}`));
        node.append(element("p", "当前房间迁移检查：" + item.message));
        node.append(element("p", [...item.unknown, item.note].join("；"), "knowledge-help"));
      }
      if (!result.items.length) target.append(element("p", "尚无已审核案例。"));
    } catch (error) { target.textContent = error.message; }
    finally { button.disabled = false; }
  };

  importForm.onsubmit = async event => {
    event.preventDefault(); const button = importForm.querySelector('[type="submit"]'); button.disabled = true;
    try {
      const document = {};
      for (const key of ["title", "domain", "source", "source_date", "applicable_to", "usage_rights"]) document[key] = formValue(importForm, key);
      document.text = importForm.elements.text.value; // 保留原始换行与字符位置。
      document.source_url = formValue(importForm, "source_url") || null;
      const structured = formValue(importForm, "structured") ? JSON.parse(formValue(importForm, "structured")) : {};
      if (!structured || Array.isArray(structured) || Object.keys(structured).some(k => !["product", "case"].includes(k))) throw new Error("结构化部分只接受 product 和 case 字段。");
      Object.assign(document, structured);
      const result = editing ? await api(`/documents/${editing.id}`, { expected_revision: editing.revision, document }, "PUT") : await api("/documents", document);
      // 新建返回包装记录；更新返回记录。
      const record = result.document?.id ? result.document : result;
      fillDocument(record.document, record);
      lastSnapshot = null;
      panel.querySelector("#knowledge-answer").replaceChildren();
      status.textContent = "资料已保存，请重新查询以使用最新审核版本。";
      libraryStatus.textContent = result.created === false ? "资料内容已存在，未重复导入。" : "草稿已保存。请核对原文，再在下方审核用于检索。";
      await refresh();
    } catch (error) { libraryStatus.textContent = error.message; }
    finally { button.disabled = false; }
  };

  panel.querySelector("#knowledge-file").onchange = async event => {
    try {
      const file = event.target.files[0]; if (!file) return;
      if (file.size > 1024 * 1024) throw new Error("请选择1 MB以内的文字或JSON文件。");
      if (!/\.(txt|md|json)$/i.test(file.name)) throw new Error("仅支持 TXT、Markdown 或本项目 JSON；PDF需先提取文字。");
      const text = await file.text();
      if (/\.json$/i.test(file.name)) { const parsed = JSON.parse(text); fillDocument(parsed.document || parsed); }
      else { setValue(importForm, "text", text); setValue(importForm, "source", file.name); setValue(importForm, "title", file.name); }
      libraryStatus.textContent = "已读取到表单，尚未保存。请补充来源、日期与适用条件。";
    } catch (error) { libraryStatus.textContent = error.message; }
  };
  panel.querySelector("#knowledge-demo").onclick = () => {
    fillDocument({ title: "【模拟】交付说明测试卡", domain: "handover", source: "项目自建虚构资料；非真实交付文件", source_date: "模拟，无真实交付日期", applicable_to: "仅演示导入检索，不代表用户房子的材料或维护要求", usage_rights: "项目自建模拟文字", text: "【虚构测试，不能用于实际维护】演示房间地板编号为 DEMO-FLOOR-X。\n该编号完全虚构，仅用于验证：导入草稿 → 核对 → 审核 → 查询地板编号。\n真实地板品牌、材质和保养方法仍需用户提供交付文件。" });
    libraryStatus.textContent = "已填入明确标注的虚构示例；保存并审核后可查询 DEMO-FLOOR-X。";
  };

  async function refresh() {
    const result = await api("/documents"), target = panel.querySelector("#knowledge-documents"); target.replaceChildren();
    target.append(element("p", `${result.retrieval}。${result.scope}。`, "knowledge-help"));
    for (const record of result.items) {
      const doc = record.document, node = card(target, doc.title);
      const labels = { draft: "草稿，不参与检索", reviewed: "已审核，可检索", archived: "已归档，不参与检索" };
      node.append(element("p", `${DOMAINS[doc.domain]} · ${record.visibility === "public" ? "公共只读" : "当前项目私有"} · v${record.revision} · ${labels[record.status]}`));
      node.append(element("p", doc.applicable_to, "knowledge-help"));
      const raw = element("details"); raw.append(element("summary", "查看原文与审核记录"), element("blockquote", doc.text), element("p", doc.source + "；" + doc.source_date), element("p", "使用范围：" + doc.usage_rights), element("p", "审核备注：" + record.review_note)); node.append(raw);
      link(raw, "来源链接", doc.source_url);
      const edit = element("button", record.visibility === "public" ? "复制为私有草稿" : "载入编辑"); edit.type = "button";
      edit.onclick = () => { fillDocument(doc, record); importForm.scrollIntoView({ behavior: "smooth", block: "start" }); }; node.append(edit);
      const history = element("button", "版本记录"); history.type = "button";
      history.onclick = async () => { try { const result = await api(`/documents/${record.id}/history`); raw.append(element("p", result.items.map(r => `v${r.revision} ${r.updated} ${r.status}：${r.review_note}`).join("\n"))); raw.open = true; } catch (error) { libraryStatus.textContent = error.message; } }; node.append(history);
      if (record.visibility === "public") continue;
      const note = element("input"); note.placeholder = "审核／归档备注（需填写）"; note.maxLength = 1000; note.setAttribute("aria-label", doc.title + "的审核备注"); node.append(note);
      for (const [next, label] of [["reviewed", "已核对来源与条件，用于检索"], ["draft", "退回草稿"], ["archived", "归档资料"]]) {
        if (next === record.status) continue;
        const action = element("button", label); action.type = "button";
        action.onclick = async () => {
          if (!note.value.trim()) { libraryStatus.textContent = "请填写核对了什么，或退回／归档原因。"; note.focus(); return; }
          action.disabled = true;
          try { await api(`/documents/${record.id}/review`, { expected_revision: record.revision, status: next, note: note.value.trim() }); lastSnapshot = null; panel.querySelector("#knowledge-answer").replaceChildren(); status.textContent = "资料状态已变化，请重新查询。"; await refresh(); libraryStatus.textContent = "资料状态已更新，历史版本保留。"; }
          catch (error) { libraryStatus.textContent = error.message; }
          finally { action.disabled = false; }
        }; node.append(action);
      }
    }
  }
  panel.querySelector("#knowledge-refresh").onclick = () => refresh().catch(error => { libraryStatus.textContent = error.message; });
  furnitureControls.subscribeState(({ busy, selected }) => {
    const select = spaceForm.elements.furniture_id, previous = select.value;
    select.replaceChildren();
    for (const item of furniture) { const option = element("option", item.name); option.value = item.id; select.append(option); }
    select.value = furniture.some(f => f.id === previous) ? previous : (selected?.id || furniture[0]?.id || "");
    spaceForm.querySelector("button").disabled = busy || !furniture.length;
    if (lastSnapshot && lastSnapshot !== planSnapshot()) { status.textContent = "方案已改变，先前资料与活动空间结果需要重新查询。"; panel.querySelector("#knowledge-answer").replaceChildren(); panel.querySelector("#knowledge-space-result").replaceChildren(); lastSnapshot = null; }
  });
  refresh().catch(error => { libraryStatus.textContent = "资料库读取失败：" + error.message; });
}

function drawMap(target, room, furniture, zone, status) {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  const padding = .6;
  svg.setAttribute("viewBox", `${-room.width_m / 2 - padding} ${-room.depth_m / 2 - padding} ${room.width_m + 2 * padding} ${room.depth_m + 2 * padding}`);
  svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "活动区域俯视示意：上A后墙，下C前墙，家具灰绿，检查区域蓝色或橙色"); svg.classList.add("knowledge-map");
  function rectangle(item, color, opacity = 1) {
    const rect = document.createElementNS(ns, "rect");
    for (const [key, value] of Object.entries({ x: -item.width_m / 2, y: -item.depth_m / 2, width: item.width_m, height: item.depth_m, fill: color, opacity, stroke: "#42624d", "stroke-width": .015, transform: `translate(${item.x_m || 0} ${item.z_m || 0}) rotate(${-item.rotation_deg || 0})` })) rect.setAttribute(key, value);
    svg.append(rect);
  }
  rectangle({ width_m: room.width_m, depth_m: room.depth_m }, "#fff");
  for (const item of furniture) rectangle(item, "#9db3a2");
  rectangle(zone, status === "clear" ? "#64b0d4" : "#f0a04d", .7);
  for (const [label, x, z] of [["A 后墙", 0, -room.depth_m / 2 - .15], ["C 前墙", 0, room.depth_m / 2 + .3]]) {
    const text = document.createElementNS(ns, "text"); text.textContent = label; text.setAttribute("x", x); text.setAttribute("y", z); text.setAttribute("font-size", ".18"); text.setAttribute("text-anchor", "middle"); svg.append(text);
  }
  target.append(svg);
}
