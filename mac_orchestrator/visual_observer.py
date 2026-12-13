"""Cross-platform, OCR-first, read-only visual observation for ChatGPT UI.

The capture adapter requests only two bounded display rectangles; no full
monitor image is constructed by application code. The rectangles can contain
private content if the visible layout differs from expectations. Use only an
operator-approved blank test chat on the selected display. Raw pixels and OCR
words are not persisted, logged, uploaded or emitted by the CLI.
This module performs no clicks, typing, pasting or sends.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from typing import Protocol


SCHEMA_VERSION = "2"
MAX_SCREEN_DIMENSION = 8192
MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_TESSERACT_OUTPUT = 256 * 1024
MAX_OCR_WORDS = 4096
DEFAULT_TESSERACT_LANG = "eng+chi_sim"
NAVIGATION = "navigation"
COMPOSER = "composer"
NEW_CHAT_PHRASES = ("new chat", "new conversation", "新聊天", "新对话")
COMPOSER_PLACEHOLDERS = (
    "message", "message chatgpt", "ask chatgpt", "ask anything",
    "send a message", "type a message",
    "向chatgpt发送消息", "给chatgpt发消息", "发送消息", "向chatgpt提问",
)
COMPOSER_CONFIDENCE_PRIMARY = 65.0
COMPOSER_CONFIDENCE_REVIEW = 50.0


class VisualAdapterError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ScreenFrame:
    region: str
    width: int
    height: int
    rgb: bytes

    def to_ppm(self) -> bytes:
        if (self.region not in {NAVIGATION, COMPOSER}
                or type(self.width) is not int or type(self.height) is not int
                or not 1 <= self.width <= MAX_SCREEN_DIMENSION
                or not 1 <= self.height <= MAX_SCREEN_DIMENSION
                or not isinstance(self.rgb, bytes)
                or len(self.rgb) != self.width * self.height * 3
                or len(self.rgb) > MAX_FRAME_BYTES):
            raise VisualAdapterError("INVALID_FRAME")
        return f"P6\n{self.width} {self.height}\n255\n".encode("ascii") + self.rgb


@dataclass(frozen=True)
class OCRWord:
    text: str
    confidence: float
    left: int
    top: int
    width: int
    height: int
    line_id: tuple[int, int, int, int]


@dataclass(frozen=True)
class CaptureResult:
    frames: dict[str, ScreenFrame]
    # Safe geometry only; never contains pixels or OCR text.
    diagnostics: dict


class ScreenCaptureProvider(Protocol):
    def capture_regions(self) -> CaptureResult: ...


class OCRProvider(Protocol):
    def recognize(self, frame: ScreenFrame) -> tuple[OCRWord, ...]: ...


def crop_rgb(rgb: bytes, screen_width: int, screen_height: int,
             left: int, top: int, width: int, height: int) -> bytes:
    if (screen_width <= 0 or screen_height <= 0
            or len(rgb) != screen_width * screen_height * 3
            or left < 0 or top < 0 or width <= 0 or height <= 0
            or left + width > screen_width or top + height > screen_height):
        raise VisualAdapterError("INVALID_CAPTURE_GEOMETRY")
    row_bytes = width * 3
    output = bytearray(row_bytes * height)
    for row in range(height):
        source_start = ((top + row) * screen_width + left) * 3
        target_start = row * row_bytes
        output[target_start:target_start + row_bytes] = rgb[source_start:source_start + row_bytes]
    return bytes(output)


class MSSCaptureProvider:
    """Request two bounded rectangles; no full-monitor grab or disk output."""

    def __init__(self, *, monitor_index: int = 1):
        if type(monitor_index) is not int or not 1 <= monitor_index <= 16:
            raise VisualAdapterError("INVALID_MONITOR_INDEX")
        self.monitor_index = monitor_index

    @staticmethod
    def list_monitors() -> tuple[dict, ...]:
        """List physical monitor geometry only; never capture pixels."""
        try:
            from mss import MSS
        except ImportError:
            raise VisualAdapterError("MSS_NOT_INSTALLED") from None
        try:
            with MSS() as capture:
                monitors = capture.monitors
                result = []
                for index, monitor in enumerate(monitors[1:], start=1):
                    left, top, width, height = (monitor[key] for key in
                                                ("left", "top", "width", "height"))
                    if (any(type(value) is not int for value in (left, top, width, height))
                            or not 1 <= width <= MAX_SCREEN_DIMENSION
                            or not 1 <= height <= MAX_SCREEN_DIMENSION):
                        raise VisualAdapterError("SCREEN_DIMENSION_UNSUPPORTED")
                    result.append({"index": index, "left": left, "top": top,
                                   "width": width, "height": height})
                return tuple(result)
        except VisualAdapterError:
            raise
        except Exception:
            raise VisualAdapterError("SCREEN_ENUMERATION_FAILED") from None

    def capture_regions(self) -> CaptureResult:
        try:
            from mss import MSS
        except ImportError:
            raise VisualAdapterError("MSS_NOT_INSTALLED") from None
        try:
            with MSS() as capture:
                monitors = capture.monitors
                if self.monitor_index >= len(monitors):
                    raise VisualAdapterError("MONITOR_NOT_FOUND")
                monitor = monitors[self.monitor_index]
                left, top, width, height = (monitor[key] for key in
                                            ("left", "top", "width", "height"))
                if (any(type(value) is not int for value in (left, top, width, height))
                        or not 320 <= width <= MAX_SCREEN_DIMENSION
                        or not 240 <= height <= MAX_SCREEN_DIMENSION):
                    raise VisualAdapterError("SCREEN_DIMENSION_UNSUPPORTED")
                # Rectangles use virtual-desktop coordinates, including negative
                # origins. Preflight both before requesting any pixels.
                rectangles = {
                    NAVIGATION: {"left": left, "top": top,
                                 "width": width * 34 // 100,
                                 "height": height * 16 // 100},
                    # The blank-chat landing screen centers its composer.
                    # Keep this crop tight around the input text area and exclude
                    # the model picker on the right and the greeting above.
                    COMPOSER: {"left": left + width * 40 // 100,
                               "top": top + height * 43 // 100,
                               "width": width * 27 // 100,
                               "height": height * 10 // 100},
                }
                for region in rectangles.values():
                    w, h = region["width"], region["height"]
                    if (not 0 < w < width or not 0 < h < height
                            or region["left"] < left or region["top"] < top
                            or region["left"] + w > left + width
                            or region["top"] + h > top + height
                            or w * h * 3 > MAX_FRAME_BYTES):
                        raise VisualAdapterError("INVALID_CAPTURE_GEOMETRY")

                frames = {}
                region_metadata = {}
                for name, region in rectangles.items():
                    shot = capture.grab(region)
                    pixel_width, pixel_height = shot.width, shot.height
                    # The backend can return 2x pixels for a logical Retina
                    # rectangle. Reject any other size or excessive allocation
                    # before accessing the converted RGB buffer.
                    if (type(pixel_width) is not int or type(pixel_height) is not int
                            or (pixel_width, pixel_height) not in {
                                (region["width"], region["height"]),
                                (region["width"] * 2, region["height"] * 2)}
                            or max(pixel_width, pixel_height) > MAX_SCREEN_DIMENSION
                            or pixel_width * pixel_height * 3 > MAX_FRAME_BYTES):
                        raise VisualAdapterError("INVALID_SCREENSHOT_BUFFER")
                    rgb = shot.rgb
                    if not isinstance(rgb, bytes) or len(rgb) != pixel_width * pixel_height * 3:
                        raise VisualAdapterError("INVALID_SCREENSHOT_BUFFER")
                    frames[name] = ScreenFrame(name, pixel_width, pixel_height, rgb)
                    region_metadata[name] = {
                        **region, "pixel_width": pixel_width, "pixel_height": pixel_height,
                    }
                return CaptureResult(
                    frames=frames,
                    diagnostics={
                        "monitor_count": len(monitors) - 1,
                        "selected_monitor_index": self.monitor_index,
                        "selected_monitor": {
                            "left": left, "top": top, "width": width, "height": height,
                        },
                        "regions": region_metadata,
                    },
                )
        except VisualAdapterError:
            raise
        except Exception:
            raise VisualAdapterError("SCREEN_CAPTURE_FAILED") from None


class TesseractOCRProvider:
    """Offline, cross-platform Tesseract TSV adapter."""

    def __init__(self, *, command: str | None = None,
                 language: str = DEFAULT_TESSERACT_LANG,
                 timeout: int = 8, minimum_confidence: float = 65.0):
        if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z0-9_+.-]{1,48}", language):
            raise VisualAdapterError("INVALID_OCR_LANGUAGE")
        if type(timeout) is not int or not 1 <= timeout <= 30:
            raise VisualAdapterError("INVALID_OCR_TIMEOUT")
        if (not isinstance(minimum_confidence, (int, float))
                or isinstance(minimum_confidence, bool)
                or not 0 <= minimum_confidence <= 100):
            raise VisualAdapterError("INVALID_OCR_CONFIDENCE")
        self.command, self.language = command, language
        self.timeout, self.minimum_confidence = timeout, float(minimum_confidence)

    def recognize(self, frame: ScreenFrame) -> tuple[OCRWord, ...]:
        executable = self.command or shutil.which("tesseract")
        if not executable:
            raise VisualAdapterError("TESSERACT_NOT_INSTALLED")
        args = [executable, "stdin", "stdout", "-l", self.language, "--psm", "11", "tsv"]
        try:
            completed = subprocess.run(
                args, input=frame.to_ppm(), capture_output=True, timeout=self.timeout,
                check=False, shell=False, cwd="/",
                env={key: os.environ[key] for key in ("HOME", "LANG", "LC_ALL", "TESSDATA_PREFIX")
                     if key in os.environ},
            )
        except subprocess.TimeoutExpired:
            raise VisualAdapterError("OCR_TIMEOUT") from None
        except OSError:
            raise VisualAdapterError("OCR_LAUNCH_FAILED") from None
        if completed.returncode != 0:
            raise VisualAdapterError("OCR_ENGINE_FAILED")
        output = completed.stdout
        if not isinstance(output, bytes) or len(output) > MAX_TESSERACT_OUTPUT:
            raise VisualAdapterError("OCR_OUTPUT_LIMIT")
        try:
            decoded = output.decode("utf-8", errors="strict")
        except UnicodeError:
            raise VisualAdapterError("OCR_INVALID_ENCODING") from None
        return self._parse_tsv(decoded, frame)

    def _parse_tsv(self, output: str, frame: ScreenFrame) -> tuple[OCRWord, ...]:
        if not isinstance(output, str) or len(output.encode("utf-8")) > MAX_TESSERACT_OUTPUT:
            raise VisualAdapterError("OCR_OUTPUT_LIMIT")
        reader = csv.DictReader(io.StringIO(output), delimiter="\t")
        required = {"level", "page_num", "block_num", "par_num", "line_num",
                    "left", "top", "width", "height", "conf", "text"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise VisualAdapterError("OCR_INVALID_TSV")
        words = []
        try:
            for row in reader:
                if row.get("level") != "5":
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                if len(words) >= MAX_OCR_WORDS or len(text) > 128:
                    raise VisualAdapterError("OCR_WORD_LIMIT")
                confidence = float(row["conf"])
                left, top = int(row["left"]), int(row["top"])
                width, height = int(row["width"]), int(row["height"])
                if not 0 <= confidence <= 100:
                    raise ValueError
                if (left < 0 or top < 0 or width <= 0 or height <= 0
                        or left + width > frame.width or top + height > frame.height):
                    raise ValueError
                words.append(OCRWord(
                    text, confidence, left, top, width, height,
                    (int(row["page_num"]), int(row["block_num"]),
                     int(row["par_num"]), int(row["line_num"])),
                ))
        except VisualAdapterError:
            raise
        except (KeyError, TypeError, ValueError):
            raise VisualAdapterError("OCR_INVALID_TSV") from None
        return tuple(words)


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", normalized, flags=re.UNICODE)


def contains_anchor(words: tuple[OCRWord, ...], phrases: tuple[str, ...],
                    minimum_confidence: float = 65.0) -> bool:
    lines: dict[tuple[int, int, int, int], list[OCRWord]] = {}
    for word in words:
        if word.confidence >= minimum_confidence:
            lines.setdefault(word.line_id, []).append(word)
    targets = tuple(_normalize(phrase) for phrase in phrases)
    for line_words in lines.values():
        line = _normalize(" ".join(word.text for word in sorted(line_words, key=lambda item: item.left)))
        if any(target and target in line for target in targets):
            return True
    return False


def contains_exact_line_anchor(words: tuple[OCRWord, ...], phrases: tuple[str, ...],
                               minimum_confidence: float = 65.0) -> bool:
    """Match a whole OCR line, never a substring or text assembled across lines."""
    lines: dict[tuple[int, int, int, int], list[OCRWord]] = {}
    for word in words:
        if word.confidence >= minimum_confidence:
            lines.setdefault(word.line_id, []).append(word)
    targets = {_normalize(phrase) for phrase in phrases}
    for line_words in lines.values():
        line = _normalize(" ".join(
            word.text for word in sorted(line_words, key=lambda item: item.left)))
        if line and line in targets:
            return True
    return False


def composer_match_tier(words: tuple[OCRWord, ...]) -> str:
    """Return safe confidence-tier metadata, never the matched OCR phrase."""
    if contains_exact_line_anchor(words, COMPOSER_PLACEHOLDERS,
                                   COMPOSER_CONFIDENCE_PRIMARY):
        return "matched_at_65"
    if contains_exact_line_anchor(words, COMPOSER_PLACEHOLDERS,
                                   COMPOSER_CONFIDENCE_REVIEW):
        return "matched_at_50"
    return "not_matched"


def _result(status: str, *, new_chat: bool = False,
            composer_placeholder: bool = False, error_code: str | None = None) -> dict:
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "visual_signature": "chatgpt_like" if new_chat and composer_placeholder else "unknown",
        "new_chat_anchor": "visible" if new_chat else "not_detected",
        "composer_placeholder": "visible" if composer_placeholder else "not_detected",
        "composer_match_tier": "not_matched",
        "composer_empty": "placeholder_visible" if composer_placeholder else "unverified",
        "chat_mode": "unknown",
        "session_ref": None,
        "session_ref_verified": False,
        "prompt_submitted": False,
        "api_call_made": False,
        "ui_action_performed": False,
        "screenshot_persisted": False,
        "raw_ocr_returned": False,
    }
    if error_code:
        result["error_code"] = error_code
    return result


class VisualObserver:
    def __init__(self, capture: ScreenCaptureProvider, ocr: OCRProvider):
        self.capture, self.ocr = capture, ocr

    @staticmethod
    def _pixel_activity_bucket(frame: ScreenFrame) -> str:
        """Return a coarse signal-only bucket; never expose pixel values."""
        active = 0
        total = frame.width * frame.height
        for offset in range(0, len(frame.rgb), 3):
            if max(frame.rgb[offset:offset + 3]) > 12:
                active += 1
        ratio = active / total if total else 0.0
        if ratio < 0.01:
            return "near_black"
        if ratio < 0.10:
            return "sparse"
        if ratio < 0.50:
            return "moderate"
        return "dense"

    @staticmethod
    def _confidence_buckets(words: tuple[OCRWord, ...]) -> dict:
        return {
            "below_65": sum(word.confidence < 65 for word in words),
            "65_to_84": sum(65 <= word.confidence < 85 for word in words),
            "85_plus": sum(word.confidence >= 85 for word in words),
        }

    def observe(self, *, diagnostics: bool = False) -> dict:
        try:
            captured = self.capture.capture_regions()
            if isinstance(captured, CaptureResult):
                frames = captured.frames
                capture_diagnostics = captured.diagnostics
            else:
                # Compatibility for injected capture providers written against v1.
                frames = captured
                capture_diagnostics = None
            if not isinstance(frames, dict) or set(frames) != {NAVIGATION, COMPOSER}:
                raise VisualAdapterError("INVALID_CAPTURE_REGIONS")
            if frames[NAVIGATION].region != NAVIGATION or frames[COMPOSER].region != COMPOSER:
                raise VisualAdapterError("INVALID_CAPTURE_REGIONS")
            nav_words = self.ocr.recognize(frames[NAVIGATION])
            composer_words = self.ocr.recognize(frames[COMPOSER])
        except VisualAdapterError as exc:
            return _result("error", error_code=exc.code)
        minimum_confidence = getattr(self.ocr, "minimum_confidence", 65.0)
        new_chat = contains_anchor(nav_words, NEW_CHAT_PHRASES, minimum_confidence)
        match_tier = composer_match_tier(composer_words)
        # Only a whole-line exact match at >=65 is a positive placeholder signal.
        # A 50-64 match is diagnostic evidence only and remains partial.
        placeholder = match_tier == "matched_at_65"
        status = "ui_candidate" if new_chat and placeholder else (
            "partial" if new_chat or match_tier == "matched_at_50" else "not_detected")
        result = _result(status, new_chat=new_chat, composer_placeholder=placeholder)
        result["composer_match_tier"] = match_tier
        if diagnostics:
            result["diagnostics"] = {
                "capture": capture_diagnostics,
                "ocr": {
                    "navigation": {
                        "word_count": len(nav_words),
                        "confidence_buckets": self._confidence_buckets(nav_words),
                    },
                    "composer": {
                        "word_count": len(composer_words),
                        "confidence_buckets": self._confidence_buckets(composer_words),
                    },
                },
            }
        return result


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Read-only OCR observation of ChatGPT UI anchors")
    parser.add_argument("--contract", action="store_true",
                        help="print static contract without screen capture")
    parser.add_argument("--confirm-capture", action="store_true",
                        help="confirm selected display contains only approved test UI")
    parser.add_argument("--monitor-index", type=int, default=1,
                        help="physical monitor index from --list-monitors (default: 1)")
    parser.add_argument("--list-monitors", action="store_true",
                        help="list physical monitor geometry only; does not capture pixels")
    parser.add_argument("--diagnostics", action="store_true",
                        help="include safe geometry, OCR word counts and confidence buckets")
    args = parser.parse_args(argv)
    if args.contract:
        print(json.dumps(_result("not_detected"), ensure_ascii=False, sort_keys=True, indent=2))
        return 0
    if args.list_monitors:
        try:
            monitors = MSSCaptureProvider.list_monitors()
            print(json.dumps({"status": "ok", "monitor_count": len(monitors),
                              "monitors": monitors}, ensure_ascii=False,
                             sort_keys=True, indent=2), flush=True)
            return 0
        except VisualAdapterError as exc:
            print(json.dumps({"status": "error", "error_code": exc.code},
                             sort_keys=True), flush=True)
            return 2
    if not args.confirm_capture:
        result = _result("error", error_code="CAPTURE_CONFIRMATION_REQUIRED")
    elif os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        result = _result("error", error_code="LOCAL_GUI_REQUIRED")
    else:
        try:
            observer = VisualObserver(
                MSSCaptureProvider(monitor_index=args.monitor_index), TesseractOCRProvider())
            result = observer.observe(diagnostics=args.diagnostics)
        except VisualAdapterError as exc:
            result = _result("error", error_code=exc.code)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] in {"ui_candidate", "partial", "not_detected"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
