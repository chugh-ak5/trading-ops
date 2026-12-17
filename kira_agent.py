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

When a user asks you to perform an action, output a JSON tool call block:
{"tool": "tool_name", "arguments": {...}}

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
}

def tool_agent_message(target: str, message: str) -> str:
    target_lower = target.lower()
    if target_lower not in {k.lower() for k in AGENT_REGISTRY}:
        return f"Unknown agent: {target}. Available: {', '.join(AGENT_REGISTRY.keys())}"
    bus_dir = HOME / "agents" / "team_bus"
    if bus_dir.exists():
        append_jsonl(bus_dir / "group_log.jsonl", {
            "ts": datetime.now(timezone.utc).isoformat(),
            "sender": "Kira",
            "target": target,
            "message": message,
        })
        return f"Message relayed to {target} via team bus."
    # Fallback: write to Kira's own artefact log
    log_artefact_entry(f"agent_msg_to_{target}", message)
    return f"Message queued for {target} (team bus not accessible)."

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
async def call_llm(history: List[Dict[str, str]]) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history

    providers = [
        ("Gemini", os.getenv("GEMINI_API_KEY"), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-2.0-flash-exp"),
        ("NVIDIA NIM", os.getenv("NVIDIA_API_KEY"), "https://integrate.api.nvidia.com/v1/chat/completions", "meta/llama-3.1-8b-instruct"),
        ("OpenRouter", os.getenv("OPENROUTER_API_KEY"), "https://openrouter.ai/api/v1/chat/completions", "meta-llama/llama-3.1-8b-instruct:free"),
        ("Groq", os.getenv("GROQ_API_KEY"), "https://api.groq.com/openai/v1/chat/completions", "llama-3.1-8b-instant"),
        ("DeepSeek", os.getenv("DEEPSEEK_API_KEY"), "https://api.deepseek.com/v1/chat/completions", "deepseek-chat"),
    ]

    for name, key, url, model in providers:
        if not key:
            continue
        try:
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
async def run_agentic_loop(update: Update, context: ContextTypes.DEFAULT_TYPE, history: List[Dict[str, str]], chat_id: str) -> None:
    try:
        answer = ""
        for step in range(5):
            response_text = await call_llm(history)

            tool_invoked = False
            try:
                # Try to parse JSON tool call
                if "{" in response_text and "}" in response_text:
                    s = response_text.find("{")
                    e = response_text.rfind("}") + 1
                    blob = response_text[s:e]
                    data = json.loads(blob)

                    # Check for tool in either "tool" or nested format
                    tool_name = None
                    args = {}
                    if "tool" in data and data["tool"] in TOOLS:
                        tool_name = data["tool"]
                        args = data.get("arguments", {})
                    elif "name" in data and data["name"] in TOOLS:
                        tool_name = data["name"]
                        args = data.get("parameters", data.get("arguments", {}))

                    if tool_name:
                        # Execute tool with real-time feedback
                        await reply_msg(update, f"⚙️ **Executing {tool_name}...**\n\nCommand: `{json.dumps(args, indent=2)[:500]}`")

                        if isinstance(args, dict):
                            result = TOOLS[tool_name](**args)
                        else:
                            result = TOOLS[tool_name](args)

                        await reply_msg(update, f"✅ **Tool result:**\n{result[:2000]}")

                        history.append({"role": "assistant", "content": response_text})
                        history.append({"role": "user", "content": f"Tool result for {tool_name}:\n{result}\nContinue or finalize."})
                        append_memory(chat_id, "tool", f"{tool_name}: {result}")
                        tool_invoked = True
            except json.JSONDecodeError:
                pass  # Not JSON, continue to final answer
            except Exception as e:
                LOG.warning("Tool execution error: %s", e)

            if not tool_invoked:
                answer = response_text
                break
        else:
            answer = "Reached maximum reasoning steps."

        history.append({"role": "assistant", "content": answer})
        history[:] = history[-30:]
        state = context.application.bot_data["state"]
        save_state(state)
        append_memory(chat_id, "assistant", answer)
        log_session_event(chat_id, "assistant_reply", answer[:100])
        await reply_msg(update, answer)

    except Exception:
        LOG.exception("Kira agentic execution failed")
        await reply_msg(update, "All fallback providers are currently unreachable or rate-limited. Please try again shortly.")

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
