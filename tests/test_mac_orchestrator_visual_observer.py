import subprocess
import unittest
from unittest.mock import Mock, patch

from mac_orchestrator.visual_observer import (
    MAX_TESSERACT_OUTPUT, COMPOSER, NAVIGATION, MSSCaptureProvider,
    OCRWord, ScreenFrame, TesseractOCRProvider, VisualAdapterError,
    VisualObserver, crop_rgb, contains_anchor, main,
)


class FakeCapture:
    def __init__(self, frames):
        self.frames = frames
    def capture_regions(self):
        return self.frames


class FakeOCR:
    def __init__(self, nav=(), composer=()):
        self.results = {NAVIGATION: tuple(nav), COMPOSER: tuple(composer)}
    def recognize(self, frame):
        return self.results[frame.region]


def word(text, *, confidence=95, x=1, line=1):
    return OCRWord(text, confidence, x, 1, max(1, len(text)), 1, (1, 1, 1, line))


def frame(region=NAVIGATION, width=4, height=3):
    return ScreenFrame(region, width, height, bytes([0, 0, 0]) * width * height)


class VisualObserverTests(unittest.TestCase):
    def test_recognizes_allowlisted_new_chat_and_composer_anchors(self):
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("New"), word("Chat", x=20)],
                    composer=[word("Message"), word("ChatGPT", x=40)]),
        ).observe()
        self.assertEqual(result["status"], "ui_candidate")
        self.assertEqual(result["visual_signature"], "chatgpt_like")
        self.assertEqual(result["composer_empty"], "placeholder_visible")
        self.assertNotIn("New", repr(result))
        self.assertNotIn("Message", repr(result))

    def test_chinese_anchors_are_supported(self):
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("新聊天")], composer=[word("向ChatGPT发送消息")]),
        ).observe()
        self.assertEqual(result["status"], "ui_candidate")

    def test_one_anchor_is_partial_and_never_authorizes_interaction(self):
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("New"), word("Chat", x=20)]),
        ).observe()
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["ui_action_performed"])
        self.assertFalse(result["session_ref_verified"])

    def test_unknown_text_is_never_returned(self):
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("private"), word("conversation")],
                    composer=[word("secret"), word("prompt")]),
        ).observe()
        self.assertEqual(result["status"], "not_detected")
        self.assertNotIn("private", repr(result))
        self.assertNotIn("secret", repr(result))

    def test_low_confidence_anchor_is_ignored(self):
        self.assertFalse(contains_anchor(
            (word("New", confidence=30), word("Chat", confidence=30, x=20)),
            ("new chat",)))

    def test_capture_errors_are_sanitized(self):
        class BrokenCapture:
            def capture_regions(self):
                raise VisualAdapterError("SCREEN_CAPTURE_FAILED")
        result = VisualObserver(BrokenCapture(), FakeOCR()).observe()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error_code"], "SCREEN_CAPTURE_FAILED")

    def test_missing_or_extra_regions_fail_closed(self):
        for frames in ({}, {NAVIGATION: frame(NAVIGATION)}, {
            NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER), "other": frame("other")
        }):
            result = VisualObserver(FakeCapture(frames), FakeOCR()).observe()
            self.assertEqual(result["error_code"], "INVALID_CAPTURE_REGIONS")

    def test_crop_exact_and_source_unchanged(self):
        source = bytes(range(36))
        expected = source[15:21] + source[27:33]
        self.assertEqual(crop_rgb(source, 4, 3, 1, 1, 2, 2), expected)
        self.assertEqual(len(source), 36)

    def test_invalid_crop_geometry(self):
        with self.assertRaisesRegex(VisualAdapterError, "INVALID_CAPTURE_GEOMETRY"):
            crop_rgb(bytes(12), 2, 2, 1, 1, 2, 2)

    def test_ppm_frame_validation(self):
        self.assertTrue(frame().to_ppm().startswith(b"P6\n4 3\n255\n"))
        with self.assertRaisesRegex(VisualAdapterError, "INVALID_FRAME"):
            ScreenFrame("full_screen", 4, 3, bytes(36)).to_ppm()

    def test_mss_optional_dependency_missing(self):
        with patch.dict("sys.modules", {"mss": None}):
            with self.assertRaisesRegex(VisualAdapterError, "MSS_NOT_INSTALLED"):
                MSSCaptureProvider().capture_regions()

    def test_tesseract_missing_binary(self):
        with patch("mac_orchestrator.visual_observer.shutil.which", return_value=None):
            with self.assertRaisesRegex(VisualAdapterError, "TESSERACT_NOT_INSTALLED"):
                TesseractOCRProvider().recognize(frame())

    def test_tesseract_fixed_stdin_command_no_shell_or_disk_file(self):
        tsv = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t0\t0\t4\t3\t95\tNew\n"
        ).encode()
        completed = Mock(returncode=0, stdout=tsv, stderr=b"")
        with patch("mac_orchestrator.visual_observer.shutil.which", return_value="/usr/bin/tesseract"), \
             patch("mac_orchestrator.visual_observer.subprocess.run", return_value=completed) as run:
            result = TesseractOCRProvider().recognize(frame())
        self.assertEqual(result[0].text, "New")
        args, kwargs = run.call_args
        self.assertEqual(args[0][:3], ["/usr/bin/tesseract", "stdin", "stdout"])
        self.assertIn("tsv", args[0])
        self.assertFalse(kwargs["shell"])
        self.assertIsInstance(kwargs["input"], bytes)
        self.assertEqual(kwargs["cwd"], "/")

    def test_tesseract_timeout_and_engine_error_are_sanitized(self):
        with patch("mac_orchestrator.visual_observer.shutil.which", return_value="/usr/bin/tesseract"), \
             patch("mac_orchestrator.visual_observer.subprocess.run",
                   side_effect=subprocess.TimeoutExpired("tesseract", 8)):
            with self.assertRaisesRegex(VisualAdapterError, "OCR_TIMEOUT"):
                TesseractOCRProvider().recognize(frame())
        with patch("mac_orchestrator.visual_observer.shutil.which", return_value="/usr/bin/tesseract"), \
             patch("mac_orchestrator.visual_observer.subprocess.run",
                   return_value=Mock(returncode=1, stdout=b"", stderr=b"private data")):
            with self.assertRaisesRegex(VisualAdapterError, "OCR_ENGINE_FAILED"):
                TesseractOCRProvider().recognize(frame())

    def test_tesseract_tsv_output_limits_and_validation(self):
        provider = TesseractOCRProvider()
        with self.assertRaisesRegex(VisualAdapterError, "OCR_OUTPUT_LIMIT"):
            provider._parse_tsv("x" * (MAX_TESSERACT_OUTPUT + 1), frame())
        with self.assertRaisesRegex(VisualAdapterError, "OCR_INVALID_TSV"):
            provider._parse_tsv("bad\theader\n", frame())

    def test_contract_mode_does_not_capture(self):
        with patch("mac_orchestrator.visual_observer.MSSCaptureProvider.capture_regions") as capture:
            self.assertEqual(main(["--contract"]), 0)
            capture.assert_not_called()


if __name__ == "__main__":
    unittest.main()
