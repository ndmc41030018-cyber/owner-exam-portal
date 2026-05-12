from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import html
import json
import mimetypes
import os
import posixpath
import re
import secrets
import shutil
import smtplib
import sqlite3
import sys
import tempfile
import urllib.parse
import zipfile
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data")).resolve()
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", ROOT / "uploads")).resolve()
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = Path(os.environ.get("DB_PATH", DATA_DIR / "exam_portal.sqlite3")).resolve()

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin")
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
DEFAULT_EMAIL_FROM = os.environ.get("SMTP_FROM", "pharmacy9118@gmail.com")

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(ts: dt.datetime | None = None) -> str:
    return (ts or utcnow()).isoformat(timespec="seconds")


def parse_iso(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    ensure_dirs()
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position INTEGER NOT NULL,
                prompt_html TEXT NOT NULL,
                choices_json TEXT NOT NULL,
                answer_label TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                student_id TEXT NOT NULL,
                email TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                submitted_at TEXT,
                score INTEGER,
                total INTEGER,
                submit_reason TEXT,
                email_sent_at TEXT,
                email_error TEXT
            );

            CREATE TABLE IF NOT EXISTS answers (
                submission_id INTEGER NOT NULL,
                question_id INTEGER NOT NULL,
                answer_label TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (submission_id, question_id),
                FOREIGN KEY (submission_id) REFERENCES submissions(id),
                FOREIGN KEY (question_id) REFERENCES questions(id)
            );
            """
        )
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(submissions)").fetchall()
        }
        if "submit_reason" not in columns:
            conn.execute("ALTER TABLE submissions ADD COLUMN submit_reason TEXT")
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('exam_title', 'Exam')")
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('duration_minutes', '90')")


def get_setting(key: str, default: str = "") -> str:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def all_questions() -> list[sqlite3.Row]:
    with db() as conn:
        return list(
            conn.execute(
                "SELECT * FROM questions WHERE active = 1 ORDER BY position, id"
            ).fetchall()
        )


def html_page(title: str, body: str, *, admin: bool = False) -> bytes:
    nav = (
        """
        <nav class="topbar">
          <a class="brand" href="/">Exam Portal</a>
          <div class="navlinks">
            <a href="/admin">Admin</a>
            <a href="/admin/submissions">Submissions</a>
          </div>
        </nav>
        """
        if admin
        else """
        <nav class="topbar">
          <a class="brand" href="/">Exam Portal</a>
        </nav>
        """
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f6f7f4;
      --ink: #17211c;
      --muted: #657169;
      --line: #d8ded6;
      --panel: #ffffff;
      --accent: #246b59;
      --accent-strong: #17483e;
      --danger: #9b2d20;
      --warn: #8a6400;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: Arial, Helvetica, sans-serif;
      line-height: 1.45;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .topbar {{
      height: 58px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 24px;
      border-bottom: 1px solid var(--line);
      background: rgba(255,255,255,.92);
      position: sticky;
      top: 0;
      z-index: 3;
    }}
    .brand {{ font-weight: 800; color: var(--ink); }}
    .navlinks {{ display: flex; gap: 18px; font-size: 14px; }}
    main {{ width: min(1060px, calc(100% - 32px)); margin: 28px auto 52px; }}
    .panel {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 24px;
      box-shadow: 0 10px 25px rgba(30, 46, 40, .06);
    }}
    .stack {{ display: grid; gap: 18px; }}
    h1 {{ margin: 0 0 8px; font-size: clamp(28px, 4vw, 44px); line-height: 1.05; }}
    h2 {{ margin: 0 0 12px; font-size: 22px; }}
    h3 {{ margin: 0 0 8px; font-size: 18px; }}
    p {{ margin: 0 0 12px; }}
    .muted {{ color: var(--muted); }}
    .grid {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); }}
    label {{ display: grid; gap: 7px; font-weight: 700; font-size: 14px; }}
    input, textarea, select {{
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 11px 12px;
      font: inherit;
      background: #fff;
      color: var(--ink);
    }}
    textarea {{ min-height: 130px; resize: vertical; font-family: Consolas, monospace; font-size: 13px; }}
    button, .button {{
      appearance: none;
      border: 0;
      border-radius: 6px;
      padding: 11px 16px;
      font: inherit;
      font-weight: 800;
      background: var(--accent);
      color: white;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 42px;
    }}
    button:hover, .button:hover {{ background: var(--accent-strong); text-decoration: none; }}
    .secondary {{ background: #e9eee8; color: var(--ink); }}
    .secondary:hover {{ background: #dce5dd; }}
    .danger {{ background: var(--danger); }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
    .timer {{
      position: fixed;
      top: 72px;
      right: 24px;
      padding: 10px 14px;
      border-radius: 8px;
      background: #14231d;
      color: #fff;
      font-weight: 900;
      z-index: 4;
      min-width: 122px;
      text-align: center;
    }}
    .question-media, .choice img, .prompt img {{
      max-width: 100%;
      height: auto;
      border-radius: 6px;
      border: 1px solid var(--line);
      margin-top: 8px;
    }}
    .choice {{
      display: grid;
      grid-template-columns: 22px 1fr;
      gap: 12px;
      padding: 14px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      cursor: pointer;
    }}
    .choice:hover {{ border-color: var(--accent); }}
    .choice input {{ width: 18px; margin-top: 3px; }}
    .exam-lock, .exam-lock * {{
      -webkit-user-select: none;
      user-select: none;
    }}
    .exam-layout {{ display: grid; gap: 16px; grid-template-columns: 180px 1fr; align-items: start; }}
    .question-nav {{
      position: sticky;
      top: 84px;
      display: grid;
      gap: 8px;
      grid-template-columns: repeat(4, minmax(0, 1fr));
    }}
    .question-nav button {{
      min-height: 38px;
      padding: 0;
      background: #e9eee8;
      color: var(--ink);
      border: 1px solid var(--line);
    }}
    .question-nav button.current {{ background: var(--accent); color: #fff; }}
    .question-nav button.answered {{ border-color: var(--accent); box-shadow: inset 0 -3px 0 var(--accent); }}
    .anti-cheat {{
      border-left: 4px solid var(--danger);
      background: #fff0ed;
      padding: 10px 12px;
      font-size: 13px;
    }}
    .exam-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .nav-jump {{
      min-width: 118px;
    }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid var(--line); }}
    th, td {{ padding: 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
    th {{ background: #eef3ed; font-size: 13px; }}
    .notice {{ border-left: 4px solid var(--accent); padding: 12px 14px; background: #edf5f1; }}
    .warning {{ border-left-color: var(--warn); background: #fff7da; }}
    .error {{ border-left-color: var(--danger); background: #ffe9e5; }}
    .small {{ font-size: 13px; }}
    @media (max-width: 720px) {{
      .topbar {{ padding: 0 16px; }}
      main {{ width: min(100% - 24px, 1060px); margin-top: 20px; }}
      .panel {{ padding: 18px; }}
      .timer {{ top: 64px; right: 12px; }}
      .exam-layout {{ grid-template-columns: 1fr; }}
      .question-nav {{ position: static; grid-template-columns: repeat(8, minmax(0, 1fr)); }}
    }}
  </style>
</head>
<body>
  {nav}
  <main>{body}</main>
</body>
</html>""".encode("utf-8")


def sign(value: str) -> str:
    digest = hmac.new(SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()
    return f"{value}.{digest}"


def verify_signed(value: str) -> str | None:
    if "." not in value:
        return None
    raw, digest = value.rsplit(".", 1)
    expected = hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return raw if hmac.compare_digest(digest, expected) else None


def strip_tags(value: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def absolutize_media(value: str) -> str:
    base_url = os.environ.get("BASE_URL", "").rstrip("/")
    if not base_url:
        return value
    return re.sub(r'src="(/media/[^"]+)"', f'src="{base_url}\\1"', value)


def redirect(path: str) -> tuple[int, dict[str, str], bytes]:
    return 303, {"Location": path}, b""


def parse_cookies(header: str | None) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if not header:
        return cookies
    for part in header.split(";"):
        if "=" in part:
            key, value = part.strip().split("=", 1)
            cookies[key] = value
    return cookies


def parse_urlencoded(body: bytes) -> dict[str, str]:
    parsed = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def parse_multipart(content_type: str, body: bytes) -> dict[str, dict[str, object]]:
    match = re.search(r"boundary=(?:\"([^\"]+)\"|([^;]+))", content_type)
    if not match:
        return {}
    boundary = (match.group(1) or match.group(2)).encode()
    result: dict[str, dict[str, object]] = {}
    for raw_part in body.split(b"--" + boundary):
        raw_part = raw_part.strip(b"\r\n")
        if not raw_part or raw_part == b"--":
            continue
        if raw_part.endswith(b"--"):
            raw_part = raw_part[:-2]
        header_blob, _, content = raw_part.partition(b"\r\n\r\n")
        headers = header_blob.decode("utf-8", errors="replace").split("\r\n")
        disposition = next((h for h in headers if h.lower().startswith("content-disposition:")), "")
        name_match = re.search(r'name="([^"]+)"', disposition)
        if not name_match:
            continue
        filename_match = re.search(r'filename="([^"]*)"', disposition)
        name = name_match.group(1)
        result[name] = {
            "filename": filename_match.group(1) if filename_match else "",
            "content": content.rstrip(b"\r\n"),
        }
    return result


def read_rels(zf: zipfile.ZipFile) -> dict[str, str]:
    rels: dict[str, str] = {}
    try:
        xml = zf.read("word/_rels/document.xml.rels")
    except KeyError:
        return rels
    root = ET.fromstring(xml)
    for rel in root.findall("rel:Relationship", NS):
        rel_id = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "")
        if rel_id and target:
            rels[rel_id] = "word/" + target.lstrip("/")
    return rels


def run_is_bold(run: ET.Element) -> bool:
    rpr = run.find("w:rPr", NS)
    if rpr is None:
        return False
    bold = rpr.find("w:b", NS)
    if bold is None:
        return False
    value = bold.attrib.get(f"{{{NS['w']}}}val")
    return value not in {"0", "false", "False"}


def paragraph_content(
    para: ET.Element,
    zf: zipfile.ZipFile,
    rels: dict[str, str],
    import_id: str,
) -> tuple[str, str, bool]:
    html_parts: list[str] = []
    text_parts: list[str] = []
    has_bold_text = False
    image_idx = 0

    for run in para.findall("w:r", NS):
        bold = run_is_bold(run)
        run_text = ""
        for node in run:
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t":
                run_text += node.text or ""
            elif tag == "tab":
                run_text += " "
            elif tag == "br":
                run_text += "\n"
        if run_text:
            text_parts.append(run_text)
            escaped = html.escape(run_text).replace("\n", "<br>")
            html_parts.append(f"<strong>{escaped}</strong>" if bold else escaped)
            if bold and run_text.strip():
                has_bold_text = True

        for blip in run.findall(".//a:blip", NS):
            embed_id = blip.attrib.get(f"{{{NS['r']}}}embed")
            media_path = rels.get(embed_id or "")
            if not media_path:
                continue
            try:
                media_bytes = zf.read(media_path)
            except KeyError:
                continue
            suffix = Path(media_path).suffix or ".bin"
            image_idx += 1
            filename = f"{import_id}-{secrets.token_hex(5)}-{image_idx}{suffix}"
            target = MEDIA_DIR / filename
            target.write_bytes(media_bytes)
            html_parts.append(f'<img class="question-media" src="/media/{html.escape(filename)}" alt="">')

    return "".join(html_parts).strip(), "".join(text_parts).strip(), has_bold_text


CHOICE_RE = re.compile(r"^\s*(?:\(?([A-Ha-h])\)?[\.\)]|([A-Ha-h])\s*[-:])\s+")
QUESTION_RE = re.compile(r"^\s*(?:Q(?:uestion)?\s*)?(\d+)[\.\)]\s+", re.I)


def import_docx(docx_path: Path) -> tuple[int, list[str]]:
    warnings: list[str] = []
    import_id = secrets.token_hex(6)
    media_before = {p.name for p in MEDIA_DIR.glob("*")}
    questions: list[dict[str, object]] = []
    current: dict[str, object] | None = None

    try:
        with zipfile.ZipFile(docx_path) as zf:
            rels = read_rels(zf)
            document = ET.fromstring(zf.read("word/document.xml"))
            body = document.find("w:body", NS)
            if body is None:
                raise ValueError("The Word document has no readable body.")
            for para in body.findall("w:p", NS):
                para_html, para_text, bold = paragraph_content(para, zf, rels, import_id)
                if not para_text and not para_html:
                    continue

                choice_match = CHOICE_RE.match(para_text)
                question_match = QUESTION_RE.match(para_text)

                if question_match:
                    current = {"prompt": para_html, "choices": []}
                    questions.append(current)
                    continue

                if choice_match and current is not None:
                    label = (choice_match.group(1) or choice_match.group(2) or "").upper()
                    choices = current["choices"]
                    assert isinstance(choices, list)
                    choices.append({"label": label, "html": para_html, "correct": bool(bold)})
                    continue

                if current is None:
                    current = {"prompt": para_html, "choices": []}
                    questions.append(current)
                else:
                    choices = current["choices"]
                    assert isinstance(choices, list)
                    if choices:
                        choices[-1]["html"] = str(choices[-1]["html"]) + "<br>" + para_html
                        choices[-1]["correct"] = bool(choices[-1].get("correct")) or bool(bold)
                    else:
                        current["prompt"] = str(current["prompt"]) + "<br>" + para_html
    except Exception:
        for file in MEDIA_DIR.glob(f"{import_id}-*"):
            file.unlink(missing_ok=True)
        raise

    cleaned: list[tuple[str, list[dict[str, str]], str]] = []
    for idx, item in enumerate(questions, start=1):
        choices_raw = item.get("choices", [])
        if not isinstance(choices_raw, list) or len(choices_raw) < 2:
            warnings.append(f"Question {idx} was skipped because fewer than two choices were detected.")
            continue
        correct = [str(c["label"]).upper() for c in choices_raw if c.get("correct")]
        if not correct:
            warnings.append(f"Question {idx} was imported but no bold correct answer was detected.")
            answer_label = str(choices_raw[0]["label"]).upper()
        elif len(set(correct)) > 1:
            warnings.append(f"Question {idx} has more than one bold choice; {correct[0]} was used.")
            answer_label = correct[0]
        else:
            answer_label = correct[0]
        choices = [
            {"label": str(choice["label"]).upper(), "html": str(choice["html"])}
            for choice in choices_raw
        ]
        cleaned.append((str(item.get("prompt", "")), choices, answer_label))

    if not cleaned:
        for file in MEDIA_DIR.glob(f"{import_id}-*"):
            file.unlink(missing_ok=True)
        raise ValueError("No usable multiple-choice questions were found.")

    with db() as conn:
        conn.execute("DELETE FROM answers")
        conn.execute("DELETE FROM submissions")
        conn.execute("DELETE FROM questions")
        for pos, (prompt, choices, answer) in enumerate(cleaned, start=1):
            conn.execute(
                "INSERT INTO questions(position, prompt_html, choices_json, answer_label, created_at) "
                "VALUES(?, ?, ?, ?, ?)",
                (pos, prompt, json.dumps(choices), answer, iso()),
            )

    for file in MEDIA_DIR.glob("*"):
        if file.name not in media_before and not file.name.startswith(import_id):
            file.unlink(missing_ok=True)
    return len(cleaned), warnings


def calculate_score(submission_id: int) -> tuple[int, int]:
    with db() as conn:
        rows = conn.execute(
            """
            SELECT q.answer_label, a.answer_label AS selected
            FROM questions q
            LEFT JOIN answers a ON a.question_id = q.id AND a.submission_id = ?
            WHERE q.active = 1
            ORDER BY q.position
            """,
            (submission_id,),
        ).fetchall()
    total = len(rows)
    score = sum(1 for row in rows if row["selected"] and row["selected"] == row["answer_label"])
    return score, total


def finalize_submission(submission_id: int, reason: str = "submitted") -> None:
    with db() as conn:
        row = conn.execute("SELECT submitted_at FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        if not row or row["submitted_at"]:
            return
        score, total = calculate_score(submission_id)
        conn.execute(
            "UPDATE submissions SET submitted_at = ?, score = ?, total = ?, submit_reason = ? WHERE id = ?",
            (iso(), score, total, reason, submission_id),
        )
    try:
        send_result_email(submission_id)
    except Exception as exc:
        with db() as conn:
            conn.execute(
                "UPDATE submissions SET email_error = ? WHERE id = ?",
                (str(exc)[:500], submission_id),
            )


def submission_detail(submission_id: int) -> tuple[sqlite3.Row, list[sqlite3.Row]]:
    with db() as conn:
        submission = conn.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        rows = list(
            conn.execute(
                """
                SELECT q.position, q.prompt_html, q.choices_json, q.answer_label, a.answer_label AS selected
                FROM questions q
                LEFT JOIN answers a ON a.question_id = q.id AND a.submission_id = ?
                WHERE q.active = 1
                ORDER BY q.position
                """,
                (submission_id,),
            ).fetchall()
        )
    if submission is None:
        raise ValueError("Submission not found.")
    return submission, rows


def send_result_email(submission_id: int) -> None:
    smtp_user = os.environ.get("SMTP_USERNAME", "")
    smtp_password = os.environ.get("SMTP_PASSWORD", "")
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    if not smtp_user or not smtp_password:
        raise RuntimeError("SMTP_USERNAME and SMTP_PASSWORD are not configured.")

    submission, rows = submission_detail(submission_id)
    subject = f"{get_setting('exam_title', 'Exam')} result: {submission['score']}/{submission['total']}"
    plain_lines = [
        f"Name: {submission['name']}",
        f"ID: {submission['student_id']}",
        f"Score: {submission['score']} / {submission['total']}",
        "",
    ]
    html_rows = [
        f"<h2>{html.escape(get_setting('exam_title', 'Exam'))}</h2>",
        f"<p><strong>Name:</strong> {html.escape(submission['name'])}<br>",
        f"<strong>ID:</strong> {html.escape(submission['student_id'])}<br>",
        f"<strong>Score:</strong> {submission['score']} / {submission['total']}</p>",
    ]
    for row in rows:
        choices = json.loads(row["choices_json"])
        selected = row["selected"] or "(blank)"
        plain_lines.append(f"Question {row['position']}: {strip_tags(row['prompt_html'])}")
        html_rows.append(f"<h3>Question {row['position']}</h3><div>{absolutize_media(row['prompt_html'])}</div><ul>")
        for choice in choices:
            marker = ""
            if choice["label"] == selected:
                marker += "Your answer. "
            if choice["label"] == row["answer_label"]:
                marker += "Correct answer."
            plain_lines.append(f"  {choice['label']}. {strip_tags(choice['html'])} {marker}".rstrip())
            html_rows.append(
                "<li>"
                f"<strong>{html.escape(choice['label'])}.</strong> {absolutize_media(choice['html'])}"
                f" <em>{html.escape(marker)}</em>"
                "</li>"
            )
        plain_lines.extend([f"Selected: {selected}", f"Correct: {row['answer_label']}", ""])
        html_rows.append("</ul>")

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = DEFAULT_EMAIL_FROM
    message["To"] = submission["email"]
    message.attach(MIMEText("\n".join(plain_lines), "plain", "utf-8"))
    message.attach(MIMEText("\n".join(html_rows), "html", "utf-8"))

    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(smtp_user, smtp_password)
        smtp.send_message(message)

    with db() as conn:
        conn.execute(
            "UPDATE submissions SET email_sent_at = ?, email_error = NULL WHERE id = ?",
            (iso(), submission_id),
        )


def flash_notice(message: str, kind: str = "notice") -> str:
    return f'<div class="notice {html.escape(kind)}">{html.escape(message)}</div>'


class ExamHandler(BaseHTTPRequestHandler):
    server_version = "ExamPortal/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args))

    def send_result(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        headers.setdefault("Content-Type", "text/html; charset=utf-8")
        headers.setdefault("Content-Length", str(len(body)))
        headers.setdefault("Cache-Control", "no-store")
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length)

    def query(self) -> dict[str, str]:
        parsed = urllib.parse.urlparse(self.path)
        values = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        return {key: value[-1] if value else "" for key, value in values.items()}

    def route_path(self) -> str:
        return urllib.parse.urlparse(self.path).path

    def is_admin(self) -> bool:
        cookies = parse_cookies(self.headers.get("Cookie"))
        raw = cookies.get("admin_session", "")
        return verify_signed(raw) == "admin"

    def require_admin(self) -> bool:
        if self.is_admin():
            return True
        self.send_result(*redirect("/admin/login"))
        return False

    def do_GET(self) -> None:
        try:
            path = self.route_path()
            if path == "/":
                self.handle_home()
            elif path == "/exam":
                self.handle_exam()
            elif path == "/done":
                self.handle_done()
            elif path == "/admin/login":
                self.handle_admin_login()
            elif path == "/admin":
                self.handle_admin()
            elif path == "/admin/questions":
                self.handle_admin_questions()
            elif path == "/admin/submissions":
                self.handle_admin_submissions()
            elif path == "/admin/export.csv":
                self.handle_export()
            elif path.startswith("/media/"):
                self.handle_media(path)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            body = html_page("Error", f"<div class='panel'><h1>Error</h1><p>{html.escape(str(exc))}</p></div>")
            self.send_result(500, {}, body)

    def do_POST(self) -> None:
        try:
            path = self.route_path()
            if path == "/start":
                self.handle_start()
            elif path == "/answer":
                self.handle_answer()
            elif path == "/force-submit":
                self.handle_force_submit()
            elif path == "/admin/login":
                self.handle_admin_login_post()
            elif path == "/admin/upload":
                self.handle_admin_upload()
            elif path == "/admin/question":
                self.handle_admin_question_post()
            elif path == "/admin/logout":
                self.handle_admin_logout()
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            body = html_page("Error", f"<div class='panel'><h1>Error</h1><p>{html.escape(str(exc))}</p></div>")
            self.send_result(500, {}, body)

    def handle_home(self) -> None:
        question_count = len(all_questions())
        title = get_setting("exam_title", "Exam")
        duration = get_setting("duration_minutes", "90")
        disabled = "disabled" if question_count == 0 else ""
        notice = flash_notice("No questions have been uploaded yet.", "warning") if question_count == 0 else ""
        body = f"""
        <section class="panel stack">
          <div>
            <h1>{html.escape(title)}</h1>
            <p class="muted">{question_count} questions. Time limit: {html.escape(duration)} minutes.</p>
          </div>
          {notice}
          <form method="post" action="/start" class="stack">
            <div class="grid">
              <label>Name<input required name="name" autocomplete="name"></label>
              <label>ID<input required name="student_id" autocomplete="off"></label>
              <label>Email<input required type="email" name="email" autocomplete="email"></label>
            </div>
            <div class="actions">
              <button {disabled}>Start</button>
            </div>
          </form>
        </section>
        """
        self.send_result(200, {}, html_page(title, body))

    def handle_start(self) -> None:
        form = parse_urlencoded(self.read_body())
        name = form.get("name", "").strip()
        student_id = form.get("student_id", "").strip()
        email_addr = form.get("email", "").strip()
        if not name or not student_id or "@" not in email_addr:
            self.send_result(*redirect("/"))
            return
        if not all_questions():
            self.send_result(*redirect("/"))
            return
        duration = max(1, int(get_setting("duration_minutes", "90")))
        started = utcnow()
        ends = started + dt.timedelta(minutes=duration)
        token = secrets.token_urlsafe(24)
        with db() as conn:
            conn.execute(
                "INSERT INTO submissions(token, name, student_id, email, started_at, ends_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (token, name, student_id, email_addr, started.isoformat(timespec="seconds"), ends.isoformat(timespec="seconds")),
            )
        self.send_result(*redirect(f"/exam?token={urllib.parse.quote(token)}&q=1"))

    def get_submission_by_token(self, token: str) -> sqlite3.Row | None:
        with db() as conn:
            return conn.execute("SELECT * FROM submissions WHERE token = ?", (token,)).fetchone()

    def save_answer(self, submission_id: int, question_id: int, answer_label: str) -> None:
        if not answer_label or not question_id:
            return
        with db() as conn:
            conn.execute(
                "INSERT INTO answers(submission_id, question_id, answer_label, updated_at) "
                "VALUES(?, ?, ?, ?) "
                "ON CONFLICT(submission_id, question_id) DO UPDATE "
                "SET answer_label = excluded.answer_label, updated_at = excluded.updated_at",
                (submission_id, question_id, answer_label, iso()),
            )

    def handle_exam(self) -> None:
        values = self.query()
        token = values.get("token", "")
        index = max(1, int(values.get("q", "1") or "1"))
        submission = self.get_submission_by_token(token)
        if submission is None:
            self.send_result(*redirect("/"))
            return
        if submission["submitted_at"]:
            self.send_result(*redirect(f"/done?token={urllib.parse.quote(token)}"))
            return
        if utcnow() >= parse_iso(submission["ends_at"]):
            finalize_submission(submission["id"], "time_expired")
            self.send_result(*redirect(f"/done?token={urllib.parse.quote(token)}"))
            return

        questions = all_questions()
        index = min(index, len(questions))
        question = questions[index - 1]
        choices = json.loads(question["choices_json"])
        with db() as conn:
            answer = conn.execute(
                "SELECT answer_label FROM answers WHERE submission_id = ? AND question_id = ?",
                (submission["id"], question["id"]),
            ).fetchone()
            answered_ids = {
                row["question_id"]
                for row in conn.execute(
                    "SELECT question_id FROM answers WHERE submission_id = ?",
                    (submission["id"],),
                ).fetchall()
            }
        selected = answer["answer_label"] if answer else ""
        nav_html = ""
        for nav_index, nav_question in enumerate(questions, start=1):
            classes = []
            if nav_index == index:
                classes.append("current")
            if nav_question["id"] in answered_ids:
                classes.append("answered")
            nav_html += (
                f'<button class="{" ".join(classes)}" name="action" '
                f'value="goto:{nav_index}" title="Question {nav_index}">{nav_index}</button>'
            )
        choice_html = ""
        for choice in choices:
            checked = "checked" if choice["label"] == selected else ""
            choice_html += f"""
              <label class="choice">
                <input type="radio" name="answer_label" value="{html.escape(choice['label'])}" {checked}>
                <span><strong>{html.escape(choice['label'])}.</strong> {choice['html']}</span>
              </label>
            """
        prev_button = (
            f'<button class="secondary" name="action" value="prev">Previous</button>' if index > 1 else ""
        )
        next_button = (
            f'<button name="action" value="next">Next</button>' if index < len(questions) else ""
        )
        body = f"""
        <div class="timer" id="timer" data-ends-at="{html.escape(submission['ends_at'])}">--:--</div>
        <form id="exam-form" method="post" action="/answer" class="exam-lock exam-layout">
          <input type="hidden" name="token" value="{html.escape(token)}">
          <input type="hidden" name="question_id" value="{question['id']}">
          <input type="hidden" name="q" value="{index}">
          <aside class="panel stack">
            <h3 id="question-map">Question Navigator</h3>
            <div class="question-nav" aria-labelledby="question-map">{nav_html}</div>
            <p class="small muted">Marked questions have saved answers.</p>
            <div class="anti-cheat">Copying is disabled. Changing tabs or hiding this window will submit the exam.</div>
          </aside>
          <section class="panel stack">
            <div class="exam-head">
              <p class="muted">Question {index} of {len(questions)}</p>
              <button type="button" class="secondary nav-jump" id="question-map-button">Questions</button>
            </div>
            <div>
              <div class="prompt"><h2>{question['prompt_html']}</h2></div>
            </div>
            <div class="stack">{choice_html}</div>
            <div class="actions">
              {prev_button}
              {next_button}
              <button class="danger" name="action" value="submit" data-submit-now="true">Submit test</button>
            </div>
          </section>
        </form>
        <div id="copy-warning" class="timer" hidden>Copy disabled</div>
        <div id="focus-warning" class="timer" hidden>Submitting...</div>
        <noscript>
          <section class="panel notice warning">JavaScript is required for the timer and test integrity controls.</section>
        </noscript>
        <script>
        (() => {{
          const timer = document.getElementById('timer');
          const form = document.getElementById('exam-form');
          const questionMap = document.getElementById('question-map');
          const questionMapButton = document.getElementById('question-map-button');
          const copyWarning = document.getElementById('copy-warning');
          const focusWarning = document.getElementById('focus-warning');
          const endMs = Date.parse(timer.dataset.endsAt);
          const doneUrl = '/done?token=' + encodeURIComponent(form.elements.token.value);
          let submitted = false;

          function selectedAnswer() {{
            const checked = form.querySelector('input[name="answer_label"]:checked');
            return checked ? checked.value : '';
          }}

          function appendAction(value) {{
            const action = document.createElement('input');
            action.type = 'hidden';
            action.name = 'action';
            action.value = value;
            form.appendChild(action);
          }}

          function forceSubmit(reason) {{
            if (submitted) return;
            submitted = true;
            focusWarning.hidden = false;
            const data = new URLSearchParams();
            data.set('token', form.elements.token.value);
            data.set('question_id', form.elements.question_id.value);
            data.set('answer_label', selectedAnswer());
            data.set('reason', reason);
            if (navigator.sendBeacon) {{
              navigator.sendBeacon('/force-submit', data);
              window.location.href = doneUrl;
              return;
            }}
            fetch('/force-submit', {{
              method: 'POST',
              headers: {{'Content-Type': 'application/x-www-form-urlencoded'}},
              body: data.toString(),
              keepalive: true
            }}).finally(() => {{ window.location.href = doneUrl; }});
          }}

          function updateTimer() {{
            const remaining = Math.max(0, endMs - Date.now());
            const totalSeconds = Math.ceil(remaining / 1000);
            const minutes = Math.floor(totalSeconds / 60);
            const seconds = totalSeconds % 60;
            timer.textContent = String(minutes).padStart(2, '0') + ':' + String(seconds).padStart(2, '0');
            if (remaining <= 0) forceSubmit('time_expired');
          }}

          function blockCopy(event) {{
            event.preventDefault();
            copyWarning.hidden = false;
            window.setTimeout(() => {{ copyWarning.hidden = true; }}, 900);
            return false;
          }}

          ['copy', 'cut', 'contextmenu', 'selectstart', 'dragstart'].forEach((name) => {{
            document.addEventListener(name, blockCopy);
          }});
          document.addEventListener('keydown', (event) => {{
            const key = event.key.toLowerCase();
            if ((event.ctrlKey || event.metaKey) && ['a', 'c', 's', 'p', 'u'].includes(key)) {{
              blockCopy(event);
            }}
          }});
          document.addEventListener('visibilitychange', () => {{
            if (document.hidden) forceSubmit('tab_changed');
          }});

          form.addEventListener('submit', (event) => {{
            const submitter = event.submitter;
            if (submitter && submitter.dataset.submitNow && !confirm('Submit the test now? Unanswered questions will be marked blank.')) {{
              event.preventDefault();
              return;
            }}
            submitted = true;
          }});
          questionMapButton.addEventListener('click', () => {{
            questionMap.scrollIntoView({{behavior: 'smooth', block: 'start'}});
          }});

          updateTimer();
          setInterval(updateTimer, 1000);
        }})();
        </script>
        """
        self.send_result(200, {}, html_page(get_setting("exam_title", "Exam"), body))

    def handle_answer(self) -> None:
        form = parse_urlencoded(self.read_body())
        token = form.get("token", "")
        q_index = max(1, int(form.get("q", "1") or "1"))
        action = form.get("action", "next")
        question_id = int(form.get("question_id", "0") or "0")
        answer_label = form.get("answer_label", "").strip().upper()
        submission = self.get_submission_by_token(token)
        if submission is None or submission["submitted_at"]:
            self.send_result(*redirect("/"))
            return
        if answer_label:
            self.save_answer(submission["id"], question_id, answer_label)
        questions = all_questions()
        timed_out = utcnow() >= parse_iso(submission["ends_at"])
        if action == "submit" or timed_out:
            finalize_submission(submission["id"], "time_expired" if timed_out else "submitted")
            self.send_result(*redirect(f"/done?token={urllib.parse.quote(token)}"))
            return
        if action.startswith("goto:"):
            next_index = int(action.split(":", 1)[1] or q_index)
        else:
            next_index = q_index - 1 if action == "prev" else q_index + 1
        next_index = max(1, min(next_index, len(questions)))
        self.send_result(*redirect(f"/exam?token={urllib.parse.quote(token)}&q={next_index}"))

    def handle_force_submit(self) -> None:
        form = parse_urlencoded(self.read_body())
        token = form.get("token", "")
        question_id = int(form.get("question_id", "0") or "0")
        answer_label = form.get("answer_label", "").strip().upper()
        reason = form.get("reason", "tab_changed").strip() or "tab_changed"
        submission = self.get_submission_by_token(token)
        if submission is None or submission["submitted_at"]:
            self.send_result(204, {"Content-Type": "text/plain"}, b"")
            return
        if answer_label:
            self.save_answer(submission["id"], question_id, answer_label)
        if utcnow() >= parse_iso(submission["ends_at"]):
            reason = "time_expired"
        finalize_submission(submission["id"], reason[:80])
        self.send_result(204, {"Content-Type": "text/plain"}, b"")

    def handle_done(self) -> None:
        token = self.query().get("token", "")
        submission = self.get_submission_by_token(token)
        if submission is None:
            self.send_result(*redirect("/"))
            return
        if not submission["submitted_at"]:
            finalize_submission(submission["id"])
            submission = self.get_submission_by_token(token)
        email_note = (
            "Result email sent."
            if submission["email_sent_at"]
            else "Result email is pending because SMTP is not configured or delivery failed."
        )
        if submission["email_error"]:
            email_note = f"Email error: {submission['email_error']}"
        body = f"""
        <section class="panel stack">
          <h1>Submitted</h1>
          <p>Thank you, {html.escape(submission['name'])}.</p>
          <p><strong>Score:</strong> {submission['score']} / {submission['total']}</p>
          <p><strong>Status:</strong> {html.escape((submission['submit_reason'] or 'submitted').replace('_', ' '))}</p>
          <p class="muted">{html.escape(email_note)}</p>
        </section>
        """
        self.send_result(200, {}, html_page("Submitted", body))

    def handle_admin_login(self) -> None:
        body = """
        <section class="panel stack">
          <h1>Admin Login</h1>
          <form method="post" action="/admin/login" class="stack">
            <label>Password<input type="password" name="password" required autofocus></label>
            <div class="actions"><button>Login</button></div>
          </form>
        </section>
        """
        self.send_result(200, {}, html_page("Admin Login", body, admin=True))

    def handle_admin_login_post(self) -> None:
        form = parse_urlencoded(self.read_body())
        if form.get("password") == ADMIN_PASSWORD:
            status, headers, body = redirect("/admin")
            headers["Set-Cookie"] = f"admin_session={sign('admin')}; HttpOnly; SameSite=Lax; Path=/"
            self.send_result(status, headers, body)
        else:
            body = html_page("Admin Login", flash_notice("Incorrect password.", "error"), admin=True)
            self.send_result(403, {}, body)

    def handle_admin_logout(self) -> None:
        status, headers, body = redirect("/admin/login")
        headers["Set-Cookie"] = "admin_session=; Max-Age=0; Path=/"
        self.send_result(status, headers, body)

    def handle_admin(self) -> None:
        if not self.require_admin():
            return
        question_count = len(all_questions())
        with db() as conn:
            submission_count = conn.execute("SELECT COUNT(*) AS c FROM submissions").fetchone()["c"]
        smtp_warning = (
            flash_notice("SMTP is not configured. Result emails will fail until SMTP_USERNAME and SMTP_PASSWORD are set.", "warning")
            if not os.environ.get("SMTP_USERNAME") or not os.environ.get("SMTP_PASSWORD")
            else ""
        )
        default_password_warning = (
            flash_notice("ADMIN_PASSWORD is still the default value 'admin'. Change it before sharing the exam link.", "warning")
            if ADMIN_PASSWORD == "admin"
            else ""
        )
        body = f"""
        <section class="stack">
          <div class="panel stack">
            <div>
              <h1>Admin Dashboard</h1>
              <p class="muted">{question_count} questions. {submission_count} submissions.</p>
            </div>
            {smtp_warning}
            {default_password_warning}
            <form method="post" action="/admin/upload" enctype="multipart/form-data" class="stack">
              <div class="grid">
                <label>Exam title<input name="exam_title" value="{html.escape(get_setting('exam_title', 'Exam'))}" required></label>
                <label>Duration minutes<input type="number" min="1" name="duration_minutes" value="{html.escape(get_setting('duration_minutes', '90'))}" required></label>
              </div>
              <label>Word file (.docx)<input type="file" name="docx" accept=".docx" required></label>
              <div class="actions">
                <button>Upload and replace exam</button>
                <a class="button secondary" href="/admin/questions">Manage questions</a>
                <a class="button secondary" href="/admin/submissions">View submissions</a>
              </div>
            </form>
          </div>
        </section>
        """
        self.send_result(200, {}, html_page("Admin", body, admin=True))

    def handle_admin_upload(self) -> None:
        if not self.require_admin():
            return
        content_type = self.headers.get("Content-Type", "")
        parts = parse_multipart(content_type, self.read_body())
        title = (parts.get("exam_title", {}).get("content", b"Exam") or b"Exam").decode("utf-8", errors="replace").strip()
        duration = (parts.get("duration_minutes", {}).get("content", b"90") or b"90").decode("utf-8", errors="replace").strip()
        docx = parts.get("docx", {})
        content = docx.get("content", b"")
        filename = str(docx.get("filename", "exam.docx") or "exam.docx")
        if not content or not filename.lower().endswith(".docx"):
            self.send_result(400, {}, html_page("Upload", flash_notice("Please upload a .docx file.", "error"), admin=True))
            return
        set_setting("exam_title", title or "Exam")
        set_setting("duration_minutes", str(max(1, int(duration or "90"))))
        target = UPLOAD_DIR / f"{secrets.token_hex(8)}-{Path(filename).name}"
        target.write_bytes(content)
        count, warnings = import_docx(target)
        warning_html = "".join(flash_notice(w, "warning") for w in warnings)
        body = f"""
        <section class="panel stack">
          <h1>Upload complete</h1>
          <p>{count} questions imported.</p>
          {warning_html}
          <div class="actions"><a class="button" href="/admin/questions">Review questions</a><a class="button secondary" href="/admin">Dashboard</a></div>
        </section>
        """
        self.send_result(200, {}, html_page("Upload complete", body, admin=True))

    def handle_admin_questions(self) -> None:
        if not self.require_admin():
            return
        forms = ""
        for q in all_questions():
            choices = json.loads(q["choices_json"])
            choices_text = "\n".join(f"{c['label']}|{strip_tags(c['html'])}" for c in choices)
            forms += f"""
            <form method="post" action="/admin/question" class="panel stack">
              <input type="hidden" name="question_id" value="{q['id']}">
              <div class="grid">
                <label>Position<input type="number" name="position" value="{q['position']}" min="1"></label>
                <label>Correct answer<input name="answer_label" value="{html.escape(q['answer_label'])}" maxlength="2"></label>
              </div>
              <label>Question HTML<textarea name="prompt_html">{html.escape(q['prompt_html'])}</textarea></label>
              <label>Choices, one per line as Label|Text<textarea name="choices_text">{html.escape(choices_text)}</textarea></label>
              <div class="actions">
                <button name="mode" value="save">Save</button>
                <button class="danger" name="mode" value="delete">Delete</button>
              </div>
            </form>
            """
        body = f"""
        <section class="stack">
          <div class="panel">
            <h1>Questions</h1>
            <p class="muted">Edits here preserve text, but uploaded images are easiest to manage from Word and re-upload.</p>
          </div>
          {forms if forms else '<div class="panel">No questions yet.</div>'}
        </section>
        """
        self.send_result(200, {}, html_page("Questions", body, admin=True))

    def parse_choices_text(self, value: str) -> list[dict[str, str]]:
        choices = []
        for line in value.splitlines():
            if not line.strip() or "|" not in line:
                continue
            label, text = line.split("|", 1)
            choices.append({"label": label.strip().upper(), "html": html.escape(text.strip())})
        return choices

    def handle_admin_question_post(self) -> None:
        if not self.require_admin():
            return
        form = parse_urlencoded(self.read_body())
        question_id = int(form.get("question_id", "0") or "0")
        mode = form.get("mode", "save")
        with db() as conn:
            if mode == "delete":
                conn.execute("UPDATE questions SET active = 0 WHERE id = ?", (question_id,))
            else:
                choices = self.parse_choices_text(form.get("choices_text", ""))
                if len(choices) < 2:
                    raise ValueError("A question needs at least two choices.")
                conn.execute(
                    "UPDATE questions SET position = ?, prompt_html = ?, choices_json = ?, answer_label = ? WHERE id = ?",
                    (
                        max(1, int(form.get("position", "1") or "1")),
                        form.get("prompt_html", ""),
                        json.dumps(choices),
                        form.get("answer_label", "").strip().upper(),
                        question_id,
                    ),
                )
        self.send_result(*redirect("/admin/questions"))

    def handle_admin_submissions(self) -> None:
        if not self.require_admin():
            return
        with db() as conn:
            rows = list(conn.execute("SELECT * FROM submissions ORDER BY started_at DESC").fetchall())
        table_rows = ""
        for row in rows:
            status = "Submitted" if row["submitted_at"] else "In progress"
            score = "" if row["score"] is None else f"{row['score']} / {row['total']}"
            email_status = "sent" if row["email_sent_at"] else (row["email_error"] or "pending")
            reason = (row["submit_reason"] or "").replace("_", " ")
            table_rows += f"""
            <tr>
              <td>{html.escape(row['name'])}</td>
              <td>{html.escape(row['student_id'])}</td>
              <td>{html.escape(row['email'])}</td>
              <td>{html.escape(status)}</td>
              <td>{html.escape(reason)}</td>
              <td>{html.escape(score)}</td>
              <td>{html.escape(row['started_at'])}</td>
              <td>{html.escape(email_status)}</td>
            </tr>
            """
        body = f"""
        <section class="panel stack">
          <div class="actions">
            <h1 style="margin-right:auto">Submissions</h1>
            <a class="button secondary" href="/admin/export.csv">Export CSV</a>
          </div>
          <div style="overflow:auto">
            <table>
              <thead><tr><th>Name</th><th>ID</th><th>Email</th><th>Status</th><th>Reason</th><th>Score</th><th>Started</th><th>Email</th></tr></thead>
              <tbody>{table_rows if table_rows else '<tr><td colspan="8">No submissions yet.</td></tr>'}</tbody>
            </table>
          </div>
        </section>
        """
        self.send_result(200, {}, html_page("Submissions", body, admin=True))

    def handle_export(self) -> None:
        if not self.require_admin():
            return
        questions = all_questions()
        output = tempfile.SpooledTemporaryFile(mode="w+", newline="", encoding="utf-8")
        writer = csv.writer(output)
        header = ["name", "student_id", "email", "started_at", "submitted_at", "submit_reason", "score", "total"]
        header.extend([f"Q{q['position']}" for q in questions])
        writer.writerow(header)
        with db() as conn:
            submissions = list(conn.execute("SELECT * FROM submissions ORDER BY started_at DESC").fetchall())
            for sub in submissions:
                answers = {
                    row["question_id"]: row["answer_label"]
                    for row in conn.execute(
                        "SELECT question_id, answer_label FROM answers WHERE submission_id = ?",
                        (sub["id"],),
                    )
                }
                writer.writerow(
                    [
                        sub["name"],
                        sub["student_id"],
                        sub["email"],
                        sub["started_at"],
                        sub["submitted_at"] or "",
                        sub["submit_reason"] or "",
                        sub["score"] if sub["score"] is not None else "",
                        sub["total"] if sub["total"] is not None else "",
                    ]
                    + [answers.get(q["id"], "") for q in questions]
                )
        output.seek(0)
        data = output.read().encode("utf-8-sig")
        self.send_result(
            200,
            {
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": 'attachment; filename="submissions.csv"',
            },
            data,
        )

    def handle_media(self, path: str) -> None:
        filename = posixpath.basename(path)
        target = (MEDIA_DIR / filename).resolve()
        if MEDIA_DIR not in target.parents or not target.exists():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        data = target.read_bytes()
        self.send_result(200, {"Content-Type": content_type, "Cache-Control": "public, max-age=86400"}, data)


def main() -> None:
    init_db()
    print(f"Exam portal running at http://{HOST}:{PORT}")
    if ADMIN_PASSWORD == "admin":
        print("Admin password is the default 'admin'. Set ADMIN_PASSWORD before sharing the app.")
    server = ThreadingHTTPServer((HOST, PORT), ExamHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
