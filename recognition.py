"""Streaming recognition, with separate decoder and speech boundaries per source."""
from collections import deque
from pathlib import Path
import re

import numpy as np
import sherpa_onnx as onnx

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "models"
RATE = 16000
FRAME = 512
TAIL = np.zeros(8000, np.float32)


def normalized(x):
    return x / max(float(np.linalg.norm(x)), 1e-8)


class Voices:
    """Explicit profiles survive a restart. Automatic guesses last one session."""

    def __init__(self, profiles, on_discovered=None, *, reserve=None, on_return=None):
        self.on_discovered = on_discovered
        self.on_return = on_return
        self.temporary = {}
        self.update(profiles, reserve)

    def update(self, profiles, reserve=None):
        self.fixed = {int(key): np.asarray(value, np.float32) for key, value in profiles.items()}
        self.reserve = {name: np.asarray(value, np.float32) for name, value in (reserve or {}).items()}
        for key in self.fixed:
            self.temporary.pop(key, None)

    def identify(self, vector, *, learn):
        known = self.fixed | self.temporary
        # Score everyone together so a close match outside the squad also counts as ambiguous.
        scores = [(float(vector @ ref), key) for key, ref in (known | self.reserve).items()]
        scores.sort(key=lambda item: item[0], reverse=True)
        best, slot = scores[0] if scores else (-1, 0)
        second = scores[1][0] if len(scores) > 1 else -1
        if best >= .55 and best - second >= .075:
            if isinstance(slot, str):
                if not learn or not self.on_return or len(known) >= 3:
                    return 0
                target = next(i for i in (2, 3, 4) if i not in known)
                self.on_return(target, slot)
                return target
            if learn and slot in self.temporary and best >= .68:
                self.temporary[slot] = normalized(.8 * known[slot] + .2 * vector)
            return slot
        # Keep uncertain voices unassigned. Manual enrollment fixes the mapping.
        if learn and (not self.fixed or self.on_discovered) and best < .47 and len(known) < 3:
            slot = next(i for i in (2, 3, 4) if i not in known)
            self.temporary[slot] = vector
            if self.on_discovered:
                self.on_discovered(slot, vector)
            return slot
        return 0


class Models:
    def __init__(self):
        folder = MODELS / "asr"
        self.asr = onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / "tokens.txt"), encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.onnx"), joiner=str(folder / "joiner.int8.onnx"),
            provider="cpu", num_threads=1)
        self.speaker = onnx.SpeakerEmbeddingExtractor(onnx.SpeakerEmbeddingExtractorConfig(
            model=str(MODELS / "cam.onnx"), provider="cpu", num_threads=1))

    def embedding(self, audio):
        stream = self.speaker.create_stream()
        stream.accept_waveform(RATE, audio)
        stream.input_finished()
        if not self.speaker.is_ready(stream):
            raise ValueError("有效语音太短，请再说一句")
        return normalized(np.array(self.speaker.compute(stream), np.float32))


class Decoder:
    def __init__(self, models, source, voices, emit):
        self.models = models
        self.source = source
        self.voices = voices
        self.emit = emit
        cfg = onnx.VadModelConfig()
        cfg.silero_vad.model = str(MODELS / "vad.onnx")
        cfg.silero_vad.min_speech_duration = .12
        cfg.silero_vad.min_silence_duration = .35
        cfg.silero_vad.threshold = .48
        self.vad = onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=32)
        self.pending = np.empty(0, np.float32)
        self.pre = deque(maxlen=10)
        self.frames = []
        self.stream = None
        self.enrolling = 0

    def reset(self):
        self.frames.clear()
        self.pre.clear()
        self.stream = None
        self.pending = np.empty(0, np.float32)
        self.vad.reset()

    def feed(self, samples):
        data = np.concatenate((self.pending, samples))
        end = len(data) - len(data) % FRAME
        for i in range(0, end, FRAME):
            self._frame(data[i:i + FRAME])
        self.pending = data[end:].copy()

    def _frame(self, frame):
        self.vad.accept_waveform(frame)
        speaking = self.vad.is_speech_detected()
        while not self.vad.empty():
            self.vad.pop()
        if self.stream is None:
            if not speaking:
                self.pre.append(frame)
                return
            self.frames = list(self.pre)
            self.pre.clear()
            self.stream = self.models.asr.create_stream()
            self.last_text = ""
            self.slot = 1 if self.source == "mic" else 0
            if self.frames:
                self.stream.accept_waveform(RATE, np.concatenate(self.frames))

        self.frames.append(frame)
        final = not speaking or len(self.frames) >= 375
        if self.enrolling:
            if final:
                audio = self._voiced()
                if len(audio) < 1.6 * RATE:
                    self.emit("notice", "这句太短，请单独连续说 3 到 5 秒")
                else:
                    self.emit("profile", (self.enrolling, self.models.embedding(audio)))
                    self.enrolling = 0
                self.frames.clear()
                self.stream = None
            return

        self.stream.accept_waveform(RATE, frame)
        if final:
            self.stream.accept_waveform(RATE, TAIL)
            self.stream.input_finished()
        asr = self.models.asr
        while asr.is_ready(self.stream):
            asr.decode_stream(self.stream)
        # Tentative match only after enough speech. Recheck the entire phrase at the end.
        if self.source == "yy" and (final or len(self.frames) == 55):
            audio = self._voiced()
            if len(audio) >= .78 * RATE:
                vector = self.models.embedding(audio)
                self.slot = self.voices.identify(vector, learn=final and len(audio) >= 1.25 * RATE)

        text = re.sub(r"([，。！？、])\s+", r"\1", asr.get_result(self.stream).strip())
        if final or (text and text != self.last_text):
            self.emit("caption", dict(source=self.source, slot=self.slot, text=text, final=final))
            self.last_text = text
        if final:
            self.frames.clear()
            self.stream = None

    def _voiced(self):
        frames = np.asarray(self.frames)
        energy = np.sqrt(np.mean(frames ** 2, axis=1))
        active = np.flatnonzero(energy > max(.001, float(energy.max()) * .035))
        if not len(active):
            return np.empty(0, np.float32)
        return frames[active[0]:active[-1] + 1].reshape(-1)
