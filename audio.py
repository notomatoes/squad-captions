"""WASAPI devices and bounded, single-worker capture. No audio is written to disk."""
from contextlib import ExitStack
import queue
import sys
import threading
import time

import numpy as np
import pyaudiowpatch as pa
import soxr

from recognition import Decoder, RATE, Voices

YY_PROCESS = "yy-process"


def devices(api):
    host = api.get_host_api_info_by_type(pa.paWASAPI)
    inputs = {"mic": [], "yy": []}
    for index in range(api.get_device_count()):
        device = api.get_device_info_by_index(index)
        if device["hostApi"] != host["index"] or not device["maxInputChannels"]:
            continue
        key = "yy" if device["isLoopbackDevice"] else "mic"
        inputs[key].append(device["name"])
        if key == "mic" and index == host["defaultInputDevice"]:
            inputs[key].insert(0, inputs[key].pop())
    inputs["yy"].sort(key=lambda name: "yy ai speaker" not in name.lower())
    if sys.getwindowsversion().build >= 20348:
        inputs["yy"].insert(0, YY_PROCESS)
    return inputs


def list_devices():
    with pa.PyAudio() as api:
        return devices(api)


class Input:
    def __init__(self, api, name, decoder, emit, on_rms=None):
        host = api.get_host_api_info_by_type(pa.paWASAPI)
        matches = []
        for i in range(api.get_device_count()):
            info = api.get_device_info_by_index(i)
            if (info["hostApi"] == host["index"] and info["name"] == name
                    and info["maxInputChannels"] and info["isLoopbackDevice"] == (decoder.source == "yy")):
                matches.append(info)
        if len(matches) != 1:
            raise ValueError(f"请重新选择音频设备 · {name}")
        device = matches[0]
        rate = int(device["defaultSampleRate"])
        self.channels = device["maxInputChannels"]
        self.decoder = decoder
        self.emit = emit
        self.on_rms = on_rms
        self.queue = queue.Queue(maxsize=50)
        self.resampler = soxr.ResampleStream(rate, RATE, 1, dtype="float32")
        self.last_meter = self.last_data = 0
        self.dropped = False
        self.stream = api.open(format=pa.paInt16, channels=self.channels, rate=rate, input=True,
                               input_device_index=device["index"], frames_per_buffer=rate // 50,
                               stream_callback=self._callback)

    def _callback(self, data, count, timing, status):
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            self.dropped = True
        return None, pa.paContinue

    def close(self):
        try:
            self.stream.stop_stream()
        finally:
            self.stream.close()

    def pump(self):
        if self.dropped:
            self.dropped = False
            self.decoder.reset()
            self.resampler.clear()
            self.emit("notice", "音频缓冲已满，已重置识别，请检查系统负载")
        if not self.stream.is_active():
            raise RuntimeError("音频设备已断开，请刷新设备后重试")
        now = time.monotonic()
        try:
            raw = self.queue.get_nowait()
        except queue.Empty:
            # WASAPI loopback may stop callbacks altogether when playback stops.
            if self.last_data and now - self.last_data > .16:
                self.last_data = 0
                self.decoder.feed(self.resampler.resample_chunk(np.zeros(0, np.float32), last=True))
                self.resampler.clear()
                self.decoder.feed(np.zeros(RATE // 2, np.float32))
                self.emit("level", (self.decoder.source, 0))
            return False
        self.last_data = now
        data = np.frombuffer(raw, np.int16).reshape(-1, self.channels).mean(axis=1, dtype=np.float32)
        data *= 1 / 32768
        if self.on_rms:
            self.on_rms(float(np.sqrt(np.mean(data ** 2))))
        elif now - self.last_meter >= .08:
            self.last_meter = now
            self.emit("level", (self.decoder.source, min(1., float(np.sqrt(np.mean(data ** 2))) * 10)))
        self.decoder.feed(self.resampler.resample_chunk(data))
        return True


class YYProcessInput:
    """Follow YY across restarts. Only the decoder thread touches the stream."""

    def __init__(self, decoder, emit):
        import capture_system_or_process_audio as capture_api

        self.api = capture_api
        self.decoder = decoder
        self.emit = emit
        self.converter = capture_api.OutputConverter(rate=RATE, channels=1, sample_format="f32")
        self.stream = None
        self.retry_at = self.last_meter = 0

    def close(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            stream.stop()

    def _wait(self, message):
        self.close()
        self.retry_at = time.monotonic() + 3
        self.decoder.reset()
        self.decoder.enrolling = 0
        self.emit("level", ("yy", 0))
        self.emit("yy_status", (False, message))
        return False

    def _connect(self):
        roots = [p for p in self.api.processes(include_non_audio=True)
                 if (p.name or "").lower() == "yy.exe"]
        if not roots:
            return self._wait("等待 YY 启动，麦克风仍在工作。")
        if len(roots) > 1:
            return self._wait("检测到多个 YY，请只保留一个客户端或切换到耳机回环。")
        root = roots[0]
        target = self.api.process(root.pid, scope="tree", start_time=root.process_start_time,
                                  on_root_exit="stop")
        self.stream = self.api.capture(target, output_converter=self.converter,
                                       overflow="drop_oldest", silence_on_idle=True)
        self.emit("yy_status", (True, "已连接 YY · 仅采集 YY 和子进程的声音。"))
        return True

    def pump(self):
        now = time.monotonic()
        if now < self.retry_at:
            return False
        try:
            if self.stream is None:
                return self._connect()
            # Bound the wait so an idle YY cannot stall the microphone.
            result = self.stream.read(frames=RATE // 50, timeout_ms=1)
        except (OSError, RuntimeError, ValueError) as exc:
            return self._wait(f"YY 连接失败，正在重试，可切换到耳机回环 · {exc}")
        if result.failure or result.reason == self.api.PartialReason.FAILURE:
            return self._wait("YY 音频中断，正在重连，可切换到耳机回环。")
        if result.reason == self.api.PartialReason.EOF:
            return self._wait("等待 YY 重新启动，麦克风仍在工作。")
        if result.boundary_kind is not None:
            self.decoder.reset()
        for block in result.blocks:
            samples = np.frombuffer(block, np.float32)
            if samples.size and now - self.last_meter >= .08:
                self.last_meter = now
                level = min(1., float(np.sqrt(np.mean(samples ** 2))) * 10)
                self.emit("level", ("yy", level))
            self.decoder.feed(samples)
        return result.frames > 0


class Capture(threading.Thread):
    def __init__(self, models, selected, profiles, emit, reserve=None):
        super().__init__(name="wasapi", daemon=True)
        self.models = models
        self.selected = selected
        self.voices = Voices(
            profiles, lambda slot, vector: emit("discovered", (slot, vector)),
            reserve=reserve, on_return=lambda slot, name: emit("returned", (slot, name)))
        self.emit = emit
        self.halt = threading.Event()
        self.commands = queue.SimpleQueue()

    def run(self):
        error = ""
        try:
            with ExitStack() as stack:
                api = stack.enter_context(pa.PyAudio())
                inputs = {}
                for key, name in self.selected.items():
                    decoder = Decoder(self.models, key, self.voices, self.emit)
                    if key == "yy" and name == YY_PROCESS:
                        source = YYProcessInput(decoder, self.emit)
                    else:
                        source = Input(api, name, decoder, self.emit)
                    inputs[key] = source
                    stack.callback(source.close)
                self.emit("started", None)
                deadline = 0
                yy = inputs.get("yy")
                while not self.halt.is_set():
                    mic_data = inputs["mic"].pump()
                    if yy is None:
                        if not mic_data:
                            self.halt.wait(.005)
                        continue
                    while not self.commands.empty():
                        command, value = self.commands.get()
                        if command == "enroll":
                            yy.decoder.reset()
                            yy.decoder.enrolling = value
                            deadline = time.monotonic() + 20
                        elif command == "profiles":
                            self.voices.update(*value)
                        elif command == "forget":
                            yy.decoder.reset()
                            for slot in value:
                                self.voices.fixed.pop(slot, None)
                                self.voices.temporary.pop(slot, None)
                            self.emit("forgot", value)
                    if yy.decoder.enrolling and time.monotonic() >= deadline:
                        yy.decoder.enrolling = 0
                        yy.decoder.reset()
                        self.emit("timeout", None)
                    yy_data = yy.pump()
                    if not mic_data and not yy_data:
                        self.halt.wait(.005)
        except Exception as exc:
            error = f"采集失败 · {exc}"
        finally:
            self.emit("stopped", error)
