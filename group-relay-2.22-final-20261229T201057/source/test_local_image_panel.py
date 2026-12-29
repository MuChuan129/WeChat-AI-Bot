"""Local image consent and lifetime tests. No Tk window, real network, or group."""
import threading
import unittest
from unittest.mock import Mock, patch

import app
import local_image_panel as panel
from bridge import Blocked


class LocalImagePanelTests(unittest.TestCase):
    def setUp(self):
        self.provider=Mock()
        self.cancel=threading.Event()

    def test_no_request_without_affirmative_confirmation_or_if_cancelled(self):
        for accepted in (False,None,"yes"):
            self.assertIsNone(panel.identify_selection(self.provider,"synthetic", "fixture-img",self.cancel,accepted))
        self.cancel.set()
        self.assertIsNone(panel.identify_selection(self.provider,"synthetic","fixture-img",self.cancel,True))
        self.provider.ask_local_image.assert_not_called()

    def test_only_question_and_selected_image_sent_no_log_no_context(self):
        def fake(text,cancel,before,log,*,picture):
            before()
            log("private fixture should be ignored")
            self.assertEqual((text,picture),("synthetic question","normalized-fixture"))
            return "synthetic answer"
        self.provider.ask_local_image.side_effect=fake
        result=panel.identify_selection(self.provider,"  synthetic question  ","normalized-fixture",self.cancel,True)
        self.assertEqual(result,("answer","synthetic answer"))
        self.assertEqual(self.provider.ask_local_image.call_count,1)
        self.assertEqual(self.provider.ask_local_image.call_args.kwargs,{"picture":"normalized-fixture"})

    def test_error_messages_do_not_expose_source_or_group_specific_error(self):
        self.provider.ask_local_image.side_effect=Blocked("raw secret question path not sent to group")
        result=panel.identify_selection(self.provider,"fixture","normalized-fixture",self.cancel,True)
        self.assertEqual(result[0],"error")
        self.assertNotIn("secret",result[1])
        self.assertNotIn("path",result[1])
        self.assertNotIn("回群",result[1])

    def test_both_structured_quota_failures_use_local_fixed_message_without_fallback(self):
        self.provider.ask_local_image.side_effect=[
            panel.ConfirmedQuotaExhausted("unsafe detail"),
            panel.ConfirmedQuotaAfterOutput("unsafe detail","unsafe quota detail",visible=True)]
        for _ in range(2):
            result=panel.identify_selection(self.provider,"fixture","normalized-fixture",self.cancel,True)
            self.assertEqual(result,("error","ChatGPT 套餐用量已受限，本次未自动调用备用。"))

    def test_content_policy_failure_is_fixed_local_message_and_never_retried(self):
        self.provider.ask_local_image.side_effect=panel.PicturePolicyRejected("private fixture")
        result=panel.identify_selection(self.provider,"fixture","normalized-fixture",self.cancel,True)
        self.assertEqual(result,("error","本次图片未通过内容检查，未自动重试，也未调用备用。"))
        self.provider.ask_local_image.assert_called_once()

    def test_cancel_after_admitted_request_discards_returned_answer(self):
        def fake(text,cancel,before,log,*,picture):
            before()
            cancel.set()
            return "discard this"
        self.provider.ask_local_image.side_effect=fake
        self.assertIsNone(panel.identify_selection(self.provider,"fixture","normalized-fixture",self.cancel,True))

    def test_decode_selection_passes_path_only_to_local_loader(self):
        with patch.object(panel,"load_local_image",return_value="normalized-fixture") as load:
            self.assertEqual(panel.decode_selection("C:/synthetic/file.jpg",self.cancel),
                             ("decoded","normalized-fixture"))
        load.assert_called_once_with("C:/synthetic/file.jpg")

    def test_physical_worker_remains_running_until_return_and_cancellation_discards_result(self):
        started=threading.Event()
        release=threading.Event()
        def fake(stop):
            started.set()
            release.wait(2)
            return ("answer","discard this")
        work=panel.LocalOperation(fake)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(1))
        work.discard()
        self.assertTrue(work.cancel.is_set())
        self.assertFalse(work.done.is_set())
        self.assertIsNone(work.take())
        release.set()
        self.assertTrue(work.done.wait(1))
        self.assertIsNone(work.take())

    def test_submit_button_starts_once_without_reconfirmation(self):
        view=object.__new__(panel.LocalImagePanel)
        view.operation=None
        view._closing=False
        view.picture="normalized-fixture"
        view.question=Mock()
        view.question.get.return_value="synthetic question"
        view.status=Mock()
        view.window=Mock()
        view.model_name="synthetic model"
        view.provider=self.provider
        view._start=Mock()
        view._set_answer=Mock()
        with patch.object(panel.messagebox,"askyesno",return_value=False) as ask:
            view.submit()
        view._start.assert_called_once()
        ask.assert_not_called()
        self.provider.ask_local_image.assert_not_called()

    def test_close_does_not_release_outer_app_while_physical_worker_active(self):
        view=object.__new__(panel.LocalImagePanel)
        view._closing=False
        view.operation=Mock()
        view.operation.done.is_set.return_value=False
        view._clear_sensitive=Mock()
        view.window=Mock()
        view._schedule_poll=Mock()
        view._finish=Mock()
        view.close()
        view.operation.discard.assert_called_once()
        view._clear_sensitive.assert_called_once()
        view.window.destroy.assert_called_once()
        view._schedule_poll.assert_called_once()
        view._finish.assert_not_called()


class AppAdmissionTests(unittest.TestCase):
    def mock_panel(self):
        fake=Mock(job=None,editor=None,local_image=None,account_ready=True,group=None)
        fake.catalog=[("synthetic ChatGPT","mock-model")]
        fake.model.current.return_value=0
        return fake

    def test_stopped_listener_draining_or_unselected_or_unlogged_block_local_window(self):
        for kind in ("running","editor","draining","unlogged","unselected"):
            with self.subTest(kind=kind):
                fake=self.mock_panel()
                if kind=="running": fake.job="群聊监听"
                if kind=="editor": fake.editor=Mock()
                if kind=="unlogged": fake.account_ready=False
                if kind=="unselected": fake.model.current.return_value=-1
                with patch.object(app,"has_inflight_work",return_value=kind=="draining"),\
                     patch.object(app,"LocalImagePanel") as create,\
                     patch.object(app.plan,"Plan") as model,\
                     patch.object(app.messagebox,"showinfo"):
                    app.Panel.open_local_image(fake)
                create.assert_not_called()
                model.assert_not_called()
                self.assertIsNone(fake.local_image)

    def test_local_window_can_open_without_wechat_and_locks_all_tasks(self):
        fake=self.mock_panel()
        view=Mock()
        with patch.object(app,"has_inflight_work",return_value=False),\
             patch.object(app,"LocalImagePanel",return_value=view) as create,\
             patch.object(app.plan,"Plan",return_value=Mock()) as model:
            app.Panel.open_local_image(fake)
        model.assert_called_once_with("mock-model")
        create.assert_called_once()
        self.assertEqual(fake.job,"本地选图识别")
        self.assertIs(fake.local_image,view)
        self.assertIs(fake.editor,view.window)
        fake.busy.assert_called_once_with(True)
        fake.stop.configure.assert_called_once_with(state="disabled")
        fake.log.assert_not_called()
        app.Panel.finish_local_image(fake)
        self.assertIsNone(fake.job)
        self.assertIsNone(fake.local_image)
        self.assertIsNone(fake.editor)
        fake.busy.assert_called_with(False)
        fake.log.assert_not_called()
