"""Run from the repository root with python -m verification.regression_0347.

The default suite uses no database or credentials. To check an isolated pair
after migration, run the documented readiness gate and exercise the role and
transaction cases in docs/RELEASE_0347.md against disposable records.
"""
from itertools import product
from pathlib import Path
from types import SimpleNamespace as Row
from unittest import TestCase, main
from unittest.mock import patch
from flask import Flask, g

from SIERRA_HEALTHCARE.app.modules.asn_booking.services import normalize_number
from SIERRA_LIFE.app.modules.flow import production, production_orders
from SIERRA_LIFE.app.modules.flow.production_order_models import ProductionOrder

ROOT = Path(__file__).resolve().parents[1]


def inspection(name, value):
    return Row(name=name, inspection_hold=value == 'ON_HOLD',
               status='PENDING' if value == 'ON_HOLD' else value, evidence_required=True)


class Quality(TestCase):
    def test_all_results(self):
        states = ('PENDING', 'ON_HOLD', 'PASSED', 'FAILED')
        accepted = []
        for results in product(states, repeat=3):
            checks = [inspection(n, v) for n, v in zip(production.STANDARD, results, strict=True)]
            with self.subTest(results=results):
                b = Row(held=False, checks=checks)
                if production.inspections_passed(b):
                    accepted.append(results)
                self.assertEqual(tuple(map(production.inspection_state, checks)), results)
        self.assertEqual(accepted, [('PASSED',) * 3])

    def test_missing_extra_and_independent_hold(self):
        b = Row(held=False, checks=[inspection(n, 'PASSED') for n in production.STANDARD])
        original = b.checks.pop()
        self.assertFalse(production.inspections_passed(b))
        b.checks.append(original)
        b.checks.append(inspection('Additional check', 'FAILED'))
        self.assertFalse(production.inspections_passed(b))
        b.checks[-1].status = 'PASSED'
        b.held = True
        with Flask(__name__).test_request_context('/life/'):
            g.flow_profile = None
            with self.assertRaises(ValueError):
                production._verification(b)
            b.held = False
            production._verification(b)
            b.checks[-1].inspection_hold = True
            with self.assertRaises(ValueError):
                production._verification(b)


class Orders(TestCase):
    def test_only_new_units_count(self):
        row = Row(qty=1000, produced_qty=300, loss_qty=20)
        self.assertEqual(ProductionOrder.remaining.fget(row), 680)
        row.produced_qty += 680
        self.assertEqual(ProductionOrder.remaining.fget(row), 0)
        self.assertEqual(row.produced_qty, 980)

    def test_quarantine_quantities(self):
        with Flask(__name__).test_request_context('/life/'):
            g.flow_profile = None
            release = production._whole('200', 300)
            reject = production._whole('20', 300 - release)
            self.assertEqual(300 - release - reject, 80)
            for bad in ('101', '0.5', '-1', '', 'NaN', True, str(2**63)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    production._whole(bad, 300 - release)

    def test_picker_respects_commitments_and_legacy_work(self):
        schedules = [Row(id=i, work_id=i + 10, qty=100) for i in range(1, 5)]
        with patch.object(production_orders, 'db') as database, \
             patch.object(production_orders, 'committed_schedule_qty', return_value={1:40, 2:100}), \
             patch.object(production_orders, 'assigned_schedule_qty', return_value={1:15}):
            database.session.scalars.side_effect = [[13], [14]]
            self.assertEqual(production_orders.available_schedules(schedules), {1:45, 2:0})
            self.assertEqual(database.session.scalars.call_count, 2)

    def test_retry_digest(self):
        rows = dict(id='9007199254740993', revision=1, qty=300)
        self.assertEqual(production_orders._digest(rows),
                         production_orders._digest(dict(reversed(list(rows.items())))))
        self.assertNotEqual(production_orders._digest(rows), production_orders._digest(dict(rows, qty=301)))


class Interfaces(TestCase):
    def test_asn(self):
        self.assertEqual(normalize_number('  asn-45   a  '), normalize_number('ASN-45 A'))
        for invalid in ('', 'a'*121, '<>', None):
            with self.assertRaises(ValueError):
                normalize_number(invalid)

    def test_history_and_shared_assets(self):
        hc = ROOT / 'SIERRA_HEALTHCARE'
        life = ROOT / 'SIERRA_LIFE'
        rev = 'versions/20261219_0347_gl_archive.py'
        self.assertEqual((hc / 'migrations' / rev).read_bytes(), (hc / 'migrations_cloud' / rev).read_bytes())
        for file in ('css/appearance_0347.css', 'js/appearance_0347.js'):
            self.assertEqual((life / 'app/static' / file).read_bytes(), (hc / 'app/static' / file).read_bytes())
        js = (life / 'app/static/js/life_studio.js').read_text()
        for name in ('frame', 'lineArt', 'motionScene', 'journey', 'moveJourney', 'finishJourney', 'scene', 'drawWide'):
            self.assertIn('function ' + name + '(', js)
        self.assertNotIn('type="file"', (life / 'app/modules/flow/templates/flow/studio.html').read_text())
        self.assertNotIn('localStorage', js)


if __name__ == '__main__':
    main()
