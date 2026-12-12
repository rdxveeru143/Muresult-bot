"""MuGayaBot on Vercel — Telegram webhook function.

Magadh University UG marksheet download bot. Button-only menu, no commands.
Environment variables (set in Vercel project settings, never in code):
- TELEGRAM_BOT_TOKEN   BotFather token (required)
- SETUP_SECRET         any long random word, used once to set the webhook
- UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN
                       optional free Redis for flow state and the daily
                       limit. Without it, state lives in function memory
                       and can reset when Vercel recycles the instance.
"""
from __future__ import annotations

import io
import json
import os
import random
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests  # noqa: E402

import _portal as portal  # noqa: E402
from _pdfgen import build_marksheet_pdf  # noqa: E402
from _portal import FormInfo, PortalError  # noqa: E402

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
DAILY_LIMIT = 10
FLOW_TTL = 1800
IST = ZoneInfo("Asia/Kolkata")


# --------------------------------------------------------------------- state

class State:
    """Flow state + daily counters. Upstash Redis REST when configured."""

    def __init__(self) -> None:
        self.url = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
        self.token = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
        self.mem: dict[str, tuple[str, float]] = {}

    def _redis(self, *args: str):
        resp = requests.post(
            self.url, json=list(args),
            headers={"Authorization": f"Bearer {self.token}"}, timeout=10,
        )
        return resp.json().get("result")

    def get(self, key: str) -> str | None:
        if self.url:
            return self._redis("GET", key)
        item = self.mem.get(key)
        if not item or item[1] < time.time():
            return None
        return item[0]

    def set(self, key: str, value: str, ttl: int = FLOW_TTL) -> None:
        if self.url:
            self._redis("SET", key, value, "EX", str(ttl))
        else:
            self.mem[key] = (value, time.time() + ttl)

    def delete(self, key: str) -> None:
        if self.url:
            self._redis("DEL", key)
        else:
            self.mem.pop(key, None)

    def seen_update(self, update_id: int) -> bool:
        """True when this update was already processed (Telegram retries)."""
        key = f"upd:{update_id}"
        if self.url:
            return self._redis("SET", key, "1", "NX", "EX", "3600") is None
        if self.get(key):
            return True
        self.set(key, "1", 3600)
        return False

    # flow helpers -------------------------------------------------------
    def get_flow(self, chat_id: int) -> dict | None:
        raw = self.get(f"flow:{chat_id}")
        return json.loads(raw) if raw else None

    def set_flow(self, chat_id: int, flow: dict) -> None:
        self.set(f"flow:{chat_id}", json.dumps(flow), FLOW_TTL)

    def clear_flow(self, chat_id: int) -> None:
        self.delete(f"flow:{chat_id}")

    # daily limit --------------------------------------------------------
    def _count_key(self, chat_id: int) -> str:
        return f"count:{chat_id}:{datetime.now(IST).strftime('%Y-%m-%d')}"

    def today_count(self, chat_id: int) -> int:
        raw = self.get(self._count_key(chat_id))
        return int(raw) if raw else 0

    def record_success(self, chat_id: int) -> int:
        key = self._count_key(chat_id)
        if self.url:
            n = int(self._redis("INCR", key))
            self._redis("EXPIRE", key, "172800")
            return n
        n = self.today_count(chat_id) + 1
        self.set(key, str(n), 172800)
        return n


state = State()


# ------------------------------------------------------------------ telegram

def tg(method: str, payload: dict | None = None, files: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    if files:
        data = {k: str(v) for k, v in (payload or {}).items()}
        resp = requests.post(url, data=data, files=files, timeout=30)
    else:
        resp = requests.post(url, json=payload or {}, timeout=30)
    return resp.json()


def send(chat_id: int, text: str, keyboard: list | None = None) -> None:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    tg("sendMessage", payload)


def btn(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def url_btn(text: str, url: str) -> dict:
    return {"text": text, "url": url}


def two_per_row(buttons: list[dict]) -> list[list[dict]]:
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


# ------------------------------------------------------------------- screens

def show_welcome(chat_id: int) -> None:
    state.clear_flow(chat_id)
    sessions = [btn(f"🎓 {k}", f"sess:{k}") for k in portal.SESSIONS]
    kb = two_per_row(sessions) + [
        [btn("❓ Kaise use karein", "how")],
        [url_btn("🌐 Official Portal", portal.OFFICIAL_HOME)],
    ]
    send(
        chat_id,
        "🎓 <b>MU Gaya Bot</b>\n"
        "Magadh University UG <b>marksheet download</b> — bilkul free.\n\n"
        "<b>Bas 3 easy steps:</b>\n"
        "1️⃣ Apna session chuno\n"
        "2️⃣ Semester chuno\n"
        "3️⃣ Registration + Roll number daalo\n\n"
        "Marksheet ka PDF seedha yahin mil jayega. "
        "Neeche se apna session chuno 👇",
        kb,
    )


def show_how(chat_id: int) -> None:
    send(
        chat_id,
        "❓ <b>Kaise use karein</b>\n\n"
        "1️⃣ <b>Session</b> chuno — jaise 2024-28\n"
        "2️⃣ <b>Semester</b> chuno — jaise Sem-III\n"
        "3️⃣ <b>Registration Number</b> bhejo — ye registration slip par hota hai\n"
        "4️⃣ <b>Roll Number</b> bhejo — ye admit card par hota hai\n"
        "5️⃣ Agar captcha photo aaye to usme dikh raha code likh kar bhejo\n\n"
        "✅ Marksheet ka PDF yahin chat me aa jayega.\n"
        "📌 Ek din me 10 marksheet tak free download kar sakte ho.\n"
        "🔒 Tumhare number save nahi hote.",
        [[btn("🎓 Marksheet Download Karo", "menu")]],
    )


def show_semesters(chat_id: int, session_key: str) -> None:
    info = portal.SESSIONS[session_key]
    if not info["semesters"]:
        send(
            chat_id,
            f"🎓 <b>Session {session_key}</b>\n\n"
            "Is session ka result abhi portal par nahi aaya hai — abhi admission chal raha hai.\n"
            "Result aate hi marksheet yahin se download ho jayegi.",
            [[url_btn("🌐 Official Portal", portal.OFFICIAL_HOME)],
             [btn("⬅️ Dusra Session", "menu")]],
        )
        return
    sems = [btn(f"📄 {label}", f"sem:{session_key}:{i}")
            for i, (label, _u) in enumerate(info["semesters"])]
    kb = two_per_row(sems) + [[btn("⬅️ Back", "menu")]]
    send(chat_id, f"🎓 <b>Session {session_key}</b>\n\nApna semester chuno 👇", kb)


def ask_reg(chat_id: int, session_key: str, sem_idx: int) -> None:
    label = portal.SESSIONS[session_key]["semesters"][sem_idx][0]
    state.set_flow(chat_id, {"step": "await_reg", "session_key": session_key,
                             "semester_idx": sem_idx})
    send(
        chat_id,
        f"📄 <b>{session_key} • {label}</b>\n\n"
        "✍️ Apna <b>Registration Number</b> likh kar bhejo.\n"
        "Ye number tumhari registration slip par hota hai.",
        [[btn("❌ Cancel", "menu")]],
    )


def ask_roll(chat_id: int, flow: dict) -> None:
    flow = {**flow, "step": "await_roll"}
    state.set_flow(chat_id, flow)
    send(
        chat_id,
        "✍️ Ab apna <b>Roll Number</b> likh kar bhejo.\n"
        "Ye number tumhare admit card par hota hai.",
        [[btn("❌ Cancel", "menu")]],
    )


def error_card(chat_id: int, message: str, session_key: str = "", sem_idx: int = -1) -> None:
    kb = []
    if session_key and sem_idx >= 0:
        kb.append([btn("🔄 Phir Try Karo", f"sem:{session_key}:{sem_idx}")])
    kb.append([url_btn("🌐 Official Portal", portal.OFFICIAL_HOME)])
    kb.append([btn("🏠 Menu", "menu")])
    send(chat_id, f"⚠️ <b>Ek dikkat aayi</b>\n\n{message}", kb)


def limit_card(chat_id: int) -> None:
    send(
        chat_id,
        "📌 <b>Aaj ke 10 download pure ho gaye hain.</b>\n\n"
        "Kal phir yahin se free download kar sakte ho. "
        "Agar abhi zaroorat hai to official portal se bhi dekh sakte ho.",
        [[url_btn("🌐 Official Portal", portal.OFFICIAL_HOME)],
         [btn("🏠 Menu", "menu")]],
    )


# ------------------------------------------------------------------- captcha

_CAPTCHA_CHARS = "ABCEFGHJKLMNPQRSTWXYZabcefghjkmnpqrstwxyz0123456789"


def make_captcha() -> tuple[str, bytes]:
    from PIL import Image, ImageDraw, ImageFont

    code = "".join(random.choice(_CAPTCHA_CHARS) for _ in range(6))
    img = Image.new("RGB", (240, 80), (245, 248, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    except Exception:
        font = ImageFont.load_default()
    for _ in range(6):
        x1, y1 = random.randint(0, 240), random.randint(0, 80)
        x2, y2 = random.randint(0, 240), random.randint(0, 80)
        draw.line([(x1, y1), (x2, y2)], fill=(170, 185, 220), width=1)
    x = 18
    for ch in code:
        layer = Image.new("RGBA", (40, 50), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.text((4, 4), ch, font=font, fill=(29, 58, 110, 255))
        layer = layer.rotate(random.randint(-22, 22), expand=True)
        img.paste(layer, (x, random.randint(8, 22)), layer)
        x += 34
    for _ in range(90):
        draw.point((random.randint(0, 240), random.randint(0, 80)), fill=(150, 165, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return code, buf.getvalue()


def _form_to_dict(info: FormInfo) -> dict:
    return {
        "page_url": info.page_url, "action": info.action, "method": info.method,
        "fields": info.fields, "reg_field": info.reg_field, "roll_field": info.roll_field,
        "captcha_field": info.captcha_field, "captcha_kind": info.captcha_kind,
        "captcha_img_url": info.captcha_img_url,
    }


def _form_from_dict(d: dict) -> FormInfo:
    return FormInfo(**d)


def send_captcha(chat_id: int, flow: dict, image: bytes, code_for_check: str,
                 form: FormInfo, cookies: dict) -> None:
    flow = {**flow, "step": "await_captcha", "captcha_code": code_for_check,
            "form": _form_to_dict(form), "cookies": cookies}
    state.set_flow(chat_id, flow)
    tg(
        "sendPhoto",
        {"chat_id": chat_id,
         "caption": "🔐 <b>Captcha</b>\nUpar photo me dikh raha code yahan likh kar bhejo.",
         "parse_mode": "HTML"},
        files={"photo": ("captcha.png", image, "image/png")},
    )


# --------------------------------------------------------------- download flow

def start_download(chat_id: int, flow: dict) -> None:
    if state.today_count(chat_id) >= DAILY_LIMIT:
        state.clear_flow(chat_id)
        limit_card(chat_id)
        return
    session_key = flow["session_key"]
    sem_idx = int(flow["semester_idx"])
    sem_label, url = portal.SESSIONS[session_key]["semesters"][sem_idx]
    send(chat_id, "⏳ <b>Portal se marksheet la raha hoon...</b>\nThoda intezaar karo.")
    try:
        sess, info = portal.fetch_form(url)
        cookies = portal.cookies_of(sess)
        if info.captcha_kind == "image":
            img = portal.fetch_captcha_image(sess, info)
            if img:
                send_captcha(chat_id, flow, img, "", info, cookies)
                return
        if info.captcha_kind == "canvas":
            code, img = make_captcha()
            send_captcha(chat_id, flow, img, code, info, cookies)
            return
        result = portal.submit_result(sess, info, flow["reg_no"], flow["roll_no"])
        deliver(chat_id, flow, result, sem_label)
    except PortalError as e:
        state.clear_flow(chat_id)
        error_card(chat_id, e.message, session_key, sem_idx)
    except Exception:
        state.clear_flow(chat_id)
        error_card(chat_id, "Kuch technical dikkat aa gayi. Thodi der baad phir try karo.",
                   session_key, sem_idx)


def captcha_submit(chat_id: int, flow: dict, typed_code: str) -> None:
    session_key = flow["session_key"]
    sem_idx = int(flow["semester_idx"])
    sem_label = portal.SESSIONS[session_key]["semesters"][sem_idx][0]
    try:
        form = _form_from_dict(flow["form"])
        sess = portal.session_with_cookies(flow.get("cookies") or {})
        send(chat_id, "⏳ <b>Portal se marksheet la raha hoon...</b>\nThoda intezaar karo.")
        result = portal.submit_result(sess, form, flow["reg_no"], flow["roll_no"], typed_code)
        deliver(chat_id, flow, result, sem_label)
    except PortalError as e:
        state.clear_flow(chat_id)
        error_card(chat_id, e.message, session_key, sem_idx)
    except Exception:
        state.clear_flow(chat_id)
        error_card(chat_id, "Kuch technical dikkat aa gayi. Thodi der baad phir try karo.",
                   session_key, sem_idx)


def deliver(chat_id: int, flow: dict, result, sem_label: str) -> None:
    session_key = flow["session_key"]
    pdf = result.pdf_bytes or build_marksheet_pdf(result, session_key, sem_label)
    d = result.details
    lines = ["✅ <b>Marksheet mil gayi!</b>", ""]
    if d.get("Name"):
        lines.append(f"👤 <b>Name:</b> {d['Name']}")
    lines.append(f"🎓 <b>Session:</b> {session_key} &nbsp;|&nbsp; <b>Semester:</b> {sem_label}")
    if d.get("Registration No"):
        lines.append(f"🪪 <b>Registration:</b> {d['Registration No']}")
    if d.get("Roll No"):
        lines.append(f"🔢 <b>Roll No:</b> {d['Roll No']}")
    if d.get("Total Marks"):
        lines.append(f"📊 <b>Total Marks:</b> {d['Total Marks']}")
    if d.get("SGPA"):
        lines.append(f"📈 <b>SGPA:</b> {d['SGPA']}")
    if d.get("Result"):
        lines.append(f"🏅 <b>Result:</b> {d['Result']}")
    lines.append("")
    lines.append("📄 PDF neeche bhej raha hoon — download karke print bhi kar sakte ho.")
    send(chat_id, "\n".join(lines))
    fname = f"Marksheet_{session_key}_{sem_label}.pdf"
    tg(
        "sendDocument",
        {"chat_id": chat_id,
         "caption": f"📄 {session_key} {sem_label} Marksheet — MU Gaya Bot",
         "parse_mode": "HTML"},
        files={"document": (fname, pdf, "application/pdf")},
    )
    count = state.record_success(chat_id)
    state.clear_flow(chat_id)
    send(
        chat_id,
        f"🎉 Ho gaya! Aaj ke <b>{count}/10</b> free download use hue.\n"
        "Aur kisi ki marksheet chahiye to neeche se shuru karo 👇",
        [[btn("📥 Ek Aur Marksheet", "menu")]],
    )


# ------------------------------------------------------------------ handlers

def _valid_reg(value: str) -> bool:
    v = value.replace(" ", "").replace("-", "")
    return len(v) >= 6 and v.isalnum()


def _valid_roll(value: str, session_key: str) -> bool:
    v = value.replace(" ", "")
    if not v.isdigit():
        return False
    need = portal.SESSIONS[session_key].get("roll_len")
    if need:
        return len(v) == int(need)
    return 6 <= len(v) <= 15


def handle_message(chat_id: int, text: str) -> None:
    text = (text or "").strip()
    if text.startswith("/start"):
        show_welcome(chat_id)
        return
    flow = state.get_flow(chat_id)
    if not flow:
        show_welcome(chat_id)
        return
    step = flow.get("step")
    if step == "await_reg":
        if not _valid_reg(text):
            send(chat_id,
                 "⚠️ Ye registration number sahi nahi lag raha.\n"
                 "Registration slip par jo number hai, wahi pura likh kar bhejo.",
                 [[btn("❌ Cancel", "menu")]])
            return
        flow["reg_no"] = text.replace(" ", "")
        ask_roll(chat_id, flow)
    elif step == "await_roll":
        if not _valid_roll(text, flow["session_key"]):
            need = portal.SESSIONS[flow["session_key"]].get("roll_len")
            hint = f"Roll number {need} ank ka hota hai. " if need else ""
            send(chat_id,
                 f"⚠️ Ye roll number sahi nahi lag raha.\n{hint}"
                 "Admit card par jo roll number hai, wahi likh kar bhejo.",
                 [[btn("❌ Cancel", "menu")]])
            return
        flow["roll_no"] = text.replace(" ", "")
        flow["step"] = "downloading"
        state.set_flow(chat_id, flow)
        start_download(chat_id, flow)
    elif step == "await_captcha":
        expected = (flow.get("captcha_code") or "").strip()
        if expected and text.strip().lower() != expected.lower():
            attempts = int(flow.get("attempts") or 0) + 1
            if attempts >= 3:
                state.clear_flow(chat_id)
                error_card(chat_id, "Captcha 3 baar galat ho gaya. Phir se shuru karo.",
                           flow["session_key"], int(flow["semester_idx"]))
                return
            flow["attempts"] = attempts
            form = _form_from_dict(flow["form"])
            code, img = make_captcha()
            send(chat_id, "⚠️ Captcha galat hai. Nayi photo bhej raha hoon, dhyaan se dekho.")
            send_captcha(chat_id, flow, img, code, form, flow.get("cookies") or {})
            return
        captcha_submit(chat_id, flow, text.strip())
    else:
        show_welcome(chat_id)


def handle_callback(chat_id: int, data: str) -> None:
    if data == "menu":
        show_welcome(chat_id)
    elif data == "how":
        show_how(chat_id)
    elif data.startswith("sess:"):
        show_semesters(chat_id, data.split(":", 1)[1])
    elif data.startswith("sem:"):
        _t, session_key, idx = data.split(":")
        ask_reg(chat_id, session_key, int(idx))
    else:
        show_welcome(chat_id)


def handle_update(update: dict) -> None:
    if state.seen_update(int(update.get("update_id", 0))):
        return
    if "callback_query" in update:
        cq = update["callback_query"]
        tg("answerCallbackQuery", {"callback_query_id": cq["id"]})
        handle_callback(cq["message"]["chat"]["id"], cq.get("data", ""))
    elif "message" in update:
        msg = update["message"]
        handle_message(msg["chat"]["id"], msg.get("text", ""))


# --------------------------------------------------------------- HTTP handler

class handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, text: str) -> None:
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        setup = (params.get("setup") or [""])[0]
        secret = os.environ.get("SETUP_SECRET", "")
        if setup and secret and setup == secret:
            host = self.headers.get("host", "")
            webhook_url = f"https://{host}/api/webhook"
            result = tg("setWebhook", {
                "url": webhook_url,
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": True,
            })
            tg("setMyCommands", {"commands": []})
            self._reply(200, f"Webhook set: {webhook_url}\n{json.dumps(result)}")
            return
        if setup:
            self._reply(403, "Wrong setup secret.")
            return
        self._reply(200, "MuGayaBot is running.")

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("content-length") or 0)
            update = json.loads(self.rfile.read(length) or b"{}")
            handle_update(update)
        except Exception:
            pass  # always answer 200 so Telegram does not retry forever
        self._reply(200, "ok")

    def log_message(self, *args) -> None:  # keep function logs clean
        pass
