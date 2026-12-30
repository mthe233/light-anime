#!/usr/bin/env python3
"""轻量追番客户端：搜索 + 观看，观看历史持久化到本地文件。

零第三方依赖，仅用 Python 标准库。运行：python app.py
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
WEB_DIR = ROOT / "web"
MEDIA_DIR = ROOT / "media"
CATALOG_FILE = DATA_DIR / "catalog.json"
HISTORY_FILE = DATA_DIR / "history.json"

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
MAX_BODY = 64 * 1024
CHUNK = 64 * 1024
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".avi", ".ts", ".m3u8"}
SAFE_NAME = re.compile(r"^[\w .\-()\[\]]+$", re.UNICODE)
START = time.perf_counter()
BOOT_MS = 0.0


def jdump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class Catalog:
    """启动时一次性载入内存，建立小写检索串，搜索不做任何 IO。"""

    def __init__(self, path: Path):
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.items = raw
        self.by_id = {str(x["id"]): x for x in raw}
        self.haystacks = []
        for item in raw:
            text = " ".join(
                [
                    str(item.get("name", "")),
                    str(item.get("name_cn", "")),
                    " ".join(item.get("tags", [])),
                    str(item.get("year", "")),
                    str(item.get("id", "")),
                ]
            ).lower()
            self.haystacks.append((text, item))

    def search(self, query: str, limit: int) -> list[dict]:
        q = query.strip().lower()
        if not q:
            return []
        terms = q.split()
        scored = []
        for hay, item in self.haystacks:
            if not all(t in hay for t in terms):
                continue
            name = str(item.get("name_cn") or item.get("name", "")).lower()
            rank = 0 if name.startswith(q) else (1 if q in name else 2)
            scored.append((rank, -float(item.get("score", 0)), item))
        scored.sort(key=lambda x: (x[0], x[1]))
        return [x[2] for x in scored[:limit]]

    def episodes(self, subject_id: str, offset: int, limit: int) -> dict | None:
        item = self.by_id.get(subject_id)
        if item is None:
            return None
        total = int(item.get("eps", 0))
        start = max(0, offset)
        end = min(total, start + limit)
        return {
            "item": item,
            "total": total,
            "offset": start,
            "episodes": [
                {"ep": n, "name": f"第 {n} 集"} for n in range(start + 1, end + 1)
            ],
        }


class History:
    """JSON 文件持久化，启动时整体读入内存，写入用临时文件 + 原子替换。"""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.records: dict[str, dict] = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    for rec in data:
                        if isinstance(rec, dict) and isinstance(rec.get("key"), str):
                            self.records[rec["key"]] = rec
            except (OSError, ValueError):
                # 损坏的历史文件不应阻塞启动
                pass

    def all(self) -> list[dict]:
        with self.lock:
            records = list(self.records.values())
        records.sort(key=lambda r: float(r.get("updated_at", 0)), reverse=True)
        return records

    def upsert(self, rec: dict) -> dict:
        with self.lock:
            self.records[rec["key"]] = rec
            self._flush()
        return rec

    def delete(self, key: str) -> bool:
        with self.lock:
            removed = self.records.pop(key, None) is not None
            if removed:
                self._flush()
        return removed

    def _flush(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(list(self.records.values()), ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)


def media_files() -> list[str]:
    if not MEDIA_DIR.is_dir():
        return []
    return sorted(
        p.name for p in MEDIA_DIR.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "light-anime"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("VERBOSE"):
            super().log_message(fmt, *args)

    # ---------- 响应工具 ----------

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj):
        self._send(status, jdump(obj), "application/json; charset=utf-8")

    def _error(self, status: int, msg: str):
        self._json(status, {"error": msg})

    def _static(self, relative: str):
        target = (WEB_DIR / relative).resolve()
        if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
            return self._error(403, "forbidden")
        if not target.is_file():
            return self._error(404, "not found")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    def _read_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ---------- 视频流，支持 Range ----------

    def _video(self, name: str):
        if not SAFE_NAME.match(name) or "/" in name or "\\" in name or ".." in name:
            return self._error(400, "bad filename")
        target = (MEDIA_DIR / name).resolve()
        if MEDIA_DIR.resolve() not in target.parents or not target.is_file():
            return self._error(404, "not found")
        if target.suffix.lower() not in VIDEO_EXT:
            return self._error(403, "unsupported type")

        size = target.stat().st_size
        ctype = mimetypes.guess_type(target.name)[0] or "video/mp4"
        start, end = 0, size - 1
        partial = False
        rng = self.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if not m:
                return self._error(416, "bad range")
            if m.group(1):
                start = int(m.group(1))
            if m.group(2):
                end = min(int(m.group(2)), size - 1)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            partial = True

        length = max(0, end - start + 1)
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with target.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                buf = f.read(min(CHUNK, remaining))
                if not buf:
                    break
                self.wfile.write(buf)
                remaining -= len(buf)

    # ---------- 路由 ----------

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        try:
            if path == "/" or path == "/index.html":
                return self._static("index.html")
            if path in ("/app.js", "/style.css"):
                return self._static(path.lstrip("/"))
            if path == "/api/health":
                return self._json(200, {
                    "ok": True,
                    "startup_ms": round(BOOT_MS, 2),
                    "subjects": len(CATALOG.items),
                    "history": len(HISTORY.all()),
                    "media": len(media_files()),
                })
            if path == "/api/search":
                q = query.get("q", [""])[0]
                try:
                    limit = min(50, max(1, int(query.get("limit", ["30"])[0])))
                except ValueError:
                    limit = 30
                t0 = time.perf_counter()
                items = CATALOG.search(q, limit)
                return self._json(200, {
                    "query": q, "count": len(items),
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
                    "items": items,
                })
            if path.startswith("/api/subjects/"):
                sid = path.rsplit("/", 1)[-1]
                try:
                    offset = max(0, int(query.get("offset", ["0"])[0]))
                    limit = min(200, max(1, int(query.get("limit", ["50"])[0])))
                except ValueError:
                    return self._error(400, "bad pagination")
                result = CATALOG.episodes(sid, offset, limit)
                if result is None:
                    return self._error(404, "subject not found")
                return self._json(200, result)
            if path == "/api/media":
                return self._json(200, {"items": media_files()})
            if path == "/api/history":
                return self._json(200, {"items": HISTORY.all()})
            if path.startswith("/media/"):
                return self._video(unquote(path[len("/media/"):]))
            return self._error(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # 单个请求异常不应终止服务
            self._error(500, f"internal error: {type(exc).__name__}")

    def do_POST(self):
        if urlsplit(self.path).path != "/api/history":
            return self._error(404, "not found")
        body = self._read_body()
        if body is None:
            return self._error(400, "invalid json body")
        try:
            sid = int(body.get("subject_id"))
            ep = int(body.get("ep"))
            position = max(0.0, float(body.get("position", 0)))
            duration = max(0.0, float(body.get("duration", 0)))
        except (TypeError, ValueError):
            return self._error(400, "invalid numbers")
        if not (1 <= ep <= 100000):
            return self._error(400, "invalid ep")
        title = str(body.get("title", ""))[:200]
        source = str(body.get("source", ""))[:2000]
        label = str(body.get("source_label", ""))[:200]
        if not source:
            return self._error(400, "source required")
        # 只接受本地 media 文件名或 http(s) 直链，避免任意路径读取
        if not (source.startswith("http://") or source.startswith("https://") or SAFE_NAME.match(source)):
            return self._error(400, "invalid source")
        rec = {
            "key": f"{sid}:{ep}:{source}",
            "subject_id": sid,
            "title": title,
            "ep": ep,
            "source": source,
            "source_label": label or source,
            "position": round(position, 2),
            "duration": round(duration, 2),
            "updated_at": round(time.time(), 2),
        }
        return self._json(200, HISTORY.upsert(rec))

    def do_DELETE(self):
        path = urlsplit(self.path).path
        if not path.startswith("/api/history/"):
            return self._error(404, "not found")
        key = unquote(path[len("/api/history/"):])
        if not HISTORY.delete(key):
            return self._error(404, "record not found")
        return self._json(200, {"ok": True})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global CATALOG, HISTORY, BOOT_MS
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    MEDIA_DIR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)
    CATALOG = Catalog(CATALOG_FILE)
    HISTORY = History(HISTORY_FILE)
    BOOT_MS = (time.perf_counter() - START) * 1000
    print(f"light-anime ready  http://{HOST}:{port}")
    print(f"startup {BOOT_MS:.1f}ms | {len(CATALOG.items)} subjects | {len(HISTORY.all())} history | {len(media_files())} media files")
    print("Ctrl+C to stop")
    try:
        Server((HOST, port), Handler).serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
