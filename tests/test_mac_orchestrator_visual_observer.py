import json
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from mac_orchestrator.visual_observer import (
    MAX_TESSERACT_OUTPUT, COMPOSER, NAVIGATION, COMPOSER_PLACEHOLDERS,
    CaptureResult, MSSCaptureProvider,
    OCRWord, ScreenFrame, TesseractOCRProvider, VisualAdapterError,
    VisualObserver, crop_rgb, contains_anchor, contains_exact_line_anchor, composer_match_tier, main,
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

    def test_composer_allowlist_supports_exact_english_variants(self):
        for phrase in ("Message", "Message ChatGPT", "Ask ChatGPT", "Ask anything",
                       "Send a message", "Type a message"):
            with self.subTest(phrase=phrase):
                self.assertTrue(contains_exact_line_anchor(
                    (word(token, x=index * 20) for index, token in enumerate(phrase.split())),
                    (phrase,), 65))

    def test_composer_allowlist_supports_chinese_variants(self):
        for phrase in ("向 ChatGPT 发送消息", "给 ChatGPT 发消息", "发送消息", "向 ChatGPT 提问"):
            with self.subTest(phrase=phrase):
                self.assertTrue(contains_exact_line_anchor((word(phrase),), (phrase,), 65))

    def test_composer_exact_line_matching_normalizes_case_punctuation_and_width(self):
        words = (word("ＭＥＳＳＡＧＥ,"), word("ChatGPT!", x=100))
        self.assertTrue(contains_exact_line_anchor(words, ("message chatgpt",), 65))

    def test_composer_word_fragments_match_only_within_one_line(self):
        same_line = (word("Mess", x=1), word("age", x=30))
        other_lines = (word("Mess", x=1, line=1), word("age", x=30, line=2))
        self.assertTrue(contains_exact_line_anchor(same_line, ("Message",), 65))
        self.assertFalse(contains_exact_line_anchor(other_lines, ("Message",), 65))

    def test_composer_matching_requires_whole_line_not_substring(self):
        self.assertFalse(contains_exact_line_anchor(
            (word("Message"), word("ChatGPT", x=60), word("support", x=150)),
            COMPOSER_PLACEHOLDERS, 65))
        self.assertFalse(contains_exact_line_anchor(
            (word("please"), word("send", x=60), word("a", x=110),
             word("message", x=130), word("now", x=220)),
            COMPOSER_PLACEHOLDERS, 65))

    def test_composer_low_confidence_match_is_review_only(self):
        words = (word("Message", confidence=58), word("ChatGPT", confidence=61, x=80))
        self.assertEqual(composer_match_tier(words), "matched_at_50")
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("New"), word("Chat", x=20)], composer=words),
        ).observe(diagnostics=True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["composer_match_tier"], "matched_at_50")
        self.assertEqual(result["composer_placeholder"], "not_detected")
        self.assertEqual(result["composer_empty"], "unverified")
        self.assertFalse(result["ui_action_performed"])

    def test_composer_high_confidence_exact_match_is_positive(self):
        words = (word("Message", confidence=70), word("ChatGPT", confidence=82, x=80))
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(nav=[word("New"), word("Chat", x=20)], composer=words),
        ).observe()
        self.assertEqual(result["status"], "ui_candidate")
        self.assertEqual(result["composer_match_tier"], "matched_at_65")
        self.assertEqual(result["composer_placeholder"], "visible")

    def test_composer_diagnostics_never_return_matched_or_unmatched_text(self):
        words = (word("private-placeholder", confidence=70),)
        result = VisualObserver(
            FakeCapture({NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}),
            FakeOCR(composer=words),
        ).observe(diagnostics=True)
        self.assertEqual(result["composer_match_tier"], "not_matched")
        self.assertNotIn("private-placeholder", json.dumps(result))
        self.assertNotIn("private-placeholder", repr(result))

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


    def capture_mock(self, monitor, *, scale=1, additional=()):
        backend = Mock()
        backend.monitors = [{"left": 0, "top": 0, "width": 1, "height": 1},
                            monitor, *additional]
        def grab(rect):
            w, h = rect["width"] * scale, rect["height"] * scale
            return SimpleNamespace(width=w, height=h, rgb=bytes(w * h * 3))
        backend.grab.side_effect = grab
        factory = Mock()
        factory.return_value.__enter__ = Mock(return_value=backend)
        factory.return_value.__exit__ = Mock(return_value=False)
        return backend, patch.dict("sys.modules", {"mss": SimpleNamespace(MSS=factory)})

    def test_mss_grabs_only_two_exact_regions_with_negative_monitor_origin(self):
        monitor = {"left": -1000, "top": -50, "width": 1000, "height": 800}
        backend, context = self.capture_mock(monitor)
        with context:
            frames = MSSCaptureProvider().capture_regions()
        self.assertEqual([c.args[0] for c in backend.grab.call_args_list], [
            {"left": -1000, "top": -50, "width": 340, "height": 128},
            {"left": -600, "top": 294, "width": 270, "height": 80},
        ])
        self.assertEqual(set(frames.frames), {NAVIGATION, COMPOSER})
        self.assertEqual(len(frames.frames[NAVIGATION].rgb), 340 * 128 * 3)
        self.assertEqual(len(frames.frames[COMPOSER].rgb), 270 * 80 * 3)
        self.assertNotIn(monitor, [c.args[0] for c in backend.grab.call_args_list])


    def test_blank_chat_composer_crop_targets_centered_input_not_bottom_dock(self):
        monitor = {"left": 0, "top": 0, "width": 1680, "height": 1050}
        backend, context = self.capture_mock(monitor)
        with context:
            captured = MSSCaptureProvider().capture_regions()
        self.assertEqual(backend.grab.call_args_list[1].args[0], {
            "left": 672, "top": 451, "width": 453, "height": 105,
        })
        self.assertLess(captured.diagnostics["regions"][COMPOSER]["top"], 600)
        self.assertLess(captured.diagnostics["regions"][COMPOSER]["left"], 700)
        self.assertEqual(captured.diagnostics["regions"][COMPOSER]["height"], 105)

    def test_blank_chat_center_crop_excludes_right_side_model_picker(self):
        monitor = {"left": 0, "top": 0, "width": 1680, "height": 1050}
        backend, context = self.capture_mock(monitor)
        with context:
            captured = MSSCaptureProvider().capture_regions()
        region = captured.diagnostics["regions"][COMPOSER]
        self.assertEqual(region["left"] + region["width"], 1125)
        self.assertLess(region["left"] + region["width"], 1680 * 68 // 100)

    def test_mss_accepts_bounded_retina_pixel_dimensions(self):
        monitor = {"left": 0, "top": 0, "width": 1000, "height": 800}
        backend, context = self.capture_mock(monitor, scale=2)
        with context:
            frames = MSSCaptureProvider().capture_regions()
        self.assertEqual((frames.frames[NAVIGATION].width, frames.frames[NAVIGATION].height), (680, 256))
        self.assertEqual(backend.grab.call_count, 2)

    def test_mss_rejects_invalid_monitors_before_grab(self):
        for invalid in (0, 17, True, "1"):
            with self.assertRaisesRegex(VisualAdapterError, "INVALID_MONITOR_INDEX"):
                MSSCaptureProvider(monitor_index=invalid)
        for w, h in ((319, 800), (1000, 239), (8193, 800), (1000.0, 800), (True, 800)):
            backend, context = self.capture_mock(
                {"left": 0, "top": 0, "width": w, "height": h})
            with context, self.assertRaisesRegex(VisualAdapterError, "SCREEN_DIMENSION_UNSUPPORTED"):
                MSSCaptureProvider().capture_regions()
            backend.grab.assert_not_called()
        backend, context = self.capture_mock({"left": 0, "top": 0, "width": 1000, "height": 800})
        with context, self.assertRaisesRegex(VisualAdapterError, "MONITOR_NOT_FOUND"):
            MSSCaptureProvider(monitor_index=2).capture_regions()
        backend.grab.assert_not_called()

    def test_mss_preflights_capture_region_budget_before_any_grab(self):
        backend, context = self.capture_mock(
            {"left": 0, "top": 0, "width": 1000, "height": 800})
        # The first (navigation) rectangle exceeds this synthetic budget.
        with context, patch("mac_orchestrator.visual_observer.MAX_FRAME_BYTES", 100000):
            with self.assertRaisesRegex(VisualAdapterError, "INVALID_CAPTURE_GEOMETRY"):
                MSSCaptureProvider().capture_regions()
        backend.grab.assert_not_called()

    def test_mss_rejects_unexpected_dimensions_without_reading_rgb(self):
        backend, context = self.capture_mock(
            {"left": 0, "top": 0, "width": 1000, "height": 800})
        class InvalidShot:
            width, height = 1000, 800
            @property
            def rgb(self):
                raise AssertionError("RGB must not be accessed")
        backend.grab.side_effect = None
        backend.grab.return_value = InvalidShot()
        with context, self.assertRaisesRegex(VisualAdapterError, "INVALID_SCREENSHOT_BUFFER"):
            MSSCaptureProvider().capture_regions()
        self.assertEqual(backend.grab.call_count, 1)

    def test_mss_rejects_malformed_rgb_and_sanitizes_backend_failure(self):
        backend, context = self.capture_mock(
            {"left": 0, "top": 0, "width": 1000, "height": 800})
        backend.grab.side_effect = None
        backend.grab.return_value = SimpleNamespace(width=340, height=128, rgb=b"")
        with context, self.assertRaisesRegex(VisualAdapterError, "INVALID_SCREENSHOT_BUFFER"):
            MSSCaptureProvider().capture_regions()
        backend, context = self.capture_mock(
            {"left": 0, "top": 0, "width": 1000, "height": 800})
        backend.grab.side_effect = RuntimeError("private window name")
        with context, self.assertRaisesRegex(VisualAdapterError, "^SCREEN_CAPTURE_FAILED$"):
            MSSCaptureProvider().capture_regions()

    def test_cli_requires_explicit_capture_and_refuses_ssh(self):
        with patch("mac_orchestrator.visual_observer.MSSCaptureProvider.capture_regions") as capture:
            self.assertEqual(main([]), 2)
            with patch.dict("os.environ", {"SSH_TTY": "fixture"}):
                self.assertEqual(main(["--confirm-capture"]), 2)
            capture.assert_not_called()

    def test_monitor_inventory_lists_geometry_without_grabbing_pixels(self):
        first = {"left": 0, "top": 0, "width": 1440, "height": 900}
        second = {"left": 1440, "top": 0, "width": 1920, "height": 1080}
        backend = Mock()
        backend.monitors = [{"left": 0, "top": 0, "width": 3360, "height": 1080},
                            first, second]
        factory = Mock()
        factory.return_value.__enter__ = Mock(return_value=backend)
        factory.return_value.__exit__ = Mock(return_value=False)
        with patch.dict("sys.modules", {"mss": SimpleNamespace(MSS=factory)}):
            monitors = MSSCaptureProvider.list_monitors()
        self.assertEqual(len(monitors), 2)
        self.assertEqual(monitors[1], {"index": 2, **second})
        backend.grab.assert_not_called()

    def test_explicit_monitor_index_selects_only_that_display(self):
        first = {"left": 0, "top": 0, "width": 1440, "height": 900}
        second = {"left": 1440, "top": 0, "width": 1920, "height": 1080}
        backend, context = self.capture_mock(first, additional=(second,))
        with context:
            captured = MSSCaptureProvider(monitor_index=2).capture_regions()
        self.assertEqual(captured.diagnostics["monitor_count"], 2)
        self.assertEqual(captured.diagnostics["selected_monitor_index"], 2)
        self.assertEqual(captured.diagnostics["selected_monitor"], second)
        self.assertEqual(backend.grab.call_args_list[0].args[0]["left"], 1440)

    def test_diagnostics_include_only_safe_counts_and_geometry(self):
        metadata = {
            "monitor_count": 2,
            "selected_monitor_index": 2,
            "selected_monitor": {"left": 1440, "top": 0, "width": 1920, "height": 1080},
            "regions": {
                NAVIGATION: {"left": 1440, "top": 0, "width": 652, "height": 172,
                             "pixel_width": 652, "pixel_height": 172},
                COMPOSER: {"left": 1824, "top": 842, "width": 1344, "height": 238,
                           "pixel_width": 1344, "pixel_height": 238},
            },
        }
        nav = (word("private-account-label", confidence=40), word("New", confidence=70),
               word("Chat", confidence=90, x=20))
        composer = (word("secret-prompt", confidence=50), word("Message", confidence=75),
                    word("ChatGPT", confidence=95, x=40))
        observer = VisualObserver(
            FakeCapture(CaptureResult(
                {NAVIGATION: frame(NAVIGATION), COMPOSER: frame(COMPOSER)}, metadata)),
            FakeOCR(nav=nav, composer=composer))
        result = observer.observe(diagnostics=True)
        diagnostic_text = json.dumps(result, ensure_ascii=False)
        self.assertEqual(result["status"], "ui_candidate")
        self.assertEqual(result["diagnostics"]["capture"]["selected_monitor_index"], 2)
        self.assertEqual(result["diagnostics"]["ocr"]["navigation"]["word_count"], 3)
        self.assertEqual(result["diagnostics"]["ocr"]["navigation"]["confidence_buckets"],
                         {"below_65": 1, "65_to_84": 1, "85_plus": 1})
        self.assertNotIn("private-account-label", diagnostic_text)
        self.assertNotIn("secret-prompt", diagnostic_text)
        self.assertNotIn("New", diagnostic_text)
        self.assertNotIn("Message", diagnostic_text)
        self.assertFalse(result["raw_ocr_returned"])
        self.assertFalse(result["screenshot_persisted"])

    def test_pixel_activity_diagnostic_is_only_a_coarse_bucket(self):
        black = ScreenFrame(NAVIGATION, 2, 2, bytes(12))
        bright = ScreenFrame(COMPOSER, 2, 2, bytes([255, 255, 255]) * 4)
        self.assertEqual(VisualObserver._pixel_activity_bucket(black), "near_black")
        self.assertEqual(VisualObserver._pixel_activity_bucket(bright), "dense")
        self.assertNotIn("255", repr(VisualObserver._pixel_activity_bucket(bright)))

    def test_selected_monitor_without_anchors_stays_not_detected(self):
        first = {"left": 0, "top": 0, "width": 1440, "height": 900}
        second = {"left": 1440, "top": 0, "width": 1920, "height": 1080}
        backend, context = self.capture_mock(first, additional=(second,))
        with context:
            captured = MSSCaptureProvider(monitor_index=2).capture_regions()
        observer = VisualObserver(
            FakeCapture(CaptureResult(captured.frames, captured.diagnostics)), FakeOCR())
        result = observer.observe(diagnostics=True)
        self.assertEqual(result["status"], "not_detected")
        self.assertEqual(result["diagnostics"]["capture"]["selected_monitor_index"], 2)

    def test_cli_monitor_index_and_diagnostics_are_wired(self):
        with patch("mac_orchestrator.visual_observer.VisualObserver.observe",
                   return_value={"status": "not_detected", "diagnostics": {"safe": True}}) as observe, \
             patch("mac_orchestrator.visual_observer.MSSCaptureProvider") as provider, \
             patch("sys.argv", ["visual_observer", "--confirm-capture", "--monitor-index", "2", "--diagnostics"]):
            self.assertEqual(main(), 0)
        provider.assert_called_once_with(monitor_index=2)
        observe.assert_called_once_with(diagnostics=True)

    def test_cli_list_monitors_does_not_capture(self):
        with patch.object(MSSCaptureProvider, "list_monitors", return_value=(
            {"index": 1, "left": 0, "top": 0, "width": 1440, "height": 900},
        )) as list_monitors, patch("sys.argv", ["visual_observer", "--list-monitors"]):
            self.assertEqual(main(), 0)
        list_monitors.assert_called_once()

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
