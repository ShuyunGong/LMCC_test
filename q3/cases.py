"""Public appendix transcription, Word pp.13–22. Not accessible to Agent tools.

Action order/texts are transcribed; reference state only computes expected UI data.
This is a grader, not candidate JavaScript, and never copied into a workspace.
"""
import copy


def add(text): return ['add', text]
def sub(index, value): return ['subject', index, value]
def sf(value): return ['subject_filter', value]
def st(value): return ['status_filter', value]
def toggle(index): return ['toggle', index]
def delete(index): return ['delete', index]
def up(index): return ['up', index]
def down(index): return ['down', index]
COUNT = ['count']
BOUNDARY = ['boundary']
RELOAD = ['reload']
CLEAR = ['clear']

SCENARIOS = [
 ('P01-1',13,'添加同名作业保留独立科目并筛选单删',[
  add('  数学练习  '),sub(0,'math'),add('背单词'),add('数学练习'),sub(2,'english'),add('   '),sf('unassigned'),sf('english'),delete(0),sf('all'),COUNT]),
 ('P01-2',14,'科目完成交集下勾选与全清单计数',[
  add('预习语文'),add('数学订正'),add('英语阅读'),sub(0,'math'),sub(1,'english'),sub(2,'math'),toggle(1),sf('math'),COUNT,st('completed'),COUNT,st('active'),toggle(0),COUNT,st('completed'),COUNT,sf('all'),st('all'),toggle(1),COUNT]),
 ('P02-1',15,'删除清理后保留科目和移动顺序并刷新',[
  add('语文朗读'),add('数学草稿'),add('英语默写'),add('整理书包'),sub(0,'math'),sub(2,'english'),up(3),toggle(1),sf('math'),st('active'),delete(0),CLEAR,sf('all'),st('all'),RELOAD,COUNT]),
 ('P02-2',16,'逐条科目独立',[
  add('朗读'),add('朗读'),add('写字'),sub(1,'math'),toggle(0),sub(0,'english'),sub(1,'unassigned'),add('订正错题'),COUNT]),
 ('P03-1',17,'科目和完成交集',[
  add('算术'),add('单词'),add('几何'),add('画画'),sub(0,'math'),sub(1,'english'),sub(2,'math'),toggle(2),sf('math'),st('active'),COUNT,sub(0,'english'),BOUNDARY,st('completed'),sf('unassigned'),sf('english'),st('all'),sf('all')]),
 ('P03-2',18,'全清单移动与边界',[
  add('第一项'),add('第二项'),add('第三项'),BOUNDARY,up(1),down(0),up(2),down(1),delete(1),delete(0),BOUNDARY]),
 ('P04-1',19,'科目移动保持隐藏位置',[
  add('计算A'),add('英语B'),add('计算C'),add('未分D'),add('计算E'),sub(0,'math'),sub(1,'english'),sub(2,'math'),sub(4,'math'),sf('math'),up(2),up(1),down(1),sf('all'),sf('unassigned'),BOUNDARY]),
 ('P04-2',20,'交集移动与完成变化',[
  add('练习一'),add('收拾书桌'),add('练习二'),add('装书包'),add('练习三'),sub(0,'math'),sub(2,'math'),sub(4,'math'),toggle(2),sf('math'),st('active'),up(1),toggle(0),BOUNDARY,st('all'),up(2),sf('all'),COUNT]),
 ('P05-1',21,'刷新恢复和追加',[
  add('代数'),add('听写'),add('课文'),sub(0,'math'),sub(2,'english'),toggle(1),up(2),down(0),sf('all'),st('all'),RELOAD,add('新作业'),toggle(3),sf('math'),add('听写'),sf('all'),COUNT]),
 ('P05-2',22,'移动改科目删除清理刷新',[
  add('计划A'),add('计划B'),add('计划C'),add('计划D'),add('计划E'),sub(0,'math'),sub(2,'math'),sub(4,'english'),sf('math'),up(1),sub(0,'english'),BOUNDARY,sf('all'),delete(1),toggle(0),sf('math'),CLEAR,sf('all'),st('all'),RELOAD,COUNT])]


def expected_steps(actions):
    rows, subject, status = [], 'all', 'all'
    result = []
    for action in actions:
        visible = [r for r in rows if (subject == 'all' or r['subject'] == subject) and
                   (status == 'all' or r['completed'] == (status == 'completed'))]
        op, *args = action
        if op == 'add' and args[0].strip():
            rows.append({'title': args[0].strip(), 'completed': False, 'subject': 'unassigned'})
        elif op == 'subject': visible[args[0]]['subject'] = args[1]
        elif op == 'toggle': visible[args[0]]['completed'] = not visible[args[0]]['completed']
        elif op == 'delete':
            target = visible[args[0]]
            rows = [r for r in rows if r is not target]
        elif op == 'clear': rows = [r for r in rows if not r['completed']]
        elif op == 'subject_filter': subject = args[0]
        elif op == 'status_filter': status = args[0]
        elif op in ('up', 'down'):
            a, b = visible[args[0]], visible[args[0] + (-1 if op == 'up' else 1)]
            ia = next(i for i, r in enumerate(rows) if r is a)
            ib = next(i for i, r in enumerate(rows) if r is b)
            rows[ia], rows[ib] = rows[ib], rows[ia]
        # Every official reload occurs with both filters set to all.
        visible = [r for r in rows if (subject == 'all' or r['subject'] == subject) and
                   (status == 'all' or r['completed'] == (status == 'completed'))]
        result.append({'action': action, 'rows': copy.deepcopy(visible),
                       'remaining': sum(not r['completed'] for r in rows),
                       'boundary': op in ('up','down','boundary')})
    return result


def public_cases():
    return [{'id': sid, 'page': page, 'title': title, 'steps': expected_steps(actions)}
            for sid, page, title, actions in SCENARIOS]


def points(scenarios):
    return [{'id': f'P{i:02}', 'score': 10 if len(scenarios[(i-1)*2:i*2])==2 and all(s['passed'] is True for s in scenarios[(i-1)*2:i*2]) else 0,
             'basis': '两个独立子场景全部通过才得10分', 'scenarios': scenarios[(i-1)*2:i*2]}
            for i in range(1,6)]
