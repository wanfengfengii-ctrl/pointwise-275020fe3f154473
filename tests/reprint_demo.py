"""复印工单业务演示：在临时库与环回 HTTP 服务上重放 REPRINT.md 的全部样例。

运行::

    python3 -B -m tests.reprint_demo

演示结束打印若干 ``POINTWISE_SCENARIO`` JSON 行（与 tests.test_day 同约定），
并以退出码报告实际办理是否与期望一致。校样台与印台使用各自的数据库和端口，
asymmetric 的印后分支会在校样台服务停机后继续办理。
"""
import json
import sys

from tests.reprint_harness import INPUTS, ReprintHarness


def _scenario(case_id, input_payload, expected, actual, code_paths, oracle):
    record = {
        'case_id': case_id,
        'input': input_payload,
        'expected': expected,
        'actual': actual,
        'code_paths': code_paths,
        'oracle': oracle,
    }
    print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False), flush=True)
    return record


def demo_asymmetric_post() -> bool:
    h = ReprintHarness(policy='post', case='asymmetric')
    ok = True
    try:
        order_page = h.start_workshop_and_issue()
        order_attrs = order_page.one('reprint-order').attrs
        loaded = h.start_press()
        load_status = loaded.status
        h.stop_workshop()  # 校样台停机，印台凭便携工单继续

        h.mount('N')
        imp_n = h.strike('asym-post-normal')
        strip_n = h.strip_for(mark='N', sheet='paper-4')
        accepted = h.check(imp_n.number, strip=strip_n.number)
        rc = accepted.one('receipt-result').attrs if accepted.status == 201 else {}

        h.mount('S')
        imp_s = h.strike('asym-post-reverse')
        strip_s = h.strip_for(mark='S', sheet='paper-4')
        misplaced = h.check(imp_s.number, strip=strip_s.number)
        mis_attrs = misplaced.one('check-conflict').attrs if misplaced.status == 409 else {}

        same_sheet = h.check(imp_s.number, strip=strip_n.number)
        same_attrs = same_sheet.one('check-conflict').attrs if same_sheet.status == 409 else {}

        h.mount('N', sheet=INPUTS['foreign_sheet'])
        imp_f = h.strike('foreign')
        strip_f = h.strip_for(sheet=INPUTS['foreign_sheet'])
        foreign = h.check(imp_s.number, strip=strip_f.number)
        foreign_attrs = foreign.one('check-conflict').attrs if foreign.status == 409 else {}

        missing = h.check(imp_s.number, strip='')
        missing_attrs = missing.one('check-conflict').attrs if missing.status == 409 else {}

        reclaimed = h.check(imp_n.number, strip=strip_n.number)
        reclaim_attrs = reclaimed.one('receipt-result').attrs if reclaimed.status == 200 else {}

        h.restart_press('post')
        queried = h.receipt('RC-1')
        query_attrs = queried.one('receipt-result').attrs if queried.status == 200 else {}

        actual = {
            'order': {k: order_attrs.get(k) for k in
                      ('data-order', 'data-proof', 'data-sheet', 'data-rows', 'data-columns')},
            'load_status': load_status,
            'compliant_receipt': {
                'status': accepted.status,
                'receipt': rc.get('data-receipt'),
                'impression': rc.get('data-impression'),
                'second_cells': rc.get('data-second-cells'),
                'samples': rc.get('data-samples'),
                'basis_kind': rc.get('data-basis-kind'),
                'basis_ref_present': bool(rc.get('data-basis-ref')),
                'basis_mark': rc.get('data-basis-mark'),
                'rule': rc.get('data-rule'),
            },
            'reverse_own_strip': {'status': misplaced.status,
                                  'state': mis_attrs.get('data-state'),
                                  'reason': mis_attrs.get('data-reason')},
            'same_sheet_other_strip': {'status': same_sheet.status,
                                       'state': same_attrs.get('data-state'),
                                       'reason': same_attrs.get('data-reason')},
            'foreign_sheet_strip': {'status': foreign.status,
                                    'state': foreign_attrs.get('data-state'),
                                    'reason': foreign_attrs.get('data-reason')},
            'missing_strip': {'status': missing.status,
                              'state': missing_attrs.get('data-state'),
                              'reason': missing_attrs.get('data-reason')},
            'reclaim': {'status': reclaimed.status,
                        'receipt': reclaim_attrs.get('data-receipt'),
                        'reclaimed': reclaim_attrs.get('data-reclaimed')},
            'after_press_restart': {'status': queried.status,
                                    'receipt': query_attrs.get('data-receipt'),
                                    'impression': query_attrs.get('data-impression'),
                                    'second_cells': query_attrs.get('data-second-cells'),
                                    'samples': query_attrs.get('data-samples'),
                                    'basis_ref': query_attrs.get('data-basis-ref')},
            'receipt_rows': h.press_row_count('reprint_receipts'),
        }
        expected = {
            'order': {'data-order': 'W-1', 'data-proof': 'Q-1', 'data-sheet': 'paper-4',
                      'data-rows': '1', 'data-columns': '4'},
            'load_status': 201,
            'compliant_receipt': {'status': 201, 'receipt': 'RC-1',
                                  'impression': str(imp_n.number), 'second_cells': '1,2',
                                  'samples': 'S-1;S-2', 'basis_kind': 'strip',
                                  'basis_ref_present': True, 'basis_mark': 'N',
                                  'rule': '印后点收'},
            'reverse_own_strip': {'status': 409, 'state': 'misplaced', 'reason': 'orientation'},
            'same_sheet_other_strip': {'status': 409, 'state': 'mixed',
                                      'reason': 'strip-adopted-other-impression'},
            'foreign_sheet_strip': {'status': 409, 'state': 'mixed', 'reason': 'sheet-mix'},
            'missing_strip': {'status': 409, 'state': 'pending', 'reason': 'basis-missing'},
            'reclaim': {'status': 200, 'receipt': 'RC-1', 'reclaimed': 'true'},
            'after_press_restart': {'status': 200, 'receipt': 'RC-1',
                                    'impression': str(imp_n.number), 'second_cells': '1,2',
                                    'samples': 'S-1;S-2',
                                    'basis_ref': strip_n.number},
            'receipt_rows': 1,
        }
        ok = actual == expected
        _scenario(
            'reprint-asymmetric-post',
            {'case': 'asymmetric', 'policy': 'post', 'sheet': 'paper-4',
             'second_designed': [[1, 2]], 'physical': {'N': [[1, 2]], 'S': [[1, 3]]}},
            expected, actual,
            ['reprint/orders.py', 'reprint/ticket.py', 'reprint/press.py',
             'reprint/geometry.py', 'reprint/pages.py', 'reprint/server.py',
             'press/fixture.py', 'proof/archive.py'],
            '四格底印皆靛蓝时反装把第二版压到第 3 格但成色不可辨；印后点收只信该次'
            '实压随纸边条：正装逐格相符发 RC-1，反装边条核出错位 409，同张另一笔条'
            '与异张条均串件拒发，缺条待核；原依据重交复领原执，印台重开按执号查回。')
    finally:
        h.close()
    return ok


def demo_asymmetric_pre() -> bool:
    h = ReprintHarness(policy='pre', case='asymmetric')
    ok = True
    try:
        h.start_workshop_and_issue()
        h.start_press()

        h.mount('N')
        reg_n = h.register()
        reg_n_attrs = reg_n.one('registration-result').attrs if reg_n.status == 200 else {}
        imp_n = h.strike('asym-pre-normal')
        accepted = h.check(imp_n.number, registration='H-1')
        rc = accepted.one('receipt-result').attrs if accepted.status == 201 else {}

        h.mount('S')  # 读出正装后掉头：新夹号
        imp_s = h.strike('asym-pre-reverse')
        stale = h.check(imp_s.number, registration='H-1')
        stale_attrs = stale.one('check-conflict').attrs if stale.status == 409 else {}

        reg_s = h.register()
        reg_s_attrs = reg_s.one('registration-result').attrs if reg_s.status == 200 else {}
        blocked = h.check(imp_s.number, registration='H-2')
        block_attrs = blocked.one('check-conflict').attrs if blocked.status == 409 else {}

        actual = {
            'normal_registration': {'status': reg_n.status,
                                    'reg': reg_n_attrs.get('data-registration'),
                                    'verdict': reg_n_attrs.get('data-verdict'),
                                    'clamp': reg_n_attrs.get('data-clamp-number'),
                                    'mark': reg_n_attrs.get('data-mark'),
                                    'actual_cells': reg_n_attrs.get('data-actual-cells')},
            'normal_receipt': {'status': accepted.status, 'receipt': rc.get('data-receipt'),
                               'basis_kind': rc.get('data-basis-kind'),
                               'basis_ref': rc.get('data-basis-ref'),
                               'second_cells': rc.get('data-second-cells'),
                               'rule': rc.get('data-rule')},
            'stale_old_page': {'status': stale.status, 'state': stale_attrs.get('data-state'),
                               'reason': stale_attrs.get('data-reason')},
            'reverse_reregister': {'status': reg_s.status,
                                   'reg': reg_s_attrs.get('data-registration'),
                                   'verdict': reg_s_attrs.get('data-verdict'),
                                   'actual_cells': reg_s_attrs.get('data-actual-cells')},
            'misplaced_blocked': {'status': blocked.status,
                                  'state': block_attrs.get('data-state'),
                                  'reason': block_attrs.get('data-reason')},
            'receipt_rows': h.press_row_count('reprint_receipts'),
        }
        expected = {
            'normal_registration': {'status': 200, 'reg': 'H-1', 'verdict': 'aligned',
                                    'clamp': '1', 'mark': 'N', 'actual_cells': '1,2'},
            'normal_receipt': {'status': 201, 'receipt': 'RC-1',
                               'basis_kind': 'registration', 'basis_ref': 'H-1',
                               'second_cells': '1,2', 'rule': '印前核位'},
            'stale_old_page': {'status': 409, 'state': 'pending',
                               'reason': 'registration-stale'},
            'reverse_reregister': {'status': 200, 'reg': 'H-2', 'verdict': 'misplaced',
                                   'actual_cells': '1,3'},
            'misplaced_blocked': {'status': 409, 'state': 'misplaced',
                                  'reason': 'registration-misplaced'},
            'receipt_rows': 1,
        }
        ok = actual == expected
        _scenario(
            'reprint-asymmetric-pre',
            {'case': 'asymmetric', 'policy': 'pre', 'sheet': 'paper-4',
             'sequence': 'N 核位交件 → 掉头重装 S → 旧核位页 → 重新核位'},
            expected, actual,
            ['reprint/press.py', 'reprint/geometry.py', 'reprint/pages.py',
             'reprint/server.py', 'press/fixture.py'],
            '印前核位只认本次装夹：正装 H-1 相符可交；掉头重装产生新夹号后，'
            '未重核的旧页 H-1 核交按待核拒绝；对 S 重新核位判定覆盖 1,3 错位，'
            '已知错位不得下压核交，全程只发一张 RC-1。')
    finally:
        h.close()
    return ok


def demo_symmetric() -> bool:
    h = ReprintHarness(policy='post', case='symmetric')
    ok = True
    try:
        h.start_workshop_and_issue()
        h.start_press()

        h.mount('N')
        imp_n = h.strike('sym-n')
        strip_n = h.strip_for(mark='N', sheet='paper-5')
        r_n = h.check(imp_n.number, strip=strip_n.number)
        a_n = r_n.one('receipt-result').attrs if r_n.status == 201 else {}

        h.mount('S')
        imp_s = h.strike('sym-s')
        strip_s = h.strip_for(mark='S', sheet='paper-5')
        r_s = h.check(imp_s.number, strip=strip_s.number)
        a_s = r_s.one('receipt-result').attrs if r_s.status == 201 else {}

        actual = {
            'N': {'status': r_n.status, 'receipt': a_n.get('data-receipt'),
                  'second_cells': a_n.get('data-second-cells'),
                  'basis_mark': a_n.get('data-basis-mark')},
            'S': {'status': r_s.status, 'receipt': a_s.get('data-receipt'),
                  'second_cells': a_s.get('data-second-cells'),
                  'basis_mark': a_s.get('data-basis-mark')},
            'receipt_rows': h.press_row_count('reprint_receipts'),
        }
        expected = {
            'N': {'status': 201, 'receipt': 'RC-1', 'second_cells': '1,2;1,3',
                  'basis_mark': 'N'},
            'S': {'status': 201, 'receipt': 'RC-2', 'second_cells': '1,2;1,3',
                  'basis_mark': 'S'},
            'receipt_rows': 2,
        }
        ok = actual == expected
        _scenario(
            'reprint-symmetric',
            {'case': 'symmetric', 'policy': 'post', 'sheet': 'paper-5',
             'second_designed': [[1, 2], [1, 3]],
             'physical': {'N': [[1, 2], [1, 3]], 'S': [[1, 2], [1, 3]]}},
            expected, actual,
            ['reprint/geometry.py', 'reprint/press.py', 'reprint/pages.py',
             'press/fixture.py'],
            '对称样例第二版跨中间两格，平面旋转半周后覆盖集合相同；两种装向等效，'
            'N 与 S 的实压逐格相符均准交，各发各的复印执。')
    finally:
        h.close()
    return ok


def main() -> int:
    results = [
        ('asymmetric-post', demo_asymmetric_post()),
        ('asymmetric-pre', demo_asymmetric_pre()),
        ('symmetric', demo_symmetric()),
    ]
    for name, passed in results:
        print(f'REPRINT_DEMO {name} {"PASS" if passed else "FAIL"}', flush=True)
    if all(passed for _, passed in results):
        print('REPRINT_DEMO_RESULT PASS', flush=True)
        return 0
    print('REPRINT_DEMO_RESULT FAIL', file=sys.stderr, flush=True)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
