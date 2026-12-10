"""Propagate row-level drawing BOM references and reconcile ERPNext transactions."""
import frappe
from frappe import _
from amp.amp.boq import WORKING_STATUSES, bom_line, lock_drawing, stock_factor
from amp.amp.quantities import number

TRANSACTIONS = (
    ("Material Request", "Material Request Item", "transaction_date"),
    ("Purchase Order", "Purchase Order Item", "transaction_date"),
    ("Purchase Receipt", "Purchase Receipt Item", "posting_date"),
    ("Stock Entry", "Stock Entry Detail", "posting_date"),
)
REFERENCES = ("custom_amp_drawing", "custom_amp_revision_no", "custom_amp_bom_line_id")
MEASURES = {"Material Request": "requested_qty", "Purchase Order": "ordered_qty", "Purchase Receipt": "received_qty"}


def stock_qty(row):
    # ERPNext's persisted stock quantity includes the transaction's conversion factor.
    field = "transfer_qty" if row.get("doctype") == "Stock Entry Detail" else "stock_qty"
    if row.get(field) is not None:
        return number(row.get(field))
    return number(row.get("qty")) * number(row.get("conversion_factor") or 1)


def material_totals(drawing, exclude_request=None):
    """Stock-UOM quantities per BOM line: draft and submitted requests, orders, receipts."""
    totals = {}
    for parenttype, childtype, _date in TRANSACTIONS[:3]:
        extra = " and p.material_request_type='Purchase'" if parenttype == "Material Request" else ""
        # Table names are fixed constants, values are parameterized.
        rows = frappe.db.sql(f"""select i.*, p.docstatus as parent_status from `tab{childtype}` i
            inner join `tab{parenttype}` p on p.name=i.parent
            where i.custom_amp_drawing=%s and i.parenttype=%s and p.docstatus<2{extra} for update""",
            (drawing, parenttype), as_dict=True)
        for row in rows:
            if parenttype == "Material Request" and row.parent == exclude_request:
                continue
            if not row.custom_amp_bom_line_id:
                continue
            field = MEASURES[parenttype]
            if row.parent_status == 0:
                if parenttype != "Material Request":
                    continue
                field = "draft_requested_qty"
            bucket = totals.setdefault(row.custom_amp_bom_line_id, {})
            bucket[field] = bucket.get(field, 0) + stock_qty(row)
    return totals


def upstream_reference(doc, row):
    if doc.doctype == "Purchase Order" and row.get("material_request_item"):
        source = frappe.db.get_value("Material Request Item", row.material_request_item, [*REFERENCES, "parent"], as_dict=True)
        if source and row.material_request != source.parent:
            frappe.throw(_("Row {0}: Material Request row does not belong to the selected request.").format(row.idx))
        return source
    if doc.doctype == "Purchase Receipt" and row.get("purchase_order_item"):
        source = frappe.db.get_value("Purchase Order Item", row.purchase_order_item, [*REFERENCES, "parent"], as_dict=True)
        if source and row.purchase_order != source.parent:
            frappe.throw(_("Row {0}: Purchase Order row does not belong to the selected order.").format(row.idx))
        return source
    return None


def validate_transaction(doc, method=None):
    for row in doc.get("items") or []:
        source = upstream_reference(doc, row)
        if source:
            for field in REFERENCES:
                row.set(field, source.get(field))
        if not row.get("custom_amp_drawing"):
            if row.get("custom_amp_bom_line_id") or row.get("custom_amp_revision_no"):
                frappe.throw(_("Row {0}: a drawing is required for an AMP BOM reference.").format(row.idx))
            continue
        drawing = frappe.get_doc("Project Drawing", row.custom_amp_drawing)
        if not source:
            # References copied from an upstream document need no drawing access by buyers/storekeepers.
            drawing.check_permission("read")
        project = row.get("project") or doc.get("project")
        if project and project != drawing.project:
            frappe.throw(_("Row {0}: transaction Project must match the drawing Project.").format(row.idx))
        row.project = drawing.project
        company = frappe.db.get_value("Project", drawing.project, "company")
        if company and doc.company != company:
            frappe.throw(_("Transaction Company must match the drawing Project Company."))
        line = bom_line(drawing, row.get("custom_amp_bom_line_id"), row.item_code)
        if not line and doc.doctype == "Stock Entry" and not row.get("custom_amp_bom_line_id"):
            # A material outside the drawing BOM (e.g. binding wire) stays allocated to the drawing only.
            row.custom_amp_revision_no = row.get("custom_amp_revision_no") or drawing.current_revision
            continue
        if not line:
            frappe.throw(_("Row {0}: {1} is not an unambiguous BOM line of drawing {2}.").format(row.idx, row.item_code, drawing.name))
        row.custom_amp_bom_line_id = line.bom_line_id
        if doc.doctype == "Material Request":
            if drawing.status not in WORKING_STATUSES or doc.material_request_type != "Purchase":
                frappe.throw(_("AMP material requests need a GFC (or Under Revision) drawing and the Purchase purpose."))
            row.custom_amp_revision_no = drawing.current_revision
        elif not row.get("custom_amp_revision_no"):
            row.custom_amp_revision_no = drawing.current_revision
    if doc.doctype == "Material Request":
        validate_request_budget(doc)


def validate_request_budget(doc):
    names = sorted({r.custom_amp_drawing for r in doc.items if r.get("custom_amp_drawing")})
    for name in names:
        lock_drawing(name)
        drawing = frappe.get_doc("Project Drawing", name, for_update=True)
        existing = material_totals(name, exclude_request=doc.name)
        requested = {}
        for row in doc.items:
            if row.get("custom_amp_drawing") == name:
                qty = number(row.qty) * stock_factor(row.item_code, row.uom)
                requested[row.custom_amp_bom_line_id] = requested.get(row.custom_amp_bom_line_id, 0) + qty
        for line_id, qty in requested.items():
            line = bom_line(drawing, line_id)
            used = existing.get(line_id, {})
            budget = number(line.approved_qty) * (1 + number(line.wastage_percent) / 100)
            available = budget * stock_factor(line.item_code, line.uom) - used.get("requested_qty", 0) - used.get("draft_requested_qty", 0)
            if qty > available + 0.000001:
                frappe.throw(_("Material request exceeds the remaining approved BOM budget for {0} on drawing {1}. Draft requests also reserve quantities.").format(line.item_code, name))


def transaction_changed(doc, method=None):
    from amp.amp.boq import refresh_drawing
    names = {r.get("custom_amp_drawing") for r in doc.get("items") or []}
    before = doc.get_doc_before_save()
    if before:
        names.update(r.get("custom_amp_drawing") for r in before.get("items") or [])
    for name in sorted(n for n in names if n):
        refresh_drawing(name)
