"""Reconstruct only the initial scaffold. New features deliberately absent."""
import hashlib
import json
from pathlib import Path
import shutil

from .config import ROOT


def prepare():
    target = ROOT / 'initial'
    target.mkdir(exist_ok=True)
    for name in ('src', 'assets'):
        (target / name).mkdir(exist_ok=True)
    source = ROOT / 'upstream'
    for path in (source / 'src').glob('*.js'):
        shutil.copyfile(path, target / 'src' / path.name)
    html = (source / 'index.html').read_text(encoding='utf-8')
    html = html.replace('lang="en"', 'lang="zh-CN"').replace('TodoMVC: JavaScript Es5', '作业安排 · 练习初始项目')
    html = html.replace('node_modules/todomvc-common/base.css', 'assets/todomvc-common.css')
    html = html.replace('node_modules/todomvc-app-css/index.css', 'assets/todomvc-app-css.css')
    html = html.replace('<h1>todos</h1>', '<h1>作业安排</h1>').replace('What needs to be done?', '输入新作业，按 Enter 添加')
    options = '<option value="all">全部科目</option><option value="unassigned">未分类</option><option value="chinese">语文</option><option value="math">数学</option><option value="english">英语</option>'
    html = html.replace('</header>', '<p>科目：<select id="subject-filter">' + options + '</select></p></header>')
    html = html.replace('>All</a>', '>全部</a>').replace('>Active</a>', '>未完成</a>').replace('>Completed</a>', '>已完成</a>')
    html = html.replace('Clear completed', '清理已完成').replace('<script src="node_modules/todomvc-common/base.js"></script>', '')
    start, end = html.index('        <footer class="info">'), html.index('\n\t\t<script') if '\n\t\t<script' in html else -1
    # Remove external links only; upstream JavaScript remains the basis.
    import re
    html = re.sub(r'<footer class="info">.*?</footer>', '<footer class="info"><p>根据题面重建的练习项目 · 科目、移动、刷新保存尚待实现</p></footer>', html, flags=re.S)
    html = html.replace('</head>', '<link rel="stylesheet" href="assets/scaffold.css"></head>')
    (target / 'index.html').write_text(html, encoding='utf-8')
    path = target / 'src' / 'template.js'
    text = path.read_text(encoding='utf-8')
    controls = '<select class="task-subject">' + options.replace('<option value="all">全部科目</option>', '') + '</select><button class="move-up">上移</button><button class="move-down">下移</button>'
    text = text.replace('+ \'<button class="destroy"></button>\'', '+ \'' + controls + '\'\n            + \'<button class="destroy" aria-label="删除"></button>\'')
    text = text.replace('return `<strong>${activeTodos}</strong> item${plural} left`;', 'return "<strong>" + activeTodos + "</strong> 条未完成";')
    text = text.replace('"Clear completed"', '"清理已完成"')
    path.write_text(text, encoding='utf-8')
    path = target / 'src' / 'view.js'
    text = path.read_text(encoding='utf-8')
    text = text.replace('$on(self.$newTodo, "change", function () {\n                handler(self.$newTodo.value);', '$on(self.$newTodo, "keydown", function (event) {\n                if (event.key === "Enter" || event.keyCode === 13) handler(self.$newTodo.value);')
    path.write_text(text, encoding='utf-8')
    for path in (ROOT / 'offline').glob('*.css'):
        shutil.copyfile(path, target / 'assets' / path.name)
    (target / 'assets' / 'scaffold.css').write_text('body{max-width:900px;margin:auto}.todoapp{margin:100px 0 40px}.header h1{font-size:54px;top:-95px}.header p{padding:8px 20px}select,button.move-up,button.move-down{font:16px sans-serif;padding:5px;border:1px solid #aaa;margin:4px}.todo-list li .view{padding-bottom:8px}.task-subject{margin-left:60px}.todo-list li .destroy{display:block}.todo-list li label{padding-right:50px}.footer{height:auto;min-height:48px}.filters{position:static;display:inline-block}.info{font-size:13px}', encoding='utf-8')
    shutil.copyfile(source / 'license.md', target / 'LICENSE')
    (target / 'SOURCE.md').write_text('根据题面重建的练习项目，并非官方原始考场包。\n上游：https://github.com/tastejs/todomvc\n目录：examples/javascript-es5\n提交：ff43b02e59dfa604386bb382034b2cd07c2bcd8a\nMIT：Addy Osmani、Sindre Sorhus、Pascal Hartig、Stephen Sawchuk，另见原许可证。\n本地调整：中文、离线CSS（todomvc-app-css 2.4.2 / todomvc-common 1.0.5）、Enter添加、科目/移动空控件。未实现科目数据/筛选、移动或持久化。上游名为ES5，固定提交本身含现代JS语法，按原源码保留。\n', encoding='utf-8')
    (target / 'TASK.txt').write_text((ROOT.parent / 'evidence' / 'q3-document-extracted.txt').read_text(encoding='utf-8'), encoding='utf-8')
    manifest = {p.relative_to(target).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in target.rglob('*') if p.is_file()}
    (ROOT / 'initial-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')


if __name__ == '__main__':
    prepare()
