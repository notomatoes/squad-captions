"""Single-microphone test on localhost. A browser connection owns the input stream."""
import argparse
import asyncio
from contextlib import closing
import json
from threading import Event
from urllib.request import urlopen
import webbrowser

from aiohttp import web, WSMsgType
import numpy as np
import pyaudiowpatch as pa

from audio import Input, list_devices
from recognition import Decoder, Models, RATE, ROOT, Voices

PORT = 17847
URL = f"http://127.0.0.1:{PORT}/"
WEB = ROOT / "web"


class Microphone:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.models = None
        self.names = []

    async def refresh(self, request):
        if not self.lock.locked():
            async with self.lock:
                self.names = (await asyncio.to_thread(list_devices))["mic"]
        return web.json_response({"devices": self.names})

    def record(self, name, halt, post):
        def emit(kind, data):
            if kind == "caption":
                post({"text": data["text"], "final": data["final"]})
            elif kind == "notice":
                post({"notice": data})

        if self.models is None:
            self.models = Models()
        if halt.is_set():
            return
        decoder = Decoder(self.models, "mic", Voices({}), emit)
        with pa.PyAudio() as api:
            source = Input(api, name, decoder, emit, on_rms=lambda rms: post({"rms": rms}))
            with closing(source):
                post({"ready": True})
                while not halt.is_set():
                    if not source.pump():
                        halt.wait(.004)
            # Finish a phrase even if Stop was pressed before the silence boundary.
            decoder.feed(np.zeros(RATE // 2, np.float32))

    async def stream(self, request):
        name = request.query.get("device")
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=256)
        await ws.prepare(request)
        if name not in self.names:
            await ws.send_json({"error": "请刷新后选择麦克风"})
            await ws.close()
            return ws

        # A reload may open its socket while WASAPI is still closing the previous stream.
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=1.5)
        except TimeoutError:
            await ws.send_json({"error": "麦克风测试正在使用中"})
            await ws.close()
            return ws
        try:
            loop = asyncio.get_running_loop()
            halt = Event()
            events = asyncio.Queue(maxsize=250)

            def enqueue(message):
                if events.full():
                    events.get_nowait()
                events.put_nowait(message)

            def work():
                try:
                    self.record(name, halt, lambda message: loop.call_soon_threadsafe(enqueue, message))
                except Exception as exc:
                    loop.call_soon_threadsafe(enqueue, {"error": f"无法读取麦克风，请检查设备 · {exc}"})
                finally:
                    loop.call_soon_threadsafe(enqueue, None)

            async def receive():
                try:
                    async for message in ws:
                        if message.type == WSMsgType.TEXT and message.data == "stop":
                            break
                finally:
                    halt.set()

            worker = asyncio.create_task(asyncio.to_thread(work))
            reader = asyncio.create_task(receive())
            try:
                while (item := await events.get()) is not None:
                    if ws.closed:
                        break
                    await ws.send_json(item)
            except ConnectionError:
                pass
            finally:
                halt.set()
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                await worker
        finally:
            self.lock.release()
            await ws.close()
        return ws


def create_app(mic, port=PORT):
    @web.middleware
    async def local_only(request, handler):
        if request.host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise web.HTTPForbidden()
        if request.path == "/listen" and request.headers.get("Origin") != f"http://{request.host}":
            raise web.HTTPForbidden()
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            f"connect-src 'self' ws://{request.host}")
        return response

    async def page(request):
        return web.FileResponse(WEB / ("mic.html" if request.path == "/" else request.path[1:]))

    app = web.Application(middlewares=[local_only])
    for path in ("/", "/mic.js", "/mic.css"):
        app.router.add_get(path, page)
    app.router.add_get("/devices", mic.refresh)
    app.router.add_get("/listen", mic.stream)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    def ready(message):
        print(message, flush=True)
        if not args.no_browser:
            webbrowser.open(URL)

    try:
        with urlopen(URL + "devices", timeout=1) as response:
            if "devices" in json.load(response):
                ready(URL)
                return
    except (OSError, ValueError):
        pass
    web.run_app(create_app(Microphone()), host="127.0.0.1", port=PORT, print=ready, access_log=None)


if __name__ == "__main__":
    main()
