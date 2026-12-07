# -*- coding: utf-8 -*-
"""index.htmlのインラインJS: 構文チェックと、サンプルJSONでの大事件の帯・円・詳細の組み立て(node必須。無ければスキップ)。"""
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境ではスキップ")


def test_inline_js_parses(tmp_path):
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    assert scripts
    for i, code in enumerate(scripts):
        f = tmp_path / f"s{i}.js"
        f.write_text(code, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_frontend_logic_with_sample_json():
    r = subprocess.run(["node", os.path.join(ROOT, "tests", "frontend_check.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
