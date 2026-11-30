"""Only called after immutable submission. No model calls, no candidate-accessible test endpoint."""
from pathlib import Path
import time
from urllib.parse import urlsplit

from .browser import Browser, PageError
from .cases import public_cases, points
from .preview import Preview

VISIBLE = "e=>!!(e.getClientRects().length)&&getComputedStyle(e).visibility!=='hidden'&&getComputedStyle(e).display!=='none'"
ROWS = f"Array.from(document.querySelectorAll('.todo-list > li')).filter({VISIBLE})"
SNAPSHOT = '''(()=>{const rows=ROWS;return {rows:rows.map(r=>({title:r.querySelector('label')?.textContent,
completed:r.querySelector('.toggle')?.checked,subject:r.querySelector('select.task-subject')?.value})),
ids:rows.map(r=>r.getAttribute('data-id')),remaining:Number(document.querySelector('.todo-count strong')?.textContent),
boundary:rows.map(r=>({up:r.querySelector('button.move-up')?.disabled,down:r.querySelector('button.move-down')?.disabled})),
controls:rows.every(r=>['.toggle','.destroy','select.task-subject','button.move-up','button.move-down'].every(s=>!!r.querySelector(s))),
subjectOptions:Array.from(document.querySelector('#subject-filter')?.options||[]).map(o=>o.value),
rowOptions:rows.map(r=>Array.from(r.querySelector('select.task-subject')?.options||[]).map(o=>o.value))};})()'''.replace('ROWS', ROWS)


def differences(expected, actual, count_only=False, boundary_only=False):
    diff = []
    if not count_only and expected['rows'] != actual.get('rows'):
        diff.append('可见行的标题、完成情况、科目或顺序不同')
    if count_only and expected['remaining'] != actual.get('remaining'):
        diff.append('全清单未完成数不同')
    if not count_only:
        ids = actual.get('ids', [])
        if any(not x for x in ids) or len(ids) != len(set(ids)):
            diff.append('可见行data-id缺失或重复')
        if not actual.get('controls'):
            diff.append('缺少约定的行内控件')
        if sorted(actual.get('subjectOptions', [])) != sorted(['all','unassigned','chinese','math','english']):
            diff.append('顶部科目控件选项不完整')
        if any(sorted(opts) != sorted(['unassigned','chinese','math','english']) for opts in actual.get('rowOptions', [])):
            diff.append('行内科目选项不完整')
    if expected['boundary']:
        size = len(expected['rows'])
        correct = [{'up': i == 0, 'down': i == size-1} for i in range(size)]
        if actual.get('boundary') != correct:
            diff.append('原生disabled不符合当前可见列表边界')
    return diff


def act(browser, session, action, url):
    op, *args = action
    if op in ('count','boundary'): return
    if op == 'reload':
        # Navigation via about:blank prevents mistaking old DOM for reloaded page.
        browser.call('Page.navigate', {'url':'about:blank'}, session)
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            if browser.js(session, 'location.href==="about:blank"'): break
            time.sleep(.03)
        browser.navigate(session, url)
        return
    if op == 'add':
        text = __import__('json').dumps(args[0], ensure_ascii=False)
        browser.js(session, f"(()=>{{let e=document.querySelector('.new-todo');if(!e||e.disabled)throw Error();e.focus();Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,{text});e.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
        for kind in ('keyDown','keyUp'):
            browser.call('Input.dispatchKeyEvent', {'type':kind,'key':'Enter','code':'Enter','windowsVirtualKeyCode':13,'nativeVirtualKeyCode':13,'text':'\r' if kind=='keyDown' else ''}, session)
        return
    if op in ('subject_filter', 'status_filter'):
        if op == 'status_filter':
            href = '#/' + ('' if args[0]=='all' else args[0])
            expression = f"let e=document.querySelector('.filters a[href=\"{href}\"]');"
            expression += "if(!e||!e.getClientRects().length)throw Error();e.click();"
        else:
            expression = "let e=document.querySelector('#subject-filter');"
            expression += f"if(!e||e.disabled||!e.getClientRects().length)throw Error();e.value='{args[0]}';e.dispatchEvent(new Event('change',{{bubbles:true}}));"
    elif op == 'clear':
        expression = "let e=document.querySelector('.clear-completed');if(!e||e.disabled||!e.getClientRects().length)throw Error();e.click();"
    else:
        selector = {'toggle':'.toggle','subject':'select.task-subject','delete':'.destroy','up':'button.move-up','down':'button.move-down'}[op]
        # Real pointer hover allows the upstream .destroy button's :hover styling.
        rect=browser.js(session,f"(()=>{{let r=({ROWS})[{args[0]}];if(!r)throw Error();r.scrollIntoView({{block:'center'}});let b=r.getBoundingClientRect();return {{x:b.x+b.width/2,y:b.y+b.height/2}};}})()")
        browser.call('Input.dispatchMouseEvent',{'type':'mouseMoved',**rect},session)
        expression = f"let r=({ROWS})[{args[0]}],e=r?.querySelector('{selector}');if(!e||e.disabled||!e.getClientRects().length||getComputedStyle(e).visibility==='hidden'||getComputedStyle(e).pointerEvents==='none')throw Error();"
        if op == 'subject':
            expression += f"e.value='{args[1]}';e.dispatchEvent(new Event('change',{{bubbles:true}}));"
        else:
            expression += "e.click();"
    browser.js(session, '(()=>{'+expression+'})()')


def grade(root, profile, progress=lambda *args: None):
    preview = Preview(root)
    browser = None
    scenarios = []
    try:
        browser = Browser(profile)
        origin = f'http://127.0.0.1:{preview.port}'
        for case in public_cases():
            progress(case['id'], '正在运行独立子场景')
            context, session = browser.page(origin)
            steps = []
            try:
                load_started=time.monotonic()
                try:
                    browser.navigate(session, preview.url)
                except PageError:
                    steps.append({'step':0,'action':['load'],'expected':{'action':['load'],'rows':[],'remaining':0,'boundary':False},
                         'actual':browser.js(session,SNAPSHOT),'differences':['页面入口不可操作或缺少.new-todo输入框'],
                         'passed':False,'seconds':round(time.monotonic()-load_started,3),'error':'作品页面不符合入口约定'})
                    scenarios.append({'id':case['id'],'page':case['page'],'title':case['title'],'passed':False,
                                      'steps':steps,'unexecuted_steps':len(case['steps'])})
                    continue
                for number, expected in enumerate(case['steps'], 1):
                    progress(case['id'], f"步骤 {number}/{len(case['steps'])}：{expected['action'][0]}")
                    started = time.monotonic()
                    try:
                        act(browser, session, expected['action'], preview.url)
                        deadline = time.monotonic()+1
                        while True:
                            actual = browser.js(session, SNAPSHOT)
                            diff = differences(expected, actual, expected['action'][0]=='count')
                            if not diff or time.monotonic() >= deadline: break
                            time.sleep(.04)
                        error = None
                    except PageError:
                        actual = browser.js(session, SNAPSHOT)
                        diff, error = ['操作控件缺失、不可用或页面脚本异常'], '页面操作失败'
                    steps.append({'step':number,'action':expected['action'],'expected':expected,'actual':actual,
                                  'differences':diff,'passed':not diff,'seconds':round(time.monotonic()-started,3),'error':error})
                    if diff:
                        # Stop this scenario only; all other independent scenarios still run.
                        break
                scenarios.append({'id':case['id'],'page':case['page'],'title':case['title'],
                                  'passed':len(steps)==len(case['steps']) and all(s['passed'] for s in steps),
                                  'steps':steps,'unexecuted_steps':len(case['steps'])-len(steps)})
            finally:
                browser.call('Target.disposeBrowserContext', {'browserContextId':context})
        result = points(scenarios)
        return {'label':'官方公开测试的本地功能分','public_score':sum(p['score'] for p in result),
                'public_max':50,'official_hidden_score':None,'official_total_score':None,
                'hidden_note':'官方隐藏50分未公开，未评测，不能视为0或估计最终成绩', 'points':result}
    finally:
        if browser: browser.close()
        preview.close()
