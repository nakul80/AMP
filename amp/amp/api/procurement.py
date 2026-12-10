import frappe
from frappe import _
from frappe.utils import add_days, nowdate
from amp.amp.boq import WORKING_STATUSES, lock_drawing, refresh_drawing, stock_factor
from amp.amp.quantities import number


@frappe.whitelist()
def create_material_request_from_drawing(drawing_no):
    """Draft a Purchase Material Request for every BOM line with an unrequested approved budget."""
    lock_drawing(drawing_no)
    drawing = frappe.get_doc("Project Drawing", drawing_no, for_update=True)
    drawing.check_permission("read")
    if drawing.status not in WORKING_STATUSES:
        frappe.throw(_("Only GFC drawings (or drawings Under Revision) can be procured. {0} is {1}.").format(drawing.name, drawing.status))
    if not drawing.get("bom_items"):
        frappe.throw(_("Drawing {0} has no BOM. Add materials to the BOM and issue a revision.").format(drawing.name))
    warehouse = frappe.db.get_value("Project", drawing.project, "custom_amp_site_warehouse")
    if not warehouse:
        frappe.throw(_("Set a Site Warehouse on Project {0} (AMP Construction section) before creating Material Requests.").format(drawing.project))
    refresh_drawing(drawing_no)
    drawing.reload()
    items = [r for r in drawing.bom_items if number(r.balance_to_order) > 0]
    if not items:
        frappe.throw(_("No remaining approved BOM budget. Submitted and draft requests already reserve these quantities."))
    mr = frappe.new_doc("Material Request")
    mr.material_request_type = "Purchase"
    mr.company = frappe.db.get_value("Project", drawing.project, "company") or frappe.defaults.get_user_default("Company")
    mr.transaction_date = nowdate()
    mr.schedule_date = add_days(nowdate(), 7)
    mr.remarks = _("Procurement against drawing {0}, revision {1}").format(drawing.name, drawing.current_revision)
    for row in items:
        mr.append("items", dict(item_code=row.item_code, qty=row.balance_to_order, uom=row.uom,
            conversion_factor=stock_factor(row.item_code, row.uom),
            schedule_date=mr.schedule_date, project=drawing.project, warehouse=warehouse,
            custom_amp_drawing=drawing.name, custom_amp_revision_no=drawing.current_revision,
            custom_amp_bom_line_id=row.bom_line_id))
    mr.insert()
    return mr.name
