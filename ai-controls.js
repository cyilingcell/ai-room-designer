// 网页提交完整指令；通过现有家具控制器应用操作，不直接修改三维对象。
export function enableAIControls(furnitureControls) {
  const form = document.getElementById("ai-form");
  const input = document.getElementById("ai-instruction");
  const button = document.getElementById("ask-ai");
  const message = document.getElementById("ai-message");
  if (!form || !input || !button || !message) {
    throw new Error("未找到 AI 指令输入区，请先添加对应的 HTML。 ");
  }
  let requesting = false;

  async function submitInstruction(event) {
    event.preventDefault();
    if (requesting) return;
    const text = input.value.trim();
    if (!text || text.length > 1000) {
      message.textContent = "请输入 1～1000 个字符的完整调整指令。";
      return;
    }

    let locked = false;
    let timer;
    let timedOut = false;
    try {
      const context = furnitureControls.beginAIRequest();
      locked = true;
      requesting = true;
      input.disabled = button.disabled = true;
      button.textContent = "理解中……";
      message.textContent = "AI 正在理解指令……";
      const controller = new AbortController();
      timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, 60000);

      const response = await fetch("/api/design-command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, ...context }),
        signal: controller.signal,
      });
      let result = null;
      if ((response.headers.get("content-type") || "").includes("application/json")) {
        try { result = await response.json(); } catch { /* 由下方统一处理异常回复。 */ }
      }
      if (!response.ok) {
        const detail = typeof result?.detail === "string" ? result.detail : "";
        throw new Error(detail || `指令请求失败（HTTP ${response.status}），请确认已重启后端。`);
      }
      if (result?.kind === "reply" && result.command == null && typeof result.message === "string") {
        message.textContent = result.message;
      } else if (result?.kind === "command" && result.command) {
        const toolName = result.tool_name ?? "move_furniture";
        furnitureControls.applyAICommand(result.command, toolName);
        message.textContent = furnitureControls.hasUnsavedChanges()
          ? (toolName === "resize_furniture" ? "已按指令修改家具尺寸，点击“保存方案”保留调整。"
            : "已按指令调整家具，点击“保存方案”保留调整。")
          : "已应用指令，当前与上次保存的方案一致。";
      } else {
        throw new Error("后端没有返回有效的指令结果，请重试。 ");
      }
    } catch (error) {
      message.textContent = "本次 AI 调整未完成：" + (timedOut ? "请求超时，请稍后重试。" : error.message);
    } finally {
      clearTimeout(timer);
      if (locked) furnitureControls.endAIRequest();
      requesting = false;
      input.disabled = button.disabled = false;
      button.textContent = "让 AI 调整";
    }
  }

  form.addEventListener("submit", submitInstruction);
  return { submitInstruction };
}
