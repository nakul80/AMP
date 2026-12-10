"""AMP 0.1.0: split each drawing into BOQ (work) and BOM (materials) and move revisions into the drawing.

Line references are reused, so existing DPR, Material Request, Purchase Order,
Purchase Receipt and Stock Entry rows stay attached to the same line.
"""
import json
from uuid import uuid4
import frappe
from amp.setup import install

GFC = "Good For Construction (GFC)"
ISSUED_STATUSES = (GFC, "As-Built", "Superseded")
TRANSACTION_CHILDREN = ("Material Request Item", "Purchase Order Item", "Purchase Receipt Item", "Stock Entry Detail")
BOQ_FIELDS = ("boq_line_id", "item_code", "uom", "discipline", "progress_weight",
              "fabrication_progress_weight", "erection_progress_weight", "item_name", "description")
BOM_FIELDS = ("bom_line_id", "item_code", "uom", "wastage_percent", "item_name", "description")


def execute():
    install()  # adds custom_amp_bom_line_id and custom_amp_revision_no
    revisions = old_revisions()
    names = {r.name: r.revision_no for r in revisions}
    move_transaction_references(names)
    if frappe.db.has_column("Drawing BOQ Item", "estimated_qty"):
        prepare_old_lines()
        split_drawing_lines()
        move_revisions(revisions)
    move_dpr_references(names)
    optional_step("delete the old Drawing Revision doctype", drop_revision_doctype)
    from amp.amp.boq import refresh_drawing
    for drawing in frappe.get_all("Project Drawing", pluck="name"):
        optional_step(f"refresh drawing {drawing}", refresh_drawing, drawing)
    from amp.amp.patches.v0_0_1.sync_workspace import execute as sync_workspace
    sync_workspace()


def optional_step(label, function, *args):
    """Run a step that must not block the migration; undo its partial writes if it fails."""
    frappe.db.savepoint("amp_v0_1_0")
    try:
        function(*args)
    except Exception:
        frappe.db.rollback(save_point="amp_v0_1_0")
        frappe.log_error(title=f"AMP 0.1.0: could not {label}")


def old_revisions():
    if not frappe.db.table_exists("Drawing Revision"):
        return []
    return frappe.db.sql("""select name, drawing, revision_no, issue_date, revision_status, drawing_file,
        revision_notes, approved_by, creation from `tabDrawing Revision` order by issue_date, creation""", as_dict=True)


def move_transaction_references(revision_names):
    for child in TRANSACTION_CHILDREN:
        if frappe.db.has_column(child, "custom_amp_boq_line_id"):
            frappe.db.sql(f"""update `tab{child}` set custom_amp_bom_line_id=custom_amp_boq_line_id
                where ifnull(custom_amp_bom_line_id, '')='' and ifnull(custom_amp_boq_line_id, '')!=''""")
        if frappe.db.has_column(child, "custom_amp_revision"):
            # The old Link held the revision document name; the new text field holds the revision number.
            for old, revision_no in revision_names.items():
                frappe.db.sql(f"update `tab{child}` set custom_amp_revision_no=%s where custom_amp_revision=%s", (revision_no, old))
        for fieldname in ("custom_amp_boq_line_id", "custom_amp_revision"):
            name = f"{child}-{fieldname}"
            if frappe.db.exists("Custom Field", name):
                frappe.delete_doc("Custom Field", name, ignore_permissions=True)


def prepare_old_lines():
    """Give every old line a reference and valid Structural stage weights before splitting."""
    for name in frappe.db.sql_list("select name from `tabDrawing BOQ Item` where ifnull(boq_line_id, '')=''"):
        frappe.db.set_value("Drawing BOQ Item", name, "boq_line_id", uuid4().hex, update_modified=False)
    frappe.db.sql("""update `tabDrawing BOQ Item` set fabrication_progress_weight=50, erection_progress_weight=50
        where discipline='Structural' and ifnull(fabrication_progress_weight, 0)=0 and ifnull(erection_progress_weight, 0)=0""")


def is_stock(item_code, cache={}):
    if item_code not in cache:
        cache[item_code] = bool(frappe.db.get_value("Item", item_code, "is_stock_item"))
    return cache[item_code]


def has_progress(drawing, line_id):
    return bool(frappe.db.sql("""select 1 from `tabDaily Progress Item`
        where drawing=%s and boq_line_id=%s limit 1""", (drawing, line_id)))


def split_drawing_lines():
    """Stock items move to the BOM; work items (and lines with site progress) stay in the BOQ."""
    rows = frappe.db.sql("""select i.*, d.status as drawing_status from `tabDrawing BOQ Item` i
        inner join `tabProject Drawing` d on d.name=i.parent
        where i.parenttype='Project Drawing' order by i.parent, i.idx""", as_dict=True)
    bom_idx = {}
    for row in rows:
        quantity = float(row.estimated_qty or 0)
        approved = quantity if row.drawing_status in ISSUED_STATUSES else 0
        if is_stock(row.item_code):
            bom_idx[row.parent] = bom_idx.get(row.parent, 0) + 1
            frappe.get_doc(dict(doctype="Drawing BOM Item", parent=row.parent, parenttype="Project Drawing",
                parentfield="bom_items", idx=bom_idx[row.parent], item_code=row.item_code, item_name=row.item_name,
                description=row.description, uom=row.uom, qty=quantity, approved_qty=approved,
                wastage_percent=row.wastage_percent, bom_line_id=row.boq_line_id)).db_insert()
            if not has_progress(row.parent, row.boq_line_id):
                frappe.db.delete("Drawing BOQ Item", {"name": row.name})
                continue
        frappe.db.set_value("Drawing BOQ Item", row.name, {"qty": quantity, "approved_qty": approved}, update_modified=False)


def move_revisions(revisions):
    """Issued revisions become history rows with a quantity snapshot; drafts are dropped."""
    by_drawing = {}
    for revision in revisions:
        if revision.revision_status in ("Approved - GFC", "Superseded") and frappe.db.exists("Project Drawing", revision.drawing):
            by_drawing.setdefault(revision.drawing, []).append(revision)
    for drawing, issued in by_drawing.items():
        for idx, revision in enumerate(issued, start=1):
            items = frappe.db.sql("""select * from `tabDrawing BOQ Item`
                where parenttype='Drawing Revision' and parent=%s order by idx""", (revision.name,), as_dict=True)
            snapshot = {"boq_items": [], "bom_items": []}
            for item in items:
                entry = dict(qty=float(item.estimated_qty or 0))
                if is_stock(item.item_code):
                    entry.update({f: item.get(f) for f in BOM_FIELDS if f != "bom_line_id"}, bom_line_id=item.boq_line_id)
                    snapshot["bom_items"].append(entry)
                else:
                    entry.update({f: item.get(f) for f in BOQ_FIELDS})
                    snapshot["boq_items"].append(entry)
            frappe.get_doc(dict(doctype="Drawing Revision Log", parent=drawing, parenttype="Project Drawing",
                parentfield="revisions", idx=idx, revision_no=revision.revision_no, revision_date=revision.issue_date,
                alteration=revision.revision_notes, drawing_file=revision.drawing_file, approved_by=revision.approved_by,
                issued_on=revision.creation, snapshot=json.dumps(snapshot, sort_keys=True, default=str))).db_insert()
        latest = issued[-1]
        frappe.db.set_value("Project Drawing", drawing, dict(current_revision=latest.revision_no,
            revision_date=latest.issue_date, revision_alteration=latest.revision_notes,
            approved_by=latest.approved_by), update_modified=False)
    frappe.db.sql("delete from `tabDrawing BOQ Item` where parenttype='Drawing Revision'")


def move_dpr_references(revision_names):
    for doctype in ("Daily Progress Item", "DPR Material Consumption"):
        if frappe.db.has_column(doctype, "drawing_revision"):
            for old, revision_no in revision_names.items():
                frappe.db.sql(f"update `tab{doctype}` set revision_no=%s where drawing_revision=%s", (revision_no, old))
    if frappe.db.has_column("DPR Material Consumption", "boq_line_id"):
        frappe.db.sql("""update `tabDPR Material Consumption` set bom_line_id=boq_line_id
            where ifnull(bom_line_id, '')='' and ifnull(boq_line_id, '')!=''""")


def drop_revision_doctype():
    if not frappe.db.exists("DocType", "Drawing Revision"):
        return
    # Called through optional_step: an orphaned, unused doctype must not block the migration.
    frappe.db.delete("Drawing Revision")
    frappe.delete_doc("DocType", "Drawing Revision", force=True, ignore_permissions=True)
