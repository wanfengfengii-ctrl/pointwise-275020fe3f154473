"""复印工单与印台办理的 UTF-8 HTML 页面。

页面沿用校样台的 ``page()`` 样式与 ``data-*`` 钩子：业务事实同时写在
稳定的元素 id 与 data 属性上，供网页办理和回归核对。
"""
from html import escape
from urllib.parse import quote, urlencode

from desk.result_page import cell_text, page, swatch
from reprint.model import (POLICY_BOTH, POLICY_LABELS, Registration,
                           ReprintConflict, ReprintOrder, ReprintReceipt)


def cells_attr(cells) -> str:
    return ';'.join(cell_text(cell) for cell in cells)


def _stroke_items(order: ReprintOrder, identifier_prefix: str) -> str:
    items = []
    role_text = {
        'base': '固定底印（第一笔）',
        'second': '第二版（第二笔）',
    }
    for stroke in order.strokes:
        cells_id = f'{identifier_prefix}-stroke-{stroke.seq}-cells'
        receipt = f' · 原回执 {escape(stroke.receipt)}' if stroke.receipt else ''
        items.append(
            f'<li class="order-stroke" data-seq="{stroke.seq}" '
            f'data-role="{escape(stroke.role)}" data-sample="{escape(stroke.sample_id)}" '
            f'data-colour="{escape(stroke.colour)}" data-cells="{escape(cells_attr(stroke.cells))}" '
            f'data-receipt="{escape(stroke.receipt or "")}">'
            f'<h3>第 {stroke.seq} 笔 · {role_text.get(stroke.role, stroke.role)}</h3>'
            f'<p>原实涂号 <strong>{escape(stroke.sample_id)}</strong>{receipt} · '
            f'{swatch(stroke.colour)}</p>'
            f'<p>格范围（一基 行,列）：</p>'
            f'<ol class="cells" id="{cells_id}">'
            + ''.join(f'<li data-cell="{cell_text(cell)}">{cell_text(cell)}</li>'
                      for cell in stroke.cells)
            + '</ol></li>'
        )
    return ''.join(items)


# ------------------------------------------------------------ 校样台领件页

def render_reprint_order(order: ReprintOrder) -> str:
    ticket_attr = escape(order.ticket, quote=True)
    download_href = 'data:application/json;charset=utf-8,' + quote(order.ticket, safe='')
    proof_url = '/proofs?' + urlencode({'proof': order.proof_id})
    workspace_url = '/workspace?' + urlencode({'paper': order.paper_id})
    body = (
        f'<section id="reprint-order" data-order="{escape(order.order_id)}" '
        f'data-order-no="{order.number}" data-proof="{escape(order.proof_id)}" '
        f'data-proof-no="{order.proof_number}" data-paper="{escape(order.paper_id)}" '
        f'data-sheet="{escape(order.sheet)}" data-rows="{order.shape.rows}" '
        f'data-columns="{order.shape.columns}" data-ticket="{ticket_attr}">'
        f'<p class="notice">带班人已为恰有两笔实涂的清样签发单张复印工单。'
        '请把工单复制或下载带到异地印台载单；工单固定印张号、尺寸与两笔实涂的'
        '原号、色号、格范围。</p>'
        f'<h2>复印工单 {escape(order.order_id)}</h2>'
        '<table id="order-facts"><tbody>'
        f'<tr><th scope="row">工单号</th><td data-field="order">{escape(order.order_id)}</td></tr>'
        f'<tr><th scope="row">原清样号</th><td data-field="proof">{escape(order.proof_id)}</td></tr>'
        f'<tr><th scope="row">原纸样号</th><td data-field="paper">{escape(order.paper_id)}</td></tr>'
        f'<tr><th scope="row">固定印张号</th><td data-field="sheet">{escape(order.sheet)}</td></tr>'
        f'<tr><th scope="row">尺寸</th><td data-field="size">{order.shape.rows} 行 × '
        f'{order.shape.columns} 列</td></tr>'
        '</tbody></table>'
        '<h2>两笔实涂（按原应用序列）</h2>'
        f'<ol id="order-strokes">{_stroke_items(order, "order")}</ol>'
        '<h2>便携工单内容</h2>'
        '<p>复制下面的文本，或下载工单文件；在印台网页 <code>/reprint</code> '
        '的“载单”处粘贴即可。印台使用自己的库，校样台停机后仍可办理。</p>'
        f'<textarea id="order-ticket" readonly rows="6" '
        f'aria-label="便携工单 JSON">{escape(order.ticket)}</textarea>'
        f'<p><a id="order-ticket-download" href="{escape(download_href)}" '
        f'download="{escape(order.order_id)}.json">下载工单 {escape(order.order_id)}.json</a></p>'
        '</section>'
        f'<p class="navigation"><a href="{escape(proof_url)}">回复领原清样 {escape(order.proof_id)}</a> · '
        f'<a href="{escape(workspace_url)}">返回工作台</a> · <a href="/">校样台首页</a></p>'
    )
    return page(f'复印工单 {order.order_id}', body)


# ------------------------------------------------------------ 印台公共片段

def _clamp_panel(clamp) -> str:
    if clamp is None:
        return ('<section id="clamp-empty"><h2>当前夹具读数</h2>'
                '<p>印台尚未装夹。请用夹具换夹第二版印台后刷新本页。</p></section>')
    return (
        f'<section id="clamp-reading" data-clamp-number="{clamp.number}" '
        f'data-clamp-sheet="{escape(clamp.sheet)}" data-clamp-mark="{escape(clamp.mark)}">'
        '<h2>当前夹具读数（只认夹具）</h2>'
        f'<p>夹号 <strong data-field="clamp-number">{clamp.number}</strong> · '
        f'印张 <strong data-field="clamp-sheet">{escape(clamp.sheet)}</strong> · '
        f'装向标 <strong data-field="clamp-mark">{escape(clamp.mark)}</strong>'
        f'（{"正装 N" if clamp.mark == "N" else "平面旋转半周 S"}）</p></section>'
    )


def _policy_rule(policy: str) -> str:
    label = POLICY_LABELS.get(policy, policy)
    if policy == 'pre':
        rule = (
            '<p>本印台采用 <strong>印前核位</strong> 规则：核位只认本次装夹，'
            '每次换夹都有新夹号；重装后必须重新核位。未重核的旧核位页以及'
            '已判定错位的装夹均不得下压核交。</p>'
        )
    elif policy == 'post':
        rule = (
            '<p>本印台采用 <strong>印后点收</strong> 规则：可以先压，'
            '但核交只凭该印张该次实压的随纸边条号读回原始条记与装向标。'
            '依据未知、串件或实压错位一律返回 409 且不发复印执；边条缺失显示待核。</p>'
        )
    else:
        rule = (
            '<p>本印台同时提供两种核位依据：<strong>印前核位</strong> 只认本次装夹，'
            '重装须重新核位，旧页与已知错位不得下压；<strong>印后点收</strong> 可先压，'
            '只凭该印张该次实压的随纸边条点收。核交时按所填依据自动适用对应规则。</p>'
        )
    return f'<section id="press-rule" data-policy="{escape(policy)}"><h2>本台核位规则</h2>{rule}</section>'


def _receipt_links(receipts, identifier: str) -> str:
    if not receipts:
        return f'<p id="{identifier}-empty">尚无复印执。</p>'
    items = []
    for receipt in receipts:
        url = '/reprint/receipts?' + urlencode({'receipt': receipt.receipt_id})
        items.append(
            f'<li data-receipt="{escape(receipt.receipt_id)}">'
            f'<a href="{escape(url)}">{escape(receipt.receipt_id)}</a> · '
            f'工单 {escape(receipt.order_id)} · 印张 {escape(receipt.sheet)} · '
            f'实压 I-{receipt.impression_no} · {escape(receipt.rule)} · '
            f'依据 {escape(receipt.basis_ref)}</li>'
        )
    return f'<ul id="{identifier}">{"".join(items)}</ul>'


def render_press_home(*, policy: str, orders, receipts, clamp, notice: str = '') -> str:
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ''
    order_items = []
    for order in orders:
        url = '/reprint/orders?' + urlencode({'order': order.order_id})
        second = order.second
        order_items.append(
            f'<li data-order="{escape(order.order_id)}">'
            f'<a href="{escape(url)}">{escape(order.order_id)}</a> · '
            f'清样 {escape(order.proof_id)} · 印张 {escape(order.sheet)} · '
            f'{order.shape.rows}×{order.shape.columns} · 第二版 {escape(second.sample_id)} '
            f'（{cells_attr(second.cells)}）</li>'
        )
    orders_html = (f'<ul id="loaded-orders">{"".join(order_items)}</ul>'
                   if order_items else '<p id="loaded-orders-empty">印台库中还没有工单，请先载单。</p>')
    body = (
        f'<section id="press-home" data-policy="{escape(policy)}">'
        f'<h2>异地印台 · 第二版复印办理</h2>{notice_html}'
        f'{_policy_rule(policy)}'
        '<section id="load-order-section"><h2>1. 载单</h2>'
        '<p>从校样台领件页复制便携工单文本（或下载工单文件后打开），粘贴到此处载入印台自己的库。</p>'
        '<form id="load-order" action="/reprint/load" method="post">'
        '<label>便携工单<textarea name="ticket" rows="7" required '
        'placeholder=\'{"kind":"pointwise-reprint-order", ...}\'></textarea></label>'
        '<button>载入工单</button></form></section>'
        '<section id="receipt-query-section"><h2>复印执查询</h2>'
        '<form id="receipt-query" action="/reprint/receipts" method="get">'
        '<label>复印执号<input name="receipt" required placeholder="RC-1"></label>'
        '<button>按执号查回</button></form></section>'
        '<section id="loaded-orders-section"><h2>已载工单</h2>{orders_html}</section>'
        '<section id="receipt-list-section"><h2>本台复印执</h2>'
        f'{_receipt_links(receipts, "receipt-list")}</section>'
        f'{_clamp_panel(clamp)}'
        '</section>'
    )
    return page('印台复印办理', body)


def _impression_options(impressions) -> str:
    if not impressions:
        return '<input name="impression" required placeholder="实压号，如 1">'
    options = []
    for impression in impressions:
        label = f'I-{impression.number} · {impression.sheet}'
        if impression.label:
            label += f' · 条记 {impression.label}'
        options.append(f'<option value="{impression.number}">{escape(label)}</option>')
    return f'<select name="impression" required>{"".join(options)}</select>'


def _strip_list(strips) -> str:
    if not strips:
        return '<p id="strip-tray-empty">出纸托盘暂无边条读数。</p>'
    items = ''.join(
        f'<li data-strip="{escape(strip.number)}" data-sheet="{escape(strip.sheet)}" '
        f'data-mark="{escape(strip.mark)}">{escape(strip.number)} · '
        f'{escape(strip.sheet)} · 装向标 {escape(strip.mark)}'
        f'{" · 条记 " + escape(strip.label) if strip.label else ""}</li>'
        for strip in strips)
    return f'<ul id="strip-tray">{items}</ul>'


def _impression_list(impressions) -> str:
    if not impressions:
        return '<p id="impression-list-empty">夹具还没有实压。</p>'
    items = ''.join(
        f'<li data-impression="{impression.number}" data-sheet="{escape(impression.sheet)}" '
        f'data-label="{escape(impression.label or "")}">实压号 I-{impression.number} · '
        f'印张 {escape(impression.sheet)}'
        f'{" · 条记 " + escape(impression.label) if impression.label else " · 无条记"}</li>'
        for impression in impressions)
    return f'<ol id="impression-list">{items}</ol>'


def _registration_list(registrations) -> str:
    if not registrations:
        return '<p id="registration-list-empty">尚无核位记录。</p>'
    items = ''.join(
        f'<li data-registration="{escape(reg.reg_id)}" data-verdict="{reg.verdict}" '
        f'data-clamp-number="{reg.clamp_number}" data-mark="{escape(reg.mark)}">'
        f'{escape(reg.reg_id)} · 夹号 {reg.clamp_number} · {escape(reg.mark)} · '
        f'判定 {"相符" if reg.verdict == "aligned" else "错位"} · '
        f'第二层格 {cells_attr(reg.actual_cells)}</li>'
        for reg in registrations)
    return f'<ul id="registration-list">{items}</ul>'


def _check_form(order: ReprintOrder, policy: str, impressions, registrations,
                *, registration_value: str = '') -> str:
    basis_fields = []
    if policy in ('pre', POLICY_BOTH):
        datalist = ''
        if registrations:
            options = ''.join(f'<option value="{escape(reg.reg_id)}">'
                              f'夹{reg.clamp_number} {reg.mark} {reg.verdict}</option>'
                              for reg in registrations)
            datalist = f'<datalist id="registration-options">{options}</datalist>'
        basis_fields.append(
            '<label>印前核位记录号<input name="registration" list="registration-options" '
            f'value="{escape(registration_value)}" placeholder="H-1">{datalist}</label>')
    if policy in ('post', POLICY_BOTH):
        basis_fields.append(
            '<label>随纸边条号<input name="strip" placeholder="托盘边条号"></label>')
    hint = ('<p class="notice">一次核交对应一次指定的第二版实压；'
            '实压与边条读数以夹具为准，网页填写的方向文字无需相信。</p>')
    return (
        '<form id="check-form" action="/reprint/check" method="post">'
        f'<input type="hidden" name="order" value="{escape(order.order_id)}">'
        f'<label>指定第二版实压{_impression_options(impressions)}</label>'
        f'{"".join(basis_fields)}'
        f'{hint}<button>核交并签发复印执</button></form>'
    )


def render_press_console(*, order: ReprintOrder, policy: str, clamp, impressions,
                          strips, registrations, receipts, notice: str = '') -> str:
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ''
    show_register = policy in ('pre', POLICY_BOTH)
    register_form = ''
    if show_register:
        register_form = (
            '<section id="register-section"><h2>印前核位（只认本次装夹）</h2>'
            '<form id="register-form" action="/reprint/register" method="post">'
            f'<input type="hidden" name="order" value="{escape(order.order_id)}">'
            '<button>读取当前夹号并核位</button></form></section>'
        )
    body = (
        f'<section id="press-order" data-order="{escape(order.order_id)}" '
        f'data-proof="{escape(order.proof_id)}" data-paper="{escape(order.paper_id)}" '
        f'data-sheet="{escape(order.sheet)}" data-rows="{order.shape.rows}" '
        f'data-columns="{order.shape.columns}" data-policy="{escape(policy)}">'
        f'<h2>工单 {escape(order.order_id)} · 第二版办理</h2>{notice_html}'
        '<table id="press-order-facts"><tbody>'
        f'<tr><th scope="row">原清样号</th><td>{escape(order.proof_id)}</td></tr>'
        f'<tr><th scope="row">固定印张号</th><td data-field="sheet">{escape(order.sheet)}</td></tr>'
        f'<tr><th scope="row">尺寸</th><td>{order.shape.rows} 行 × {order.shape.columns} 列</td></tr>'
        '</tbody></table>'
        f'<ol id="press-order-strokes">{_stroke_items(order, "press")}</ol>'
        f'<p id="base-basis">固定底印依据：第一笔 {escape(order.base.sample_id)} · '
        f'{escape(order.base.colour)} · {cells_attr(order.base.cells)}（四格底印照常办理）；'
        f'本次只办第二版 {escape(order.second.sample_id)}，'
        f'正装目标格 {cells_attr(order.second.cells)}。</p>'
        '</section>'
        f'{_clamp_panel(clamp)}'
        '<section id="fixture-readings"><h2>夹具原始读数</h2>'
        '<h3>原始实压（按实压号升序）</h3>'
        f'{_impression_list(impressions)}'
        '<h3>出纸托盘边条（列表无压印顺序）</h3>'
        f'{_strip_list(strips)}</section>'
        f'{register_form}'
        '<section id="check-section"><h2>核交（第二版）</h2>'
        f'{_check_form(order, policy, impressions, registrations)}</section>'
        '<section id="registration-history"><h2>核位记录</h2>'
        f'{_registration_list(registrations)}</section>'
        '<section id="order-receipts-section"><h2>本工单复印执</h2>'
        f'{_receipt_links(receipts, "order-receipts")}</section>'
        '<p class="navigation"><a href="/reprint">返回印台首页载单/查执</a></p>'
    )
    return page(f'印台工单 {order.order_id}', body)


def render_registration_result(*, order: ReprintOrder, reg: Registration,
                                policy: str, impressions, registrations) -> str:
    aligned = reg.verdict == 'aligned'
    verdict_text = '核位相符：本次装向的第二层覆盖与工单固定格范围逐格相符。' if aligned \
        else '核位错位：本次装向的第二层覆盖与工单固定格范围不符；已知错位不得下压核交。'
    check_form = ''
    if aligned and policy in ('pre', POLICY_BOTH):
        check_form = (
            '<section id="registration-next"><h2>凭本核位记录核交</h2>'
            + _check_form(order, policy, impressions, registrations,
                          registration_value=reg.reg_id)
            + '</section>'
        )
    body = (
        f'<section id="registration-result" data-registration="{escape(reg.reg_id)}" '
        f'data-verdict="{reg.verdict}" data-order="{escape(order.order_id)}" '
        f'data-clamp-number="{reg.clamp_number}" data-clamp-sheet="{escape(reg.clamp_sheet)}" '
        f'data-mark="{escape(reg.mark)}" '
        f'data-expected-cells="{escape(cells_attr(reg.expected_cells))}" '
        f'data-actual-cells="{escape(cells_attr(reg.actual_cells))}">'
        f'<h2>印前核位结果 {escape(reg.reg_id)}</h2>'
        f'<p class="{"notice" if not aligned else ""}" id="registration-verdict">{escape(verdict_text)}</p>'
        '<table><tbody>'
        f'<tr><th scope="row">本次装夹号</th><td>{reg.clamp_number}</td></tr>'
        f'<tr><th scope="row">印张号</th><td>{escape(reg.clamp_sheet)}</td></tr>'
        f'<tr><th scope="row">装向标</th><td>{escape(reg.mark)}</td></tr>'
        f'<tr><th scope="row">工单要求格</th><td>{escape(cells_attr(reg.expected_cells))}</td></tr>'
        f'<tr><th scope="row">本次实际第二层格</th><td data-field="actual-cells">'
        f'{escape(cells_attr(reg.actual_cells))}</td></tr>'
        '</tbody></table></section>'
        f'{check_form}'
        f'<p class="navigation"><a href="/reprint/orders?{urlencode({"order": order.order_id})}">'
        '返回工单办理页</a> · <a href="/reprint">印台首页</a></p>'
    )
    return page(f'核位 {reg.reg_id}', body)


# ------------------------------------------------------------ 复印执

def render_receipt_page(receipt: ReprintReceipt, order: ReprintOrder | None = None,
                        *, reclaimed: bool = False) -> str:
    reclaim = ('<p class="notice" id="receipt-reclaimed">同一实压凭原依据重交，'
               f'复领原执 {escape(receipt.receipt_id)}。</p>' if reclaimed else '')
    stroke_rows = ''
    if order is not None:
        items = []
        for stroke in order.strokes:
            items.append(
                f'<li data-sample="{escape(stroke.sample_id)}" '
                f'data-colour="{escape(stroke.colour)}" data-cells="{escape(cells_attr(stroke.cells))}">'
                f'{escape(stroke.sample_id)} · {swatch(stroke.colour)} · '
                f'{escape(cells_attr(stroke.cells))}</li>')
        stroke_rows = f'<ol id="receipt-original-strokes">{"".join(items)}</ol>'
    basis_text = ('印前核位 · 核位记录 ' if receipt.basis_kind == 'registration'
                  else '印后点收 · 随纸边条 ') + escape(receipt.basis_ref)
    if receipt.basis_mark:
        basis_text += f' · 压印装向标 {escape(receipt.basis_mark)}'
    body = (
        f'<section id="receipt-result" data-receipt="{escape(receipt.receipt_id)}" '
        f'data-order="{escape(receipt.order_id)}" data-proof="{escape(receipt.proof_id)}" '
        f'data-sheet="{escape(receipt.sheet)}" data-impression="{receipt.impression_no}" '
        f'data-second-cells="{escape(cells_attr(receipt.second_cells))}" '
        f'data-samples="{escape(";".join(receipt.sample_ids))}" '
        f'data-colours="{escape(";".join(receipt.colours))}" '
        f'data-basis-kind="{escape(receipt.basis_kind)}" '
        f'data-basis-ref="{escape(receipt.basis_ref)}" '
        f'data-basis-mark="{escape(receipt.basis_mark or "")}" '
        f'data-rule="{escape(receipt.rule)}" data-reclaimed="{str(reclaimed).lower()}">'
        f'<h2>复印执 {escape(receipt.receipt_id)}</h2>{reclaim}'
        '<table id="receipt-facts"><tbody>'
        f'<tr><th scope="row">工单号</th><td data-field="order">{escape(receipt.order_id)}</td></tr>'
        f'<tr><th scope="row">原清样号</th><td>{escape(receipt.proof_id)}</td></tr>'
        f'<tr><th scope="row">印张号</th><td data-field="sheet">{escape(receipt.sheet)}</td></tr>'
        f'<tr><th scope="row">实压号</th><td data-field="impression">I-{receipt.impression_no}</td></tr>'
        f'<tr><th scope="row">第二层实压格</th><td id="receipt-second-cells">'
        f'{escape(cells_attr(receipt.second_cells))}</td></tr>'
        f'<tr><th scope="row">两笔原实涂号</th><td id="receipt-samples">'
        f'{escape("、".join(receipt.sample_ids))}</td></tr>'
        f'<tr><th scope="row">两笔色号</th><td>{escape("、".join(receipt.colours))}</td></tr>'
        f'<tr><th scope="row">采用的核位依据</th><td id="receipt-basis">{basis_text}</td></tr>'
        '</tbody></table>'
        f'<h2>两笔原实涂固定内容</h2>{stroke_rows or "<p>工单内容未随本页载入。</p>"}'
        '</section>'
        f'<p class="navigation"><a href="/reprint/receipts?{urlencode({"receipt": receipt.receipt_id})}">'
        '按执号再查</a> · '
        f'<a href="/reprint/orders?{urlencode({"order": receipt.order_id})}">返回工单</a> · '
        '<a href="/reprint">印台首页</a></p>'
    )
    return page(f'复印执 {receipt.receipt_id}', body)


def render_check_conflict(conflict: ReprintConflict) -> str:
    if conflict.state == 'pending':
        heading = '待核：暂不发复印执'
        next_hint = ('请补齐或核对依据后按网页提示续办：印后点收核对实际交来的边条号；'
                     '印前核位在本次装夹上重新核位。已产生的实压仍按原号保留可查。')
    elif conflict.state == 'misplaced':
        heading = '实压错位：拒发复印执'
        next_hint = '请重新装向或换夹核位；只有实际覆盖与工单第二版逐格相符（或两种装向等效）才准交。'
    else:
        heading = '串件或依据冲突：拒发复印执'
        next_hint = '请核对印张号、指定实压与随纸边条/核位记录是否属于同一笔同一张纸。'
    order_link = ''
    if conflict.order_id:
        order_link = (f'<p class="navigation"><a href="/reprint/orders?'
                      f'{urlencode({"order": conflict.order_id})}">返回工单 {escape(conflict.order_id)} 续办</a></p>')
    body = (
        f'<section id="check-conflict" data-state="{escape(conflict.state)}" '
        f'data-reason="{escape(conflict.reason)}" '
        f'data-order="{escape(conflict.order_id or "")}">'
        f'<h2>{heading}</h2>'
        f'<p id="rejection" class="notice" data-state="{escape(conflict.state)}" '
        f'data-reason="{escape(conflict.reason)}">{escape(conflict.message)}</p>'
        f'<p>{escape(next_hint)}</p></section>'
        f'{order_link}<p class="navigation"><a href="/reprint">返回印台首页</a></p>'
    )
    return page(heading, body)


def render_press_not_found(message: str) -> str:
    return page('没有这个印台入口',
                f'<section id="press-not-found"><p id="rejection" class="notice">{escape(message)}</p>'
                '<p class="navigation"><a href="/reprint">返回印台首页</a></p></section>')


def render_receipt_not_found(receipt_ref: str) -> str:
    return page('复印执不存在',
                f'<section id="receipt-not-found"><p id="rejection" class="notice">无此复印执 {escape(receipt_ref)}。</p>'
                '<p class="navigation"><a href="/reprint">返回印台首页查执</a></p></section>')
