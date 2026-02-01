const chatArea = document.getElementById("chatArea");
const messageInput = document.getElementById("messageInput");
const sendButton = document.getElementById("sendButton");

function appendUserMessage(text) {
  const message = document.createElement("div");
  message.className = "message user";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;

  message.appendChild(bubble);
  chatArea.appendChild(message);
  chatArea.scrollTop = chatArea.scrollHeight;
}

// 简单的 Markdown 转 HTML 函数
function simpleMarkdownToHtml(text) {
  if (!text) return '';
  
  let html = text
    // 转义 HTML 特殊字符
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    // 标题 ### -> h3, ## -> h2, # -> h1
    .replace(/^### (.+)$/gm, '<h4>$1</h4>')
    .replace(/^## (.+)$/gm, '<h3>$1</h3>')
    .replace(/^# (.+)$/gm, '<h2>$1</h2>')
    // 粗体 **text** -> <strong>
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    // 斜体 *text* -> <em>
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    // 代码 `code` -> <code>
    .replace(/`(.+?)`/g, '<code>$1</code>')
    // 无序列表 - item -> <li>
    .replace(/^- (.+)$/gm, '<li>$1</li>')
    // 有序列表 1. item -> <li>
    .replace(/^\d+\. (.+)$/gm, '<li>$1</li>')
    // 换行
    .replace(/\n/g, '<br>');
  
  // 包裹连续的 <li> 为 <ul>
  html = html.replace(/(<li>.*?<\/li>)(<br>)?(<li>)/g, '$1$3');
  html = html.replace(/(<li>.*?<\/li>)+/g, '<ul>$&</ul>');
  
  // 清理多余的 <br>
  html = html.replace(/<br><br>/g, '<br>');
  html = html.replace(/<\/h[234]><br>/g, '</h$&>'.replace('<br>', ''));
  html = html.replace(/<\/ul><br>/g, '</ul>');
  
  return html;
}

function appendAssistantMessage(text, options = {}) {
  const message = document.createElement("div");
  message.className = "message assistant";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (options.bubbleClass) {
    bubble.classList.add(options.bubbleClass);
  }
  if (options.isHtml) {
    bubble.innerHTML = text;
  } else if (options.renderMarkdown !== false) {
    // 默认渲染 Markdown
    bubble.innerHTML = simpleMarkdownToHtml(text);
  } else {
    bubble.textContent = text;
  }

  message.appendChild(bubble);
  chatArea.appendChild(message);
  chatArea.scrollTop = chatArea.scrollHeight;
  return { message, bubble };
}

// 支持 SSE 或流式更新（模拟）
// 注意：真正的后端执行是串行且可能耗时的，当前后端实现是一次性返回
// 为了模拟“一个个点亮”，我们在前端用定时器依次勾选
// 若要真实反映后端进度，需要后端改为 WebSocket 或 SSE，目前我们先优化这个模拟动画
// 让它看起来更像“真的在执行”，而不是“瞬间完成”

function renderTodoList(bubble, todos) {
  const listItems = todos
    .map(
      (todo, index) =>
        `<li class="todo-item" id="todo-${index}">
          <span class="todo-check">○</span>
          <span class="todo-text">${todo.task}</span>
          <div class="todo-loading" style="display:none; margin-left:8px; font-size:12px; color:#999;">执行中...</div>
        </li>`
    )
    .join("");

  bubble.innerHTML = `
    <div class="todo-title">任务清单</div>
    <ul class="todo-list">${listItems}</ul>
    <div class="todo-status" id="global-status">准备执行...</div>
  `;
}

function animateTodos(bubble, total) {
  const status = bubble.querySelector("#global-status");
  let index = 0;

  // 初始状态
  if(status) status.textContent = "正在执行任务 1...";
  
  // 模拟第一个任务开始loading
  const firstItem = bubble.querySelector(`#todo-0`);
  if(firstItem) {
      firstItem.querySelector(".todo-loading").style.display = "inline";
  }

  const timer = setInterval(() => {
    // 每次循环代表一个任务完成了

    // 1. 标记当前任务完成
    const currentItem = bubble.querySelector(`#todo-${index}`);
    if (currentItem) {
      currentItem.classList.add("done");
      currentItem.querySelector(".todo-check").textContent = "✓";
      currentItem.querySelector(".todo-loading").style.display = "none";
    }

    // 2. 准备下一个任务
    index += 1;
    
    if (index >= total) {
      if (status) status.textContent = "所有任务执行完成 ✅";
      clearInterval(timer);
      return;
    }

    const nextItem = bubble.querySelector(`#todo-${index}`);
    if(nextItem) {
        nextItem.querySelector(".todo-loading").style.display = "inline";
        if (status) status.textContent = `正在执行任务 ${index + 1}...`;
    }

    chatArea.scrollTop = chatArea.scrollHeight;
  }, 1500); // 增加间隔时间到 1.5s，看起来更真实
}

// 核心修改：改为 fetch 读取 stream（处理 SSE 格式）
// 因为后端是 POST 请求返回 event-stream，标准 EventSource 只支持 GET
// 所以我们需要用 fetch + ReadableStream 来解析

async function handleSend() {
  const text = messageInput.value.trim();
  if (!text) return;

  // 1. 显示用户消息
  appendUserMessage(text);
  messageInput.value = "";
  
  // 显示规划中 Bubble（初始状态）
  let currentBubbleObj = appendAssistantMessage("正在规划任务...", { bubbleClass: "planning" });
  let todoListRendered = false;

  try {
    const response = await fetch('http://127.0.0.1:8000/api/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ message: text })
    });

    if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);

    // 读取流
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      
      buffer += decoder.decode(value, { stream: true });
      
      // 解析 SSE 格式 (data: {...}\n\n)
      // 简单处理：按 \n\n 分割事件
      const parts = buffer.split("\n\n");
      buffer = parts.pop(); // 保留最后一个不完整的块

      for (const part of parts) {
        if (!part.trim()) continue;
        
        // 提取 event 和 data
        const lines = part.split("\n");
        let eventType = null;
        let eventData = null;
        
        for (const line of lines) {
          if (line.startsWith("event: ")) eventType = line.substring(7).trim();
          if (line.startsWith("data: ")) eventData = JSON.parse(line.substring(6));
        }

        if (eventType && eventData) {
            handleStreamEvent(eventType, eventData, currentBubbleObj);
        }
      }
    }

  } catch (error) {
    console.error('Error:', error);
    if (currentBubbleObj && currentBubbleObj.bubble) {
      currentBubbleObj.bubble.textContent += "\n⚠️ 连接中断或出错。";
    }
  }
  
  messageInput.focus();
}

// 处理后端推过来的各种事件
function handleStreamEvent(type, data, bubbleObj) {
    const bubble = bubbleObj.bubble;

    if (type === "step_planner") {
        if (data.status === "thinking") {
            bubble.textContent = "正在思考任务拆解...";
        } else if (data.status === "done") {
            // Planner 完成，等待 Executor
            bubble.textContent = "任务拆解完成，正在生成执行清单...";
        }
    }
    
    else if (type === "step_todo_list") {
        // 收到 Todo 列表，渲染 UI
        renderTodoList(bubble, data.todos);
    }
    
    else if (type === "step_execution") {
        // 更新某个任务的状态
        const { index, status } = data;
        const item = bubble.querySelector(`#todo-${index}`);
        if (!item) return;

        if (status === "running") {
            item.querySelector(".todo-loading").style.display = "inline";
            const globalStatus = bubble.querySelector("#global-status");
            if(globalStatus) globalStatus.textContent = `正在执行任务 ${index + 1}/${bubble.querySelectorAll('.todo-item').length}...`;
        } else if (status === "completed") {
            item.classList.add("done");
            item.querySelector(".todo-check").textContent = "✓";
            item.querySelector(".todo-loading").style.display = "none";
        }
        chatArea.scrollTop = chatArea.scrollHeight;
    }
    
    else if (type === "step_summarizer") {
        // Summarizer 汇总阶段
        const globalStatus = bubble.querySelector("#global-status");
        if (data.status === "thinking") {
            if(globalStatus) globalStatus.textContent = "任务执行完成，正在汇总结果...";
        } else if (data.status === "done") {
            if(globalStatus) globalStatus.textContent = "汇总完成，正在校验优化...";
        }
        chatArea.scrollTop = chatArea.scrollHeight;
    }
    
    else if (type === "step_verifier") {
        // Verifier 校验阶段
        const globalStatus = bubble.querySelector("#global-status");
        if (data.status === "thinking") {
            if(globalStatus) globalStatus.textContent = "正在校验并优化回答...";
        } else if (data.status === "done") {
            if(globalStatus) globalStatus.textContent = "校验完成 ✅";
        }
        chatArea.scrollTop = chatArea.scrollHeight;
    }
    
    else if (type === "step_final_answer") {
        // 全部完成，显示最终总结
        const globalStatus = bubble.querySelector("#global-status");
        if(globalStatus) globalStatus.textContent = "全部完成 ✅";
        
        // 追加一个新气泡显示最终回复
        appendAssistantMessage(data.reply);
    }
    
    else if (type === "error") {
        bubble.textContent = `出错: ${data.message}`;
    }
}

// 移除旧的 animateTodos，因为不再需要前端假动画
// renderTodoList 保持基本不变（除了 id 逻辑确认匹配）


sendButton.addEventListener("click", handleSend);

messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    handleSend();
  }
});
