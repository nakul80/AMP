"""Drawing line identity, location boundaries and rebuilt operational quantities.

A Project Drawing holds two independent tables:

* BOQ (``boq_items``): work to be done, measured by Daily Progress Reports.
* BOM (``bom_items``): materials, procured through Material Requests, Purchase
  Orders, Purchase Receipts and issued through Stock Entries.

Each line keeps a stable reference (``boq_line_id`` / ``bom_line_id``) for its
whole life. Budgets always use ``approved_qty`` (the last issued revision);
``qty`` is the working quantity being drafted for the next revision.
"""
from uuid import uuid4
import frappe
from frappe import _
from amp.amp.quantities import number, structural_progress_values, unique_match

GFC = "Good For Construction (GFC)"
UNDER_REVISION = "Under Revision"
AS_BUILT = "As-Built"
# Design data may be edited only in these states.
EDITABLE_STATUSES = ("Draft", "Issued For Review", UNDER_REVISION)
# Site work and procurement continue on approved quantities in these states.
WORKING_STATUSES = (GFC, UNDER_REVISION)
# Reports include drawings that have (or had) an approved revision.
REPORTED_STATUSES = (GFC, UNDER_REVISION, AS_BUILT)

BOQ_COUNTERS = ("executed_qty", "balance_to_execute", "fabricated_qty", "erected_qty",
                "fabrication_balance_qty", "erection_balance_qty")
BOM_COUNTERS = ("total_budget_qty", "draft_requested_qty", "requested_qty", "ordered_qty",
                "received_qty", "balance_to_order")


def lock_drawing(name):
    # Serialize procurement, revisions and execution against the same drawing.
    frappe.db.sql("select name from `tabProject Drawing` where name=%s for update", (name,))


def validate_location(project, main_area=None, sub_area=None):
    frappe.get_doc("Project", project).check_permission("read")
    if main_area and frappe.db.get_value("Project Main Area", main_area, "project") != project:
        frappe.throw(_("Main Area does not belong to the selected Project."))
    if sub_area:
        area = frappe.db.get_value("Project Sub Area", sub_area, "main_area")
        if not area or (main_area and area != main_area) or frappe.db.get_value("Project Main Area", area, "project") != project:
            frappe.throw(_("Sub Area does not belong to the selected Project/Main Area."))


def ensure_line_ids(rows, id_field):
    seen = set()
    for row in rows:
        if not row.get(id_field):
            row.set(id_field, uuid4().hex)
        if row.get(id_field) in seen:
            frappe.throw(_("Duplicate line reference in row {0}. Add a new row instead of copying one.").format(row.idx))
        seen.add(row.get(id_field))


def validate_boq_rows(rows, existing_ids=()):
    ensure_line_ids(rows, "boq_line_id")
    for row in rows:
        for field in ("qty", "progress_weight", "fabrication_progress_weight", "erection_progress_weight"):
            if number(row.get(field)) < 0:
                frappe.throw(_("BOQ row {0}: quantities and weights cannot be negative.").format(row.idx))
        # Checked for new lines only, so a line with recorded progress never becomes unsaveable.
        if row.boq_line_id not in existing_ids and frappe.db.get_value("Item", row.item_code, "is_stock_item"):
            frappe.throw(_("BOQ row {0}: {1} is a stock item. The BOQ lists work; use a non-stock (service) item here and put materials in the BOM.").format(row.idx, row.item_code))
        # Stage weights matter only for Structural lines; others keep whatever value they have.
        if row.discipline == "Structural":
            if round(number(row.fabrication_progress_weight) + number(row.erection_progress_weight), 6) != 100:
                frappe.throw(_("BOQ row {0}: fabrication and erection weights must total 100%.").format(row.idx))


def validate_bom_rows(rows):
    ensure_line_ids(rows, "bom_line_id")
    for row in rows:
        for field in ("qty", "wastage_percent"):
            if number(row.get(field)) < 0:
                frappe.throw(_("BOM row {0}: quantity and wastage cannot be negative.").format(row.idx))
        stock_factor(row.item_code, row.uom)  # fails early when the UOM cannot be converted


def find_line(rows, id_field, line_id=None, item_code=None, uom=None):
    """Return one line by reference, or by a unique item (and UOM); None when ambiguous."""
    if line_id:
        matches = [r for r in rows if r.get(id_field) == line_id]
        row = matches[0] if len(matches) == 1 else None
    elif item_code:
        row = unique_match(rows, item_code, uom)
    else:
        row = None
    if row and item_code and row.item_code != item_code:
        return None
    return row


def boq_line(drawing, line_id=None, item_code=None, uom=None):
    row = find_line(drawing.get("boq_items") or [], "boq_line_id", line_id, item_code, None if line_id else uom)
    if not row:
        frappe.throw(_("Select a valid, unambiguous BOQ line of drawing {0}.").format(drawing.name))
    return row


def bom_line(drawing, line_id=None, item_code=None):
    return find_line(drawing.get("bom_items") or [], "bom_line_id", line_id, item_code)


def stock_factor(item_code, uom):
    stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
    if uom == stock_uom:
        return 1.0
    factor = frappe.db.get_value("UOM Conversion Detail", {"parent": item_code, "parenttype": "Item", "uom": uom}, "conversion_factor")
    if not factor or number(factor) <= 0:
        frappe.throw(_("No stock UOM conversion for item {0}, UOM {1}.").format(item_code, uom))
    return number(factor)


def execution_totals(drawing_name, for_update=False):
    """Sum submitted DPR quantities per BOQ line; never increment a stored counter."""
    locking = " for update" if for_update else ""
    rows = frappe.db.sql("""select i.boq_line_id, i.today_executed_qty, i.today_fabricated_qty, i.today_erected_qty
        from `tabDaily Progress Item` i inner join `tabDaily Progress Report` d on d.name=i.parent
        where d.docstatus=1 and i.parenttype='Daily Progress Report' and i.drawing=%s""" + locking,
        (drawing_name,), as_dict=True)
    totals = {}
    for row in rows:
        state = totals.setdefault(row.boq_line_id, {"executed": 0.0, "fabricated": 0.0, "erected": 0.0})
        state["executed"] += number(row.today_executed_qty)
        state["fabricated"] += number(row.today_fabricated_qty)
        state["erected"] += number(row.today_erected_qty)
    return totals


def line_progress(line, state):
    """Physical-equivalent executed quantity of a BOQ line against its approved quantity."""
    state = state or {}
    if line.discipline == "Structural":
        # Recomputed from the stages so a revised approved quantity is applied consistently.
        return structural_progress_values(line.approved_qty, line.fabrication_progress_weight,
            line.erection_progress_weight, state.get("fabricated"), state.get("erected"))["executed_qty"]
    return number(state.get("executed"))


def populate_operational_quantities(drawing):
    """Replace client/cached counters with authoritative transaction quantities."""
    from amp.amp.transactions import material_totals
    execution = execution_totals(drawing.name, for_update=True)
    for row in drawing.get("boq_items") or []:
        state = execution.get(row.boq_line_id, {})
        row.executed_qty = line_progress(row, state)
        structural = row.discipline == "Structural"
        row.fabricated_qty = state.get("fabricated", 0) if structural else 0
        row.erected_qty = state.get("erected", 0) if structural else 0
    materials = material_totals(drawing.name)
    for row in drawing.get("bom_items") or []:
        quantities = materials.get(row.bom_line_id, {})
        factor = stock_factor(row.item_code, row.uom)
        for field in ("draft_requested_qty", "requested_qty", "ordered_qty", "received_qty"):
            row.set(field, quantities.get(field, 0) / factor)


def refresh_drawing(name):
    lock_drawing(name)
    drawing = frappe.get_doc("Project Drawing", name, for_update=True)
    populate_operational_quantities(drawing)
    drawing.calculate_totals_and_progress()
    for row in drawing.get("boq_items") or []:
        frappe.db.set_value("Drawing BOQ Item", row.name, {f: row.get(f) for f in BOQ_COUNTERS}, update_modified=False)
    for row in drawing.get("bom_items") or []:
        frappe.db.set_value("Drawing BOM Item", row.name, {f: row.get(f) for f in BOM_COUNTERS}, update_modified=False)
    frappe.db.set_value("Project Drawing", name, "percent_progress", drawing.percent_progress, update_modified=False)
