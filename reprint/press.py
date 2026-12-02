"""印台一侧：载单、印前核位、印后点收核交与复印执。

印台使用自己的 SQLite 库（与校样台库分离），并在同一库上调用
:mod:`press.fixture` 的装夹、实压与边条原始读数。物理事实只信夹具：
网页填写的方向文字不参与判定。

两类核位规则：

* ``pre`` 印前核位：核位记录只绑定本次装夹号；重装后旧记录失效（待核），
  核位判定错位的记录不得核交。
* ``post`` 印后点收：可以先压，核交只凭该印张该次实压的随纸边条号读数；
  边条缺失/无读数为待核，印张或边条串件、覆盖逐格不符为 409 且不发执。

同一实压凭原依据重复核交时复领同一复印执；执在印台重开后仍可按执号查回。
"""
import json
import sqlite3

from paper.records import transaction
from press import fixture
from reprint.geometry import coverage_matches_order, second_layer_cells
from reprint.model import (POLICY_BOTH, POLICY_POST, POLICY_PRE,
                           REGISTRATION_PREFIX, RECEIPT_PREFIX,
                           Registration, ReprintConflict, ReprintOrder,
                           ReprintReceipt, ReceiptNotFound,
                           RegistrationNotFound, OrderNotFound,
                           STATE_MISPLACED, STATE_MIXED, STATE_PENDING,
                           STATE_UNKNOWN, parse_impression_ref,
                           parse_receipt_ref)
from reprint.ticket import decode_ticket


def init_press_store(database: sqlite3.Connection, policy: str = POLICY_BOTH) -> None:
    """初始化印台库：夹具表 + 复印工单/核位/执表 + 本机规则。"""
    fixture.initialize(database)
    with transaction(database, write=True):
        database.execute('''
            CREATE TABLE IF NOT EXISTS reprint_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS reprint_orders (
                order_id TEXT PRIMARY KEY,
                order_no INTEGER NOT NULL,
                proof_id TEXT NOT NULL,
                paper_id TEXT NOT NULL,
                sheet TEXT NOT NULL,
                grid_rows INTEGER NOT NULL,
                grid_columns INTEGER NOT NULL,
                ticket TEXT NOT NULL,
                loaded_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS reprint_registrations (
                reg_no INTEGER PRIMARY KEY AUTOINCREMENT,
                reg_id TEXT NOT NULL UNIQUE,
                order_id TEXT NOT NULL REFERENCES reprint_orders(order_id),
                clamp_number INTEGER NOT NULL,
                clamp_sheet TEXT NOT NULL,
                mark TEXT NOT NULL CHECK (mark IN ('N', 'S')),
                expected_cells TEXT NOT NULL,
                actual_cells TEXT NOT NULL,
                verdict TEXT NOT NULL CHECK (verdict IN ('aligned', 'misplaced')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS reprint_receipts (
                receipt_no INTEGER PRIMARY KEY,
                receipt_id TEXT NOT NULL UNIQUE,
                order_id TEXT NOT NULL REFERENCES reprint_orders(order_id),
                proof_id TEXT NOT NULL,
                sheet TEXT NOT NULL,
                impression_no INTEGER NOT NULL,
                second_cells TEXT NOT NULL,
                sample_ids TEXT NOT NULL,
                colours TEXT NOT NULL,
                basis_kind TEXT NOT NULL CHECK (basis_kind IN ('registration', 'strip')),
                basis_ref TEXT NOT NULL,
                basis_mark TEXT,
                rule TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE (order_id, impression_no)
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS reprint_attempts (
                attempt_no INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT,
                impression_no INTEGER,
                basis_kind TEXT,
                basis_ref TEXT,
                state TEXT NOT NULL,
                reason TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        ''')
        database.execute('''
            INSERT OR IGNORE INTO reprint_meta (key, value) VALUES ('policy', ?)
        ''', (policy,))


def set_press_policy(database: sqlite3.Connection, policy: str) -> None:
    if policy not in (POLICY_PRE, POLICY_POST, POLICY_BOTH):
        raise ValueError('核位规则只能是 pre、post 或 both。')
    with transaction(database, write=True):
        database.execute('''
            INSERT INTO reprint_meta (key, value) VALUES ('policy', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        ''', (policy,))


def read_press_policy(database: sqlite3.Connection) -> str:
    row = database.execute("SELECT value FROM reprint_meta WHERE key = 'policy'").fetchone()
    return row[0] if row else POLICY_BOTH


# ---------------------------------------------------------------- 载单

def load_order_ticket(database: sqlite3.Connection, ticket_text: str
                      ) -> tuple[ReprintOrder, bool]:
    """把便携工单读入印台库；同工单号重复载单幂等。返回（工单，是否新载入）。"""
    order = decode_ticket(ticket_text)
    with transaction(database, write=True):
        existing = database.execute(
            'SELECT order_id FROM reprint_orders WHERE order_id = ?',
            (order.order_id,)).fetchone()
        if existing is not None:
            return order, False
        database.execute('''
            INSERT INTO reprint_orders
                (order_id, order_no, proof_id, paper_id, sheet,
                 grid_rows, grid_columns, ticket)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (order.order_id, order.number, order.proof_id, order.paper_id,
              order.sheet, order.shape.rows, order.shape.columns, order.ticket))
    return order, True


def _order_from_row(row: tuple) -> ReprintOrder:
    return decode_ticket(row[7])


def get_loaded_order(database: sqlite3.Connection, order_ref: str) -> ReprintOrder:
    from reprint.model import parse_order_ref
    number = parse_order_ref(order_ref)
    row = database.execute('''
        SELECT order_id, order_no, proof_id, paper_id, sheet,
               grid_rows, grid_columns, ticket
        FROM reprint_orders WHERE order_no = ? OR order_id = ?
    ''', (str(number), f'W-{number}')).fetchone()
    if row is None:
        raise OrderNotFound(f'印台库中没有工单 {order_ref}，请先在载单页载入工单。')
    return _order_from_row(row)


def list_loaded_orders(database: sqlite3.Connection) -> tuple[ReprintOrder, ...]:
    rows = database.execute('''
        SELECT order_id, order_no, proof_id, paper_id, sheet,
               grid_rows, grid_columns, ticket
        FROM reprint_orders ORDER BY order_no
    ''').fetchall()
    return tuple(_order_from_row(row) for row in rows)


# ---------------------------------------------------------------- 印前核位

def _record_attempt(database: sqlite3.Connection, *, order_id: str | None,
                    impression_no: int | None, basis_kind: str | None,
                    basis_ref: str | None, conflict: ReprintConflict) -> None:
    try:
        database.execute('''
            INSERT INTO reprint_attempts
                (order_id, impression_no, basis_kind, basis_ref, state, reason, message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (order_id, impression_no, basis_kind, basis_ref,
              conflict.state, conflict.reason, conflict.message))
    except sqlite3.Error:
        pass


def register_position(database: sqlite3.Connection, order_ref: str) -> Registration:
    """对当前本次装夹做印前核位，返回夹具读数与逐格判定。"""
    order = get_loaded_order(database, order_ref)
    try:
        clamp = fixture.read_clamp(database)
    except LookupError:
        raise ReprintConflict(
            STATE_PENDING, 'no-clamp',
            '印台尚未装夹，无法核位；请先换夹第二版印台后再核位。',
            order.order_id) from None
    if clamp.sheet != order.sheet:
        raise ReprintConflict(
            STATE_MIXED, 'clamp-sheet',
            f'当前夹号 {clamp.number} 装的是印张 {clamp.sheet}，'
            f'与工单 {order.order_id} 固定印张 {order.sheet} 不符（串件）。',
            order.order_id)
    actual = second_layer_cells(order.second.cells, order.shape, clamp.mark)
    aligned = coverage_matches_order(actual, order.second.cells)
    verdict = 'aligned' if aligned else 'misplaced'
    with transaction(database, write=True):
        cursor = database.execute('''
            INSERT INTO reprint_registrations
                (reg_id, order_id, clamp_number, clamp_sheet, mark,
                 expected_cells, actual_cells, verdict)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', ('', order.order_id, clamp.number, clamp.sheet, clamp.mark,
              json.dumps([list(c) for c in order.second.cells]),
              json.dumps([list(c) for c in actual]), verdict))
        number = cursor.lastrowid
        reg_id = f'{REGISTRATION_PREFIX}{number}'
        database.execute('UPDATE reprint_registrations SET reg_id = ? WHERE reg_no = ?',
                         (reg_id, number))
    return Registration(number, reg_id, order.order_id, clamp.number, clamp.sheet,
                        clamp.mark, tuple(order.second.cells), actual, verdict)


def list_registrations(database: sqlite3.Connection,
                       order_id: str) -> tuple[Registration, ...]:
    rows = database.execute('''
        SELECT reg_no, reg_id, order_id, clamp_number, clamp_sheet, mark,
               expected_cells, actual_cells, verdict
        FROM reprint_registrations WHERE order_id = ? ORDER BY reg_no
    ''', (order_id,)).fetchall()
    result = []
    for row in rows:
        (no, reg_id, oid, clamp_no, sheet, mark, expected, actual, verdict) = row
        result.append(Registration(
            no, reg_id, oid, clamp_no, sheet, mark,
            tuple(tuple(c) for c in json.loads(expected)),
            tuple(tuple(c) for c in json.loads(actual)), verdict))
    return tuple(result)


def get_registration(database: sqlite3.Connection, order_id: str,
                     ref: str) -> Registration:
    text = str(ref or '').strip()
    number = None
    if text.isdecimal():
        number = int(text)
    elif text[:2].upper() == REGISTRATION_PREFIX[:2]:
        tail = text[len(REGISTRATION_PREFIX):]
        if tail.isdecimal():
            number = int(tail)
    row = None
    if number is not None:
        row = database.execute('''
            SELECT reg_no, reg_id, order_id, clamp_number, clamp_sheet, mark,
                   expected_cells, actual_cells, verdict
            FROM reprint_registrations WHERE reg_no = ? AND order_id = ?
        ''', (str(number), order_id)).fetchone()
    if row is None:
        raise RegistrationNotFound(f'找不到核位记录 {ref}，请先对本次装夹核位。')
    return Registration(
        row[0], row[1], row[2], row[3], row[4], row[5],
        tuple(tuple(c) for c in json.loads(row[6])),
        tuple(tuple(c) for c in json.loads(row[7])), row[8])


# ---------------------------------------------------------------- 复印执

def _receipt_from_row(row: tuple) -> ReprintReceipt:
    return ReprintReceipt(
        number=row[0], receipt_id=row[1], order_id=row[2], proof_id=row[3],
        sheet=row[4], impression_no=row[5],
        second_cells=tuple(tuple(c) for c in json.loads(row[6])),
        sample_ids=tuple(json.loads(row[7])),
        colours=tuple(json.loads(row[8])),
        basis_kind=row[9], basis_ref=row[10], basis_mark=row[11], rule=row[12],
        created_at=row[13])


_RECEIPT_SELECT = '''
    SELECT receipt_no, receipt_id, order_id, proof_id, sheet, impression_no,
           second_cells, sample_ids, colours, basis_kind, basis_ref,
           basis_mark, rule, created_at
    FROM reprint_receipts
'''


def read_receipt(database: sqlite3.Connection, receipt_ref: str) -> ReprintReceipt:
    number = parse_receipt_ref(receipt_ref)
    row = database.execute(_RECEIPT_SELECT + ' WHERE receipt_no = ?',
                           (str(number),)).fetchone()
    if row is None:
        raise ReceiptNotFound(f'无此复印执 {receipt_ref}。')
    return _receipt_from_row(row)


def list_receipts(database: sqlite3.Connection) -> tuple[ReprintReceipt, ...]:
    rows = database.execute(_RECEIPT_SELECT + ' ORDER BY receipt_no').fetchall()
    return tuple(_receipt_from_row(row) for row in rows)


def receipts_for_order(database: sqlite3.Connection,
                       order_id: str) -> tuple[ReprintReceipt, ...]:
    rows = database.execute(
        _RECEIPT_SELECT + ' WHERE order_id = ? ORDER BY receipt_no',
        (order_id,)).fetchall()
    return tuple(_receipt_from_row(row) for row in rows)


def _find_impression(database: sqlite3.Connection, ref: str):
    number = parse_impression_ref(ref)
    for impression in fixture.impressions(database):
        if impression.number == number:
            return impression
    raise ReprintConflict(
        STATE_UNKNOWN, 'impression-unknown',
        f'夹具原始实压中没有第 {number} 号实压，无法核交。')


def _receipt_for_impression(database: sqlite3.Connection, order_id: str,
                            impression_no: int) -> ReprintReceipt | None:
    row = database.execute(_RECEIPT_SELECT + ' WHERE order_id = ? AND impression_no = ?',
                           (order_id, str(impression_no))).fetchone()
    return _receipt_from_row(row) if row else None


def _receipt_for_basis(database: sqlite3.Connection, basis_kind: str,
                       basis_ref: str) -> ReprintReceipt | None:
    row = database.execute(
        _RECEIPT_SELECT + ' WHERE basis_kind = ? AND basis_ref = ?',
        (basis_kind, basis_ref)).fetchone()
    return _receipt_from_row(row) if row else None


def _save_receipt(database: sqlite3.Connection, order: ReprintOrder,
                  impression_no: int, second_cells, *, basis_kind: str,
                  basis_ref: str, basis_mark: str | None,
                  rule: str) -> ReprintReceipt:
    sample_ids = [stroke.sample_id for stroke in order.strokes]
    colours = [stroke.colour for stroke in order.strokes]
    with transaction(database, write=True):
        cursor = database.execute('''
            INSERT INTO reprint_receipts
                (receipt_id, order_id, proof_id, sheet, impression_no,
                 second_cells, sample_ids, colours, basis_kind, basis_ref,
                 basis_mark, rule)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', ('', order.order_id, order.proof_id, order.sheet, impression_no,
              json.dumps([list(c) for c in second_cells]),
              json.dumps(sample_ids), json.dumps(colours),
              basis_kind, basis_ref, basis_mark, rule))
        number = cursor.lastrowid
        receipt_id = f'{RECEIPT_PREFIX}{number}'
        database.execute('UPDATE reprint_receipts SET receipt_id = ? WHERE receipt_no = ?',
                         (receipt_id, number))
    return read_receipt(database, receipt_id)


# ---------------------------------------------------------------- 核交

def submit_check(database: sqlite3.Connection, order_ref: str,
                 impression_ref: str, *, strip_no: str | None = None,
                 registration_ref: str | None = None,
                 mode: str = POLICY_BOTH) -> tuple[ReprintReceipt, bool]:
    """一次核交对应一次指定的第二版实压。

    返回 ``(复印执, 是否复领原执)``。任何核验失败抛 :class:`ReprintConflict`
    （HTTP 409，不发执）。
    """
    order = get_loaded_order(database, order_ref)
    impression = _find_impression(database, impression_ref)

    strip_text = (strip_no or '').strip()
    reg_text = (registration_ref or '').strip()
    if strip_text:
        basis_kind = 'strip'
    elif reg_text:
        basis_kind = 'registration'
    else:
        conflict = ReprintConflict(
            STATE_PENDING, 'basis-missing',
            '核交必须指定采用的核位依据：印后点收填写该次实压的随纸边条号，'
            '印前核位选择本次装夹的核位记录。', order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind=None,
                        basis_ref=None, conflict=conflict)
        raise conflict

    if mode == POLICY_PRE and basis_kind != 'registration':
        raise ValueError('本印台采用印前核位规则：请先对本次装夹核位，再凭核位记录核交。')
    if mode == POLICY_POST and basis_kind != 'strip':
        raise ValueError('本印台采用印后点收规则：请凭该印张该次实压的随纸边条号点收。')

    existing = _receipt_for_impression(database, order.order_id, impression.number)

    if basis_kind == 'strip':
        return _submit_with_strip(database, order, impression, strip_text, existing)
    return _submit_with_registration(database, order, impression, reg_text, existing)


def _reclaim(existing: ReprintReceipt, *, basis_kind: str, basis_ref: str
             ) -> tuple[ReprintReceipt, bool]:
    if existing.basis_kind == basis_kind and existing.basis_ref == basis_ref:
        return existing, True
    conflict = ReprintConflict(
        STATE_MIXED, 'impression-reused-different-basis',
        f'实压 {existing.impression_no} 已凭原依据 {existing.basis_ref} 签发复印执 '
        f'{existing.receipt_id}；同一实压只能凭原依据复领原执，不能换依据发新执。',
        existing.order_id)
    raise conflict


def _submit_with_strip(database, order: ReprintOrder, impression, strip_text: str,
                       existing: ReprintReceipt | None) -> tuple[ReprintReceipt, bool]:
    if existing is not None:
        return _reclaim(existing, basis_kind='strip', basis_ref=strip_text)

    try:
        strip = fixture.read_strip(database, strip_text)
    except LookupError:
        conflict = ReprintConflict(
            STATE_PENDING, 'basis-unknown',
            f'夹具读不到边条 {strip_text} 的原始读数：依据未知。'
            '边条可能迟到或拿错，请以实际交来的随纸边条号重新点收（待核）。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind='strip',
                        basis_ref=strip_text, conflict=conflict)
        raise conflict from None

    if impression.sheet != order.sheet or strip.sheet != order.sheet:
        conflict = ReprintConflict(
            STATE_MIXED, 'sheet-mix',
            f'串件：工单 {order.order_id} 固定印张为 {order.sheet}，'
            f'指定实压 {impression.number} 属于 {impression.sheet}，'
            f'边条 {strip.number} 属于 {strip.sheet}；'
            '不同印张的实压或边条不能为当前实压发执。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind='strip',
                        basis_ref=strip_text, conflict=conflict)
        raise conflict

    adopted = _receipt_for_basis(database, 'strip', strip.number)
    if adopted is not None and adopted.impression_no != impression.number:
        conflict = ReprintConflict(
            STATE_MIXED, 'strip-adopted-other-impression',
            f'串件：边条 {strip.number} 已作为实压 {adopted.impression_no} '
            f'的随纸依据签发 {adopted.receipt_id}；同一张纸上另一笔实压的边条'
            '不能为当前实压发执。', order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind='strip',
                        basis_ref=strip_text, conflict=conflict)
        raise conflict

    if strip.label is not None and impression.label is not None \
            and strip.label != impression.label:
        conflict = ReprintConflict(
            STATE_MIXED, 'label-mismatch',
            f'串件：边条 {strip.number} 的条记 {strip.label!r} 与指定实压 '
            f'{impression.number} 的条记 {impression.label!r} 不一致。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind='strip',
                        basis_ref=strip_text, conflict=conflict)
        raise conflict

    actual = second_layer_cells(order.second.cells, order.shape, strip.mark)
    if not coverage_matches_order(actual, order.second.cells):
        expected_text = ';'.join(f'{r},{c}' for r, c in order.second.cells)
        actual_text = ';'.join(f'{r},{c}' for r, c in actual)
        conflict = ReprintConflict(
            STATE_MISPLACED, 'orientation',
            f'实压 {impression.number} 的随纸边条 {strip.number} 留下装向标 '
            f'{strip.mark}，第二层实际覆盖 {actual_text}，'
            f'与工单第二版固定格范围 {expected_text} 不逐格相符（实压错位），拒发复印执。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number, basis_kind='strip',
                        basis_ref=strip_text, conflict=conflict)
        raise conflict

    receipt = _save_receipt(
        database, order, impression.number, actual,
        basis_kind='strip', basis_ref=strip.number, basis_mark=strip.mark,
        rule='印后点收')
    return receipt, False


def _submit_with_registration(database, order: ReprintOrder, impression,
                             reg_text: str,
                             existing: ReprintReceipt | None
                             ) -> tuple[ReprintReceipt, bool]:
    registration = get_registration(database, order.order_id, reg_text)

    if existing is not None:
        return _reclaim(existing, basis_kind='registration',
                        basis_ref=registration.reg_id)

    try:
        clamp = fixture.read_clamp(database)
    except LookupError:
        conflict = ReprintConflict(
            STATE_PENDING, 'no-clamp',
            '印台当前没有装夹读数，印前核位依据已无法对应本次装夹，请重新装夹核位。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number,
                        basis_kind='registration', basis_ref=registration.reg_id,
                        conflict=conflict)
        raise conflict from None

    if clamp.number != registration.clamp_number:
        conflict = ReprintConflict(
            STATE_PENDING, 'registration-stale',
            f'待核：核位记录 {registration.reg_id} 对应夹号 '
            f'{registration.clamp_number}（装向 {registration.mark}），'
            f'当前本次装夹已是夹号 {clamp.number}（装向 {clamp.mark}）。'
            '重装后必须重新核位；未重核的旧页不得下压核交。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number,
                        basis_kind='registration', basis_ref=registration.reg_id,
                        conflict=conflict)
        raise conflict

    if clamp.sheet != order.sheet or impression.sheet != order.sheet:
        conflict = ReprintConflict(
            STATE_MIXED, 'sheet-mix',
            f'串件：工单固定印张 {order.sheet}，当前夹 {clamp.sheet} 与'
            f'指定实压 {impression.number}（{impression.sheet}）不一致。',
            order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number,
                        basis_kind='registration', basis_ref=registration.reg_id,
                        conflict=conflict)
        raise conflict

    if registration.verdict == 'misplaced' or not coverage_matches_order(
            registration.actual_cells, order.second.cells):
        expected_text = ';'.join(f'{r},{c}' for r, c in order.second.cells)
        actual_text = ';'.join(f'{r},{c}' for r, c in registration.actual_cells)
        conflict = ReprintConflict(
            STATE_MISPLACED, 'registration-misplaced',
            f'核位记录 {registration.reg_id} 已判定本次装夹（夹号 '
            f'{registration.clamp_number}，装向 {registration.mark}）第二层覆盖 '
            f'{actual_text}，与固定格范围 {expected_text} 不符；'
            '已知错位不得下压，拒发复印执。', order.order_id)
        _record_attempt(database, order_id=order.order_id,
                        impression_no=impression.number,
                        basis_kind='registration', basis_ref=registration.reg_id,
                        conflict=conflict)
        raise conflict

    receipt = _save_receipt(
        database, order, impression.number, registration.actual_cells,
        basis_kind='registration', basis_ref=registration.reg_id,
        basis_mark=registration.mark, rule='印前核位')
    return receipt, False
