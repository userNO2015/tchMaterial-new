# -*- coding: utf-8 -*-
"""选择目录源；各目录在后台按需加载，右侧的下载列表不随来源切换。"""

import tkinter as tk
from concurrent.futures import Future
from tkinter import ttk

from .. import zjer
from ..catalog import ResourceHelper
from ..platform_utils import print_error
from . import runtime
from .resource_tree import build_resource_tree
from .runtime import scaled, thread_it

SMARTEDU = "国家中小学智慧教育平台"
ZJER = "之江汇课程中心"


def build_catalog_panel(pane: ttk.Frame, url_text: tk.Text) -> None:
    pane.columnconfigure(0, weight=1)
    pane.rowconfigure(2, weight=1)
    controls = ttk.Frame(pane)
    controls.grid(row=0, column=0, sticky="ew", pady=(0, scaled(6)))
    controls.columnconfigure(1, weight=1)
    ttk.Label(controls, text="目录源").grid(row=0, column=0, sticky="w", padx=(0, scaled(8)))
    source = ttk.Combobox(controls, values=(SMARTEDU, ZJER), state="readonly", width=12)
    source.grid(row=0, column=1, sticky="ew")
    source.current(0)
    group_label = ttk.Label(controls, text="分类")
    group_label.grid(row=1, column=0, sticky="w", pady=(scaled(4), 0))
    group = ttk.Combobox(controls, state="readonly", width=12)
    group.grid(row=1, column=1, sticky="ew", pady=(scaled(4), 0))
    status = ttk.Label(pane, style="Caption.TLabel", wraplength=scaled(240))
    status.grid(row=1, column=0, sticky="w")
    tree = ttk.Frame(pane)
    tree.grid(row=2, column=0, sticky="nsew")
    replace = build_resource_tree(tree, {}, url_text)
    cache = {}
    pending = set()

    def load(_event=None):
        use_zjer = source.get() == ZJER
        key = (source.get(), group.get() if use_zjer else "")
        for widget in (group_label, group):
            if use_zjer:
                widget.grid()
            else:
                widget.grid_remove()
        retry.grid_remove()

        def display(result):
            options, selected, books = result
            if use_zjer:
                group.configure(values=options)
                group.set(selected)
                cache[(ZJER, selected)] = result
            status.grid_remove()
            replace(books)

        if key in cache:
            display(cache[key])
            return
        replace({})
        status.configure(text="正在加载目录…")
        status.grid()
        if key in pending:
            return  # 此请求的完成回调按当前选项决定是否展示。
        future = Future()
        pending.add(key)

        def worker():
            try:
                future.set_result(zjer.fetch_catalog(key[1]) if use_zjer else ((), "", ResourceHelper().fetch_resource_list()))
            except Exception as error:
                future.set_exception(error)

        def poll():
            if runtime.app_closing or not pane.winfo_exists():
                return
            if not future.done():
                pane.after(80, poll)
                return
            pending.remove(key)
            active = key == (source.get(), group.get() if source.get() == ZJER else "")
            try:
                cache[key] = future.result()
            except Exception as error:
                print_error(error)
                if active:
                    status.configure(text=str(error) if isinstance(error, (RuntimeError, ValueError)) else "目录加载失败，请检查网络后重试。")
                    retry.grid()
                return
            if active:
                display(cache[key])

        thread_it(worker)
        pane.after(80, poll)

    retry = ttk.Button(controls, text="重试", width=4, command=load)
    retry.grid(row=0, column=2, padx=(scaled(4), 0))
    source.bind("<<ComboboxSelected>>", load)
    group.bind("<<ComboboxSelected>>", load)
    load()
