"""Compare the quantities of two issued revisions, or of a revision and the working copy."""
import json
import frappe
from frappe import _
from amp.amp.doctype.project_drawing.project_drawing import snapshot

WORKING = "Working Copy"
TABLE_LABELS = {"boq_items": "BOQ", "bom_items": "BOM"}
ID_FIELDS = {"boq_items": "boq_line_id", "bom_items": "bom_line_id"}


def revision_snapshot(doc, revision):
    if revision == WORKING:
        return snapshot(doc, working=True)
    row = next((r for r in doc.get("revisions") or [] if r.revision_no == revision), None)
    if not row:
        frappe.throw(_("Revision {0} is not issued on drawing {1}.").format(revision, doc.name))
    return json.loads(row.snapshot or "{}")


@frappe.whitelist()
def compare_revisions(drawing, from_revision, to_revision=WORKING):
    doc = frappe.get_doc("Project Drawing", drawing)
    doc.check_permission("read")
    before, after = revision_snapshot(doc, from_revision), revision_snapshot(doc, to_revision)
    items = []
    for table, label in TABLE_LABELS.items():
        id_field = ID_FIELDS[table]
        old = {r[id_field]: r for r in before.get(table, [])}
        new = {r[id_field]: r for r in after.get(table, [])}
        for line_id in [*old, *(k for k in new if k not in old)]:
            a, b = old.get(line_id), new.get(line_id)
            row = b or a
            qty1 = float(a["qty"]) if a else 0.0
            qty2 = float(b["qty"]) if b else 0.0
            variance = round(qty2 - qty1, 3)
            status = (_("Added") if not a else _("Removed") if not b else _("Increased") if variance > 0
                      else _("Decreased") if variance < 0 else _("Unchanged"))
            items.append(dict(table=label, item_code=row.get("item_code"), item_name=row.get("item_name") or "",
                discipline=row.get("discipline") or "", uom=row.get("uom"), rev1_qty=qty1, rev2_qty=qty2,
                variance=variance, status=status))
    return dict(rev1_title=f"{doc.name} ({from_revision})", rev2_title=f"{doc.name} ({to_revision})", items=items)
