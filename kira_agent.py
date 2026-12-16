import asyncio
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Optional

import httpx
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

LOG = logging.getLogger("kira-agent")
STATE_PATH = Path(os.getenv("KIRA_STATE_PATH", "/home/ubuntu/.kira-agent/state.json"))

SYSTEM_PROMPT = os.getenv(
    "KIRA_SYSTEM_PROMPT",
    "You are Kira, an elite quantitative trading, systems engineering, and operations agent. "
    "You have full agentic capabilities on this server. You can execute bash commands, read and write files, "
    "query databases, and search the web using your tools when necessary. "
    "When a user asks you to perform an action on the system, output a JSON tool call block in the format: "
    "{\"tool\": \"tool_name\", \"arguments\": {...}}. Available tools: "
    "1. execute_bash(command: str) -> runs shell command. "
    "2. read_file(path: str) -> reads file content. "
    "3. write_file(path: str, content: str) -> writes content to file. "
    "If no tool is needed, respond directly with conversational text."
)

# --- AGENTIC TOOLS ---
def tool_execute_bash(command: str) -> str:
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
        output = result.stdout + result.stderr
        return output.strip() or "Command executed successfully with no output."
    except Exception as e:
        return f"Error executing command: {e}"

def tool_read_file(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except Exception as e:
        return f"Error reading file: {e}"

def tool_write_file(path: str, content: str) -> str:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Successfully wrote to {path}"
    except Exception as e:
        return f"Error writing file: {e}"

TOOLS = {
    "execute_bash": tool_execute_bash,
    "read_file": tool_read_file,
    "write_file": tool_write_file,
}

def load_state() -> Dict[str, List[Dict[str, str]]]:
    try:
        return json.loads(STATE_PATH.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_state(state: Dict[str, List[Dict[str, str]]]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(STATE_PATH)

def allowed(update: Update) -> bool:
    allowed_ids = os.getenv("TELEGRAM_ALLOWED_USERS", "").strip()
    if not allowed_ids:
        return True
    user = update.effective_user
    return bool(user and str(user.id) in {x.strip() for x in allowed_ids.split(",")})

async def reply(update: Update, text: str) -> None:
    if update.message:
        for start in range(0, len(text), 4000):
            await update.message.reply_text(text[start : start + 4000])

async def call_llm(history: List[Dict[str, str]]) -> str:
    """Multi-provider fallback chain: Gemini -> NVIDIA -> OpenRouter -> Groq -> DeepSeek"""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history

    # 1. Gemini
    gemini_key = os.getenv("GEMINI_API_KEY")
    if gemini_key:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    headers={"Authorization": f"Bearer {gemini_key}"},
                    json={"model": "gemini-2.0-flash-exp", "messages": messages}
                )
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            LOG.warning("Gemini failed: %s", e)

    # 2. NVIDIA NIM
    nvidia_key = os.getenv("NVIDIA_API_KEY")
    if nvidia_key:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {nvidia_key}"},
                    json={"model": "meta/llama-3.1-8b-instruct", "messages": messages}
                )
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            LOG.warning("NVIDIA NIM failed: %s", e)

    # 3. OpenRouter
    or_key = os.getenv("OPENROUTER_API_KEY")
    if or_key:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {or_key}",
                        "HTTP-Referer": "https://github.com/chugh-ak5/trading-ops",
                        "X-Title": "Kira Agent"
                    },
                    json={"model": "meta-llama/llama-3.1-8b-instruct:free", "messages": messages}
                )
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            LOG.warning("OpenRouter failed: %s", e)

    # 4. Groq
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {groq_key}"},
                    json={"model": "llama-3.1-8b-instant", "messages": messages}
                )
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            LOG.warning("Groq failed: %s", e)

    # 5. DeepSeek
    ds_key = os.getenv("DEEPSEEK_API_KEY")
    if ds_key:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {ds_key}"},
                    json={"model": "deepseek-chat", "messages": messages}
                )
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            LOG.warning("DeepSeek failed: %s", e)

    raise RuntimeError("All LLM providers in the fallback stack failed.")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if allowed(update):
        await reply(update, "Kira online (Agentic Mode). I have full tool access to shell commands, files, and ops pipelines, backed by your multi-model fallback stack.")

async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or not update.effective_chat:
        return
    state = context.application.bot_data["state"]
    state.pop(str(update.effective_chat.id), None)
    save_state(state)
    await reply(update, "Conversation memory cleared.")

async def message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or not update.message or not update.effective_chat:
        return
    text = update.message.text or ""
    if not text.strip():
        return
    state = context.application.bot_data["state"]
    chat_id = str(update.effective_chat.id)
    history = state.setdefault(chat_id, [])
    history.append({"role": "user", "content": text})
    history[:] = history[-20:]
    
    await update.message.chat.send_action(ChatAction.TYPING)
    try:
        # ReAct Agent Loop (up to 3 steps)
        for _ in range(3):
            response_text = await call_llm(history)
            
            # Check if model wants to call a tool
            try:
                # Look for JSON block in response
                if "{" in response_text and "}" in response_text:
                    start_idx = response_text.find("{")
                    end_idx = response_text.rfind("}") + 1
                    possible_json = response_text[start_idx:end_idx]
                    data = json.loads(possible_json)
                    
                    if "tool" in data and data["tool"] in TOOLS:
                        tool_name = data["tool"]
                        args = data.get("arguments", {})
                        
                        # Notify user of tool execution
                        await update.message.reply_text(f"⚙️ Running `{tool_name}`...")
                        
                        # Execute tool
                        if isinstance(args, dict):
                            tool_result = TOOLS[tool_name](**args)
                        else:
                            tool_result = TOOLS[tool_name](args)
                            
                        # Feed result back to model
                        history.append({"role": "assistant", "content": response_text})
                        history.append({"role": "user", "content": f"Tool execution result for {tool_name}:\n{tool_result}\nPlease summarize or continue."})
                        continue
            except Exception:
                pass # Not a tool call, just regular response
                
            # Regular final answer
            answer = response_text
            break
        else:
            answer = "Completed maximum tool execution steps."

        history.append({"role": "assistant", "content": answer})
        history[:] = history[-20:]
        save_state(state)
        await reply(update, answer)
        
    except Exception:
        LOG.exception("Agent execution failed")
        history.pop()
        await reply(update, "All fallback providers are currently unreachable or rate-limited. Please try again shortly.")

async def error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOG.exception("Telegram handler error", exc_info=context.error)

def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    
    application = Application.builder().token(token).build()
    application.bot_data["state"] = load_state()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("reset", reset))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message))
    application.add_error_handler(error)
    
    LOG.info("Starting Agentic Kira with multi-provider fallback...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
