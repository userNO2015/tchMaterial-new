from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.tchmaterial_parser import api, zjer
from src.tchmaterial_parser.ui import download_panel as panel
from src.tchmaterial_parser.ui.resource_tree import build_resource_url

PDF = "https://wkfile.zjer.cn/input/doc/coursezjer/2025/2/18/vks1739848354486.pdf"
DETAIL = "https://k.zjer.cn/learn/detail?id=308"


def test_catalog_entry_resolves_public_detail_and_direct_pdf(monkeypatch):
    response = Mock(ok=True)
    response.json.return_value = {"code": "0", "data": {"courseTextbookName": "语文一年级上册", "pdf": PDF.removeprefix("https:")}}
    page = Mock()
    page.expect_response.return_value = nullcontext(SimpleNamespace(value=response))
    monkeypatch.setattr(zjer, "public_page", lambda: nullcontext(page))
    url = build_resource_url("zjer-308", {"zjer_id": 308, "display_name": "语文"})
    assert url == DETAIL
    book, = api.parse(url, True)
    direct, = api.parse(PDF, False)
    assert book.title == "语文一年级上册"
    assert book.url == direct.url == PDF
    assert direct.title == "vks1739848354486"
    assert not book.chapters
    page.goto.assert_called_once_with(DETAIL, wait_until="domcontentloaded")
    response.json.return_value["data"]["pdf"] = "https://example.com/book.pdf"
    with pytest.raises(ValueError, match="公开"):
        zjer.resolve_pdf(url)


@pytest.mark.parametrize("url", ["http://wkfile.zjer.cn/a.pdf", "https://wkfile.zjer.cn.test/a.pdf",
                                "https://wkfile.zjer.cn@other.test/a.pdf", "https://wkfile.zjer.cn/book.html", "http://["])
def test_direct_links_accept_only_https_pdf_on_official_file_host(url):
    assert not zjer.is_pdf(url)


def test_catalog_uses_all_four_filter_ids(monkeypatch):
    tree = [{"id": 1, "typeName": "小学", "nodeList": [{"id": 4, "typeName": "一年级", "nodeList": [
        {"id": 5, "typeName": "语文", "nodeList": [{"id": 298, "typeName": "统编版"}, {"id": 299, "typeName": "新版"}]},
    ]}]}]
    books = [{"id": 308, "courseTextbookName": "语文一年级上册"}]

    def received(data, url=""):
        res = Mock(ok=True, url=url)
        res.json.return_value = {"code": "0", "data": data}
        return nullcontext(SimpleNamespace(value=res))

    url = zjer.API + "list?periodId=1&gradeId=4&subjectId=5&editionId="
    page = Mock()
    page.expect_response.side_effect = [received(tree), received([], url + "298"), received(books, url + "299")]
    monkeypatch.setattr(zjer, "public_page", lambda: nullcontext(page))
    options, selected, result = zjer.fetch_catalog("小学 / 一年级 / 语文 / 新版")
    assert len(options) == 2 and selected == options[1]
    assert result == {"zjer-308": {"zjer_id": 308, "display_name": "语文一年级上册"}}
    page.locator.return_value.filter.return_value.get_by_text.return_value.first.click.assert_called_once()


@pytest.mark.parametrize("body, success", [(b"%PDF-1.6 test", True), (b"<html>login</html>", False)])
def test_download_is_anonymous_and_does_not_save_html(monkeypatch, tmp_path, body, success):
    response = Mock(ok=True, headers={"Content-Length": str(len(body)), "Content-Type": "text/plain"})
    response.iter_content.return_value = iter([body])
    request = Mock(return_value=response)
    monkeypatch.setattr(zjer.public_session, "get", request)
    monkeypatch.setattr(panel, "request_headers", Mock(side_effect=AssertionError("不应使用智慧教育平台凭据")))
    path = tmp_path / "book.pdf"
    state = panel.create_download_state(PDF, str(path))
    panel.download_file(PDF, str(path), current_state=state)
    request.assert_called_once_with(PDF, stream=True, timeout=panel.REQUEST_TIMEOUT)
    assert path.is_file() == success
    assert bool(state["failed_reason"]) != success
    assert not path.with_suffix(".pdf.tmp").exists()
