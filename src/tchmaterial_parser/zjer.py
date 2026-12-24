# -*- coding: utf-8 -*-
"""通过之江汇公开教材页面读取当前分类和教材；不使用用户的浏览器配置。"""

import shutil
from contextlib import contextmanager
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

from .network import TimeoutSession

SITE = "https://k.zjer.cn"
CATALOG = SITE + "/learn/material"
API = SITE + "/api/s/c/courseTextbook/"
FILE_HOST = "wkfile.zjer.cn"
public_session = TimeoutSession()
public_session.trust_env = False


def is_pdf(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc == FILE_HOST and parts.path.lower().endswith(".pdf")


def detail_id(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme == "https" and parts.netloc == "k.zjer.cn" and parts.path == "/learn/detail":
        value = parse_qs(parts.query).get("id", [""])[0]
        if value.isascii() and value.isdigit():
            return value
    return None


@contextmanager
def public_page():
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as driver:
        chromium = shutil.which("chromium") or shutil.which("chromium-browser")
        choices = [{"channel": "chrome"}, {"channel": "msedge"}]
        if chromium:
            choices.append({"executable_path": chromium})
        for options in [*choices, {}]:
            try:
                browser = driver.chromium.launch(**options, timeout=8000)
                break
            except Error:
                continue
        else:
            raise RuntimeError("无法启动浏览器，请安装 Chrome 或 Edge 后重试。")
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            yield page
        finally:
            browser.close()


def response_data(response):
    if response.ok:
        payload = response.json()
        if str(payload.get("code")) == "0":
            return payload["data"]
    raise ValueError("之江汇没有返回公开教材数据。")


def catalog_groups(nodes, parents=()):
    for node in nodes:
        path = (*parents, (str(node["id"]), node["typeName"].strip()))
        if len(path) == 4:
            yield path
        else:
            yield from catalog_groups(node.get("nodeList") or [], path)


def fetch_catalog(group: str = "") -> tuple[tuple[str, ...], str, dict]:
    """使用官网筛选控件，每次只获取用户选中的一个版本。"""
    def is_list(response):
        return response.url.partition("?")[0] == API + "list"

    with public_page() as page:
        with page.expect_response(API + "teachType/tree") as tree, page.expect_response(is_list) as first:
            page.goto(CATALOG, wait_until="domcontentloaded")
        groups = {" / ".join(name for _, name in path): path for path in catalog_groups(response_data(tree.value))}
        response = first.value

        def selected_ids(response):
            params = parse_qs(urlsplit(response.url).query)
            return tuple(params.get(key, [""])[0] for key in ("periodId", "gradeId", "subjectId", "editionId"))

        if not group:
            group = next((name for name, path in groups.items() if tuple(i for i, _ in path) == selected_ids(response)), "")
        if group not in groups:
            raise ValueError("之江汇教材分类已变更，请重新加载目录。")
        path = groups[group]
        for index, (axis, (value, label)) in enumerate(zip(("", "年级：", "学科：", "版本："), path)):
            if selected_ids(response)[index] == value:
                continue
            scope = page.locator(".select-list-box").filter(has=page.get_by_text(axis, exact=True)) if axis else page
            with page.expect_response(is_list) as changed:
                scope.get_by_text(label, exact=True).first.click()
            response = changed.value
        if selected_ids(response) != tuple(value for value, _ in path):
            raise ValueError("官网返回的教材分类与选择不一致，请重试。")
        books = {
            f"zjer-{book['id']}": {"display_name": book["courseTextbookName"], "zjer_id": int(book["id"])}
            for book in response_data(response)
        }
        return tuple(groups), group, books


def resolve_pdf(url: str) -> tuple[str, str]:
    if is_pdf(url):
        return PurePosixPath(unquote(urlsplit(url).path)).stem, url
    book_id = detail_id(url)
    if not book_id:
        raise ValueError("不是之江汇教材链接。")
    with public_page() as page:
        with page.expect_response(API + book_id) as detail:
            page.goto(f"{SITE}/learn/detail?id={book_id}", wait_until="domcontentloaded")
        data = response_data(detail.value)
    pdf = data.get("pdf") or ""
    if pdf.startswith("//"):
        pdf = "https:" + pdf
    if is_pdf(pdf):
        return data["courseTextbookName"], pdf
    raise ValueError("该教材没有公开的之江汇 PDF 链接。")
