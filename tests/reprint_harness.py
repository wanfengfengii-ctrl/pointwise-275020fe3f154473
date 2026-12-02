"""复印工单端到端演练共用的脚手架：真实环回 HTTP + 独立校样台/印台库 + 夹具。

不匹配 ``test*.py`` 发现规则，仅被 ``tests.test_reprint_workflow`` 与
``tests.reprint_demo`` 导入。
"""
import json
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from desk.runtime import connect_database, initialize_database
from desk.server import make_server as make_workshop_server
from press import fixture
from reprint.server import make_press_server
from tests import Browser, SAMPLES


INPUTS = json.loads((SAMPLES / 'reprint-inputs.json').read_text(encoding='utf-8'))


class ReprintHarness:
    def __init__(self, policy='both', case='asymmetric'):
        self._tmp = TemporaryDirectory(prefix='reprint-task-')
        self.root = Path(self._tmp.name)
        self.case_name = case
        self.case = INPUTS['cases'][case]
        self.policy = policy
        self.ws_db_path = self.root / 'workshop.sqlite3'
        self.press_db_path = self.root / 'press.sqlite3'
        self.ws_server = None
        self.ws_thread = None
        self.ws_browser = None
        self.press_server = None
        self.press_thread = None
        self.press_browser = None
        self.press_db = None
        self.ticket = None
        self.order_page = None
        self.order_attrs = None
        self.order_id = None
        self.proof_id = None
        self.base_sample = None
        self.second_sample = None

    # ------------------------------------------------------------ 校样台
    def start_workshop_and_issue(self):
        with closing(connect_database(self.ws_db_path)) as database:
            initialize_database(database)
        self.ws_server = make_workshop_server(
            partial(connect_database, self.ws_db_path), port=0)
        self.ws_thread = Thread(target=self.ws_server.serve_forever,
                                kwargs={'poll_interval': 0.02}, daemon=True)
        self.ws_thread.start()
        self.ws_browser = Browser(self.ws_server.server_address)
        self._prepare_case()
        return self.order_page

    def _prepare_case(self):
        data = INPUTS
        paper = data['paper']
        paintable = ';'.join(f'{row},{column}' for row, column in data['paintable'])
        registered = self.ws_browser.request('/papers', dict(
            paper=paper, rows=data['rows'], columns=data['columns'], paintable=paintable))
        assert registered.status == 201, registered.source

        base = data['base']
        start = f'{base["start"][0]},{base["start"][1]}'
        preview = self.ws_browser.request('/previews', dict(
            paper=paper, start=start, colour=base['colour']))
        assert preview.status == 200, preview.source
        applied = self.ws_browser.confirm(preview)
        assert applied.status == 201, applied.source
        self.base_sample = applied.one('sample-result').attrs['data-sample']

        for first, second in self.case['guides']:
            edited = self.ws_browser.request('/guides', dict(
                paper=paper, action='add',
                first=f'{first[0]},{first[1]}', second=f'{second[0]},{second[1]}'))
            assert edited.status == 200, edited.source

        second = self.case['second']
        start2 = f'{second["start"][0]},{second["start"][1]}'
        preview2 = self.ws_browser.request('/previews', dict(
            paper=paper, start=start2, colour=second['colour']))
        assert preview2.status == 200, preview2.source
        applied2 = self.ws_browser.confirm(preview2)
        assert applied2.status == 201, applied2.source
        self.second_sample = applied2.one('sample-result').attrs['data-sample']

        proof = self.ws_browser.request('/proofs', {'paper': paper})
        assert proof.status == 201, proof.source
        self.proof_id = proof.one('proof-result').attrs['data-proof']

        order = self.ws_browser.request('/reprint/orders', dict(
            proof=self.proof_id, sheet=self.case['sheet']))
        assert order.status == 201, order.source
        self.order_page = order
        self.order_attrs = order.one('reprint-order').attrs
        self.order_id = self.order_attrs['data-order']
        self.ticket = self.order_attrs['data-ticket']

    def workshop_browser(self) -> Browser:
        return self.ws_browser

    def stop_workshop(self):
        if self.ws_server is not None:
            self.ws_server.shutdown()
            self.ws_thread.join()
            self.ws_server.server_close()
            self.ws_server = None
            self.ws_thread = None
            self.ws_browser = None

    # ------------------------------------------------------------ 印台
    def start_press(self, policy=None):
        policy = policy or self.policy
        if self.press_db is None:
            self.press_db = connect_database(self.press_db_path)
        self.press_server = make_press_server(
            partial(connect_database, self.press_db_path), 0, policy)
        self.press_thread = Thread(target=self.press_server.serve_forever,
                                    kwargs={'poll_interval': 0.02}, daemon=True)
        self.press_thread.start()
        self.press_browser = Browser(self.press_server.server_address)
        loaded = self.press_browser.request('/reprint/load', {'ticket': self.ticket})
        assert loaded.status in (200, 201), loaded.source
        return loaded

    def restart_press(self, policy=None):
        self.stop_press()
        return self.start_press(policy)

    def stop_press(self):
        if self.press_server is not None:
            self.press_server.shutdown()
            self.press_thread.join()
            self.press_server.server_close()
            self.press_server = None
            self.press_thread = None
            self.press_browser = None
        if self.press_db is not None:
            self.press_db.close()
            self.press_db = None

    def close(self):
        self.stop_press()
        self.stop_workshop()
        self._tmp.cleanup()

    # ------------------------------------------------------------ 夹具原始动作
    def mount(self, mark, sheet=None):
        return fixture.mount(self.press_db,
                             sheet if sheet is not None else self.case['sheet'], mark)

    def strike(self, label=None):
        return fixture.strike(self.press_db, label)

    def tray_strips(self):
        return [fixture.read_strip(self.press_db, number)
                for number in fixture.tray(self.press_db)]

    def strip_for(self, *, mark=None, sheet=None):
        for strip in self.tray_strips():
            if (mark is None or strip.mark == mark) and \
               (sheet is None or strip.sheet == sheet):
                return strip
        raise AssertionError(f'找不到边条 mark={mark} sheet={sheet}')

    def impression_numbers(self):
        return [item.number for item in fixture.impressions(self.press_db)]

    # ------------------------------------------------------------ 印台网页动作
    def home(self):
        return self.press_browser.request('/reprint')

    def console(self, order=None):
        path = '/reprint/orders?' + urlencode({'order': order or self.order_id})
        return self.press_browser.request(path)

    def register(self, order=None):
        return self.press_browser.request(
            '/reprint/register', {'order': order or self.order_id})

    def check(self, impression, *, strip=None, registration=None, order=None):
        data = {'order': order or self.order_id, 'impression': str(impression)}
        if strip is not None:
            data['strip'] = strip
        if registration is not None:
            data['registration'] = registration
        return self.press_browser.request('/reprint/check', data)

    def receipt(self, ref):
        return self.press_browser.request(
            '/reprint/receipts?' + urlencode({'receipt': ref}))

    def press_row_count(self, table: str) -> int:
        return self.press_db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
