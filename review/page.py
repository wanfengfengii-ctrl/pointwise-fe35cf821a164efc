import sqlite3
from html import escape
from urllib.parse import urlencode

from review.session import ReviewSession, SessionSelection
from review.stop import StopView
from takes.catalog import get_take


STYLE = '''
:root { color-scheme: light; font-family: system-ui, sans-serif; color: #25332e; background: #f4f3ed; }
body { max-width: 64rem; margin: 0 auto; padding: 2rem 1.25rem; }
a { color: #245b4b; }
header { margin-bottom: 1.5rem; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr)); gap: 1rem; }
article { background: #fff; border: 1px solid #cfd6ce; border-radius: .75rem; padding: 1rem 1.25rem; }
article h2 { margin: 0; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .5rem 1rem; }
dd { margin: 0; overflow-wrap: anywhere; }
audio { width: 100%; }
form { margin-top: 1.5rem; }
button { font: inherit; color: white; background: #245b4b; border: 0; border-radius: .4rem; padding: .65rem 1rem; }
'''


def _document(title: str, body: str) -> str:
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><style>{STYLE}</style></head>
<body>{body}</body></html>'''


def render_index(items: tuple[str, ...]) -> str:
    links = []
    for item in items:
        url = '/review?' + urlencode({'item': item})
        stop_url = '/review?' + urlencode({'item': item, 'stop': '1'})
        links.append(f'<li><a href="{escape(url)}">{escape(item)}</a> '
                     f'<a href="{escape(stop_url)}">可止放开单</a></li>')
    if links:
        listing = '<ul>' + ''.join(links) + '</ul>'
    else:
        listing = '<p>请先在剪辑工作区发布甲乙两稿。</p>'
    return _document('桥西社区口述史对听室', '<h1>桥西社区口述史对听室</h1>' + listing)


def _render_lane(db: sqlite3.Connection, review: ReviewSession, selection: SessionSelection,
                 stop: StopView | None = None) -> str:
    take = get_take(db, selection.take_id)
    if take is None:
        raise RuntimeError('对听单的来源记录丢失')
    lane = selection.lane
    mark = selection.revision.mark
    name = {'A': '甲稿', 'B': '乙稿'}[lane]
    seconds = take.measure.display_seconds()
    player = ''
    if not review.closed:
        src = f'/media/{review.id}/{lane}'
        if lane == 'B' and stop is not None and stop.player is not None:
            src = stop.player
        player = f'<audio controls preload="none" aria-label="{name} {mark}" src="{src}"></audio>'
    return f'''<article data-lane="{lane}" data-revision="{mark}" data-take="{take.id}">
<h2>{name} · {mark}</h2>
<dl><dt>来源</dt><dd>{escape(take.source)}</dd>
<dt>时长</dt><dd><time>{seconds} 秒</time></dd></dl>
{player}</article>'''


def _render_stop(review: ReviewSession, stop: StopView) -> str:
    status_text = {'ready': '未申请', 'pending': '待核', 'stopped': '已止放'}[stop.status]
    if stop.start is None:
        interval_text = '尚未申请'
        interval_attrs = ''
    else:
        interval_text = f'第 {stop.start} 帧至第 {stop.end} 帧（零基半开）'
        interval_attrs = f' data-stop-start="{stop.start}" data-stop-end="{stop.end}"'
    form = ''
    if not review.closed:
        form = f'''<form method="post" action="/review/stop">
<input type="hidden" name="review" value="{review.id}">
<label>起帧 <input type="text" name="start" inputmode="numeric" autocomplete="off"></label>
<label>止帧 <input type="text" name="end" inputmode="numeric" autocomplete="off"></label>
<button type="submit">申请止放</button></form>'''
    return f'''<section data-stop="B" data-stop-revision="{escape(stop.revision)}" \
data-stop-status="{stop.status}"{interval_attrs}>
<h2>乙稿止放 · {escape(stop.revision)}</h2>
<p>原乙修订 {escape(stop.revision)} · 区间 {escape(interval_text)} · {status_text}</p>
{form}</section>'''


def render_review(db: sqlite3.Connection, review: ReviewSession, stop: StopView | None = None) -> str:
    state = 'closed' if review.closed else 'open'
    status = '已结束' if review.closed else '进行中'
    title = f'{review.item} · 对听单 {review.id}'
    lanes = ''.join(_render_lane(db, review, selection, stop) for selection in review.selections)
    stop_section = _render_stop(review, stop) if stop is not None else ''
    form = ''
    if not review.closed:
        form = f'''<form method="post" action="/review/close">
<input type="hidden" name="review" value="{review.id}">
<button type="submit">结束对听</button></form>'''
    return _document(title, f'''<main data-review="{review.id}" data-state="{state}">
<header><a href="/">返回条目</a><h1>{escape(title)}</h1><p>{status}</p></header>
<div class="grid">{lanes}</div>{stop_section}{form}</main>''')


def render_review_unavailable(message: str) -> str:
    return _document('无法对听', f'<h1>无法对听</h1><p>{escape(message)}</p><a href="/">返回条目</a>')
