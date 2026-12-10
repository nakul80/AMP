import json
import frappe
from frappe import _
from amp.amp.boq import WORKING_STATUSES, execution_totals, line_progress, validate_location
from amp.amp.quantities import number


def working_drawings(project, main_area=None, sub_area=None, drawing=None):
    validate_location(project, main_area, sub_area)
    filters = dict(project=project, status=["in", list(WORKING_STATUSES)])
    for field, value in (("main_area", main_area), ("sub_area", sub_area), ("name", drawing)):
        if value:
            filters[field] = value
    return [frappe.get_doc("Project Drawing", name)
            for name in frappe.get_list("Project Drawing", filters=filters, pluck="name", limit_page_length=0)]


@frappe.whitelist()
def get_pending_drawing_items(project, main_area=None, sub_area=None, drawing=None, discipline=None):
    """Open BOQ (work) lines with an approved quantity, for DPR entry."""
    if not project:
        return []
    results = []
    for doc in working_drawings(project, main_area, sub_area, drawing):
        totals = execution_totals(doc.name)
        for row in doc.get("boq_items") or []:
            row_discipline = row.discipline or doc.discipline
            approved = number(row.approved_qty)
            if approved <= 0 or (discipline and row_discipline != discipline):
                continue
            state = totals.get(row.boq_line_id, {})
            executed = line_progress(row, state)
            is_structural = row.discipline == "Structural"
            if executed >= approved and (not is_structural or state.get("erected", 0) >= approved):
                continue
            results.append(dict(drawing=doc.name, drawing_title=doc.drawing_title, revision=doc.current_revision,
                discipline=row_discipline, main_area=doc.main_area, sub_area=doc.sub_area,
                boq_line_id=row.boq_line_id, item_code=row.item_code, item_name=row.item_name,
                description=row.description, uom=row.uom, approved_qty=approved,
                executed_qty=executed, balance_to_execute=max(0, approved - executed),
                is_structural=is_structural,
                fabricated_qty=state.get("fabricated", 0), erected_qty=state.get("erected", 0),
                fabrication_progress_weight=number(row.fabrication_progress_weight),
                erection_progress_weight=number(row.erection_progress_weight)))
    return results


@frappe.whitelist()
def get_drawing_materials(project, main_area=None, sub_area=None, drawing=None):
    """Approved BOM (material) lines, for recording material used on site."""
    if not project:
        return []
    results = []
    for doc in working_drawings(project, main_area, sub_area, drawing):
        for row in doc.get("bom_items") or []:
            if number(row.approved_qty) <= 0:
                continue
            results.append(dict(drawing=doc.name, bom_line_id=row.bom_line_id, item_code=row.item_code,
                item_name=row.item_name, uom=row.uom, budget_qty=number(row.total_budget_qty),
                received_qty=number(row.received_qty),
                is_stock_item=frappe.db.get_value("Item", row.item_code, "is_stock_item")))
    return results


@frappe.whitelist()
def submit_quick_progress(payload):
    data = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(data, dict) or not data.get("project") or not data.get("main_area"):
        frappe.throw(_("Project and Main Area are required for a DPR."))
    items = data.get("items") or []
    materials = data.get("materials") or []
    if any(number(i.get(f)) < 0 for i in items for f in ("today_qty", "fabricated_qty", "erected_qty")) or \
            any(number(m.get("qty")) < 0 for m in materials):
        frappe.throw(_("Quantities cannot be negative."))
    valid = [i for i in items if any(number(i.get(f)) > 0 for f in ("today_qty", "fabricated_qty", "erected_qty"))]
    if not valid:
        frappe.throw(_("No quantities entered to log progress."))
    dpr = frappe.new_doc("Daily Progress Report")
    for field in ("project", "main_area", "sub_area", "contractor", "source_warehouse"):
        dpr.set(field, data.get(field))
    dpr.posting_date = data.get("posting_date") or frappe.utils.nowdate()
    dpr.general_remarks = data.get("remarks") or ""
    for item in valid:
        dpr.append("progress_items", dict(drawing=item.get("drawing"), boq_item=item.get("item_code"),
            boq_line_id=item.get("boq_line_id"), activity_description=item.get("description") or item.get("item_name"),
            uom=item.get("uom"), location_grid=item.get("location_grid"),
            today_executed_qty=number(item.get("today_qty")),
            today_fabricated_qty=number(item.get("fabricated_qty")),
            today_erected_qty=number(item.get("erected_qty")), remarks=item.get("remarks")))
    # Materials are recorded against BOM lines, independent of the work quantities above.
    for material in materials:
        if number(material.get("qty")) > 0:
            dpr.append("material_consumptions", dict(item_code=material.get("item_code"),
                item_name=material.get("item_name"), uom=material.get("uom"), qty_consumed=number(material["qty"]),
                drawing=material.get("drawing"), bom_line_id=material.get("bom_line_id")))
    dpr.auto_create_stock_entry = 1 if dpr.source_warehouse and dpr.material_consumptions else 0
    dpr.stock_entry_type = "Material Issue"
    dpr.insert()
    dpr.submit()
    return dict(status="success", dpr_name=dpr.name, stock_entry=dpr.stock_entry)
