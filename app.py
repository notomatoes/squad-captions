"""Windows-only local control surface and transparent OBS source."""
import argparse
import asyncio
import http.client
import json
import os
from pathlib import Path
import sys
import time
import webbrowser

from aiohttp import web

from app_version import VERSION
from audio import Capture, YY_PROCESS, list_devices
from recognition import Models, ROOT

WEB = ROOT / "web"
SETTINGS = (Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT) / "settings.json"
MEMBERS = ["我", "声纹 A", "声纹 B", "声纹 C"]
OLD_LABELS = ["我", "二号", "三号", "四号"]
HUD_DEFAULTS = [dict(x=258, y=890 + 39 * i, scale=1, width=360) for i in range(4)]
HUD_EXAMPLES = ["我架枪，你们往左拉。", "245 方向，树后两个人。", "我在封烟。", "收到，我绕到侧面。"]
PORT = 17846


def read_team(saved):
    names = saved.get("names", [""] * 4)
    if "bindings" not in saved:
        names = ["" if name in (OLD_LABELS[i], f"{i + 1}号") else name
                 for i, name in enumerate(names)]
    # Bindings are indexed by speaker, with 0 reserved for an off-air voice.
    bindings = saved.get("bindings", [1] + [
        i if str(i) in saved.get("profiles", {}) else 0 for i in range(2, 5)])
    assigned = [row for row in bindings if row]
    if (len(bindings) != 4 or any(type(row) is not int or row not in range(5) for row in bindings)
            or len(set(assigned)) != len(assigned)):
        raise ValueError("字幕行绑定无效")
    return names, bindings


def rebind(bindings, speaker, row):
    if type(speaker) is not int or speaker not in range(1, 5) or type(row) is not int or row not in range(5):
        raise ValueError("无效的声纹或行号")
    updated = bindings.copy()
    if row and row in updated:
        updated[updated.index(row)] = bindings[speaker - 1]
    updated[speaker - 1] = row
    return updated


def validate_rows(rows, previous=HUD_DEFAULTS):
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError("需要四行字幕")
    bounds = {"x": (0, 1920), "y": (0, 1080), "scale": (.6, 2.5), "width": (160, 1920)}
    result = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("字幕布局格式错误")
        # Older settings and editors only supply position and scale.
        row = {"width": previous[i]["width"], **row}
        if row.keys() != bounds.keys() or type(row["width"]) is not int:
            raise ValueError("字幕布局格式错误")
        for key, (low, high) in bounds.items():
            if type(row[key]) not in (float, int) or not low <= row[key] <= high:
                raise ValueError("字幕位置或大小超出范围")
        result.append(row)
    return result


class Studio:
    def __init__(self, settings=SETTINGS):
        self.settings = settings
        self.saved = json.loads(settings.read_text("utf-8")) if settings.exists() else {}
        self.names, self.bindings = read_team(self.saved)
        # Named teammates outside the current squad can rejoin any free YY slot.
        self.reserve = self.saved.get("reserve", {})
        history = self.saved.get("nameHistory", [])
        if not isinstance(history, list):
            history = []
        self.name_history = list(dict.fromkeys(
            n.strip() for n in [*history, *self.names, *self.reserve] if isinstance(n, str) and n.strip()))
        self.profiles = self.saved.get("profiles", {})
        self.discovered = {}
        self.forgetting = set()
        self.recent = {}
        self.output = True
        self.layout = validate_rows(self.saved.get("layout", HUD_DEFAULTS))
        self.hud_lines = {}
        self.mic_prefix = ""
        self.devices = list_devices()
        self.selected = self.saved.get("devices", {})
        self.models = None
        self.capture = None
        self.phase = "idle"
        self.message = ""
        self.enrolling = 0
        self.levels = {"mic": 0, "yy": 0}
        self.yy_ready = False
        self.yy_status = ""
        self.lines = []
        self.lock = asyncio.Lock()
        self.reset_selection()

    def reset_selection(self):
        for key, choices in self.devices.items():
            if self.selected.get(key) not in choices:
                if key == "yy":
                    if self.selected.get("yy") == "":
                        continue
                    self.selected[key] = next((s for s in choices if "yy ai speaker" in s.lower()), "")
                else:
                    self.selected[key] = choices[0] if choices else ""

    def save(self):
        document = dict(names=self.names, nameHistory=self.name_history,
                        profiles=self.profiles, reserve=self.reserve, devices=self.selected,
                        layout=self.layout, bindings=self.bindings)
        temp = self.settings.with_suffix(".tmp")
        temp.write_text(json.dumps(document, ensure_ascii=False), "utf-8")
        os.replace(temp, self.settings)

    def save_team(self, names, bindings, profiles, remember=(), reserve=None):
        old = self.names, self.bindings, self.profiles, self.reserve
        if reserve is not None:
            self.reserve = reserve
        history = self.name_history
        self.name_history = list(dict.fromkeys(n for n in [*remember, *history] if n))
        self.names, self.bindings, self.profiles = names, bindings, profiles
        try:
            self.save()
        except OSError:
            self.name_history = history
            self.names, self.bindings, self.profiles, self.reserve = old
            raise
        if (profiles is not old[2] or reserve is not None) and self.capture and self.selected.get("yy"):
            self.capture.commands.put(("profiles", (profiles, self.reserve)))

    def restore_voice(self, slot, name, row=None):
        if (name not in self.reserve or slot in self.forgetting or str(slot) in self.profiles
                or slot in self.discovered or self.enrolling):
            raise ValueError("请选择空闲的队友位")
        names = self.names.copy()
        names[slot - 1] = name
        bindings = self.bindings if row is None else rebind(self.bindings, slot, row)
        reserve = self.reserve.copy()
        profiles = {**self.profiles, str(slot): reserve.pop(name)}
        self.save_team(names, bindings, profiles, [name], reserve)
        self.message = f"已匹配 {name}，请确认字幕行位"

    def update_member(self, body):
        slot = body["slot"]
        if type(slot) is not int or slot not in range(1, 5) or slot in self.forgetting:
            raise ValueError("请重新选择队员")
        names = self.names.copy()
        bindings = self.bindings
        remember = []
        if "name" in body:
            names[slot - 1] = str(body["name"]).strip()[:12]
            if slot != 1 and names[slot - 1] in self.reserve:
                if body.get("draft"):
                    return
                self.restore_voice(slot, names[slot - 1], body.get("row"))
                return
            # A pause while typing saves the current label, but only the final name goes in the menu.
            if not body.get("draft"):
                remember.append(names[slot - 1])
        if "row" in body:
            bindings = rebind(bindings, slot, body["row"])
        profiles = self.profiles
        if slot in self.discovered and (bindings[slot - 1] or names[slot - 1]):
            profiles = {**profiles, str(slot): self.discovered[slot]}
        self.save_team(names, bindings, profiles, remember)
        if str(slot) in profiles:
            self.discovered.pop(slot, None)
        self.message = ""

    def forget(self, slots, *, keep=False):
        names, bindings = self.names.copy(), self.bindings.copy()
        profiles = self.profiles.copy()
        reserve = self.reserve.copy()
        for slot in slots:
            if keep:
                name = names[slot - 1]
                if not name or str(slot) not in profiles:
                    raise ValueError("请先给已保存的声纹填写昵称")
                if name in reserve:
                    raise ValueError("已存在同名声纹，请换一个备注")
                reserve[name] = profiles[str(slot)]
            profiles.pop(str(slot), None)
            names[slot - 1] = ""
            bindings[slot - 1] = 0
        self.save_team(names, bindings, profiles, reserve=reserve)
        for slot in slots:
            self.discovered.pop(slot, None)
            self.recent.pop(slot, None)
            self.hud_lines.pop(slot, None)
        self.lines = [line for line in self.lines if line["slot"] not in slots]
        if self.capture and self.selected.get("yy"):
            self.forgetting.update(slots)
            self.capture.commands.put(("forget", slots))
        self.message = ""

    def report(self, kind, data):
        if kind == "stopped":
            self.discovered.clear()
            self.forgetting.clear()
            self.recent.clear()
            self.capture = None
            self.phase = "idle"
            self.enrolling = 0
            self.message = data
            self.levels = {"mic": 0, "yy": 0}
            self.yy_ready = False
            self.yy_status = ""
            self.lines.clear()
            self.hud_lines.clear()
            return
        if self.phase == "stopping":
            return
        if kind == "started":
            self.phase = "live"
        elif kind == "yy_status":
            self.yy_ready, self.yy_status = data
            if not self.yy_ready:
                self.enrolling = 0
        elif kind == "level":
            key, level = data
            self.levels[key] = round(level, 3)
        elif kind == "notice":
            self.message = data
        elif kind == "timeout":
            self.enrolling = 0
            self.message = "录入超时，请检查队友音频来源和电平"
        elif kind == "forgot":
            self.forgetting.difference_update(data)
        elif kind == "returned":
            try:
                self.restore_voice(*data)
            except (OSError, ValueError) as exc:
                self.message = f"恢复声纹失败 · {exc}"
        elif kind == "discovered":
            slot, vector = data
            if slot not in self.forgetting and str(slot) not in self.profiles:
                self.discovered[slot] = vector.tolist()
        elif kind == "profile":
            slot, vector = data
            if self.enrolling != slot:
                return
            self.enrolling = 0
            try:
                self.save_team(self.names, self.bindings, {**self.profiles, str(slot): vector.tolist()})
            except OSError as exc:
                self.message = f"保存失败 · {exc}"
                return
            self.discovered.pop(slot, None)
            self.recent.pop(slot, None)
            self.message = f"{self.names[slot - 1] or MEMBERS[slot - 1]} 已录入"
        elif kind == "caption":
            if self.enrolling or data["slot"] in self.forgetting:
                return
            if data["slot"] and data["text"]:
                self.recent[data["slot"]] = data["text"][-32:]
            # Preserve order while the two sources update concurrently.
            item = {**data, "at": time.monotonic()}
            if item["source"] == "mic":
                previous = self.hud_lines.get(1)
                if not previous or item["at"] - previous["at"] >= 7:
                    self.mic_prefix = ""
                elif previous["final"]:
                    self.mic_prefix = previous["text"]
                # Streaming hypotheses replace one another. Append only completed phrases.
                rolling = "　".join(filter(None, [self.mic_prefix, item["text"]]))
                self.hud_lines[1] = {**item, "text": rolling[-240:]}
            elif item["slot"] in (2, 3, 4) and item["text"]:
                self.hud_lines[item["slot"]] = item
            if item["final"]:
                for slot, row in list(self.hud_lines.items()):
                    if row["source"] == item["source"] and not row["final"]:
                        del self.hud_lines[slot]
            for index, row in enumerate(self.lines):
                if row["source"] == data["source"] and not row["final"]:
                    if data["text"]:
                        self.lines[index] = item
                    else:
                        self.lines.pop(index)
                    return
            if data["text"]:
                self.lines.append(item)
                if len(self.lines) > 4:
                    oldest = next(i for i, row in enumerate(self.lines) if row["final"])
                    self.lines.pop(oldest)

    @property
    def row_y(self):
        # Include empty rows so a silent or unassigned teammate keeps their position.
        return [min(row["y"], 1080 - 30.4 * row["scale"]) for row in self.layout]

    def hud(self, editing=False):
        now = time.monotonic()
        texts = []
        positions = []
        for slot, position in enumerate(self.bindings, 1):
            row = self.hud_lines.get(slot)
            visible = self.output and position and row and now - row["at"] < (7 if slot == 1 or row["final"] else 4)
            texts.append(row["text"] if visible else "")
            positions.append(self.layout[position - 1] if position else HUD_DEFAULTS[slot - 1])
        # The OBS page keeps its original speaker order, even across a hot upgrade.
        if editing:
            labels = [f"第 {i} 行" for i in range(1, 5)]
            for i, position in enumerate(self.bindings):
                if position:
                    labels[position - 1] += " · " + (self.names[i] or MEMBERS[i])
            return dict(layout=self.layout, names=labels, defaults=HUD_DEFAULTS, examples=HUD_EXAMPLES)
        return dict(layout=positions, names=self.names, texts=texts, phase=self.phase,
                    bindings=self.bindings, rowY=self.row_y)

    def snapshot(self, overlay=False):
        now = time.monotonic()
        self.lines = [line for line in self.lines if now - line["at"] < (7 if line["final"] else 4)]
        view = dict(names=self.names, lines=self.lines if self.output or not overlay else [],
                    bindings=self.bindings, rowY=self.row_y)
        if not overlay:
            view.update(version=VERSION, phase=self.phase, devices=self.devices, selected=self.selected,
                        nameHistory=self.name_history, reserve=list(self.reserve),
                        yyStatus=self.yy_status, yyReady=self.yy_ready,
                        profiles=list(self.profiles), enrolling=self.enrolling,
                        levels=self.levels, message=self.message,
                        discovered=list(self.discovered), recent=self.recent, output=self.output)
        return view

    def select_devices(self, selected):
        if self.phase != "idle":
            raise ValueError("采集正在运行")
        if selected.get("mic") not in self.devices["mic"]:
            raise ValueError("请先选择麦克风")
        if selected.get("yy") and selected["yy"] not in self.devices["yy"]:
            raise ValueError("请重新选择 YY 输出")
        previous = self.selected
        self.selected = {"mic": selected["mic"], "yy": selected.get("yy") or ""}
        try:
            self.save()
        except OSError:
            self.selected = previous
            raise

    async def start(self, selected):
        self.select_devices(selected)
        self.output = True
        self.phase = "loading"
        self.message = ""
        try:
            if self.models is None:
                self.models = await asyncio.to_thread(Models)
            loop = asyncio.get_running_loop()

            def send(kind, value):
                loop.call_soon_threadsafe(self.report, kind, value)

            inputs = {key: name for key, name in self.selected.items() if name}
            self.capture = Capture(self.models, inputs, self.profiles, send, self.reserve)
            self.capture.start()
        except Exception:
            self.phase = "idle"
            self.capture = None
            raise

    async def control(self, body):
        action = body.get("action")
        if action == "start":
            await self.start(body["selected"])
        elif action == "devices":
            self.select_devices(body["selected"])
        elif action == "stop":
            if self.capture:
                self.phase = "stopping"
                self.capture.halt.set()
                self.lines.clear()
                self.hud_lines.clear()
        elif action == "refresh" and self.phase == "idle":
            self.devices = await asyncio.to_thread(list_devices)
            self.reset_selection()
        elif action == "member":
            self.update_member(body)
        elif action == "output":
            self.output = bool(body["enabled"])
            self.hud_lines.clear()
            self.lines.clear()
        elif action == "names":
            names = body["names"]
            if not isinstance(names, list) or len(names) != 4:
                raise ValueError("请填写四个名字")
            names = [str(n).strip()[:12] for n in names]
            self.save_team(names, self.bindings, self.profiles, names)
        elif action == "enroll" and self.phase == "live":
            if not self.selected["yy"]:
                raise ValueError("请开启 YY 采集后再录入声纹")
            if self.selected["yy"] == YY_PROCESS and not self.yy_ready:
                raise ValueError("请等待 YY 连接后再录入声纹")
            slot = int(body["slot"])
            if slot not in (0, 2, 3, 4):
                raise ValueError("无效的队员编号")
            self.enrolling = slot
            self.message = ""
            self.lines.clear()
            self.hud_lines.clear()
            self.capture.commands.put(("enroll", slot))
        elif action in ("forget", "leave") and not self.enrolling:
            slot = body["slot"]
            if type(slot) is not int or slot not in (2, 3, 4):
                raise ValueError("请选择队友声纹")
            self.forget([slot], keep=action == "leave")
        elif action == "deleteVoice" and not self.enrolling:
            reserve = self.reserve.copy()
            del reserve[body["name"]]
            self.save_team(self.names, self.bindings, self.profiles, reserve=reserve)
            self.message = ""
        elif action == "clear" and not self.enrolling:
            self.forget([2, 3, 4])
        else:
            raise ValueError("当前状态无法执行，请稍后重试")


def create_app(studio, port, shutdown=None):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @web.middleware
    async def local_only(request, handler):
        origin = request.headers.get("Origin")
        if request.host not in hosts or (origin and origin != f"http://{request.host}"):
            raise web.HTTPForbidden()
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'")
        return response

    app = web.Application(middlewares=[local_only], client_max_size=8192)

    async def page(request):
        return web.FileResponse(WEB / ("overlay.html" if request.path == "/obs" else "index.html"))

    async def state(request):
        return web.json_response(studio.snapshot(request.path == "/captions"))

    async def hud(request):
        if request.path == "/hud":
            return web.FileResponse(WEB / "hud.html")
        if request.method == "POST":
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            async with studio.lock:
                previous = studio.layout
                try:
                    studio.layout = validate_rows(await request.json(), previous)
                    studio.save()
                except (ValueError, OSError) as exc:
                    studio.layout = previous
                    return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(studio.hud(request.query.get("edit") == "1"))

    async def control(request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        async with studio.lock:
            try:
                body = await request.json()
                if body.get("action") == "quit" and shutdown:
                    asyncio.get_running_loop().call_later(.25, shutdown.set)
                else:
                    await studio.control(body)
            except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
                return web.json_response({"error": str(exc)}, status=400)
            return web.json_response(studio.snapshot())

    async def cleanup(app):
        worker = studio.capture
        if worker:
            worker.halt.set()
            await asyncio.to_thread(worker.join, 4)

    app.on_cleanup.append(cleanup)
    app.router.add_get("/", page)
    app.router.add_get("/obs", page)
    app.router.add_get("/hud", hud)
    app.router.add_get("/hud/state", hud)
    app.router.add_post("/hud/layout", hud)
    app.router.add_get("/state", state)
    app.router.add_get("/captions", state)
    app.router.add_post("/control", control)
    app.router.add_static("/ui/", WEB)
    return app


def running(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/state")
        response = connection.getresponse()
        return response.status == 200 and "phase" in json.loads(response.read())
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


async def serve(port, no_browser):
    url = f"http://127.0.0.1:{port}/"
    if running(port):
        if not no_browser:
            webbrowser.open(url)
        return
    shutdown = asyncio.Event()
    runner = web.AppRunner(create_app(Studio(), port, shutdown), access_log=None)
    await runner.setup()
    try:
        try:
            await web.TCPSite(runner, "127.0.0.1", port).start()
        except OSError:
            if not running(port):
                raise
            shutdown.set()
        if not no_browser:
            webbrowser.open(url)
        await shutdown.wait()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    try:
        asyncio.run(serve(args.port, args.no_browser))
    except KeyboardInterrupt:
        pass
