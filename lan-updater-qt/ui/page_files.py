"""步骤 2 · 更新内容：扫描源目录，勾选要下发的文件。

对照 Web 版补齐的点：
- 「排除规则」可以直接改（Web 版就在源目录下面，Qt 版原来只能改配置文件）
- 目录行显示该目录下的文件数与总大小，勾选目录能整段选
- 勾选结果实时写进 data\\session.json，关掉窗口再开还是上次的选择
- 目录排在文件前面，和 Web 版一致
"""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit,
    QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from .common import human_size, label

PROG_EXT = re.compile(r"\.(exe|dll|py|pyd|so|bat|ps1|cmd|json|yaml|yml|ini|cfg)$", re.I)


class BuildWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, core, source_dir: str, excludes):
        super().__init__()
        self.core = core
        self.source_dir = source_dir
        self.excludes = excludes

    def run(self) -> None:
        try:
            mf = self.core.build_manifest(self.source_dir, self.excludes)
            self.finished_ok.emit(mf)
        except Exception as e:
            self.failed.emit(str(e))


class PageFiles(QWidget):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self.manifest = None
        self._updating = False
        self._worker = None
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._poll_progress)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(700)
        self._save_timer.timeout.connect(self._save_session)
        self._build()
        self._load_current()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("源目录"))
        self.ed_src = QLineEdit()
        self.ed_src.setPlaceholderText("存放新版本文件的目录，如 D:\\Deploy\\site-console")
        row.addWidget(self.ed_src, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self.browse)
        row.addWidget(b)
        self.btn_build = QPushButton("扫描生成清单")
        self.btn_build.setObjectName("Primary")
        self.btn_build.clicked.connect(self.build)
        row.addWidget(self.btn_build)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(label("排除规则"))
        self.ed_exclude = QLineEdit()
        self.ed_exclude.setPlaceholderText("__pycache__, *.pyc, *.log, .git")
        self.ed_exclude.setToolTip("逗号分隔；对文件名和相对路径做通配符匹配，写目录名会排除整个目录")
        row2.addWidget(self.ed_exclude, 1)
        v.addLayout(row2)

        self.pg = QProgressBar()
        self.pg.setRange(0, 100)
        self.pg.setVisible(False)
        v.addWidget(self.pg)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText("筛选文件名")
        self.ed_filter.setMaximumWidth(200)
        self.ed_filter.textChanged.connect(self._apply_filter)
        bar.addWidget(self.ed_filter)
        for text, slot in (("全选", self.select_all), ("清空", self.select_none),
                           ("只选程序文件", self.select_prog)):
            btn = QPushButton(text)
            btn.setObjectName("Small")
            btn.clicked.connect(slot)
            bar.addWidget(btn)
        self.lb_sel = label("已选 0 个 · 0 B", "dim")
        bar.addWidget(self.lb_sel)
        bar.addStretch(1)
        self.lb_info = label("", "dim")
        bar.addWidget(self.lb_info)
        v.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["文件", "大小", "类型"])
        self.tree.setColumnWidth(0, 620)
        self.tree.setColumnWidth(1, 90)
        self.tree.setColumnWidth(2, 70)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setUniformRowHeights(True)
        self.tree.itemChanged.connect(self._on_item_changed)

        self.lb_tree_empty = label(
            "点「扫描生成清单」后这里会列出源目录下的所有文件（按上面的排除规则过滤）。", "dim")
        self.lb_tree_empty.setAlignment(Qt.AlignCenter)
        self.lb_tree_empty.setMinimumHeight(140)

        treebox = QWidget()
        tbox = QVBoxLayout(treebox)
        tbox.setContentsMargins(0, 0, 0, 0)
        tbox.setSpacing(6)
        tbox.addWidget(self.lb_tree_empty)
        tbox.addWidget(self.tree, 1)
        v.addWidget(treebox, 1)
        self.tree.setVisible(False)

    # ---------------- 数据 ----------------
    def on_show(self) -> None:
        self.reload_excludes()
        if not self.ed_src.text():
            self._load_current()

    def reload_excludes(self, force: bool = False) -> None:
        """设置里改过排除规则后同步到输入框。

        默认只在输入框为空时填（避免抢用户正在编辑的内容），
        设置窗口保存后调用 force=True 强制覆盖。
        """
        if force or not self.ed_exclude.text():
            self.ed_exclude.setText(", ".join(self.core.cfg.get("exclude") or []))
            self.ed_exclude.setCursorPosition(0)
            self.ed_exclude.setToolTip(self.ed_exclude.text())

    def _load_current(self) -> None:
        if not self.ed_src.text():
            src = self.core.session.get().get("source_dir") or self.core.cfg.get("source_dir") or ""
            self.ed_src.setText(src)
        self.reload_excludes()
        mf = self.core.manifests.current()
        if mf:
            self._render(mf, select_all=True)

    def browse(self) -> None:
        start = self.ed_src.text().strip() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "选择源目录", start)
        if d:
            self.ed_src.setText(str(Path(d)))

    def _excludes(self) -> list:
        return [p for p in re.split(r"[,;\s]+", self.ed_exclude.text() or "") if p]

    def build(self) -> None:
        src = self.ed_src.text().strip()
        if not src:
            self._notify("请填写源目录", "warn")
            return
        if not Path(src).is_dir():
            self._notify("目录不存在：%s" % src, "err")
            return
        excludes = self._excludes()
        self.core.cfg.update({"exclude": excludes})
        self.btn_build.setEnabled(False)
        self.pg.setVisible(True)
        self.pg.setValue(2)
        self._timer.start()
        self._worker = BuildWorker(self.core, src, excludes)
        self._worker.finished_ok.connect(self._on_built)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    def _poll_progress(self) -> None:
        p = self.core.manifest_progress()
        if p.get("total"):
            self.pg.setValue(int(p["done"] * 100 / max(1, p["total"])))
        elif p.get("building"):
            self.pg.setValue(3)

    def _on_built(self, mf) -> None:
        self._timer.stop()
        self.pg.setVisible(False)
        self.btn_build.setEnabled(True)
        src = self.ed_src.text().strip()
        self.core.cfg.update({"source_dir": src})
        # 换源目录重新扫描 = 从零开始选，先落到会话里，再整棵全选
        self.core.save_session({"source_dir": mf.get("source_dir") or src, "files": []})
        self._render(mf, select_all=True)
        self._notify("清单已生成：%d 个文件 · %s" % (
            mf.get("count", 0), human_size(mf.get("total_size"))), "ok")

    def _on_fail(self, msg: str) -> None:
        self._timer.stop()
        self.pg.setVisible(False)
        self.btn_build.setEnabled(True)
        self._notify("扫描失败：%s" % msg, "err", 7000)

    # ---------------- 提示 ----------------
    def _notify(self, text: str, kind: str = "info", msec: int = 4200) -> None:
        w = self.window()
        if hasattr(w, "notify"):
            w.notify(text, kind, msec)

    def _set_status(self, text: str) -> None:
        w = self.window()
        if hasattr(w, "set_status"):
            w.set_status(text)

    # ---------------- 渲染 ----------------
    def _render(self, mf, select_all: bool = False) -> None:
        self.manifest = mf
        self._updating = True
        self.tree.clear()
        has_files = bool((mf or {}).get("files"))
        self.tree.setVisible(has_files)
        self.lb_tree_empty.setVisible(not has_files)

        files = (mf or {}).get("files") or []
        sess = self.core.session.get()
        saved = set(sess.get("files") or [])
        if mf and mf.get("source_dir") != sess.get("source_dir"):
            saved = set()
        if select_all and not saved:
            saved = {f["rel"] for f in files}

        root = {"dirs": {}, "files": []}
        for f in files:
            node = root
            parts = f["rel"].split("/")
            for name in parts[:-1]:
                node = node["dirs"].setdefault(name, {"dirs": {}, "files": []})
            node["files"].append(f)

        def measure(node):
            size = sum(f.get("size", 0) for f in node["files"])
            count = len(node["files"])
            for child in node["dirs"].values():
                s, c = measure(child)
                size += s
                count += c
            node["size"], node["count"] = size, count
            return size, count

        measure(root)

        def render_node(node, parent, path=""):
            for name in sorted(node["dirs"], key=str.lower):
                child = node["dirs"][name]
                p = name if not path else path + "/" + name
                it = QTreeWidgetItem(parent if parent else self.tree)
                it.setText(0, name)
                it.setText(1, human_size(child["size"]))
                it.setText(2, "%d 个" % child["count"])
                it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                it.setData(0, Qt.UserRole, "__dir__" + p)
                it.setCheckState(0, Qt.Checked)
                render_node(child, it, p)
            for f in sorted(node["files"], key=lambda x: x["rel"].lower()):
                leaf = QTreeWidgetItem(parent if parent else self.tree)
                leaf.setText(0, f["rel"].split("/")[-1])
                leaf.setText(1, human_size(f.get("size")))
                leaf.setText(2, (f.get("ext") or "").replace(".", "") or "file")
                leaf.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                leaf.setData(0, Qt.UserRole, f["rel"])
                leaf.setCheckState(0, Qt.Checked if f["rel"] in saved else Qt.Unchecked)

        render_node(root, None)
        self._sync_all_parents()
        self.tree.expandAll()
        self._updating = False
        self._apply_filter(self.ed_filter.text())
        self._update_summary()

        if mf:
            self.lb_info.setText("%d 个文件 · %s · %s" % (
                mf.get("count", 0), human_size(mf.get("total_size")), mf.get("built_at", "")))
        else:
            self.lb_info.setText("")
        if select_all:
            self._save_session()

    def _apply_filter(self, kw: str) -> None:
        kw = (kw or "").strip().lower()
        if not kw:
            self._walk(self.tree, lambda it: it.setHidden(False))
            return

        def visit(item: QTreeWidgetItem) -> bool:
            is_dir = str(item.data(0, Qt.UserRole) or "").startswith("__dir__")
            if not is_dir:
                hit = kw in item.text(0).lower()
                item.setHidden(not hit)
                return hit
            any_hit = False
            for i in range(item.childCount()):
                if visit(item.child(i)):
                    any_hit = True
            item.setHidden(not any_hit)
            if any_hit:
                item.setExpanded(True)
            return any_hit

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    def _walk(self, parent, fn) -> None:
        if isinstance(parent, QTreeWidgetItem):
            fn(parent)
            for i in range(parent.childCount()):
                self._walk(parent.child(i), fn)
        else:
            for i in range(parent.topLevelItemCount()):
                self._walk(parent.topLevelItem(i), fn)

    # ---------------- 勾选联动 ----------------
    def _on_item_changed(self, item: QTreeWidgetItem, col: int) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            state = item.checkState(0)
            if item.childCount():
                self._set_children(item, state)
            self._update_parent(item.parent())
        finally:
            self._updating = False
        self._update_summary()
        self._save_timer.start()

    def _set_children(self, node: QTreeWidgetItem, state) -> None:
        if state == Qt.PartiallyChecked:
            return
        for i in range(node.childCount()):
            ch = node.child(i)
            ch.setCheckState(0, state)
            if ch.childCount():
                self._set_children(ch, state)

    def _update_parent(self, node) -> None:
        """只更新有子节点的目录节点；叶子节点的空列表会让 all() 恒为真。"""
        while node is not None:
            n = node.childCount()
            if n:
                states = [node.child(i).checkState(0) for i in range(n)]
                if all(s == Qt.Checked for s in states):
                    node.setCheckState(0, Qt.Checked)
                elif all(s == Qt.Unchecked for s in states):
                    node.setCheckState(0, Qt.Unchecked)
                else:
                    node.setCheckState(0, Qt.PartiallyChecked)
            node = node.parent()

    def _sync_all_parents(self) -> None:
        def walk(node):
            for i in range(node.childCount()):
                walk(node.child(i))
            self._update_parent(node)
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    # ---------------- 选择 ----------------
    def selected_rels(self) -> list:
        out = []

        def visit(item: QTreeWidgetItem):
            rel = str(item.data(0, Qt.UserRole) or "")
            if not rel.startswith("__dir__") and item.checkState(0) == Qt.Checked:
                out.append(rel)

        for i in range(self.tree.topLevelItemCount()):
            self._walk(self.tree.topLevelItem(i), visit)
        return out

    def _set_all(self, predicate) -> None:
        self._updating = True
        mf = self.manifest or {}
        keep = {f["rel"] for f in (mf.get("files") or []) if predicate(f)}

        def visit(item: QTreeWidgetItem):
            rel = str(item.data(0, Qt.UserRole) or "")
            if rel.startswith("__dir__"):
                return
            item.setCheckState(0, Qt.Checked if rel in keep else Qt.Unchecked)

        for i in range(self.tree.topLevelItemCount()):
            self._walk(self.tree.topLevelItem(i), visit)
        self._updating = False
        self._sync_all_parents()
        self._update_summary()
        self._save_timer.start()

    def select_all(self) -> None:
        self._set_all(lambda f: True)

    def select_none(self) -> None:
        self._set_all(lambda f: False)

    def select_prog(self) -> None:
        self._set_all(lambda f: bool(PROG_EXT.search(f["rel"])))

    def _update_summary(self) -> None:
        rels = set(self.selected_rels())
        mf = self.manifest or {}
        total = sum(f.get("size", 0) for f in (mf.get("files") or []) if f["rel"] in rels)
        self.lb_sel.setText("已选 %d 个 · %s" % (len(rels), human_size(total)))
        w = self.window()
        if hasattr(w, "refresh_stat"):
            w.refresh_stat()
        self._set_status("已选 %d 个文件 · %s" % (len(rels), human_size(total)))

    def _save_session(self) -> None:
        mf = self.manifest or {}
        try:
            self.core.save_session({
                "source_dir": mf.get("source_dir") or self.ed_src.text().strip(),
                "files": self.selected_rels(),
            })
        except Exception:
            pass
