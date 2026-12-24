from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import unittest
from typing import get_type_hints

import pytest

from src.tchmaterial_parser.api import ResourceInfo
from src.tchmaterial_parser.ui import download_panel as panel


def make_resource(url: str, title: str = "资源") -> ResourceInfo:
    return ResourceInfo(title, url, "pdf", [])


class CollectParsedResourcesTest(unittest.TestCase):
    def test_callback_annotations_can_be_evaluated(self) -> None:
        # Python 3.14 延迟求值注解；显式求值以免启动错误被新版解释器掩盖。
        get_type_hints(panel.collect_parsed_resources)
        get_type_hints(panel.parse_urls_in_background)

    def test_flattens_multiple_resources_per_url(self) -> None:
        items = [make_resource("https://example.com/a.pdf"), make_resource("https://example.com/b.mp3")]
        resources, failed = panel.collect_parsed_resources([("https://example.com/1", items)])

        self.assertEqual([resource.url for resource in resources], ["https://example.com/a.pdf", "https://example.com/b.mp3"])
        self.assertEqual(failed, {})

    def test_deduplicates_by_resource_url_across_urls(self) -> None:
        items = [make_resource("https://example.com/a.pdf")]
        resources, failed = panel.collect_parsed_resources([("https://example.com/1", items), ("https://example.com/2", items)])

        self.assertEqual([resource.url for resource in resources], ["https://example.com/a.pdf"])
        self.assertEqual(failed, {})

    def test_collects_urls_that_fail_to_parse(self) -> None:
        items = [make_resource("https://example.com/a.pdf")]
        resources, failed = panel.collect_parsed_resources([("https://example.com/good", items), ("https://example.com/bad", None)])

        self.assertEqual([resource.url for resource in resources], ["https://example.com/a.pdf"])
        self.assertEqual(list(failed), ["https://example.com/bad"])


@pytest.fixture
def parse_ui(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    callbacks = deque()

    def after(_delay, callback):
        assert threading.current_thread() is threading.main_thread()
        callbacks.append(callback)

    monkeypatch.setattr(panel, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(panel.runtime, "root", SimpleNamespace(after=after), raising=False)
    monkeypatch.setattr(panel.runtime, "app_closing", False)
    for name in ("_batch_running", "_parsing_download", "_parsing_copy"):
        monkeypatch.setattr(panel, name, False)
    monkeypatch.setattr(panel, "download_states", [])
    monkeypatch.setattr(panel.config, "access_token", None)
    for name in ("download_btn", "copy_btn", "download_progress_bar", "progress_label", "bookmark_var", "url_text"):
        monkeypatch.setattr(panel, name, Mock(), raising=False)
    monkeypatch.setattr(panel, "show_download_manager", Mock())
    return clock, callbacks


def test_download_timeout_restores_button_and_allows_retry(parse_ui, monkeypatch):
    clock, callbacks = parse_ui
    page = "https://example.com/detail"
    resource = make_resource("https://example.com/new.pdf")
    entered = threading.Event()
    release = threading.Event()
    threads = []

    def launch(fn):
        thread = threading.Thread(target=fn, daemon=True)
        threads.append(thread)
        thread.start()

    def slow_parse(_url, _bookmarks, *, deadline):
        assert deadline == 160
        entered.set()
        release.wait(timeout=5)
        return [make_resource("https://example.com/late.pdf")]

    monkeypatch.setattr(panel, "thread_it", launch)
    monkeypatch.setattr(panel, "parse", slow_parse)
    save = Mock(return_value="/test/book.pdf")
    monkeypatch.setattr(panel.filedialog, "asksaveasfilename", save)
    batch = Mock()
    monkeypatch.setattr(panel, "start_download_batch", batch)
    try:
        panel.download([page])
        assert entered.wait(timeout=2)
        clock.now = 159.99
        callbacks.popleft()()
        assert panel.downloads_active()
        assert not panel.download_states

        clock.now = 160
        callbacks.popleft()()
        assert not panel.downloads_active()
        panel.download_btn.config.assert_called_with(state="normal", text="下载")
        assert "解析超时（60 秒）" in panel.download_states[0]["failed_reason"]
        panel.show_download_manager.assert_called_once()
        save.assert_not_called()

        monkeypatch.setattr(panel, "parse", Mock(return_value=[resource]))
        panel.download([page])
        threads[-1].join(timeout=2)
        callbacks.popleft()()
        assert not panel.download_states
        batch.assert_called_once_with([(resource, "/test/book.pdf")], "/test", skip_existing=False)
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=2)

    assert not any(thread.is_alive() for thread in threads)
    assert not callbacks
    save.assert_called_once()


def test_timeout_keeps_partial_results_and_skips_pending_urls(parse_ui, monkeypatch):
    clock, callbacks = parse_ui
    urls = ["https://example.com/1", "https://example.com/2", "https://example.com/3"]
    resource = make_resource("https://example.com/first.pdf")

    def fake_parse(url, _bookmarks, *, deadline):
        if url == urls[0]:
            return [resource]
        clock.now = deadline
        return [make_resource("https://example.com/late.pdf")]

    parser = Mock(side_effect=fake_parse)
    completed = Mock()
    monkeypatch.setattr(panel, "parse", parser)
    monkeypatch.setattr(panel, "thread_it", lambda fn: fn())
    panel.parse_urls_in_background(urls, False, completed)
    callbacks.popleft()()

    assert [call.args[0] for call in parser.call_args_list] == urls[:2]
    completed.assert_called_once()
    resources, failures = completed.call_args.args
    assert resources == [resource]
    assert list(failures) == urls[1:]
    assert all("解析超时（60 秒）" in reason for reason in failures.values())
    assert not callbacks


def test_copy_button_is_restored_when_parser_raises(parse_ui, monkeypatch):
    _, callbacks = parse_ui
    panel.url_text.get.return_value = "https://example.com/detail"
    monkeypatch.setattr(panel, "parse", Mock(side_effect=ValueError("invalid data")))
    monkeypatch.setattr(panel, "print_error", Mock())
    monkeypatch.setattr(panel, "thread_it", lambda fn: fn())

    panel.parse_and_copy()
    callbacks.popleft()()

    assert not panel._parsing_copy
    panel.copy_btn.config.assert_called_with(state="normal")
    assert panel.task_status(panel.download_states[0]) == "解析失败"
    panel.show_download_manager.assert_called_once()


if __name__ == "__main__":
    unittest.main()
