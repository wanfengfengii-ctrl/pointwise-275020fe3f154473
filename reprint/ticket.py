"""便携复印工单的编码与解码。

工单页面把自包含 JSON 放进只读文本与 ``data-ticket`` 属性；印台载单时粘贴
或读入该文本即可，不需要回连签发清样的校样台数据库。
"""
import base64
import binascii
import json

from colour.palette import get_colour
from paper.grid import GridShape
from reprint.model import ReprintOrder, ReprintStroke

TICKET_KIND = 'pointwise-reprint-order'
TICKET_VERSION = 1


class TicketError(ValueError):
    pass


def encode_ticket(order: ReprintOrder) -> str:
    payload = {
        'v': TICKET_VERSION,
        'kind': TICKET_KIND,
        'order': order.order_id,
        'order_no': order.number,
        'proof': order.proof_id,
        'proof_no': order.proof_number,
        'paper': order.paper_id,
        'sheet': order.sheet,
        'rows': order.shape.rows,
        'columns': order.shape.columns,
        'strokes': [
            {
                'seq': stroke.seq,
                'role': stroke.role,
                'sample': stroke.sample_id,
                'colour': stroke.colour,
                'receipt': stroke.receipt,
                'cells': [[row, column] for row, column in stroke.cells],
            }
            for stroke in order.strokes
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def _loads_lenient(text: str) -> dict:
    raw = text.strip()
    if not raw:
        raise TicketError('工单内容为空，请先在校样台领件页复制工单。')
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            padded = raw + '=' * (-len(raw) % 4)
            decoded = base64.urlsafe_b64decode(padded.encode('ascii'))
            data = json.loads(decoded.decode('utf-8'))
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise TicketError('工单内容不是有效的复印工单。') from None
    if not isinstance(data, dict):
        raise TicketError('工单内容必须是工单对象。')
    return data


def decode_ticket(text: str) -> ReprintOrder:
    """校验便携工单并重建 :class:`ReprintOrder`。"""
    data = _loads_lenient(text)
    if data.get('kind') != TICKET_KIND:
        raise TicketError('这不是复印工单，请粘贴清样页签发的工单内容。')
    if data.get('v') != TICKET_VERSION:
        raise TicketError('工单版本不受支持。')

    def require_str(key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise TicketError(f'工单缺少有效字段 {key}。')
        return value.strip()

    order_id = require_str('order')
    proof_id = require_str('proof')
    paper_id = require_str('paper')
    sheet = require_str('sheet')
    try:
        rows = int(data['rows'])
        columns = int(data['columns'])
    except (KeyError, TypeError, ValueError):
        raise TicketError('工单尺寸无效。') from None
    if type(rows) is not int or type(columns) is not int or rows < 1 or columns < 1:
        raise TicketError('工单尺寸必须是正整数行列数。')
    shape = GridShape(rows, columns)

    raw_strokes = data.get('strokes')
    if not isinstance(raw_strokes, list) or len(raw_strokes) != 2:
        raise TicketError('复印工单必须固定恰有两笔实涂。')

    strokes: list[ReprintStroke] = []
    for index, item in enumerate(raw_strokes):
        if not isinstance(item, dict):
            raise TicketError('工单的实涂条目无效。')
        sample_id = item.get('sample')
        colour = item.get('colour')
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise TicketError('工单缺少两笔实涂的原号。')
        if not isinstance(colour, str):
            raise TicketError('工单缺少色号。')
        try:
            get_colour(colour)
        except ValueError:
            raise TicketError(f'工单色号 {colour} 未知。') from None
        raw_cells = item.get('cells')
        if not isinstance(raw_cells, list) or not raw_cells:
            raise TicketError(f'实涂 {sample_id} 缺少格范围。')
        cells = []
        for cell in raw_cells:
            if (not isinstance(cell, (list, tuple)) or len(cell) != 2
                    or type(cell[0]) is not int or type(cell[1]) is not int
                    or not (1 <= cell[0] <= rows and 1 <= cell[1] <= columns)):
                raise TicketError(f'实涂 {sample_id} 的格坐标超出 {rows}×{columns} 尺寸。')
            cells.append((cell[0], cell[1]))
        role = item.get('role') or ('base' if index == 0 else 'second')
        if role not in ('base', 'second'):
            role = 'base' if index == 0 else 'second'
        receipt = item.get('receipt')
        if receipt is not None and not isinstance(receipt, str):
            receipt = None
        strokes.append(ReprintStroke(
            seq=int(item.get('seq', index + 1)) if isinstance(item.get('seq'), int) else index + 1,
            role=role, sample_id=sample_id.strip(), colour=colour,
            cells=tuple(sorted(set(cells))), receipt=receipt))

    order_no = data.get('order_no')
    if not isinstance(order_no, int) or order_no < 1:
        digits = ''.join(ch for ch in order_id if ch.isdigit())
        order_no = int(digits or 0)
    proof_no = data.get('proof_no')
    if not isinstance(proof_no, int) or proof_no < 1:
        digits = ''.join(ch for ch in proof_id if ch.isdigit())
        proof_no = int(digits or 0)

    return ReprintOrder(
        number=order_no, order_id=order_id, proof_number=proof_no,
        proof_id=proof_id, paper_id=paper_id, sheet=sheet, shape=shape,
        strokes=tuple(strokes), ticket=text.strip() if isinstance(text, str) else text,
    )
