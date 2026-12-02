"""复印工单新接口的端到端回归：

* 校样台 ``POST /reprint/orders`` 只给恰有两笔实涂的清样发单；
* 印台独立库载单，校样台停机后仍可办理；
* 印后点收：正装合规、反装错位、同张/异张边条串件、边条缺失待核；
* 印前核位：本次装夹绑定、重装旧页待核、已知错位拒交；
* 对称样例两种装向等效均可用；
* 同一实压原依据重交复领原执，印台重开可按执号查回。
"""
import json
import unittest
from contextlib import closing

from desk.runtime import connect_database
from paper.grid import GridShape
from reprint.geometry import (orientations_equivalent, second_layer_cells)
from reprint.press import read_receipt
from reprint.ticket import TicketError, decode_ticket
from tests.reprint_harness import INPUTS, ReprintHarness


class ReprintOrderIssuanceTests(unittest.TestCase):
    def setUp(self):
        self.harness = ReprintHarness(policy='post', case='asymmetric')
        self.addCleanup(self.harness.close)
        self.order_page = self.harness.start_workshop_and_issue()

    def test_order_page_fixes_sheet_size_and_two_strokes(self):
        page = self.order_page
        self.assertEqual(page.status, 201)
        attrs = page.one('reprint-order').attrs
        self.assertEqual(attrs['data-order'], 'W-1')
        self.assertEqual(attrs['data-proof'], 'Q-1')
        self.assertEqual(attrs['data-paper'], INPUTS['paper'])
        self.assertEqual(attrs['data-sheet'], 'paper-4')
        self.assertEqual((attrs['data-rows'], attrs['data-columns']), ('1', '4'))

        self.assertEqual(page.values('data-seq', 'order-strokes'), ['1', '2'])
        self.assertEqual(page.values('data-role', 'order-strokes'),
                         ['base', 'second'])
        self.assertEqual(page.values('data-sample', 'order-strokes'),
                         ['S-1', 'S-2'])
        self.assertEqual(page.values('data-colour', 'order-strokes'),
                         ['blue', 'blue'])
        self.assertEqual(page.values('data-cells', 'order-strokes'),
                         ['1,1;1,2;1,3;1,4', '1,2'])
        self.assertEqual(page.values('data-cell', 'order-stroke-2-cells'),
                         ['1,2'])

        order = decode_ticket(attrs['data-ticket'])
        self.assertEqual(order.order_id, 'W-1')
        self.assertEqual(order.sheet, 'paper-4')
        self.assertEqual((order.shape.rows, order.shape.columns), (1, 4))
        self.assertEqual([s.sample_id for s in order.strokes], ['S-1', 'S-2'])
        self.assertEqual(order.base.cells, ((1, 1), (1, 2), (1, 3), (1, 4)))
        self.assertEqual(order.second.cells, ((1, 2),))
        self.assertIn('"kind":"pointwise-reprint-order"', order.ticket)

        proof_page = self.harness.workshop_browser().proof('Q-1')
        self.assertEqual(proof_page.status, 200)
        form = proof_page.one('reprint-order-form')
        self.assertEqual(form.attrs['action'], '/reprint/orders')
        self.assertEqual(form.attrs['method'], 'post')
        action, hidden = proof_page.form('reprint-order-form')
        self.assertEqual(action, '/reprint/orders')
        self.assertEqual(hidden, {'proof': 'Q-1'})
        self.assertIn('name="sheet"', proof_page.source)
        self.assertEqual(proof_page.one('issue-reprint-order').attrs['data-two-strokes'],
                         'true')

    def test_non_two_stroke_proof_and_unknown_proof_rejected(self):
        browser = self.harness.workshop_browser()
        paper = INPUTS['paper']
        third = browser.request('/previews', dict(paper=paper, start='1,4', colour='red'))
        self.assertEqual(third.status, 200, third.source)
        confirmed = browser.confirm(third)
        self.assertEqual(confirmed.status, 201, confirmed.source)
        proof_three = browser.request('/proofs', {'paper': paper})
        self.assertEqual(proof_three.status, 201, proof_three.source)
        q_two = proof_three.one('proof-result').attrs['data-proof']
        self.assertEqual(q_two, 'Q-2')
        self.assertEqual(proof_three.one('issue-reprint-order').attrs['data-two-strokes'],
                         'false')

        rejected = browser.request('/reprint/orders',
                                   {'proof': q_two, 'sheet': 'paper-9'})
        self.assertEqual(rejected.status, 409)
        self.assertIn('恰有两笔实涂', rejected.source)
        self.assertEqual(rejected.values('data-order'), [])
        with closing(connect_database(self.harness.ws_db_path)) as database:
            self.assertEqual(database.execute(
                'SELECT COUNT(*) FROM reprint_orders WHERE proof_no = 2').fetchone()[0], 0)

        one_paper = browser.request('/papers', dict(
            paper='P-one', rows=1, columns=2, paintable='1,1;1,2'))
        self.assertEqual(one_paper.status, 201, one_paper.source)
        preview = browser.preview(start='1,1', colour='yellow', paper='P-one')
        single = browser.confirm(preview)
        self.assertEqual(single.status, 201, single.source)
        proof_one = browser.issue('P-one')
        self.assertEqual(proof_one.status, 201, proof_one.source)
        q_one = proof_one.one('proof-result').attrs['data-proof']
        rejected_one = browser.request('/reprint/orders',
                                      {'proof': q_one, 'sheet': 'paper-x'})
        self.assertEqual(rejected_one.status, 409)
        self.assertIn('1 笔实涂', rejected_one.source)

        unknown = browser.request('/reprint/orders',
                                  {'proof': 'Q-999', 'sheet': 'paper-x'})
        self.assertEqual(unknown.status, 404)
        blank_sheet = browser.request('/reprint/orders',
                                     {'proof': 'Q-1', 'sheet': '   '})
        self.assertEqual(blank_sheet.status, 400)

    def test_workshop_get_order_readback(self):
        browser = self.harness.workshop_browser()
        page = browser.request('/reprint/orders?order=W-1')
        self.assertEqual(page.status, 200)
        self.assertEqual(page.one('reprint-order').attrs['data-sheet'], 'paper-4')
        missing = browser.request('/reprint/orders?order=W-9')
        self.assertEqual(missing.status, 404)


class PostPressAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.harness = ReprintHarness(policy='post', case='asymmetric')
        self.addCleanup(self.harness.close)
        self.harness.start_workshop_and_issue()
        self.loaded = self.harness.start_press()

    def test_home_declares_post_rule_and_loads(self):
        self.assertEqual(self.loaded.status, 201)
        home = self.harness.home()
        self.assertEqual(home.status, 200)
        self.assertEqual(home.one('press-home').attrs['data-policy'], 'post')
        self.assertEqual(home.one('press-rule').attrs['data-policy'], 'post')
        self.assertIn('印后点收', home.source)
        self.assertTrue(home.one('load-order').attrs['action'] == '/reprint/load')
        self.assertEqual(home.one('receipt-query').attrs['action'], '/reprint/receipts')
        console = self.harness.console()
        self.assertEqual(console.status, 200)
        self.assertEqual(console.one('press-order').attrs['data-order'], 'W-1')
        self.assertEqual(console.values('data-sample', 'press-order-strokes'),
                         ['S-1', 'S-2'])
        self.assertEqual(console.one('check-form').attrs['action'], '/reprint/check')
        self.assertIn('name="strip"', console.source)

    def test_compliant_normal_accept_reclaim_and_reopen(self):
        self.harness.stop_workshop()  # 校样台停机，印台凭自包含工单继续
        mount = self.harness.mount('N')
        self.assertEqual(mount.number, 1)
        impression = self.harness.strike('asym-normal')
        strip = self.harness.strip_for(mark='N', sheet='paper-4')

        accepted = self.harness.check(impression.number, strip=strip.number)
        self.assertEqual(accepted.status, 201, accepted.source)
        receipt = accepted.one('receipt-result').attrs
        self.assertEqual(receipt['data-receipt'], 'RC-1')
        self.assertEqual(receipt['data-order'], 'W-1')
        self.assertEqual(receipt['data-proof'], 'Q-1')
        self.assertEqual(receipt['data-sheet'], 'paper-4')
        self.assertEqual(receipt['data-impression'], str(impression.number))
        self.assertEqual(receipt['data-second-cells'], '1,2')
        self.assertEqual(receipt['data-samples'], 'S-1;S-2')
        self.assertEqual(receipt['data-colours'], 'blue;blue')
        self.assertEqual(receipt['data-basis-kind'], 'strip')
        self.assertEqual(receipt['data-basis-ref'], strip.number)
        self.assertEqual(receipt['data-basis-mark'], 'N')
        self.assertEqual(receipt['data-rule'], '印后点收')
        self.assertEqual(receipt['data-reclaimed'], 'false')

        queried = self.harness.receipt('RC-1')
        self.assertEqual(queried.status, 200)
        self.assertEqual(queried.one('receipt-result').attrs['data-impression'],
                         str(impression.number))
        self.assertEqual(queried.one('receipt-result').attrs['data-second-cells'], '1,2')
        self.assertEqual(queried.one('receipt-second-cells').tag, 'td')

        reclaimed = self.harness.check(impression.number, strip=strip.number)
        self.assertEqual(reclaimed.status, 200, reclaimed.source)
        again = reclaimed.one('receipt-result').attrs
        self.assertEqual(again['data-receipt'], 'RC-1')
        self.assertEqual(again['data-reclaimed'], 'true')
        self.assertEqual(self.harness.press_row_count('reprint_receipts'), 1)

        self.harness.restart_press('post')
        reopened = self.harness.receipt('RC-1')
        self.assertEqual(reopened.status, 200)
        reopened_attrs = reopened.one('receipt-result').attrs
        self.assertEqual(reopened_attrs['data-receipt'], 'RC-1')
        self.assertEqual(reopened_attrs['data-impression'], str(impression.number))
        self.assertEqual(reopened_attrs['data-second-cells'], '1,2')
        self.assertEqual(reopened_attrs['data-samples'], 'S-1;S-2')
        self.assertEqual(reopened_attrs['data-basis-ref'], strip.number)
        console = self.harness.console()
        self.assertEqual(console.status, 200)
        self.assertEqual(console.one('press-order').attrs['data-order'], 'W-1')

        with closing(connect_database(self.harness.press_db_path)) as database:
            record = read_receipt(database, 'RC-1')
        self.assertEqual(record.impression_no, impression.number)
        self.assertEqual(record.second_cells, ((1, 2),))
        self.assertEqual(record.sample_ids, ('S-1', 'S-2'))
        self.assertEqual(record.basis_kind, 'strip')
        self.assertEqual(record.basis_ref, strip.number)

    def test_misplacement_mixups_and_missing_strip_all_409_no_receipt(self):
        normal = self.harness.mount('N')
        imp_n = self.harness.strike('normal')
        strip_n = self.harness.strip_for(mark='N', sheet='paper-4')
        ok = self.harness.check(imp_n.number, strip=strip_n.number)
        self.assertEqual(ok.status, 201, ok.source)
        self.assertEqual(normal.number, 1)

        self.harness.mount('S')
        imp_s = self.harness.strike('reverse')
        strip_s = self.harness.strip_for(mark='S', sheet='paper-4')
        self.assertEqual(strip_s.mark, 'S')

        misplaced = self.harness.check(imp_s.number, strip=strip_s.number)
        self.assertEqual(misplaced.status, 409)
        conflict = misplaced.one('check-conflict').attrs
        self.assertEqual(conflict['data-state'], 'misplaced')
        self.assertEqual(conflict['data-reason'], 'orientation')
        self.assertIn('错位', misplaced.source)
        self.assertEqual(misplaced.values('data-receipt'), [])

        same_sheet_other = self.harness.check(imp_s.number, strip=strip_n.number)
        self.assertEqual(same_sheet_other.status, 409)
        self.assertEqual(same_sheet_other.one('check-conflict').attrs['data-state'],
                         'mixed')
        self.assertIn('串件', same_sheet_other.source)

        foreign_sheet = INPUTS['foreign_sheet']
        self.harness.mount('N', sheet=foreign_sheet)
        imp_f = self.harness.strike('foreign')
        strip_f = self.harness.strip_for(sheet=foreign_sheet)

        foreign_strip_for_current = self.harness.check(
            imp_s.number, strip=strip_f.number)
        self.assertEqual(foreign_strip_for_current.status, 409)
        self.assertEqual(
            foreign_strip_for_current.one('check-conflict').attrs['data-state'],
            'mixed')

        foreign_impression = self.harness.check(imp_f.number, strip=strip_f.number)
        self.assertEqual(foreign_impression.status, 409)
        self.assertEqual(foreign_impression.one('check-conflict').attrs['data-state'],
                         'mixed')

        missing = self.harness.check(imp_s.number, strip='')
        self.assertEqual(missing.status, 409)
        self.assertEqual(missing.one('check-conflict').attrs['data-state'], 'pending')
        self.assertIn('待核', missing.source)

        unknown = self.harness.check(imp_s.number, strip='0' * 32)
        self.assertEqual(unknown.status, 409)
        unknown_attrs = unknown.one('check-conflict').attrs
        self.assertEqual(unknown_attrs['data-state'], 'pending')
        self.assertEqual(unknown_attrs['data-reason'], 'basis-unknown')

        self.assertEqual(self.harness.press_row_count('reprint_receipts'), 1)
        self.assertEqual(set(self.harness.impression_numbers()),
                         {imp_n.number, imp_s.number, imp_f.number})
        self.assertEqual(self.harness.receipt('RC-999').status, 404)

    def test_bad_ticket_rejected(self):
        response = self.harness.press_browser.request(
            '/reprint/load', {'ticket': 'not-a-ticket'})
        self.assertEqual(response.status, 400)
        wrong_kind = json.dumps({'kind': 'other', 'v': 1})
        response = self.harness.press_browser.request(
            '/reprint/load', {'ticket': wrong_kind})
        self.assertEqual(response.status, 400)


class PrePressRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.harness = ReprintHarness(policy='pre', case='asymmetric')
        self.addCleanup(self.harness.close)
        self.harness.start_workshop_and_issue()
        self.harness.start_press()

    def test_aligned_normal_issues_receipt_with_registration_basis(self):
        home = self.harness.home()
        self.assertEqual(home.one('press-home').attrs['data-policy'], 'pre')
        self.assertIn('印前核位', home.source)

        mount = self.harness.mount('N')
        self.assertEqual(mount.number, 1)
        reg_page = self.harness.register()
        self.assertEqual(reg_page.status, 200, reg_page.source)
        reg = reg_page.one('registration-result').attrs
        self.assertEqual(reg['data-registration'], 'H-1')
        self.assertEqual(reg['data-verdict'], 'aligned')
        self.assertEqual(reg['data-clamp-number'], '1')
        self.assertEqual(reg['data-mark'], 'N')
        self.assertEqual(reg['data-expected-cells'], '1,2')
        self.assertEqual(reg['data-actual-cells'], '1,2')

        impression = self.harness.strike('pre-normal')
        accepted = self.harness.check(impression.number, registration='H-1')
        self.assertEqual(accepted.status, 201, accepted.source)
        receipt = accepted.one('receipt-result').attrs
        self.assertEqual(receipt['data-receipt'], 'RC-1')
        self.assertEqual(receipt['data-impression'], str(impression.number))
        self.assertEqual(receipt['data-second-cells'], '1,2')
        self.assertEqual(receipt['data-basis-kind'], 'registration')
        self.assertEqual(receipt['data-basis-ref'], 'H-1')
        self.assertEqual(receipt['data-basis-mark'], 'N')
        self.assertEqual(receipt['data-rule'], '印前核位')

        reclaimed = self.harness.check(impression.number, registration='H-1')
        self.assertEqual(reclaimed.status, 200)
        self.assertEqual(reclaimed.one('receipt-result').attrs['data-receipt'], 'RC-1')
        self.assertEqual(self.harness.press_row_count('reprint_receipts'), 1)

    def test_remount_stales_old_page_and_misplaced_registration_blocked(self):
        self.harness.mount('N')
        first_reg = self.harness.register()
        self.assertEqual(first_reg.one('registration-result').attrs['data-registration'],
                         'H-1')
        imp_n = self.harness.strike('pre-n')
        ok = self.harness.check(imp_n.number, registration='H-1')
        self.assertEqual(ok.status, 201, ok.source)

        # 读出正装后掉头：同纸同向重装也另编新夹号，当前夹变为 S。
        turned = self.harness.mount('S')
        self.assertEqual(turned.number, 2)
        self.assertEqual(self.harness.press_db.execute(
            'SELECT mark FROM fixture_clamps ORDER BY number DESC LIMIT 1'
        ).fetchone()[0], 'S')
        imp_s = self.harness.strike('pre-reverse')

        stale = self.harness.check(imp_s.number, registration='H-1')
        self.assertEqual(stale.status, 409)
        stale_attrs = stale.one('check-conflict').attrs
        self.assertEqual(stale_attrs['data-state'], 'pending')
        self.assertEqual(stale_attrs['data-reason'], 'registration-stale')
        self.assertIn('重新核位', stale.source)

        recheck = self.harness.register()
        self.assertEqual(recheck.status, 200, recheck.source)
        new_reg = recheck.one('registration-result').attrs
        self.assertEqual(new_reg['data-registration'], 'H-2')
        self.assertEqual(new_reg['data-verdict'], 'misplaced')
        self.assertEqual(new_reg['data-mark'], 'S')
        self.assertEqual(new_reg['data-actual-cells'], '1,3')

        blocked = self.harness.check(imp_s.number, registration='H-2')
        self.assertEqual(blocked.status, 409)
        blocked_attrs = blocked.one('check-conflict').attrs
        self.assertEqual(blocked_attrs['data-state'], 'misplaced')
        self.assertEqual(blocked_attrs['data-reason'], 'registration-misplaced')
        self.assertEqual(self.harness.press_row_count('reprint_receipts'), 1)

    def test_register_without_clamp_is_pending(self):
        fresh = ReprintHarness(policy='pre', case='asymmetric')
        self.addCleanup(fresh.close)
        fresh.start_workshop_and_issue()
        fresh.start_press()
        result = fresh.register()
        self.assertEqual(result.status, 409)
        attrs = result.one('check-conflict').attrs
        self.assertEqual(attrs['data-state'], 'pending')
        self.assertEqual(attrs['data-reason'], 'no-clamp')


class SymmetricOrientationTests(unittest.TestCase):
    def test_post_both_marks_equivalent(self):
        harness = ReprintHarness(policy='post', case='symmetric')
        self.addCleanup(harness.close)
        harness.start_workshop_and_issue()
        harness.start_press()
        self.assertEqual(harness.order_attrs['data-sheet'], 'paper-5')
        self.assertEqual(harness.order_page.one('reprint-order').attrs['data-columns'], '4')

        harness.mount('N')
        imp_n = harness.strike('sym-n')
        strip_n = harness.strip_for(mark='N', sheet='paper-5')
        r_n = harness.check(imp_n.number, strip=strip_n.number)
        self.assertEqual(r_n.status, 201, r_n.source)
        self.assertEqual(r_n.one('receipt-result').attrs['data-second-cells'],
                         '1,2;1,3')

        harness.mount('S')
        imp_s = harness.strike('sym-s')
        strip_s = harness.strip_for(mark='S', sheet='paper-5')
        r_s = harness.check(imp_s.number, strip=strip_s.number)
        self.assertEqual(r_s.status, 201, r_s.source)
        attrs_s = r_s.one('receipt-result').attrs
        self.assertEqual(attrs_s['data-receipt'], 'RC-2')
        self.assertEqual(attrs_s['data-second-cells'], '1,2;1,3')
        self.assertEqual(attrs_s['data-basis-mark'], 'S')
        self.assertEqual(harness.press_row_count('reprint_receipts'), 2)

    def test_pre_both_marks_aligned_when_equivalent(self):
        harness = ReprintHarness(policy='pre', case='symmetric')
        self.addCleanup(harness.close)
        harness.start_workshop_and_issue()
        harness.start_press()

        harness.mount('N')
        reg_n = harness.register()
        self.assertEqual(reg_n.one('registration-result').attrs['data-verdict'], 'aligned')
        imp_n = harness.strike('sym-pre-n')
        ok_n = harness.check(imp_n.number, registration='H-1')
        self.assertEqual(ok_n.status, 201, ok_n.source)

        harness.mount('S')
        reg_s = harness.register()
        attrs = reg_s.one('registration-result').attrs
        self.assertEqual(attrs['data-registration'], 'H-2')
        self.assertEqual(attrs['data-verdict'], 'aligned')
        self.assertEqual(attrs['data-actual-cells'], '1,2;1,3')
        imp_s = harness.strike('sym-pre-s')
        ok_s = harness.check(imp_s.number, registration='H-2')
        self.assertEqual(ok_s.status, 201, ok_s.source)
        self.assertEqual(ok_s.one('receipt-result').attrs['data-receipt'], 'RC-2')


class GeometryAndTicketUnitTests(unittest.TestCase):
    def test_half_turn_maps_single_and_middle_cells(self):
        shape = GridShape(1, 4)
        self.assertEqual(second_layer_cells([(1, 2)], shape, 'N'), ((1, 2),))
        self.assertEqual(second_layer_cells([(1, 2)], shape, 'S'), ((1, 3),))
        self.assertEqual(second_layer_cells([(1, 2), (1, 3)], shape, 'S'),
                         ((1, 2), (1, 3)))
        self.assertFalse(orientations_equivalent([(1, 2)], shape))
        self.assertTrue(orientations_equivalent([(1, 2), (1, 3)], shape))

    def test_ticket_validation(self):
        valid = {
            'v': 1, 'kind': 'pointwise-reprint-order', 'order': 'W-7', 'order_no': 7,
            'proof': 'Q-3', 'proof_no': 3, 'paper': 'P-reprint', 'sheet': 'paper-4',
            'rows': 1, 'columns': 4,
            'strokes': [
                {'seq': 1, 'role': 'base', 'sample': 'S-1', 'colour': 'blue',
                 'cells': [[1, 1], [1, 2], [1, 3], [1, 4]]},
                {'seq': 2, 'role': 'second', 'sample': 'S-2', 'colour': 'blue',
                 'cells': [[1, 2]]},
            ],
        }
        order = decode_ticket(json.dumps(valid))
        self.assertEqual(order.order_id, 'W-7')
        self.assertEqual(order.second.cells, ((1, 2),))

        with self.assertRaises(TicketError):
            decode_ticket('{broken')
        with self.assertRaises(TicketError):
            decode_ticket(json.dumps({**valid, 'kind': 'wrong'}))
        with self.assertRaises(TicketError):
            decode_ticket(json.dumps({**valid, 'strokes': valid['strokes'][:1]}))
        bad_colour = json.loads(json.dumps(valid))
        bad_colour['strokes'][1]['colour'] = 'green'
        with self.assertRaises(TicketError):
            decode_ticket(json.dumps(bad_colour))
        out_of_grid = json.loads(json.dumps(valid))
        out_of_grid['strokes'][1]['cells'] = [[1, 9]]
        with self.assertRaises(TicketError):
            decode_ticket(json.dumps(out_of_grid))


class PressRouteContractTests(unittest.TestCase):
    def setUp(self):
        self.harness = ReprintHarness(policy='both', case='asymmetric')
        self.addCleanup(self.harness.close)
        self.harness.start_workshop_and_issue()
        self.harness.start_press()

    def test_unknown_route_and_method(self):
        missing = self.harness.press_browser.request('/reprint/nowhere')
        self.assertEqual(missing.status, 404)
        method = self.harness.press_browser.request('/reprint/load')  # GET not allowed
        self.assertEqual(method.status, 405)

    def test_alias_routes_accept_submission(self):
        self.harness.mount('N')
        impression = self.harness.strike('alias')
        strip = self.harness.strip_for(mark='N')
        response = self.harness.press_browser.request(
            '/reprint/submit',
            {'order': 'W-1', 'impression': str(impression.number), 'strip_no': strip.number})
        self.assertEqual(response.status, 201, response.source)
        self.assertEqual(response.one('receipt-result').attrs['data-receipt'], 'RC-1')

        query = self.harness.receipt('RC-1')
        self.assertEqual(query.status, 200)


if __name__ == '__main__':
    unittest.main(verbosity=2)
