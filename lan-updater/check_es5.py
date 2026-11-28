#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""检查 web/legacy.html 里的脚本是否只用 ES5 —— 现场只有 IE11 时的兜底页。

IE11 的 JS 引擎停在 ES5：模板字符串、箭头函数、let/const、Set/Map、Promise、
fetch 任何一样出现，整个 <script> 都会解析失败、一行都不执行（这正是现场看到的
「页面能打开但功能全无」）。这个脚本把危险语法扫出来，改完兼容页跑一次即可。

用法：python check_es5.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "web" / "legacy.html"

# (正则, 说明)
CHECKS = [
    (r"`", "模板字符串（反引号）"),
    (r"=>", "箭头函数"),
    (r"\b(let|const)\s+[A-Za-z_$]", "let / const"),
    (r"\bclass\s+[A-Za-z_$][\w$]*\s*[\{\(]", "class 声明"),
    (r"\bnew\s+(Set|Map|WeakMap|WeakSet|Promise|Proxy)\b", "ES6 内置对象"),
    (r"\.includes\s*\(", "String/Array.prototype.includes"),
    (r"\bArray\.from\b", "Array.from"),
    (r"\bObject\.(assign|entries|values|fromEntries)\b", "Object 新方法"),
    (r"\bfetch\s*\(", "fetch"),
    (r"\bURLSearchParams\b", "URLSearchParams"),
    (r"\.closest\s*\(", "Element.closest"),
    (r"\bfor\s*\([^)]*\bof\b", "for...of"),
    (r"\.\.\.", "展开运算符 / rest"),
    (r"\b(async|await)\b", "async / await"),
    (r"\bSymbol\b", "Symbol"),
    (r"\?\.", "可选链 ?."),
    (r"\?\?", "空值合并 ??"),
    (r"\.padStart\s*\(|\.padEnd\s*\(", "padStart / padEnd"),
    (r"\bPromise\b", "Promise"),
]


def extract_scripts(html: str) -> list:
    """取出所有 <script> 块的内容（忽略带 src 的外链）。"""
    blocks = []
    for m in re.finditer(r"<script([^>]*)>(.*?)</script>", html, re.S | re.I):
        attrs, body = m.group(1), m.group(2)
        if "src=" in attrs.lower():
            continue
        blocks.append(body)
    return blocks


def strip_comments(script: str) -> list:
    """逐行去掉注释，避免注释里的英文单词被误判成语法特征。"""
    out = []
    in_block = False
    for line in script.splitlines():
        s = line
        if in_block:
            if "*/" in s:
                s = s.split("*/", 1)[1]
                in_block = False
            else:
                out.append("")
                continue
        while "/*" in s:
            before, rest = s.split("/*", 1)
            if "*/" in rest:
                s = before + rest.split("*/", 1)[1]
            else:
                s = before
                in_block = True
                break
        idx = s.find("//")
        if idx >= 0:
            s = s[:idx]
        out.append(s)
    return out


def main() -> int:
    if not TARGET.exists():
        print("找不到 %s" % TARGET)
        return 1
    html = TARGET.read_text(encoding="utf-8")
    blocks = extract_scripts(html)
    if not blocks:
        print("没有内联脚本，跳过")
        return 0

    script = "\n".join(blocks)
    lines = strip_comments(script)
    problems = []

    for pattern, label in CHECKS:
        for idx, line in enumerate(lines, 1):
            if not line.strip():
                continue
            if re.search(pattern, line):
                problems.append((idx, label, line.strip()[:90]))

    total_lines = len(lines)
    print("检查 %s" % TARGET.name)
    print("  内联脚本 %d 块 / %d 行" % (len(blocks), total_lines))
    print("  HTML 总大小 %.1f KB" % (len(html.encode("utf-8")) / 1024))

    if not problems:
        print("  结果：未发现 ES6+ 语法，IE11 可解析")
        # 顺带提示必须有的兼容声明
        if 'http-equiv="X-UA-Compatible"' not in html:
            print("  ! 缺少 <meta http-equiv=\"X-UA-Compatible\" content=\"IE=edge\">")
            return 1
        return 0

    print("  结果：发现 %d 处不兼容 IE11 的写法" % len(problems))
    for line_no, label, text in problems[:40]:
        print("    L%-4d %-28s %s" % (line_no, label, text))
    if len(problems) > 40:
        print("    …… 另有 %d 处" % (len(problems) - 40))
    return 1


if __name__ == "__main__":
    sys.exit(main())
