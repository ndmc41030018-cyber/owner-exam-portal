from __future__ import annotations

import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

VERCEL_DATA_DIR = Path("/tmp/exam-portal")
os.environ.setdefault("DATA_DIR", str(VERCEL_DATA_DIR / "data"))
os.environ.setdefault("UPLOAD_DIR", str(VERCEL_DATA_DIR / "uploads"))
os.environ.setdefault("DB_PATH", str(VERCEL_DATA_DIR / "data" / "exam_portal.sqlite3"))
os.environ.setdefault("HOST", "0.0.0.0")

from app.server import ExamHandler, init_db  # noqa: E402


init_db()


class handler(ExamHandler):
    pass
