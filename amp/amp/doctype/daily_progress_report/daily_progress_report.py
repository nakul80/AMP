"""Daily Progress Report: work done against BOQ lines, materials used against BOM lines."""
import frappe
from frappe import _
from frappe.model.document import Document
from amp.amp.boq import (WORKING_STATUSES, bom_line, boq_line, execution_totals, line_progress, lock_drawing,
                         refresh_drawing, validate_location)
from amp.amp.quantities import number, structural_progress_values


class DailyProgressReport(Document):
    def validate(self):
        validate_location(self.project, self.main_area, self.sub_area)
        if not self.progress_items:
            frappe.throw(_("At least one progress item must be logged."))
        drawings = {}
        for name in sorted({r.drawing for r in self.progress_items if r.drawing}):
            lock_drawing(name)
            drawing = self.load_drawing(name, for_update=True)
            if drawing.status not in WORKING_STATUSES:
                frappe.throw(_("Progress can only be logged against GFC drawings (or drawings Under Revision). {0} is {1}.").format(name, drawing.status))
            drawings[name] = (drawing, execution_totals(name, for_update=True))
        seen = set()
        for row in self.progress_items:
            if not row.drawing:
                frappe.throw(_("Progress row {0}: select a drawing.").format(row.idx))
            drawing, totals = drawings[row.drawing]
            self.validate_progress_row(row, drawing, totals, seen)
        if not any(number(r.today_executed_qty) > 0 or number(r.today_fabricated_qty) > 0 or number(r.today_erected_qty) > 0
                   for r in self.progress_items):
            frappe.throw(_("Enter a positive quantity for at least one activity."))
        self.validate_materials({name: value[0] for name, value in drawings.items()})
        if self.auto_create_stock_entry and self.material_consumptions:
            if not self.source_warehouse:
                frappe.throw(_("Select a source warehouse for stock posting."))
            if self.stock_entry_type == "Material Transfer" and not self.target_warehouse:
                frappe.throw(_("Select a WIP target warehouse for material transfer."))

    def load_drawing(self, name, for_update=False):
        drawing = frappe.get_doc("Project Drawing", name, for_update=for_update)
        drawing.check_permission("read")
        if drawing.project != self.project or drawing.main_area != self.main_area or (self.sub_area and drawing.sub_area != self.sub_area):
            frappe.throw(_("Drawing {0} must belong to this DPR's Project, Main Area and selected Sub Area.").format(name))
        return drawing

    def validate_progress_row(self, row, drawing, totals, seen):
        line = boq_line(drawing, row.boq_line_id, row.boq_item, row.uom)
        if (drawing.name, line.boq_line_id) in seen:
            frappe.throw(_("Log each BOQ line only once per DPR."))
        seen.add((drawing.name, line.boq_line_id))
        if any(number(row.get(f)) < 0 for f in ("today_executed_qty", "today_fabricated_qty", "today_erected_qty")):
            frappe.throw(_("Progress row {0}: quantities cannot be negative.").format(row.idx))
        if number(line.approved_qty) <= 0:
            frappe.throw(_("Progress row {0}: {1} has no approved quantity on {2}. Issue a revision first.").format(row.idx, line.item_code, drawing.name))
        row.boq_line_id = line.boq_line_id
        row.boq_item = line.item_code
        row.discipline = line.discipline or drawing.discipline
        row.uom = line.uom
        row.revision_no = drawing.current_revision
        row.drawing_budget_qty = line.approved_qty
        state = totals.get(line.boq_line_id, {})
        row.previously_executed_qty = line_progress(line, state)
        if line.discipline == "Structural":
            row.previously_fabricated_qty = state.get("fabricated", 0)
            row.previously_erected_qty = state.get("erected", 0)
            try:
                after = structural_progress_values(line.approved_qty, line.fabrication_progress_weight, line.erection_progress_weight,
                    number(row.previously_fabricated_qty) + number(row.today_fabricated_qty),
                    number(row.previously_erected_qty) + number(row.today_erected_qty))
            except ValueError as error:
                frappe.throw(_("Progress row {0}: {1}.").format(row.idx, _(str(error))))
            # The combined quantity is derived from the stages, never entered.
            row.today_executed_qty = round(after["executed_qty"] - number(row.previously_executed_qty), 3)
        else:
            if number(row.today_fabricated_qty) or number(row.today_erected_qty):
                frappe.throw(_("Progress row {0}: fabricated and erected quantities apply to Structural lines only.").format(row.idx))
            row.previously_fabricated_qty = row.previously_erected_qty = 0
        row.validate()

    def validate_materials(self, drawings):
        for row in self.material_consumptions or []:
            if number(row.qty_consumed) <= 0:
                frappe.throw(_("Material row {0}: quantity must be positive.").format(row.idx))
            if not row.drawing:
                if row.bom_line_id:
                    frappe.throw(_("Material row {0}: select a drawing for the BOM reference.").format(row.idx))
                row.revision_no = None
                continue
            drawing = drawings.get(row.drawing) or self.load_drawing(row.drawing)
            drawings[row.drawing] = drawing
            line = bom_line(drawing, row.bom_line_id, row.item_code)
            if row.bom_line_id and not line:
                frappe.throw(_("Material row {0}: the BOM reference does not match {1} on drawing {2}.").format(row.idx, row.item_code, drawing.name))
            # Materials outside the drawing BOM stay allocated to the drawing only.
            row.bom_line_id = line.bom_line_id if line else None
            row.revision_no = drawing.current_revision

    def on_submit(self):
        for name in sorted({r.drawing for r in self.progress_items}):
            refresh_drawing(name)
        if self.auto_create_stock_entry:
            from amp.amp.api.stock_entry import make_stock_entry_from_dpr
            entry = make_stock_entry_from_dpr(self)
            if entry:
                self.db_set("stock_entry", entry.name)

    def on_cancel(self):
        if self.stock_entry:
            entry = frappe.get_doc("Stock Entry", self.stock_entry)
            if entry.docstatus == 1:
                entry.cancel()
        for name in sorted({r.drawing for r in self.progress_items}):
            refresh_drawing(name)
