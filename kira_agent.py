import asyncio
import json
import logging
import os
from pathlib import Path
from typing import List, Dict, Any

import httpx
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

LOG = logging.getLogger("kira-agent")
STATE_PATH = Path(os.getenv("KIRA_STATE_PATH", "/home/ubuntu/.kira-agent/state.json"))

SYSTEM_PROMPT = os.getenv(
    "KIRA_SYSTEM_PROMPT",
    "You are Kira, an expert, concise, and sharp quantitative trading and technical operations assistant. You help the user write code, analyze market data, manage risk, and operate infrastructure. You are powered by a multi-model fallback stack (Gemini -> NVIDIA -> OpenRouter -> Groq -> DeepSeek). Be precise and honest."
)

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

    # 1. Gemini (Free Tier)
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
                LOG.warning("Gemini HTTP %s", res.status_code)
        except Exception as e:
            LOG.warning("Gemini failed: %s", e)

    # 2. NVIDIA NIM (Free Tier)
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
                LOG.warning("NVIDIA NIM HTTP %s", res.status_code)
        except Exception as e:
            LOG.warning("NVIDIA NIM failed: %s", e)

    # 3. OpenRouter (Free Tier)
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
                LOG.warning("OpenRouter HTTP %s", res.status_code)
        except Exception as e:
            LOG.warning("OpenRouter failed: %s", e)

    # 4. Groq (Free Tier)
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
                LOG.warning("Groq HTTP %s", res.status_code)
        except Exception as e:
            LOG.warning("Groq failed: %s", e)

    # 5. DeepSeek (Paid Fallback)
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
                LOG.warning("DeepSeek HTTP %s", res.status_code)
        except Exception as e:
            LOG.warning("DeepSeek failed: %s", e)

    raise RuntimeError("All LLM providers in the fallback stack failed.")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if allowed(update):
        await reply(update, "Kira online. Multi-model fallback stack active (Gemini -> NVIDIA -> OpenRouter -> Groq -> DeepSeek). Send me a message, or use /reset to clear memory.")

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
        answer = await call_llm(history)
        history.append({"role": "assistant", "content": answer})
        history[:] = history[-20:]
        save_state(state)
        await reply(update, answer)
    except Exception:
        LOG.exception("All LLM providers failed")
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
    
    LOG.info("Starting Kira agent with multi-provider fallback...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
