"""HTTP 层：一个标准库服务器，把 Controller 暴露成几个 JSON 接口。

════════════════════════════════════════════════════════════
【为什么用 http.server 而不是 Flask/FastAPI】
这个项目从 V0 起就只有两个依赖：标准库 + requests。
Web 版沿用这条线：ThreadingHTTPServer 已经够用，而且
出了问题你能一层层读到底，不用猜框架在背后做了什么。

【线程模型：一定要记清楚】
  - 主线程：serve_forever，接受连接
  - 每个请求：一个线程（ThreadingHTTPServer 自动开）
  - agent 那个 turn：**另一个**独立的后台线程

三层同时跑，所以共享状态（Plan / messages / 事件队列）
全部由 Controller 里的那把 RLock 保护。HTTP 层不碰它们。

【本文件只做三件事】
1. 把 URL 映射到 controller 的方法
2. 把结果写成 JSON
3. 拒绝一切越界的静态文件请求
════════════════════════════════════════════════════════════
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

# 允许 `uv run python src/web/server.py` 直接跑：
# 那样 sys.path 里没有 src/，得自己补上（测试里 import 时这行无害）。
SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent.client import MODEL, API_URL  # noqa: E402
from web.controller import Controller  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"


def make_server(controller: Controller, port: int = 8765, static_dir: Path | None = None):
    """造一个还没开始 serve 的服务器。测试传 port=0 让系统分配。"""
    static = Path(static_dir) if static_dir else STATIC_DIR

    class Handler(BaseHTTPRequestHandler):
        # 关掉默认的 "GET /api/state HTTP/1.1 200" 刷屏。
        # 排查时想看就把它改成 super().log_message(...)。
        def log_message(self, fmt, *args):
            return

        # ── 输出小工具 ────────────────────────────────────

        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # 页面和接口同源，不需要 CORS；加一条禁缓存，
            # 免得浏览器把 /api/state 缓存成旧状态。
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _error(self, code: int, message: str) -> None:
            self._json(code, {"ok": False, "error": message})

        def _file(self, path: Path) -> None:
            if not path.is_file():
                self._error(404, "文件不存在")
                return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", _content_type(path))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                return {}
            return data if isinstance(data, dict) else {}

        # ── 本机校验 ──────────────────────────────────────
        # 浏览器里随便一个网页都能向 127.0.0.1:8765 发 POST（简单请求不触发预检），
        # 而我们的接口能改 D:/E:。所以必须自己把门：
        #   1. Host 必须是本机（挡 DNS rebinding）
        #   2. 带 Origin 的请求必须是同源（挡跨站表单/fetch）
        #   3. POST 必须是 application/json（跨站表单发不出这个类型，会先触发预检）
        # 脚本/curl 没有 Origin，照常可用——它们本来就能直接读本地文件，不算额外风险。

        ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}

        def _hostname(self, value: str) -> str:
            value = (value or "").strip().lower()
            if value.startswith("["):  # [::1]:8765
                return value[1:value.find("]")] if "]" in value else value
            if ":" in value:
                return value.rsplit(":", 1)[0]
            return value

        def _guard(self, is_post: bool) -> bool:
            host = self._hostname(self.headers.get("Host") or "")
            if host not in self.ALLOWED_HOSTS:
                self._error(403, "只接受本机访问（Host 不匹配）")
                return False

            origin = self.headers.get("Origin")
            if origin:
                origin_host = self._hostname(urlparse(origin).hostname or "")
                if origin_host not in self.ALLOWED_HOSTS:
                    self._error(403, "跨站请求被拒绝")
                    return False

            if is_post:
                ctype = (self.headers.get("Content-Type") or "").lower()
                if not ctype.startswith("application/json"):
                    self._error(415, "请求体必须是 application/json")
                    return False
            return True

        # ── GET ───────────────────────────────────────────

        def do_GET(self):
            if not self._guard(is_post=False):
                return
            parsed = urlparse(self.path)
            route = parsed.path

            if route in ("/", "/index.html"):
                self._file(static / "index.html")
                return

            if route.startswith("/static/"):
                # 关键一行：把 .. 和 %2e%2e 都解析成真实路径，
                # 再确认它没跑出 static 目录。
                # 不做这一步，/static/../server.py 就能读到源码。
                name = unquote(route[len("/static/"):])
                target = (static / name).resolve()
                if not target.is_relative_to(static.resolve()):
                    self._error(404, "文件不存在")
                    return
                self._file(target)
                return

            if route == "/api/state":
                self._json(200, controller.state())
                return

            if route == "/api/events":
                qs = parse_qs(parsed.query)
                try:
                    after = int((qs.get("after") or ["0"])[0])
                except ValueError:
                    after = 0
                self._json(200, {"events": controller.events(after)})
                return

            if route == "/api/config":
                # 只回答「有没有」，绝不把 key 发出去。
                self._json(200, {
                    "has_key": bool(os.environ.get("ARK_API_KEY")),
                    # 报的是 client.py 里真正生效的那个值（可能来自环境变量）
                    "model": MODEL,
                    "api_url": API_URL,
                    "root": controller.state()["root"],
                })
                return

            self._error(404, f"没有这个接口：{route}")

        # ── POST ──────────────────────────────────────────

        def do_POST(self):
            if not self._guard(is_post=True):
                return
            route = urlparse(self.path).path
            data = self._read_json()

            if route == "/api/message":
                text = str(data.get("text") or "")
                if not text.strip():
                    self._error(400, "内容不能为空")
                    return
                if not controller.send(text):
                    self._error(
                        409,
                        "现在不能发：上一轮还在跑，或还有没做完的计划（先点「继续」，或点「新建」再发）",
                    )
                    return
                self._json(200, {"ok": True})
                return

            if route == "/api/confirm":
                rid = str(data.get("id") or "")
                decision = str(data.get("decision") or "")
                if decision not in ("yes", "no"):
                    self._error(400, "decision 只能是 yes 或 no")
                    return
                if not controller.confirm(rid, decision):
                    # 已经超时或重复点击。页面收到 409 应该把卡片撤掉。
                    self._error(409, "这条确认已经失效")
                    return
                self._json(200, {"ok": True})
                return

            if route == "/api/plan":
                action = str(data.get("action") or "")
                if action not in ("skip", "retry", "add", "rm", "edit"):
                    self._error(400, "action 只能是 skip / retry / add / rm / edit")
                    return
                ok = controller.plan_action(
                    action,
                    task_id=data.get("task_id"),
                    title=str(data.get("title") or ""),
                )
                if not ok:
                    self._error(409, "现在没有可改的计划")
                    return
                self._json(200, {"ok": True})
                return

            if route == "/api/mode":
                mode = str(data.get("mode") or "")
                if mode not in ("task", "chat"):
                    self._error(400, "mode 只能是 task 或 chat")
                    return
                if not controller.set_mode(mode):
                    self._error(
                        409,
                        "现在不能切模式：正在跑，或还有没做完的计划（先点「继续」或「新建」）",
                    )
                    return
                self._json(200, {"ok": True, "mode": mode})
                return

            if route == "/api/resume":
                if not controller.resume():
                    self._error(409, "现在没有可继续的状态（被拒绝或已完成的计划不会被执行）")
                    return
                self._json(200, {"ok": True})
                return

            if route == "/api/reset":
                if not controller.reset():
                    self._error(409, "正在执行，不能新建")
                    return
                self._json(200, {"ok": True})
                return

            self._error(404, f"没有这个接口：{route}")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    # 只绑 127.0.0.1：这是一个能改 D:/E: 的进程，
    # 绝不能因为「顺手监听 0.0.0.0」被局域网里别的机器用上。
    return server


def _content_type(path: Path) -> str:
    return {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".png": "image/png",
    }.get(path.suffix.lower(), "application/octet-stream")


def main() -> None:
    raw_port = os.environ.get("PORT", "8765")
    try:
        port = int(raw_port)
        if not (0 < port < 65536):
            raise ValueError
    except ValueError:
        print(f"PORT 必须是 1-65535 的整数，收到：{raw_port!r}")
        return

    if not os.environ.get("ARK_API_KEY"):
        # 这里只提示，不退出：页面还能打开，/api/config 会告诉前端缺 key。
        print("提示：环境变量 ARK_API_KEY 没设置，对话会失败（页面会显示原因）。")

    controller = Controller()
    try:
        server = make_server(controller, port=port)
    except OSError as exc:
        controller.close()
        print(f"端口 {port} 启动失败：{exc}")
        print('换一个端口再试：$env:PORT = "8766"')
        return

    print(f"本地 Agent 已启动： http://127.0.0.1:{port}")
    print("可写范围：D:\\ 与 E:\\（C:\\ 会被拒绝）。按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
        controller.close()


if __name__ == "__main__":
    main()
