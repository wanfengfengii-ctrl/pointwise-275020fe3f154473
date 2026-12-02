"""异地印台网页服务：``GET /reprint`` 为入口。

与校样台服务相互独立，使用印台自己的数据库连接工厂；只监听本机回环地址。
路由除 REPRINT.md 明定的 ``GET /reprint`` 与
``GET /reprint/receipts?receipt=...`` 外，还提供载单、核位与核交表单入口，
并保留若干同义路径与字段名，方便网页办理与回归核对。
"""
from collections.abc import Callable
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sqlite3
from urllib.parse import parse_qs, urlsplit

from press import fixture
from reprint import pages, press as press_service
from reprint.model import (POLICY_BOTH, POLICY_POST, POLICY_PRE,
                           ReceiptNotFound, RegistrationNotFound,
                           OrderNotFound, ReprintConflict)
from reprint.ticket import TicketError


_ROUTE_METHODS = {
    '/': 'GET',
    '/reprint': 'GET',
    '/reprint/': 'GET',
    '/reprint/orders': 'GET, POST',
    '/reprint/load': 'POST',
    '/reprint/load-order': 'POST',
    '/reprint/ticket': 'POST',
    '/reprint/register': 'POST',
    '/reprint/align': 'POST',
    '/reprint/register-position': 'POST',
    '/reprint/check': 'POST',
    '/reprint/submit': 'POST',
    '/reprint/accept': 'POST',
    '/reprint/receipts': 'GET, POST',
    '/reprint/receipt': 'GET',
    '/reprint/receipt-query': 'GET',
}
_MAX_BODY = 2 * 1024 * 1024

_POLICY_ALIASES = {
    'pre': POLICY_PRE, 'precheck': POLICY_PRE, 'pre-check': POLICY_PRE,
    'pre_press': POLICY_PRE, 'prepress': POLICY_PRE, '印前': POLICY_PRE,
    '印前核位': POLICY_PRE,
    'post': POLICY_POST, 'postcheck': POLICY_POST, 'post-check': POLICY_POST,
    'post_press': POLICY_POST, 'postpress': POLICY_POST, '印后': POLICY_POST,
    '印后点收': POLICY_POST,
    'both': POLICY_BOTH, 'auto': POLICY_BOTH, 'any': POLICY_BOTH,
}


def _first(fields: dict[str, list[str]], *names: str) -> str:
    for name in names:
        values = fields.get(name)
        if values:
            return values[0]
    return ''


def _policy_from_request(fields: dict[str, list[str]], configured: str) -> str:
    raw = _first(fields, 'policy', 'rule', 'mode').strip().lower()
    if not raw:
        return configured
    return _POLICY_ALIASES.get(raw, configured)


def _clamp_or_none(database: sqlite3.Connection):
    try:
        return fixture.read_clamp(database)
    except LookupError:
        return None


def _strips_for_tray(database: sqlite3.Connection):
    strips = []
    for number in fixture.tray(database):
        try:
            strips.append(fixture.read_strip(database, number))
        except LookupError:
            continue
    return tuple(strips)


def _home(database: sqlite3.Connection, policy: str, notice: str = '') -> str:
    return pages.render_press_home(
        policy=policy,
        orders=press_service.list_loaded_orders(database),
        receipts=press_service.list_receipts(database),
        clamp=_clamp_or_none(database), notice=notice)


def _console(database: sqlite3.Connection, order_ref: str, policy: str) -> tuple[int, str]:
    try:
        order = press_service.get_loaded_order(database, order_ref)
    except OrderNotFound as error:
        return HTTPStatus.NOT_FOUND, pages.render_press_not_found(str(error))
    return HTTPStatus.OK, pages.render_press_console(
        order=order, policy=policy, clamp=_clamp_or_none(database),
        impressions=fixture.impressions(database),
        strips=_strips_for_tray(database),
        registrations=press_service.list_registrations(database, order.order_id),
        receipts=press_service.receipts_for_order(database, order.order_id))


def _load(database: sqlite3.Connection, fields: dict[str, list[str]],
          policy: str) -> tuple[int, str]:
    ticket = _first(fields, 'ticket', 'ticket_json', 'payload', 'order_ticket',
                    'ticket_text', 'data')
    if not ticket:
        maybe_order = _first(fields, 'order', 'order_id', 'order_no')
        if maybe_order and ('{' in maybe_order or maybe_order.lstrip().startswith('ey')):
            ticket = maybe_order
    if not ticket:
        return HTTPStatus.BAD_REQUEST, pages.render_press_not_found(
            '请粘贴校样台领件页上的便携工单内容。')
    try:
        order, created = press_service.load_order_ticket(database, ticket)
    except TicketError as error:
        return HTTPStatus.BAD_REQUEST, pages.render_press_not_found(str(error))
    status = HTTPStatus.CREATED if created else HTTPStatus.OK
    body = pages.render_press_console(
        order=order, policy=policy, clamp=_clamp_or_none(database),
        impressions=fixture.impressions(database),
        strips=_strips_for_tray(database),
        registrations=press_service.list_registrations(database, order.order_id),
        receipts=press_service.receipts_for_order(database, order.order_id),
        notice=('工单已载入印台库。' if created
                else '工单已在本台库中，按固定内容继续办理。'))
    return status, body


def _register(database: sqlite3.Connection, fields: dict[str, list[str]],
              policy: str) -> tuple[int, str]:
    order_ref = _first(fields, 'order', 'order_id', 'order_no', 'order_ref')
    try:
        reg = press_service.register_position(database, order_ref)
        order = press_service.get_loaded_order(database, reg.order_id)
    except OrderNotFound as error:
        return HTTPStatus.NOT_FOUND, pages.render_press_not_found(str(error))
    except ReprintConflict as conflict:
        return HTTPStatus.CONFLICT, pages.render_check_conflict(conflict)
    return HTTPStatus.OK, pages.render_registration_result(
        order=order, reg=reg, policy=policy,
        impressions=fixture.impressions(database),
        registrations=press_service.list_registrations(database, order.order_id))


def _check(database: sqlite3.Connection, fields: dict[str, list[str]],
           policy: str) -> tuple[int, str]:
    order_ref = _first(fields, 'order', 'order_id', 'order_no', 'order_ref')
    impression_ref = _first(fields, 'impression', 'impression_no', 'impression_id',
                            'press_no', 'strike')
    strip_no = _first(fields, 'strip', 'strip_no', 'strip_number', 'strip_id',
                      'edge_strip', 'paper_strip', 'bar')
    registration_ref = _first(fields, 'registration', 'registration_no', 'reg',
                              'reg_id', 'check_no', 'clamp_check', 'registration_id')
    request_policy = _policy_from_request(fields, policy)
    try:
        receipt, reclaimed = press_service.submit_check(
            database, order_ref, impression_ref, strip_no=strip_no or None,
            registration_ref=registration_ref or None, mode=request_policy)
    except OrderNotFound as error:
        return HTTPStatus.NOT_FOUND, pages.render_press_not_found(str(error))
    except (ReceiptNotFound, RegistrationNotFound) as error:
        return HTTPStatus.NOT_FOUND, pages.render_press_not_found(str(error))
    except ReprintConflict as conflict:
        return HTTPStatus.CONFLICT, pages.render_check_conflict(conflict)
    except ValueError as error:
        return HTTPStatus.BAD_REQUEST, pages.render_press_not_found(str(error))
    order = press_service.get_loaded_order(database, receipt.order_id)
    status = HTTPStatus.OK if reclaimed else HTTPStatus.CREATED
    return status, pages.render_receipt_page(receipt, order, reclaimed=reclaimed)


def _receipt_query(database: sqlite3.Connection, fields: dict[str, list[str]]
                   ) -> tuple[int, str]:
    ref = _first(fields, 'receipt', 'receipt_id', 'receipt_no', 'id', 'receipt_ref')
    if not ref:
        return HTTPStatus.OK, _home(database, press_service.read_press_policy(database))
    try:
        receipt = press_service.read_receipt(database, ref)
    except ReceiptNotFound:
        return HTTPStatus.NOT_FOUND, pages.render_receipt_not_found(ref)
    try:
        order = press_service.get_loaded_order(database, receipt.order_id)
    except OrderNotFound:
        order = None
    return HTTPStatus.OK, pages.render_receipt_page(receipt, order)


def dispatch_press(database: sqlite3.Connection, method: str, path: str,
                   fields: dict[str, list[str]], policy: str
                   ) -> tuple[int, str]:
    methods = _ROUTE_METHODS.get(path)
    if methods is None:
        return HTTPStatus.NOT_FOUND, pages.render_press_not_found(
            '没有这个印台入口；印台入口是 GET /reprint。')
    if method not in methods.split(', '):
        return HTTPStatus.METHOD_NOT_ALLOWED, pages.render_press_not_found(
            '此入口不支持该请求方法。')

    if method == 'GET' and path in ('/', '/reprint', '/reprint/'):
        return HTTPStatus.OK, _home(database, policy)
    if path == '/reprint/orders':
        if method == 'GET':
            order_ref = _first(fields, 'order', 'order_id', 'order_no', 'id')
            if not order_ref:
                return HTTPStatus.OK, _home(database, policy)
            return _console(database, order_ref, policy)
        return _load(database, fields, policy)
    if path in ('/reprint/load', '/reprint/load-order', '/reprint/ticket'):
        return _load(database, fields, policy)
    if path in ('/reprint/register', '/reprint/align', '/reprint/register-position'):
        return _register(database, fields, policy)
    if path in ('/reprint/check', '/reprint/submit', '/reprint/accept'):
        return _check(database, fields, policy)
    if path == '/reprint/receipts':
        if method == 'GET':
            return _receipt_query(database, fields)
        return _check(database, fields, policy)
    if path in ('/reprint/receipt', '/reprint/receipt-query'):
        return _receipt_query(database, fields)
    raise RuntimeError('印台路由未配置。')


class PressRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def _handle(self) -> None:
        try:
            target = urlsplit(self.path)
            encoded = target.query
            if self.command == 'POST':
                if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                    self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                               pages.render_press_not_found('请使用印台网页表单。'))
                    return
                length = int(self.headers.get('Content-Length', '0') or '0')
                if length > _MAX_BODY:
                    self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                               pages.render_press_not_found('表单内容过大。'))
                    return
                encoded = self.rfile.read(length).decode('utf-8')
            fields = parse_qs(encoded, keep_blank_values=True, strict_parsing=True,
                             errors='strict', max_num_fields=64)
        except ValueError:
            self._send(HTTPStatus.BAD_REQUEST,
                       pages.render_press_not_found('表单或查询参数格式错误。'))
            return

        try:
            with closing(self.server.open_database()) as database:
                policy = getattr(self.server, 'policy', POLICY_BOTH)
                status, body = dispatch_press(database, self.command, target.path,
                                              fields, policy)
        except sqlite3.Error as error:
            self.log_error('Press database request failed: %s', error)
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            body = pages.render_press_not_found('印台库暂时无法办理，请按执号稍后查回。')
        self._send(status, body, _ROUTE_METHODS.get(target.path))

    def _send(self, status: int, body: str, allow: str | None = None) -> None:
        payload = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        if status == HTTPStatus.METHOD_NOT_ALLOWED and allow:
            self.send_header('Allow', allow)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:
        # 与校样台一致，保留默认访问日志到 stderr（测试输出中可见）。
        super().log_message(fmt, *args)


class _PressServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int],
                 open_database: Callable[[], sqlite3.Connection], policy: str):
        self.open_database = open_database
        self.policy = policy
        super().__init__(address, PressRequestHandler)


def make_press_server(open_database: Callable[[], sqlite3.Connection], port: int = 0,
                      policy: str = POLICY_BOTH) -> ThreadingHTTPServer:
    """在本机回环地址启动印台网页；启动时确保印台库表就绪。"""
    if policy not in (POLICY_PRE, POLICY_POST, POLICY_BOTH):
        raise ValueError('核位规则只能是 pre、post 或 both。')
    with closing(open_database()) as database:
        press_service.init_press_store(database, policy)
        press_service.set_press_policy(database, policy)
    return _PressServer(('127.0.0.1', port), open_database, policy)
