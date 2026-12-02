"""校样台一侧：为恰有两笔实涂的清样签发单张复印工单。

工单保存在持有清样的校样台库中；领件页同时给出可带到印台库的自包含工单。
"""
import sqlite3

from paper.catalog import get_paper
from paper.records import transaction
from proof.archive import ProofNotFound, read_issued_proof
from reprint.model import (BASE_ROLE, SECOND_ROLE, OrderNotFound,
                           ReprintNotEligible, ReprintOrder, ReprintStroke,
                           parse_number_ref, validate_sheet)
from reprint.ticket import encode_ticket


def init_reprint_order_store(database: sqlite3.Connection) -> None:
    database.execute('''
        CREATE TABLE IF NOT EXISTS reprint_orders (
            order_no INTEGER PRIMARY KEY,
            order_id TEXT NOT NULL UNIQUE,
            proof_no INTEGER NOT NULL,
            proof_id TEXT NOT NULL,
            paper_id TEXT NOT NULL,
            sheet TEXT NOT NULL,
            grid_rows INTEGER NOT NULL,
            grid_columns INTEGER NOT NULL,
            ticket TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    ''')


def _strokes_from_proof(proof) -> tuple[ReprintStroke, ...]:
    if len(proof.origins) != 2:
        raise ReprintNotEligible(
            f'清样 {proof.proof_id} 按应用顺序有 {len(proof.origins)} 笔实涂；'
            '单张复印工单只签发给恰有两笔实涂的清样。'
        )
    strokes = []
    for index, origin in enumerate(proof.origins):
        role = BASE_ROLE if index == 0 else SECOND_ROLE
        strokes.append(ReprintStroke(
            seq=index + 1, role=role, sample_id=origin.sample_id,
            colour=origin.colour, cells=tuple(origin.cells),
            receipt=origin.receipt,
        ))
    return tuple(strokes)


def issue_reprint_order(database: sqlite3.Connection, proof_ref: str,
                         sheet: str) -> ReprintOrder:
    """从已签清样签发工单；清样不存在返回 404 类，笔数不符抛 409 类。"""
    proof_number = parse_number_ref(proof_ref, 'Q-')
    sheet_id = validate_sheet(sheet)
    proof = read_issued_proof(database, proof_number)  # ProofNotFound -> 404
    strokes = _strokes_from_proof(proof)
    paper = get_paper(database, proof.paper_id)

    with transaction(database, write=True):
        cursor = database.execute('''
            INSERT INTO reprint_orders
                (order_id, proof_no, proof_id, paper_id, sheet,
                 grid_rows, grid_columns, ticket)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (f'W-0', proof.number, proof.proof_id, proof.paper_id, sheet_id,
              paper.shape.rows, paper.shape.columns, ''))
        number = cursor.lastrowid
        order_id = f'W-{number}'
        order = ReprintOrder(
            number=number, order_id=order_id, proof_number=proof.number,
            proof_id=proof.proof_id, paper_id=proof.paper_id, sheet=sheet_id,
            shape=paper.shape, strokes=strokes, ticket='')
        ticket = encode_ticket(order)
        database.execute('''
            UPDATE reprint_orders SET order_id = ?, ticket = ? WHERE order_no = ?
        ''', (order_id, ticket, number))
    return ReprintOrder(
        number=number, order_id=order_id, proof_number=proof.number,
        proof_id=proof.proof_id, paper_id=proof.paper_id, sheet=sheet_id,
        shape=paper.shape, strokes=strokes, ticket=ticket,
    )


def _order_from_row(row: tuple) -> ReprintOrder:
    from reprint.ticket import decode_ticket
    order_no, order_id, proof_no, proof_id, paper_id, sheet, rows, columns, ticket = row
    order = decode_ticket(ticket)
    # 以库内固定列为准，避免工单文本被改动后与登记不一致。
    return ReprintOrder(
        number=order_no, order_id=order_id, proof_number=proof_no,
        proof_id=proof_id, paper_id=paper_id, sheet=sheet,
        shape=order.shape, strokes=order.strokes, ticket=ticket)


def read_reprint_order(database: sqlite3.Connection, order_ref: str) -> ReprintOrder:
    from reprint.model import parse_order_ref
    number = parse_order_ref(order_ref)
    row = database.execute('''
        SELECT order_no, order_id, proof_no, proof_id, paper_id, sheet,
               grid_rows, grid_columns, ticket
        FROM reprint_orders WHERE order_no = ?
    ''', (str(number),)).fetchone()
    if row is None:
        raise OrderNotFound(f'无此复印工单 W-{number}。')
    return _order_from_row(row)


def list_reprint_orders(database: sqlite3.Connection) -> tuple[ReprintOrder, ...]:
    rows = database.execute('''
        SELECT order_no, order_id, proof_no, proof_id, paper_id, sheet,
               grid_rows, grid_columns, ticket
        FROM reprint_orders ORDER BY order_no
    ''').fetchall()
    return tuple(_order_from_row(row) for row in rows)
