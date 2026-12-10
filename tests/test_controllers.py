"""Controller regression tests with explicit document/database mocks."""
import importlib
import json
import sys
import types
import unittest
from unittest.mock import Mock, patch
from test_reports import FakeFrappe, Row

GFC = 'Good For Construction (GFC)'


class Doc:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.flags = Row()

    def __getattr__(self, key):
        return None

    def get(self, key, default=None):
        return self.__dict__.get(key, default)

    def set(self, key, value):
        setattr(self, key, value)

    def update(self, values):
        self.__dict__.update(values)

    def check_permission(self, permission):
        pass

    def get_doc_before_save(self):
        return self.get('_before')

    def append(self, field, values):
        rows = self.get(field) or []
        rows.append(Doc(**values))
        self.set(field, rows)
        return rows[-1]


def boq(line_id='L1', **values):
    return Doc(**dict(boq_line_id=line_id, item_code='RCC-M30', uom='Cum', discipline='Civil', qty=12.5,
                      approved_qty=12.5, progress_weight=1, fabrication_progress_weight=0, erection_progress_weight=0) | values)


def bom(line_id='M1', **values):
    return Doc(**dict(bom_line_id=line_id, item_code='TMT-16', uom='Kg', qty=610, approved_qty=610,
                      wastage_percent=0) | values)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.frappe = FakeFrappe()
        self.frappe.whitelist = lambda: lambda function: function
        self.frappe.session = Row(user='engineer@example.com')
        document = types.ModuleType('frappe.model.document')
        document.Document = Doc
        utils = types.ModuleType('frappe.utils')
        utils.nowdate = lambda: '2026-12-10'
        utils.add_days = lambda date, days: '2026-12-17'
        utils.now_datetime = lambda: '2026-12-10 12:00:00'
        self.frappe.utils = utils
        self.frappe.defaults = Row(get_user_default=lambda key: 'Company')
        self.modules = patch.dict(sys.modules, {'frappe': self.frappe, 'frappe.model': types.ModuleType('frappe.model'),
                                                'frappe.model.document': document, 'frappe.utils': utils})
        self.modules.start()
        self.loaded = {}
        for name in ['amp.amp.boq', 'amp.amp.transactions',
                     'amp.amp.doctype.drawing_boq_item.drawing_boq_item',
                     'amp.amp.doctype.drawing_bom_item.drawing_bom_item',
                     'amp.amp.doctype.project_drawing.project_drawing',
                     'amp.amp.doctype.daily_progress_item.daily_progress_item',
                     'amp.amp.doctype.daily_progress_report.daily_progress_report',
                     'amp.amp.api.procurement', 'amp.amp.api.progress', 'amp.amp.api.stock_entry',
                     'amp.amp.api.revision_delta']:
            self.loaded[name] = importlib.reload(importlib.import_module(name))
        self.drawing_module = self.loaded['amp.amp.doctype.project_drawing.project_drawing']
        self.dpr_module = self.loaded['amp.amp.doctype.daily_progress_report.daily_progress_report']
        self.item_cls = self.loaded['amp.amp.doctype.daily_progress_item.daily_progress_item'].DailyProgressItem

    def tearDown(self):
        self.modules.stop()

    # ------------------------------------------------------------------ naming
    def test_drawing_is_named_by_number_and_sheet(self):
        name = self.drawing_module.drawing_name
        self.assertEqual(name('2609-704', '24'), '2609-704-sh24')
        self.assertEqual(name(' 2609-704 ', 'sh24'), '2609-704-sh24')
        self.assertEqual(name('2609-704', 'Sheet 24'), '2609-704-sh24')
        self.assertEqual(name('2609-704', ''), '2609-704')

    # ------------------------------------------------------------------ revisions
    def drawing(self, **values):
        defaults = dict(name='2609-704-sh24', project='P1', main_area='A1', sub_area=None, status='Draft',
                        current_revision=None, drawing_file='/files/sheet24.pdf', revisions=[],
                        boq_items=[boq(approved_qty=0)], bom_items=[bom(approved_qty=0)])
        return self.drawing_module.ProjectDrawing(**(defaults | values))

    def test_issue_revision_approves_working_quantities_and_records_history(self):
        drawing = self.drawing()
        drawing.save = Mock()
        drawing.issue_revision('0', '2026-12-08', 'RELEASED FOR CONSTRUCTION', designed_by='SOUMYA', approved_by='D.TOMAR')
        self.assertEqual((drawing.boq_items[0].approved_qty, drawing.bom_items[0].approved_qty), (12.5, 610))
        self.assertEqual((drawing.status, drawing.current_revision, drawing.approved_by), (GFC, '0', 'D.TOMAR'))
        log = drawing.revisions[0]
        self.assertEqual((log.revision_no, log.drawing_file, log.issued_by), ('0', '/files/sheet24.pdf', 'engineer@example.com'))
        snapshot = json.loads(log.snapshot)
        self.assertEqual(snapshot['boq_items'][0]['qty'], 12.5)
        self.assertEqual(snapshot['bom_items'][0]['qty'], 610)
        self.assertTrue(drawing.flags.issuing_revision)
        drawing.save.assert_called_once()

    def test_issue_revision_rejects_duplicate_number_and_locked_drawing(self):
        drawing = self.drawing(revisions=[Doc(revision_no='0')])
        with self.assertRaisesRegex(ValueError, 'already been issued'):
            drawing.issue_revision('0', '2026-12-08')
        with self.assertRaisesRegex(ValueError, 'Start a revision'):
            self.drawing(status=GFC).issue_revision('1', '2026-12-09')

    def test_gfc_drawing_is_locked_and_approved_quantities_cannot_be_edited(self):
        before = self.drawing(status=GFC, boq_items=[boq(qty=10, approved_qty=10)])
        drawing = self.drawing(status=GFC, boq_items=[boq(qty=20, approved_qty=999)], _before=before)
        drawing.protect_approved_quantities(before)
        self.assertEqual(drawing.boq_items[0].approved_qty, 10)
        with self.assertRaisesRegex(ValueError, 'Start Revision'):
            drawing.validate_design_lock(before)

    def test_under_revision_edits_working_qty_but_keeps_approved_qty(self):
        before = self.drawing(status='Under Revision', boq_items=[boq(qty=10, approved_qty=10)])
        drawing = self.drawing(status='Under Revision', boq_items=[boq(qty=15, approved_qty=10), boq('L2', approved_qty=5)])
        drawing.protect_approved_quantities(before)
        drawing.validate_design_lock(before)
        self.assertEqual([r.approved_qty for r in drawing.boq_items], [10, 0])

    def test_status_cannot_jump_to_gfc_without_issuing(self):
        with self.assertRaisesRegex(ValueError, 'Issue Revision'):
            self.drawing(status=GFC).validate_status(self.drawing(status='Draft'))
        self.drawing(status='Under Revision').validate_status(self.drawing(status=GFC))

    def test_revision_history_cannot_be_edited(self):
        before = self.drawing(revisions=[Doc(revision_no='0', alteration='RELEASED FOR CONSTRUCTION')])
        drawing = self.drawing(revisions=[Doc(revision_no='0', alteration='edited')])
        with self.assertRaisesRegex(ValueError, 'cannot be edited'):
            drawing.validate_revision_history(before)

    def test_saving_after_a_revision_accepts_dates_sent_as_text(self):
        import datetime
        stored = Doc(revision_no='0', revision_date=datetime.date(2026, 12, 8), alteration='RELEASED FOR CONSTRUCTION',
                     issued_on=datetime.datetime(2026, 12, 10, 10, 46, 13, 123456), drawing_file=None, snapshot='{}')
        from_form = Doc(revision_no='0', revision_date='2026-12-08', alteration='RELEASED FOR CONSTRUCTION',
                        issued_on='2026-12-10 10:46:13.123456', drawing_file=None, snapshot='{}')
        before = self.drawing(status=GFC, revisions=[stored])
        self.drawing(status='Under Revision', revisions=[from_form]).validate_revision_history(before)
        issuing = self.drawing(revisions=[from_form, Doc(revision_no='1', revision_date='2026-12-11')])
        issuing.flags.issuing_revision = True
        issuing.validate_revision_history(before)

    def test_existing_line_keeps_its_identity(self):
        before = self.drawing(boq_items=[boq()])
        drawing = self.drawing(boq_items=[boq(item_code='PCC-M15')])
        with self.assertRaisesRegex(ValueError, 'must keep its item'):
            drawing.validate_line_identity(before)

    def test_line_with_transactions_cannot_be_deleted(self):
        before = self.drawing(bom_items=[bom()])
        drawing = self.drawing(bom_items=[])
        with patch.object(self.drawing_module, 'line_has_transactions', return_value=True):
            with self.assertRaisesRegex(ValueError, 'Working Qty to 0'):
                drawing.validate_removed_lines(before)

    def test_discard_revision_restores_last_issued_snapshot(self):
        issued = {'boq_items': [dict(boq_line_id='L1', item_code='RCC-M30', uom='Cum', discipline='Civil', qty=10,
                                     progress_weight=1, fabrication_progress_weight=0, erection_progress_weight=0)],
                  'bom_items': []}
        drawing = self.drawing(status='Under Revision', revisions=[Doc(revision_no='0', snapshot=json.dumps(issued))],
                               boq_items=[boq(qty=15, approved_qty=10), boq('L2', qty=3, approved_qty=0)], bom_items=[])
        drawing.save = Mock()
        drawing.discard_revision()
        self.assertEqual([(r.boq_line_id, r.qty, r.approved_qty) for r in drawing.boq_items], [('L1', 10, 10)])
        self.assertEqual(drawing.status, GFC)
        self.assertTrue(drawing.flags.restoring_revision)

    def test_compare_revisions_reports_changes_per_table(self):
        module = self.loaded['amp.amp.api.revision_delta']
        rev0 = {'boq_items': [dict(boq_line_id='L1', item_code='RCC-M30', uom='Cum', qty=10)],
                'bom_items': [dict(bom_line_id='M1', item_code='TMT-16', uom='Kg', qty=610)]}
        drawing = self.drawing(status='Under Revision', revisions=[Doc(revision_no='0', snapshot=json.dumps(rev0))],
                               boq_items=[boq(qty=12.5, approved_qty=10)], bom_items=[bom('M2', item_code='TMT-10', qty=100)])
        with patch.object(self.frappe, 'get_doc', return_value=drawing):
            result = module.compare_revisions('2609-704-sh24', '0')
        changes = {(r['table'], r['item_code']): (r['status'], r['variance']) for r in result['items']}
        self.assertEqual(changes, {('BOQ', 'RCC-M30'): ('Increased', 2.5), ('BOM', 'TMT-16'): ('Removed', -610),
                                   ('BOM', 'TMT-10'): ('Added', 100)})

    # ------------------------------------------------------------------ line quantities
    def test_bom_budget_includes_wastage_and_boq_balance_uses_approved_qty(self):
        bom_cls = self.loaded['amp.amp.doctype.drawing_bom_item.drawing_bom_item'].DrawingBOMItem
        row = bom_cls(approved_qty=100, wastage_percent=10, requested_qty=30, draft_requested_qty=20)
        row.calculate_quantities()
        self.assertEqual((row.total_budget_qty, row.balance_to_order), (110, 60))
        boq_cls = self.loaded['amp.amp.doctype.drawing_boq_item.drawing_boq_item'].DrawingBOQItem
        row = boq_cls(qty=150, approved_qty=100, executed_qty=40, discipline='Civil')
        row.calculate_quantities()
        self.assertEqual(row.balance_to_execute, 60)

    # ------------------------------------------------------------------ DPR
    def validate_dpr(self, drawing, rows, totals, materials=()):
        dpr = self.dpr_module.DailyProgressReport(project='P1', main_area='A1', progress_items=rows,
                                                 material_consumptions=list(materials), auto_create_stock_entry=0)
        with patch.object(self.dpr_module, 'validate_location'), patch.object(self.dpr_module, 'lock_drawing'), \
                patch.object(self.dpr_module, 'execution_totals', return_value=totals), \
                patch.object(self.frappe, 'get_doc', return_value=drawing):
            dpr.validate()
        return dpr

    def test_dpr_uses_server_quantities_and_distinguishes_repeated_items(self):
        drawing = Doc(name='D1', project='P1', main_area='A1', status=GFC, current_revision='0',
                      boq_items=[boq('L1', item_code='ERECT', uom='Kg', approved_qty=100), boq('L2', item_code='ERECT', uom='Kg', approved_qty=200)])
        rows = [self.item_cls(drawing='D1', boq_item='ERECT', boq_line_id=key, uom='Kg', today_executed_qty=5,
                              drawing_budget_qty=9999, previously_executed_qty=9999) for key in ['L1', 'L2']]
        self.validate_dpr(drawing, rows, {'L1': {'executed': 20}, 'L2': {'executed': 30}})
        self.assertEqual((rows[0].drawing_budget_qty, rows[0].previously_executed_qty, rows[0].cumulative_executed_qty), (100, 20, 25))
        self.assertEqual((rows[1].cumulative_executed_qty, rows[1].revision_no), (35, '0'))

    def test_structural_dpr_tracks_fabrication_and_erection_separately(self):
        line = boq(item_code='STEEL-WORK', uom='Kg', approved_qty=100, discipline='Structural',
                   fabrication_progress_weight=40, erection_progress_weight=60)
        drawing = Doc(name='D1', project='P1', main_area='A1', status='Under Revision', boq_items=[line])
        row = self.item_cls(drawing='D1', boq_line_id='L1', boq_item='STEEL-WORK', uom='Kg', today_executed_qty=99,
                            today_fabricated_qty=10, today_erected_qty=5)
        self.validate_dpr(drawing, [row], {'L1': {'fabricated': 20, 'erected': 10}})
        self.assertEqual((row.previously_fabricated_qty, row.cumulative_fabricated_qty), (20, 30))
        self.assertEqual((row.previously_erected_qty, row.cumulative_erected_qty), (10, 15))
        # 20%×40 + 10%×60 = 14 before; 30%×40 + 15%×60 = 21 after. The typed 99 is ignored.
        self.assertEqual((row.previously_executed_qty, row.today_executed_qty), (14, 7))

    def test_structural_dpr_rejects_erection_ahead_of_fabrication(self):
        line = boq(approved_qty=100, discipline='Structural', fabrication_progress_weight=50, erection_progress_weight=50)
        drawing = Doc(name='D1', project='P1', main_area='A1', status=GFC, boq_items=[line])
        row = self.item_cls(drawing='D1', boq_line_id='L1', boq_item='RCC-M30', uom='Cum', today_erected_qty=1)
        with self.assertRaisesRegex(ValueError, 'Erected quantity'):
            self.validate_dpr(drawing, [row], {})

    def test_dpr_needs_approved_line_and_working_drawing(self):
        drawing = Doc(name='D1', project='P1', main_area='A1', status=GFC, boq_items=[boq(approved_qty=0)])
        row = self.item_cls(drawing='D1', boq_line_id='L1', boq_item='RCC-M30', uom='Cum', today_executed_qty=1)
        with self.assertRaisesRegex(ValueError, 'no approved quantity'):
            self.validate_dpr(drawing, [row], {})
        drawing = Doc(name='D1', project='P1', main_area='A1', status='Draft', boq_items=[boq()])
        with self.assertRaisesRegex(ValueError, 'GFC'):
            self.validate_dpr(drawing, [row], {})

    def test_dpr_rejects_cross_project_drawing(self):
        drawing = Doc(name='D2', project='P2', main_area='A1', status=GFC)
        with self.assertRaisesRegex(ValueError, 'must belong'):
            self.validate_dpr(drawing, [Doc(drawing='D2')], {})

    def test_dpr_materials_link_bom_lines_independent_of_work(self):
        drawing = Doc(name='D1', project='P1', main_area='A1', status=GFC, current_revision='0',
                      boq_items=[boq()], bom_items=[bom()])
        work = self.item_cls(drawing='D1', boq_line_id='L1', boq_item='RCC-M30', uom='Cum', today_executed_qty=2)
        used = Doc(drawing='D1', item_code='TMT-16', uom='Kg', qty_consumed=40)
        extra = Doc(drawing='D1', item_code='BINDING-WIRE', uom='Kg', qty_consumed=2)
        self.validate_dpr(drawing, [work], {}, [used, extra])
        self.assertEqual((used.bom_line_id, used.revision_no), ('M1', '0'))
        self.assertIsNone(extra.bom_line_id)  # not in the BOM: allocated to the drawing only

    def test_cancel_stock_then_rebuild_drawing_once(self):
        events = []
        entry = Doc(docstatus=1, cancel=lambda: events.append('cancel-stock'))
        dpr = self.dpr_module.DailyProgressReport(docstatus=2, stock_entry='SE1', progress_items=[Doc(drawing='D1'), Doc(drawing='D1')])
        with patch.object(self.frappe, 'get_doc', return_value=entry), \
                patch.object(self.dpr_module, 'refresh_drawing', side_effect=lambda name: events.append('refresh-' + name)):
            dpr.on_cancel()
        self.assertEqual(events, ['cancel-stock', 'refresh-D1'])

    # ------------------------------------------------------------------ procurement
    def test_ambiguous_item_without_line_reference_is_rejected(self):
        module = self.loaded['amp.amp.boq']
        drawing = Doc(name='D1', boq_items=[boq('A'), boq('B')])
        with self.assertRaisesRegex(ValueError, 'unambiguous'):
            module.boq_line(drawing, item_code='RCC-M30', uom='Cum')
        self.assertEqual(module.boq_line(drawing, 'B', 'RCC-M30').boq_line_id, 'B')

    def test_budget_guard_uses_approved_bom_and_draft_requests(self):
        module = self.loaded['amp.amp.transactions']
        drawing = Doc(name='D1', bom_items=[bom(approved_qty=100, qty=500)])
        doc = Doc(name='NEW', items=[Doc(custom_amp_drawing='D1', custom_amp_bom_line_id='M1', item_code='TMT-16', uom='Kg', qty=25)])
        with patch.object(module, 'lock_drawing'), patch.object(module, 'stock_factor', return_value=1), \
                patch.object(module, 'material_totals', return_value={'M1': {'requested_qty': 60, 'draft_requested_qty': 20}}), \
                patch.object(self.frappe, 'get_doc', return_value=drawing):
            with self.assertRaisesRegex(ValueError, 'exceeds'):
                module.validate_request_budget(doc)
            doc.items[0].qty = 20
            module.validate_request_budget(doc)

    def test_material_request_needs_bom_line_but_stock_entry_may_use_drawing_only(self):
        module = self.loaded['amp.amp.transactions']
        self.frappe.tables['Project'] = [Row(name='P1', company='C1')]
        drawing = Doc(name='D1', project='P1', status=GFC, current_revision='0', bom_items=[bom()])
        stock = Doc(doctype='Stock Entry', company='C1', items=[Doc(idx=1, custom_amp_drawing='D1', item_code='BINDING-WIRE')])
        with patch.object(self.frappe, 'get_doc', return_value=drawing):
            module.validate_transaction(stock)
            self.assertEqual((stock.items[0].custom_amp_revision_no, stock.items[0].project), ('0', 'P1'))
            request = Doc(doctype='Material Request', company='C1', material_request_type='Purchase',
                          items=[Doc(idx=1, custom_amp_drawing='D1', item_code='BINDING-WIRE')])
            with self.assertRaisesRegex(ValueError, 'not an unambiguous BOM line'):
                module.validate_transaction(request)

    def test_inherited_references_need_no_drawing_permission(self):
        module = self.loaded['amp.amp.transactions']
        self.frappe.tables['Project'] = [Row(name='P1', company='C1')]
        drawing = Doc(name='D1', project='P1', status=GFC, current_revision='0', bom_items=[bom()],
                      check_permission=Mock(side_effect=PermissionError('no drawing access')))
        order = Doc(doctype='Purchase Order', company='C1', items=[Doc(idx=1, item_code='TMT-16')])
        source = Row(custom_amp_drawing='D1', custom_amp_revision_no='0', custom_amp_bom_line_id='M1')
        with patch.object(module, 'upstream_reference', return_value=source), patch.object(self.frappe, 'get_doc', return_value=drawing):
            module.validate_transaction(order)
        self.assertEqual(order.items[0].custom_amp_bom_line_id, 'M1')

    def test_procurement_rejects_unapproved_drawing_and_missing_warehouse(self):
        module = self.loaded['amp.amp.api.procurement']
        with patch.object(module, 'lock_drawing'), patch.object(self.frappe, 'get_doc', return_value=Doc(name='D1', status='Draft')):
            with self.assertRaisesRegex(ValueError, 'GFC'):
                module.create_material_request_from_drawing('D1')
        self.frappe.tables['Project'] = [Row(name='P1')]
        drawing = Doc(name='D1', project='P1', status=GFC, bom_items=[bom()])
        with patch.object(module, 'lock_drawing'), patch.object(self.frappe, 'get_doc', return_value=drawing):
            with self.assertRaisesRegex(ValueError, 'Site Warehouse'):
                module.create_material_request_from_drawing('D1')

    def test_stock_conversion_uses_persisted_transaction_factor(self):
        module = self.loaded['amp.amp.transactions']
        self.assertEqual(module.stock_qty({'doctype': 'Purchase Receipt Item', 'qty': 2, 'conversion_factor': 100, 'stock_qty': 200}), 200)
        self.assertEqual(module.stock_qty({'doctype': 'Stock Entry Detail', 'qty': 2, 'conversion_factor': 100, 'transfer_qty': 200}), 200)
