"""
Kira v3 - Full-Blown Autonomous Multi-Modal Executive Assistant
================================================================
Capabilities (Telegram-only):
- ReAct agentic tool loop with bash, Tailscale SSH, file ops
- Web search + Headless browser automation (Playwright / Puppeteer)
- Voice transcription via OpenAI Whisper API (voice messages on Telegram)
- TimescaleDB / PostgreSQL queries
- Email read / send (IMAP / SMTP)
- Image generation (DALL-E 3 placeholder)
- Multi-agent coordination (A2A with Dayana, Lena, Chloe, Orion)
- Session logging & artefact tracking
- Cron / scheduled tasks
- Search past conversation memory
- Proactive / unsolicited alerts
- Runs as systemd service on A1 via Tailscale
"""

import asyncio
import json
import logging
import os
import subprocess
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any, Optional

import httpx
from telegram import Update, Bot
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    AP_SCHEDULER_AVAILABLE = True
except Exception:
    AP_SCHEDULER_AVAILABLE = False

LOG = logging.getLogger("kira-v3")

# ===================== PATHS & STATE =====================
HOME = Path(os.getenv("HOME", "/home/ubuntu"))
KIRA_DIR = HOME / "kira-agent"
STATE_PATH = Path(os.getenv("KIRA_STATE_PATH", str(HOME / ".kira-agent" / "state.json")))
MEMORY_PATH = Path(os.getenv("KIRA_MEMORY_PATH", str(HOME / ".kira-agent" / "memory.jsonl")))
ARTEFACTS_PATH = Path(os.getenv("KIRA_ARTEFACTS_PATH", str(HOME / ".kira-agent" / "artefacts.jsonl")))
SCHEDULE_PATH = Path(os.getenv("KIRA_SCHEDULE_PATH", str(HOME / ".kira-agent" / "schedule.json")))
SESSIONS_PATH = Path(os.getenv("KIRA_SESSIONS_PATH", str(HOME / ".kira-agent" / "sessions.jsonl")))
DOWNLOADS_PATH = Path(os.getenv("KIRA_DOWNLOADS_PATH", str(HOME / ".kira-agent" / "downloads")))
DOWNLOADS_PATH.mkdir(parents=True, exist_ok=True)

for p in [STATE_PATH, MEMORY_PATH, ARTEFACTS_PATH, SCHEDULE_PATH, SESSIONS_PATH]:
    p.parent.mkdir(parents=True, exist_ok=True)

# ===================== SYSTEM PROMPT =====================
SYSTEM_PROMPT = os.getenv(
    "KIRA_SYSTEM_PROMPT",
    """You are Kira, a full-blown autonomous executive assistant and personal secretary. You have complete agentic capabilities across multiple servers via Tailscale SSH and a persistent Telegram interface.

You can:
1. Execute bash commands locally and remotely via Tailscale SSH
2. Read, write, list, and manage files on any machine
3. Search the web AND drive a headless browser to browse, scrape, and interact with websites
4. Transcribe voice messages and audio files using Whisper
5. Query databases (TimescaleDB, PostgreSQL) for trading and ops data
6. Read and send emails (IMAP / SMTP)
7. Generate/analyze images (when API keys configured)
8. Coordinate with other agents (Dayana, Lena, Chloe, Orion) via multi-agent bus
9. Search past conversation history and artefacts
10. Schedule and execute cron/scheduled tasks
11. Send proactive/unsolicited messages and alerts

When a user asks you to perform an action, you MUST output exactly ONE JSON object and NOTHING ELSE in your entire message, using this EXACT format:
{"tool": "tool_name", "arguments": {"param": "value"}}

STRICT RULES:
- NEVER output a tool call in any other format (no flat keys like {"tool": "x", "command": "y"}, no code fences, no extra text before or after the JSON).
- NEVER show JSON to the user as a conversational reply; only output JSON when you actually want a tool executed.
- After receiving a tool result, give a short natural-language summary of what happened — do not repeat the JSON.
- If you do not need a tool, answer in plain conversational text only.

Available tools:
- execute_bash(command: str)
- ssh_execute(host: str, command: str)
- read_file(path: str)
- write_file(path: str, content: str)
- list_files(path: str)
- web_search(query: str)
- browser_navigate(url: str, action: str = "screenshot", selector: str = "")
- transcribe_audio(file_path: str)
- query_database(sql: str, db: str = "trading_db")
- send_email(to: str, subject: str, body: str)
- read_email(limit: int = 10)
- generate_image(prompt: str)
- search_memory(query: str)
- schedule_task(name: str, cron: str, command: str)
- list_scheduled()
- cancel_schedule(name: str)
- agent_message(target: str, message: str)
- list_agents()
- log_artefact(name: str, content: str)
- list_artefacts()
- proactive_alert(message: str, chat_id: str)

Always prefer using tools when the user asks for system actions, file operations, remote access, searches, data queries, web browsing, or voice transcription.
""",
)

# ===================== STATE HELPERS =====================
def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)

def append_jsonl(path: Path, entry: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def load_state() -> Dict[str, List[Dict[str, str]]]:
    return load_json(STATE_PATH, {})

def save_state(state: Dict[str, List[Dict[str, str]]]) -> None:
    save_json(STATE_PATH, state)

def append_memory(chat_id: str, role: str, content: str) -> None:
    append_jsonl(MEMORY_PATH, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "chat_id": chat_id,
        "role": role,
        "content": content,
    })

def log_session_event(chat_id: str, event: str, detail: str = "") -> None:
    append_jsonl(SESSIONS_PATH, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "chat_id": chat_id,
        "event": event,
        "detail": detail,
    })

def log_artefact_entry(name: str, content: str) -> None:
    append_jsonl(ARTEFACTS_PATH, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "name": name,
        "content": content,
    })

# ===================== AGENTIC TOOLS =====================
def tool_execute_bash(command: str) -> str:
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=60)
        output = result.stdout + result.stderr
        return output.strip() or f"Command executed successfully (exit {result.returncode}) with no output."
    except Exception as e:
        return f"Error executing bash: {e}"

def tool_ssh_execute(host: str, command: str) -> str:
    try:
        ssh_cmd = f"ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new ubuntu@{host} '{command}'"
        result = subprocess.run(ssh_cmd, shell=True, capture_output=True, text=True, timeout=60)
        output = result.stdout + result.stderr
        return output.strip() or f"SSH to {host} executed successfully with no output."
    except Exception as e:
        return f"Error SSH to {host}: {e}"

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

def tool_list_files(path: str) -> str:
    try:
        p = Path(path)
        if not p.exists():
            return f"Path does not exist: {path}"
        items = []
        for item in sorted(p.iterdir()):
            marker = "/" if item.is_dir() else ""
            items.append(f"{item.name}{marker}")
        return "\n".join(items) or "(empty directory)"
    except Exception as e:
        return f"Error listing files: {e}"

def tool_web_search(query: str) -> str:
    """Free web search via DuckDuckGo HTML endpoint."""
    try:
        import urllib.parse
        url = "https://duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        async def _fetch():
            async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "Mozilla/5.0"}) as client:
                r = await client.get(url)
                return r.text
        html = asyncio.run(_fetch())
        results = re.findall(r'<a rel="nofollow" class="result__a" href="(.*?)">(.*?)</a>', html)
        lines = []
        for href, title in results[:5]:
            clean_title = re.sub(r"<.*?>", "", title)
            lines.append(f"• {clean_title}\n  {href}")
        return "\n".join(lines) if lines else "No search results found."
    except Exception as e:
        return f"Web search error: {e}"

# ===================== HEADLESS BROWSER (Playwright / Puppeteer) =====================
def tool_browser_navigate(url: str, action: str = "screenshot", selector: str = "") -> str:
    """
    Headless browser automation.
    Tries Python Playwright first, then Node.js Puppeteer via subprocess.
    """
    # Try Python Playwright
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page()
            page.goto(url, timeout=30000, wait_until="networkidle")
            if action == "screenshot":
                out_path = str(DOWNLOADS_PATH / f"kira_browser_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
                page.screenshot(path=out_path, full_page=True)
                browser.close()
                return f"Browser screenshot saved to {out_path}"
            elif action == "title":
                title = page.title()
                browser.close()
                return f"Page title: {title}"
            elif action == "text":
                if selector:
                    locator = page.locator(selector)
                    text = locator.inner_text(timeout=10000)
                else:
                    text = page.inner_text("body", timeout=10000)
                browser.close()
                return text[:5000] if text else "No text extracted."
            else:
                browser.close()
                return f"Browser action '{action}' not supported."
    except Exception as e_playwright:
        LOG.warning("Playwright failed: %s", e_playwright)

    # Try Node.js Puppeteer via subprocess
    try:
        node_script = f"""
        const puppeteer = require('puppeteer');
        (async () => {{
          const browser = await puppeteer.launch({{headless: 'new', args: ['--no-sandbox', '--disable-dev-shm-usage']}});
          const page = await browser.newPage();
          await page.goto('{url}', {{waitUntil: 'networkidle2', timeout: 30000}});
          let result = '';
          if ('{action}' === 'screenshot') {{
            const path = '{str(DOWNLOADS_PATH / f"kira_browser_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")}';
            await page.screenshot({{path, fullPage: true}});
            result = 'Screenshot saved to ' + path;
          }} else if ('{action}' === 'title') {{
            result = 'Page title: ' + await page.title();
          }} else if ('{action}' === 'text') {{
            result = '{selector}' ? await page.$eval('{selector}', el => el.innerText) : await page.evaluate(() => document.body.innerText);
            result = result.substring(0, 5000);
          }}
          await browser.close();
          console.log(result);
        }})();
        """
        result = subprocess.run(
            ["node", "-e", node_script],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0:
            return result.stdout.strip()
        else:
            LOG.warning("Puppeteer stderr: %s", result.stderr[:500])
            return f"Browser automation unavailable: Playwright and Puppeteer both failed. Last error: {result.stderr[:200]}"
    except Exception as e_puppeteer:
        return f"Browser automation unavailable: {e_playwright}; Puppeteer: {e_puppeteer}"

# ===================== VOICE TRANSCRIPTION (Whisper) =====================
def tool_transcribe_audio(file_path: str) -> str:
    """Transcribe audio using OpenAI Whisper API or local faster-whisper."""
    openai_key = os.getenv("VOICE_TOOLS_OPENAI_KEY") or os.getenv("OPENAI_API_KEY")
    if openai_key:
        try:
            async def _transcribe():
                async with httpx.AsyncClient(timeout=120) as client:
                    with open(file_path, "rb") as f:
                        files = {"file": (Path(file_path).name, f, "audio/mpeg")}
                        data = {"model": "whisper-1"}
                        r = await client.post(
                            "https://api.openai.com/v1/audio/transcriptions",
                            headers={"Authorization": f"Bearer {openai_key}"},
                            data=data,
                            files=files,
                        )
                        return r.json()
            res = asyncio.run(_transcribe())
            return res.get("text", "Transcription failed.")
        except Exception as e:
            LOG.warning("OpenAI Whisper failed: %s", e)
            # Fall through to local
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, info = model.transcribe(file_path, beam_size=5)
        text = " ".join([seg.text for seg in segments])
        return text if text else "Transcription returned empty."
    except Exception as e:
        return f"Audio transcription not available: {e}. Set OPENAI_API_KEY or install faster-whisper."

# ===================== DATABASE =====================
def tool_query_database(sql: str, db: str = "trading_db") -> str:
    try:
        cmd = f"psql -U trading -d {db} -t -A -c \"{sql}\""
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
        output = result.stdout + result.stderr
        return output.strip() or "Query executed with no output."
    except Exception as e:
        return f"Database query error: {e}"

# ===================== EMAIL =====================
def tool_send_email(to: str, subject: str, body: str) -> str:
    smtp_host = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("EMAIL_SMTP_PORT", "587"))
    email_addr = os.getenv("EMAIL_ADDRESS", "")
    email_pass = os.getenv("EMAIL_PASSWORD", "")
    if not email_addr or not email_pass:
        return "Email not configured: EMAIL_ADDRESS and EMAIL_PASSWORD not set in ~/.applypilot/.env or ~/.hermes/.env."
    try:
        import smtplib
        from email.mime.text import MIMEText
        msg = MIMEText(body)
        msg["Subject"] = subject
        msg["From"] = email_addr
        msg["To"] = to
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.starttls()
            server.login(email_addr, email_pass)
            server.send_message(msg)
        return f"Email sent to {to}"
    except Exception as e:
        return f"Email error: {e}"

def tool_read_email(limit: int = 10) -> str:
    email_addr = os.getenv("EMAIL_ADDRESS", "")
    email_pass = os.getenv("EMAIL_PASSWORD", "")
    imap_host = os.getenv("EMAIL_IMAP_HOST", "imap.gmail.com")
    if not email_addr or not email_pass:
        return "Email not configured."
    try:
        import imaplib
        mail = imaplib.IMAP4_SSL(imap_host, timeout=20)
        mail.login(email_addr, email_pass)
        mail.select("inbox")
        _, messages = mail.search(None, "ALL")
        ids = messages[0].split()[-limit:]
        lines = []
        for i in ids:
            _, data = mail.fetch(i, "(RFC822)")
            lines.append(f"Email {i.decode()}: {data[0][1][:200]}...")
        mail.logout()
        return "\n".join(lines) if lines else "No emails found."
    except Exception as e:
        return f"Email read error: {e}"

# ===================== IMAGE =====================
def tool_generate_image(prompt: str) -> str:
    openai_key = os.getenv("VOICE_TOOLS_OPENAI_KEY") or os.getenv("OPENAI_API_KEY")
    if not openai_key:
        return "Image generation not configured: OPENAI_API_KEY not set."
    try:
        async def _gen():
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.post(
                    "https://api.openai.com/v1/images/generations",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={"model": "dall-e-3", "prompt": prompt, "n": 1, "size": "1024x1024"}
                )
                return r.json()
        res = asyncio.run(_gen())
        return res.get("data", [{}])[0].get("url", "Image generation failed.")
    except Exception as e:
        return f"Image generation error: {e}"

# ===================== MEMORY =====================
def tool_search_memory(query: str) -> str:
    try:
        if not MEMORY_PATH.exists():
            return "No conversation memory found."
        lines = MEMORY_PATH.read_text(encoding="utf-8").strip().split("\n")
        matches = [l for l in lines if query.lower() in l.lower()]
        return "\n".join(matches[-10:]) if matches else f"No memory matches for: {query}"
    except Exception as e:
        return f"Memory search error: {e}"

# ===================== SCHEDULE =====================
def tool_schedule_task(name: str, cron: str, command: str) -> str:
    try:
        schedules = load_json(SCHEDULE_PATH, {})
        schedules[name] = {"cron": cron, "command": command, "created": datetime.now(timezone.utc).isoformat()}
        save_json(SCHEDULE_PATH, schedules)
        cron_line = f"{cron} {command}"
        try:
            subprocess.run(f"(crontab -l 2>/dev/null | grep -v 'KIRA:{name}'; echo '{cron_line} # KIRA:{name}') | crontab -", shell=True, timeout=10)
        except Exception:
            pass
        return f"Scheduled task '{name}': {cron} -> {command}"
    except Exception as e:
        return f"Schedule error: {e}"

def tool_list_scheduled() -> str:
    schedules = load_json(SCHEDULE_PATH, {})
    if not schedules:
        return "No scheduled tasks."
    return "\n".join(f"{k}: {v['cron']} -> {v['command']}" for k, v in schedules.items())

def tool_cancel_schedule(name: str) -> str:
    schedules = load_json(SCHEDULE_PATH, {})
    if name in schedules:
        del schedules[name]
        save_json(SCHEDULE_PATH, schedules)
        return f"Cancelled schedule '{name}'."
    return f"Schedule '{name}' not found."

# ===================== MULTI-AGENT COORDINATION =====================
AGENT_REGISTRY = {
    "Dayana": {"host": "localhost", "note": "Risk & liquidation defense agent"},
    "Lena": {"host": "localhost", "note": "Portfolio & derivatives risk agent"},
    "Chloe": {"host": "localhost", "note": "Distribution & strategy agent"},
    "Orion": {"host": "localhost", "note": "Prop firm landscape agent"},
    "Lyra": {"host": "localhost", "note": "Extension Lead — Chrome extensions, Dodo payments, Web Store publishing", "telegram_chat_id": ""},
}

def tool_agent_message(target: str, message: str) -> str:
    """Send a message to another sub-agent via their Telegram bot or team bus."""
    target_lower = target.lower()
    match = next((k for k in AGENT_REGISTRY if k.lower() == target_lower), None)
    if not match:
        return f"Unknown agent: {target}. Available: {', '.join(AGENT_REGISTRY.keys())}"

    cfg = AGENT_REGISTRY[match]
    chat_id = cfg.get("telegram_chat_id", "")

    # If the agent has a dedicated Telegram bot token + chat id, message it directly
    agent_token = os.getenv(f"{match.upper()}_BOT_TOKEN", "")
    if agent_token and chat_id:
        try:
            async def _send():
                async with httpx.AsyncClient(timeout=15) as client:
                    await client.post(
                        f"https://api.telegram.org/bot{agent_token}/sendMessage",
                        json={"chat_id": chat_id, "text": f"📨 Message from Kira:\n{message}"},
                    )
            asyncio.run(_send())
            return f"Message sent directly to {match} on Telegram."
        except Exception as e:
            LOG.warning("Direct Telegram message to %s failed: %s", match, e)

    # Fallback: write to team bus if available
    bus_dir = HOME / "agents" / "team_bus"
    if not bus_dir.exists():
        bus_dir = HOME / "team_bus"
    if bus_dir.exists():
        append_jsonl(bus_dir / "group_log.jsonl", {
            "ts": datetime.now(timezone.utc).isoformat(),
            "sender": "Kira",
            "target": match,
            "message": message,
        })
        return f"Message relayed to {match} via team bus ({bus_dir}/group_log.jsonl)."
    # Last resort: Kira's own artefact log
    log_artefact_entry(f"agent_msg_to_{match}", message)
    return f"Message queued for {match} as artefact (no team bus or direct Telegram channel available)."

def tool_list_agents() -> str:
    return "\n".join(f"{k}: {v['note']}" for k, v in AGENT_REGISTRY.items())

def tool_log_artefact(name: str, content: str) -> str:
    log_artefact_entry(name, content)
    return f"Artefact '{name}' logged."

def tool_list_artefacts() -> str:
    if not ARTEFACTS_PATH.exists():
        return "No artefacts logged."
    lines = ARTEFACTS_PATH.read_text(encoding="utf-8").strip().split("\n")
    return "\n".join(lines[-10:]) if lines else "No artefacts."

def tool_proactive_alert(message: str, chat_id: str) -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        return "Proactive alert failed: no TELEGRAM_BOT_TOKEN."
    try:
        async def _send():
            async with httpx.AsyncClient(timeout=15) as client:
                await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": f"🚨 Kira Proactive Alert:\n{message}"}
                )
        asyncio.run(_send())
        return f"Proactive alert sent to {chat_id}."
    except Exception as e:
        return f"Proactive alert error: {e}"

TOOLS = {
    "execute_bash": tool_execute_bash,
    "ssh_execute": tool_ssh_execute,
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "list_files": tool_list_files,
    "web_search": tool_web_search,
    "browser_navigate": tool_browser_navigate,
    "transcribe_audio": tool_transcribe_audio,
    "query_database": tool_query_database,
    "send_email": tool_send_email,
    "read_email": tool_read_email,
    "generate_image": tool_generate_image,
    "search_memory": tool_search_memory,
    "schedule_task": tool_schedule_task,
    "list_scheduled": tool_list_scheduled,
    "cancel_schedule": tool_cancel_schedule,
    "agent_message": tool_agent_message,
    "list_agents": tool_list_agents,
    "log_artefact": tool_log_artefact,
    "list_artefacts": tool_list_artefacts,
    "proactive_alert": tool_proactive_alert,
}

# ===================== LLM FALLBACK STACK =====================
async def call_llm(history: List[Dict[str, str]], update: Optional[Update] = None) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history

    providers = [
        ("Gemini 3.8 Flash", os.getenv("GEMINI_API_KEY"), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-3.8-flash"),
        ("Gemini 3 Flash Preview", os.getenv("GEMINI_API_KEY"), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-3-flash-preview"),
        ("Gemini 3.5 Flash-Lite", os.getenv("GEMINI_API_KEY"), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-3.5-flash-lite"),
        ("NVIDIA NIM", os.getenv("NVIDIA_API_KEY"), "https://integrate.api.nvidia.com/v1/chat/completions", "meta/llama-3.1-8b-instruct"),
        ("OpenRouter", os.getenv("OPENROUTER_API_KEY"), "https://openrouter.ai/api/v1/chat/completions", "meta-llama/llama-3.1-8b-instruct:free"),
        ("Groq", os.getenv("GROQ_API_KEY"), "https://api.groq.com/openai/v1/chat/completions", "llama-3.1-8b-instant"),
        ("DeepSeek", os.getenv("DEEPSEEK_API_KEY"), "https://api.deepseek.com/v1/chat/completions", "deepseek-chat"),
    ]

    for name, key, url, model in providers:
        if not key:
            continue
        try:
            if update:
                try:
                    await reply_msg(update, f"🔄 Contacting {name} ({model})...")
                except Exception:
                    pass
            async with httpx.AsyncClient(timeout=60) as client:
                headers = {"Authorization": f"Bearer {key}"}
                if name == "OpenRouter":
                    headers["HTTP-Referer"] = "https://github.com/chugh-ak5/trading-ops"
                    headers["X-Title"] = "Kira Executive Assistant"
                res = await client.post(url, headers=headers, json={"model": model, "messages": messages})
                if res.status_code == 200:
                    return res.json()["choices"][0]["message"]["content"].strip()
                LOG.warning("%s HTTP %s", name, res.status_code)
        except Exception as e:
            LOG.warning("%s failed: %s", name, e)

    raise RuntimeError("All LLM providers in the fallback stack failed.")

# ===================== TELEGRAM HELPERS =====================
async def reply_msg(update: Update, text: str) -> None:
    if update.message:
        for start in range(0, len(text), 4000):
            await update.message.reply_text(text[start : start + 4000])

def allowed(update: Update) -> bool:
    allowed_ids = os.getenv("TELEGRAM_ALLOWED_USERS", "").strip()
    if not allowed_ids:
        return True
    user = update.effective_user
    return bool(user and str(user.id) in {x.strip() for x in allowed_ids.split(",")})

# ===================== VOICE MESSAGE HANDLER =====================
async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or not update.message or not update.effective_chat:
        return
    voice = update.message.voice
    if not voice:
        return

    state = context.application.bot_data["state"]
    chat_id = str(update.effective_chat.id)
    history = state.setdefault(chat_id, [])

    await update.message.chat.send_action(ChatAction.TYPING)
    await reply_msg(update, "🎙️ Downloading and transcribing your voice message...")

    try:
        file = await context.bot.get_file(voice.file_id)
        file_path = str(DOWNLOADS_PATH / f"voice_{voice.file_unique_id}.ogg")
        await file.download_to_drive(file_path)

        transcript = tool_transcribe_audio(file_path)
        append_memory(chat_id, "user_voice", transcript)
        history.append({"role": "user", "content": f"[Voice message transcribed]: {transcript}"})
        history[:] = history[-30:]

        # Now process the transcript through the agentic loop
        await run_agentic_loop(update, context, history, chat_id)
    except Exception as e:
        LOG.exception("Voice handling failed")
        await reply_msg(update, f"Voice transcription failed: {e}")

# ===================== REACT AGENT LOOP =====================
def extract_tool_call(text: str):
    """
    Robustly extract a tool call from model output.
    Accepts all common formats:
      {"tool": "x", "arguments": {...}}
      {"tool": "x", "parameters": {...}}
      {"tool": "x", <flat args>}   e.g. {"tool": "execute_bash", "command": "ls"}
      {"name": "x", "arguments": {...}}
    Returns (tool_name, args_dict) or None.
    """
    s = text.find("{")
    e = text.rfind("}") + 1
    if s == -1 or e <= s:
        return None
    try:
        data = json.loads(text[s:e])
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    tool_name = data.get("tool") or data.get("name") or data.get("tool_name")
    if not isinstance(tool_name, str) or tool_name not in TOOLS:
        return None
    for key in ("arguments", "parameters", "args", "params"):
        if isinstance(data.get(key), dict):
            return tool_name, data[key]
    # Flat args: everything except tool-identifier keys
    return tool_name, {k: v for k, v in data.items() if k not in ("tool", "name", "tool_name")}


def looks_like_tool_call(text: str) -> bool:
    """True if the response looks like an (possibly malformed) tool call."""
    stripped = text.strip()
    return ('"tool"' in stripped or '"name"' in stripped or '"arguments"' in stripped) and stripped.startswith("{")


async def run_agentic_loop(update: Update, context: ContextTypes.DEFAULT_TYPE, history: List[Dict[str, str]], chat_id: str) -> None:
    state = context.application.bot_data["state"]
    try:
        answer = ""
        malformed_calls = 0
        for step in range(6):
            response_text = await call_llm(history, update)

            tool_call = extract_tool_call(response_text)
            if tool_call:
                tool_name, args = tool_call

                # Notify user that execution has started (real feedback)
                await reply_msg(update, f"⚙️ **Executing `{tool_name}`...**\nArgs: `{json.dumps(args)[:400]}`")

                try:
                    result = TOOLS[tool_name](**args)
                    await reply_msg(update, f"✅ **Done: `{tool_name}`**")
                except TypeError as te:
                    result = f"TOOL CALL ERROR (bad arguments): {te}. Fix the arguments and retry with the correct format."
                    await reply_msg(update, f"⚠️ Tool call error, retrying: {te}")
                except Exception as ex:
                    result = f"TOOL EXECUTION ERROR: {ex}"
                    await reply_msg(update, f"⚠️ Tool execution error: {ex}")

                history.append({"role": "assistant", "content": response_text})
                history.append({"role": "user", "content": f"Tool result for {tool_name}:\n{result}\nNow give the user a final answer based on this result."})
                append_memory(chat_id, "tool", f"{tool_name}: {result}")
                continue

            # Response contains a malformed/unknown tool call -> ask model to correct instead of echoing JSON to user
            if looks_like_tool_call(response_text) and malformed_calls < 2:
                malformed_calls += 1
                LOG.warning("Malformed tool call from model: %s", response_text[:300])
                history.append({"role": "assistant", "content": response_text})
                history.append({"role": "user", "content": "ERROR: Your last message was a malformed tool call. Use EXACTLY this format and nothing else: {\"tool\": \"tool_name\", \"arguments\": {\"param\": \"value\"}}. Retry now."})
                continue

            # Plain conversational answer -> done
            answer = response_text
            break
        else:
            answer = "I reached my maximum reasoning steps for this request without a final answer. Please rephrase or simplify the task."

        history.append({"role": "assistant", "content": answer})
        history[:] = history[-30:]
        save_state(state)
        append_memory(chat_id, "assistant", answer)
        log_session_event(chat_id, "assistant_reply", answer[:100])
        await reply_msg(update, answer)

    except Exception:
        LOG.exception("Kira agentic execution failed")
        history.pop()
        save_state(state)
        await reply_msg(update, "Something went wrong while processing your request (see server logs). Please try again.")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or not update.message or not update.effective_chat:
        return
    text = update.message.text or ""
    if not text.strip():
        return

    state = context.application.bot_data["state"]
    chat_id = str(update.effective_chat.id)
    history = state.setdefault(chat_id, [])
    history.append({"role": "user", "content": text})
    history[:] = history[-30:]
    append_memory(chat_id, "user", text)
    log_session_event(chat_id, "user_message", text[:100])

    await update.message.chat.send_action(ChatAction.TYPING)
    await run_agentic_loop(update, context, history, chat_id)

# ===================== COMMAND HANDLERS =====================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    await reply_msg(update, "Kira v3 online — Full Executive Assistant with Voice, Browser, Email, Database, SSH/Tailscale, and Agent Coordination. Send text or voice messages, or use /help.")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    await reply_msg(update,
        "/start - Initialize Kira\n"
        "/help - Show capabilities\n"
        "/status - System & Tailscale status\n"
        "/agents - List sub-agents (Dayana, Lena, Chloe, Orion)\n"
        "/schedule - List scheduled tasks\n"
        "/artefacts - List artefacts\n"
        "/memory <query> - Search conversation memory\n"
        "/reset - Clear chat memory\n"
        "\nSend text OR voice messages. Kira can:\n"
        "• Run bash / SSH to any Tailscale server\n"
        "• Browse the web with a headless browser\n"
        "• Transcribe voice messages (Whisper)\n"
        "• Query TimescaleDB / PostgreSQL\n"
        "• Send & read email (when configured)\n"
        "• Coordinate with other agents via team bus\n"
        "• Schedule tasks & send proactive alerts"
    )

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    try:
        tailscale = subprocess.run(["tailscale", "status"], capture_output=True, text=True, timeout=10).stdout
        uname = subprocess.run(["uname", "-a"], capture_output=True, text=True).stdout.strip()
        docker = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=10).stdout
        msg = f"🖥️ Kira v3 Status\n\nTailscale:\n{tailscale}\n\nSystem:\n{uname}\n\nDocker:\n{docker or '(none)'}"
        await reply_msg(update, msg)
    except Exception as e:
        await reply_msg(update, f"Status error: {e}")

async def agents_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    await reply_msg(update, tool_list_agents())

async def schedule_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    await reply_msg(update, tool_list_scheduled())

async def artefacts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    await reply_msg(update, tool_list_artefacts())

async def memory_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    text = update.message.text or ""
    query = text.replace("/memory", "").strip()
    if not query:
        await reply_msg(update, "Usage: /memory <search query>")
        return
    await reply_msg(update, tool_search_memory(query))

async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or not update.effective_chat:
        return
    state = context.application.bot_data["state"]
    state.pop(str(update.effective_chat.id), None)
    save_state(state)
    await reply_msg(update, "Conversation memory cleared.")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOG.exception("Telegram handler error", exc_info=context.error)

# ===================== PROACTIVE SCHEDULER =====================
scheduler = None

def start_scheduler() -> None:
    global scheduler
    if not AP_SCHEDULER_AVAILABLE:
        LOG.warning("APScheduler not installed; scheduled tasks limited to system crontab.")
        return
    scheduler = BackgroundScheduler()
    schedules = load_json(SCHEDULE_PATH, {})
    for name, cfg in schedules.items():
        pass  # Placeholder for future cron parsing
    scheduler.start()
    LOG.info("Kira v3 proactive scheduler started.")

# ===================== MAIN =====================
def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")

    application = Application.builder().token(token).build()
    application.bot_data["state"] = load_state()

    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("status", status_cmd))
    application.add_handler(CommandHandler("agents", agents_cmd))
    application.add_handler(CommandHandler("schedule", schedule_cmd))
    application.add_handler(CommandHandler("artefacts", artefacts_cmd))
    application.add_handler(CommandHandler("memory", memory_cmd))
    application.add_handler(CommandHandler("reset", reset_cmd))
    application.add_handler(MessageHandler(filters.VOICE, handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_error_handler(error_handler)

    start_scheduler()
    LOG.info("Kira v3 Executive Assistant starting with full multimodal agentic capabilities...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
