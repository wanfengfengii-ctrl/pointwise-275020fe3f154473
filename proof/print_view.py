from html import escape

from desk.result_page import cell_list, cell_text, hidden, page, render_rejection, swatch, url_for
from proof.archive import IssuedProof


def render_print_proof(proof: IssuedProof) -> str:
    workspace = escape(url_for('/workspace', paper=proof.paper_id))
    original = escape(url_for('/proofs', proof=proof.proof_id))
    rows = []
    for entry in proof.colours:
        coordinate = cell_text(entry.cell)
        rows.append(f'<tr data-cell="{coordinate}" data-colour="{escape(entry.colour)}">'
                    f'<td>{coordinate}</td><td>{swatch(entry.colour)}</td></tr>')
    painted = {entry.cell for entry in proof.colours}
    blank = tuple(cell for cell in proof.paintable if cell not in painted)
    origins = []
    for item in proof.origins:
        sample_url = escape(url_for('/samples', sample=item.sample_id))
        origins.append(
            f'<li data-origin="{item.sample_id}" data-order="{item.order}" '
            f'data-colour="{escape(item.colour)}" data-receipt="{escape(item.receipt)}">'
            f'<a href="{sample_url}">{item.sample_id}</a> · 回执 {escape(item.receipt)} · '
            f'起格 {cell_text(item.start)} · {swatch(item.colour)}'
            f'{cell_list(item.cells, "origin-" + item.sample_id + "-cells")}</li>'
        )
    blank_text = cell_list(blank, 'blank-cells') if blank else '<p id="blank-cells">无留白。</p>'
    stroke_count = len(proof.origins)
    eligible = stroke_count == 2
    eligibility_text = (
        '本清样恰有两笔实涂，可签发单张复印工单：工单固定印张号、尺寸，'
        '以及两笔实涂的原号、色号与格范围；印台据此按固定底印办理第二版。'
        if eligible else
        f'本清样按应用顺序有 {stroke_count} 笔实涂，复印工单只签发给恰有两笔实涂的清样；'
        '提交签发将返回 409 且不发工单。'
    )
    reprint_form = (
        f'<section id="issue-reprint-order" data-two-strokes="{str(eligible).lower()}" '
        f'data-stroke-count="{stroke_count}">'
        '<h2>签发异地复印工单</h2>'
        f'<p id="reprint-eligibility">{escape(eligibility_text)}</p>'
        '<form id="reprint-order-form" action="/reprint/orders" method="post">'
        f'{hidden("proof", proof.proof_id)}'
        '<label>实际印张号<input name="sheet" required maxlength="120" '
        'placeholder="如 paper-4"></label>'
        '<button>签发单张复印工单</button></form></section>'
    )
    return page(f'清样 {proof.proof_id}', (
        f'<section id="proof-result" data-proof="{proof.proof_id}" data-paper="{escape(proof.paper_id)}">'
        f'<p>纸样 {escape(proof.paper_id)}</p><h2>最终格色</h2>'
        '<table id="proof-colours"><thead><tr><th scope="col">格（行,列）</th>'
        f'<th scope="col">色号</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
        f'<h2>留白格</h2>{blank_text}<h2>实涂出处（按应用序）</h2>'
        f'<ol id="proof-origins">{"".join(origins)}</ol></section>'
        f'{reprint_form}'
        f'<p class="navigation"><a href="{original}">按清样号复领</a> · '
        f'<a href="{workspace}">返回工作台</a></p>'
    ))


def render_proof_not_found(number: int) -> str:
    return render_rejection(f'无此清样 Q-{number}。')
