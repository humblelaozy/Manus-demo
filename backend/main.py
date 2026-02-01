import uvicorn
import os
import json
import re
import asyncio
from fastapi import FastAPI
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from openai import OpenAI
from prompts import get_planner_prompt, get_executor_prompt, get_summarizer_prompt, get_verifier_prompt
from tools import TOOL_FUNCTIONS

# 加载环境变量
current_dir = os.path.dirname(os.path.abspath(__file__))
env_path = os.path.join(current_dir, ".env")
api_key = None
try:
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("DEEPSEEK_API_KEY="):
                api_key = line.split("=", 1)[1].strip()
                if api_key.startswith(('"', "'")) and api_key.endswith(('"', "'")):
                    api_key = api_key[1:-1]
                break
except Exception:
    pass

if api_key:
    os.environ["DEEPSEEK_API_KEY"] = api_key

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ChatRequest(BaseModel):
    message: str

client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com"
)

def extract_planner_tasks(planner_text: str):
    tasks = []
    for line in planner_text.splitlines():
        match = re.match(r"^\s*\d+\.\s*子任务[:：]?\s*(.+)$", line.strip())
        if match:
            tasks.append(match.group(1).strip())
    if not tasks:
        for line in planner_text.splitlines():
            if "子任务" in line:
                parts = line.split("子任务", 1)
                task = parts[-1].lstrip("：: ").strip()
                if task:
                    tasks.append(task)
    return tasks

def extract_executor_json(executor_text: str):
    try:
        start = executor_text.find("{")
        end = executor_text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        json_text = executor_text[start:end + 1]
        return json.loads(json_text)
    except Exception:
        return None

def build_fallback_executor(tasks):
    todos = []
    for task in tasks:
        if "搜索" in task or "查询" in task:
            query = re.sub(r"^(搜索并整理|搜索|查询)\s*", "", task).strip() or task
            todos.append({"task": task, "tool": "web_search", "params": {"query": query}})
        else:
            todos.append({"task": task, "tool": "none", "params": {}})
    return {"todos": todos}


def format_search_result(result):
    """
    将搜索工具返回的 JSON 结果转换成可读文本
    """
    if isinstance(result, dict):
        if "info" in result:
            return result["info"]
        if "error" in result:
            return f"执行出错: {result['error']}"
        return str(result)
    
    if isinstance(result, list):
        if not result:
            return "无搜索结果"
        
        lines = []
        for i, item in enumerate(result, 1):
            if isinstance(item, dict):
                title = item.get("title", "无标题")
                url = item.get("url", "")
                snippet = item.get("snippet", "")
                
                if title == "搜索失败" or title == "无结果" or title == "未解析到结果":
                    lines.append(f"  - {title}: {snippet}")
                else:
                    line = f"  {i}. {title}"
                    if snippet:
                        line += f"\n     摘要: {snippet}"
                    if url:
                        line += f"\n     链接: {url}"
                    lines.append(line)
            else:
                lines.append(f"  {i}. {item}")
        
        return "\n".join(lines)
    
    return str(result)

async def process_chat_stream(user_message: str):
    """
    生成器函数，逐步通过 SSE 格式推送事件给前端
    事件类型:
    - event: step_planner (输出 Planner 思考/结果)
    - event: step_todo_list (输出 Executor 拆解出的 Todo 列表)
    - event: step_execution (输出单个任务执行状态)
    - event: step_final_answer (输出最终汇总结果)
    - event: error
    """
    try:
        # 1. Planner 阶段
        # -------------------------------------------------
        yield f"event: step_planner\ndata: {json.dumps({'status': 'thinking'})}\n\n"
        
        planner_instruction = get_planner_prompt()
        planner_response = client.chat.completions.create(
            model="deepseek-reasoner",
            messages=[
                {"role": "system", "content": planner_instruction},
                {"role": "user", "content": user_message}
            ]
        )
        planner_text = planner_response.choices[0].message.content
        planner_tasks = extract_planner_tasks(planner_text)
        
        yield f"event: step_planner\ndata: {json.dumps({'status': 'done', 'content': planner_text})}\n\n"

        # 2. Executor 规划阶段 (拆解为 Todo)
        # -------------------------------------------------
        executor_instruction = get_executor_prompt()
        executor_input = (
            f"用户问题: {user_message}\n\n"
            f"Planner 子任务列表:\n" +
            "\n".join([f"{idx + 1}. {task}" for idx, task in enumerate(planner_tasks)])
        )
        executor_response = client.chat.completions.create(
            model="deepseek-reasoner",
            messages=[
                {"role": "system", "content": executor_instruction},
                {"role": "user", "content": executor_input}
            ]
        )
        executor_text = executor_response.choices[0].message.content
        executor_json = extract_executor_json(executor_text)
        if not executor_json:
            executor_json = build_fallback_executor(planner_tasks)
        
        todos = executor_json.get("todos", [])
        
        # 推送任务列表给前端（前端此时渲染出列表，全未勾选）
        yield f"event: step_todo_list\ndata: {json.dumps({'todos': todos})}\n\n"

        # 3. 逐个执行阶段 (真实执行工具)
        # -------------------------------------------------
        final_results = []
        
        for idx, todo in enumerate(todos):
            tool_name = todo.get("tool", "none")
            params = todo.get("params", {}) if isinstance(todo.get("params", {}), dict) else {}
            
            # 通知前端：第 idx 个任务开始执行
            yield f"event: step_execution\ndata: {json.dumps({'index': idx, 'status': 'running'})}\n\n"
            
            # --- 工具执行逻辑 ---
            if tool_name in TOOL_FUNCTIONS:
                tool_fn = TOOL_FUNCTIONS[tool_name]
                try:
                    result = await asyncio.to_thread(tool_fn, **params)
                except Exception as e:
                    result = {"error": str(e)}
            else:
                result = {"info": "无需工具执行"}
            
            final_results.append(result)
            
            # 通知前端：第 idx 个任务完成
            yield f"event: step_execution\ndata: {json.dumps({'index': idx, 'status': 'completed', 'result': result})}\n\n"

        # 4. Summarizer 汇总阶段
        # -------------------------------------------------
        yield f"event: step_summarizer\ndata: {json.dumps({'status': 'thinking'})}\n\n"
        
        # 构建 Summarizer 输入
        summarizer_input_parts = [
            f"用户原始问题: {user_message}",
            "",
            "子任务执行结果:"
        ]
        for idx, (todo, result) in enumerate(zip(todos, final_results)):
            summarizer_input_parts.append(f"\n--- 子任务 {idx + 1}: {todo.get('task', '')} ---")
            formatted_result = format_search_result(result)
            summarizer_input_parts.append(f"执行结果:\n{formatted_result}")
        
        summarizer_input = "\n".join(summarizer_input_parts)
        
        # 【日志】打印 Summarizer 输入，验证 executor 结果是否传入
        print("\n" + "=" * 60)
        print("【Summarizer 输入】")
        print("=" * 60)
        print(summarizer_input)
        print("=" * 60 + "\n")
        
        summarizer_response = client.chat.completions.create(
            model="deepseek-reasoner",
            messages=[
                {"role": "system", "content": get_summarizer_prompt()},
                {"role": "user", "content": summarizer_input}
            ]
        )
        summarizer_answer = summarizer_response.choices[0].message.content
        
        yield f"event: step_summarizer\ndata: {json.dumps({'status': 'done', 'content': summarizer_answer})}\n\n"

        # 5. Verifier 校验优化阶段
        # -------------------------------------------------
        yield f"event: step_verifier\ndata: {json.dumps({'status': 'thinking'})}\n\n"
        
        verifier_input = f"""用户原始问题: {user_message}

Summarizer 生成的回答:
{summarizer_answer}

请校验并优化上述回答。"""
        
        verifier_response = client.chat.completions.create(
            model="deepseek-reasoner",
            messages=[
                {"role": "system", "content": get_verifier_prompt()},
                {"role": "user", "content": verifier_input}
            ]
        )
        verified_answer = verifier_response.choices[0].message.content
        
        # 【日志】打印 Verifier 输出
        print("\n" + "=" * 60)
        print("【Verifier 输出】")
        print("=" * 60)
        print(verified_answer)
        print("=" * 60 + "\n")
        
        yield f"event: step_verifier\ndata: {json.dumps({'status': 'done'})}\n\n"
        
        # 6. 最终回复
        # -------------------------------------------------
        yield f"event: step_final_answer\ndata: {json.dumps({'reply': verified_answer})}\n\n"

    except Exception as e:
        yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"


@app.post("/api/chat")
async def chat(request: ChatRequest):
    # 这里改用 StreamingResponse
    return StreamingResponse(
        process_chat_stream(request.message),
        media_type="text/event-stream"
    )

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
