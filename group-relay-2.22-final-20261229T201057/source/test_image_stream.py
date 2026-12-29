"""All responses, images and group rows are synthetic. No real service or UI."""
import base64
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import plan
from bridge import Blocked, NetworkIssue, SkipQuestion
from session import Options, run


def events(*values):
    return io.BytesIO(b"".join(b"data: " + json.dumps(v).encode() + b"\n" for v in values))


def synthetic_jpeg():
    with Image.new('RGB',(20,20),'red') as im, io.BytesIO() as out:
        im.save(out,'JPEG')
        return base64.b64encode(out.getvalue()).decode('ascii')


def failed(code):
    return {"type": "response.failed", "response": {"error": {"code": code}}}


class ImageStreamTests(unittest.TestCase):
    def test_explicit_image_codes_only_when_question_has_image(self):
        for event in (failed("invalid_image"), {"type": "error", "code": "image_parse_error"},
                      {"type": "error", "error": {"code": "invalid_image_format"}}):
            for has_image in (False, True):
                with self.subTest(event=event, has_image=has_image), self.assertRaises(SkipQuestion) as err:
                    plan.consume(events(event), threading.Event(), has_picture=has_image)
                self.assertIs(type(err.exception), plan.PictureRejected if has_image else SkipQuestion)

    def test_access_quota_and_ambiguous_errors_unchanged(self):
        cases = [(failed("subscription_sharing_usage_exhausted"), Blocked),
                 (failed("permission_denied"), SkipQuestion), (failed("server_error"), SkipQuestion),
                 ({"type": "error", "message": "invalid_image"}, SkipQuestion),
                 ({"type": "error", "error": {"code": ["invalid_image"]}}, SkipQuestion),
                 ({"type": "response.incomplete"}, SkipQuestion)]
        for ev, expected in cases:
            with self.subTest(ev=ev), self.assertRaises(Blocked) as err:
                plan.consume(events(ev), threading.Event(), has_picture=True)
            self.assertIs(type(err.exception), expected)
        with patch.object(plan, "credential", return_value="fixture"), \
             patch.object(plan, "request", side_effect=NetworkIssue("offline")), \
             self.assertRaises(NetworkIssue):
            plan.Plan("fixture").ask("one", threading.Event(), lambda: None, lambda _: None,
                                     picture=synthetic_jpeg())

    def test_rejected_picture_gets_one_notice_then_next_question_is_answered(self):
        stop = threading.Event()
        room = Mock()
        old = [{"key": "old", "question": "@bot history", "picture": True}]
        rows = old + [{"key": "A", "question": "first@bot", "picture": True},
                      {"key": "B", "question": "@bot second"}]
        room.rows.side_effect = [old, rows, rows]
        room.picture.return_value = synthetic_jpeg()
        bad = events(failed("invalid_image"))
        good = events({"type": "response.output_text.delta", "delta": "ok"},
                      {"type": "response.completed"})
        with patch.object(plan, "credential", return_value="fixture"), \
             patch.object(plan, "request", side_effect=[bad, good]) as req, \
             patch.object(stop, "wait", side_effect=lambda _: stop.set() if room.send.call_count == 2 else None):
            run(room, plan.Plan("fixture"), Options("bot"), stop, lambda _: None)
        self.assertEqual([(c.args[0], c.args[-1]) for c in room.send.call_args_list],
                         [("这次图片请求没成功，可以换个支持看图的模型再试", "A"), ("ok", "B")])
        self.assertEqual(req.call_count, 2)
        room.picture.assert_called_once_with("bot", "A")
        self.assertNotIn("input_image", json.dumps(req.call_args_list[1].kwargs["payload"]["input"]))


if __name__ == "__main__":
    unittest.main()
