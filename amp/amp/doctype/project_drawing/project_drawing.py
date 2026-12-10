"""Project Drawing: title block, BOQ (work), BOM (materials) and in-document revisions.

Revisions are part of the drawing. Every transaction links to the drawing name
and a stable line reference, so issuing a revision never breaks a link.
"""
import json
import re
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime
from amp.amp.boq import (EDITABLE_STATUSES, GFC, UNDER_REVISION, populate_operational_quantities,
                         validate_bom_rows, validate_boq_rows, validate_location)
from amp.amp.quantities import number, weighted_completion

TABLES = {
    # table: (line reference, fields that define the line's identity, design fields frozen outside revisions)
    "boq_items": ("boq_line_id", ("item_code", "uom", "discipline"),
                  ("item_code", "uom", "discipline", "qty", "progress_weight",
                   "fabrication_progress_weight", "erection_progress_weight")),
    "bom_items": ("bom_line_id", ("item_code", "uom"), ("item_code", "uom", "qty", "wastage_percent")),
}
SNAPSHOT_TEXT = ("item_name", "description")
REVISION_FIELDS = ("revision_no", "revision_date", "alteration", "drawing_file", "designed_by", "drawn_by",
                   "checked_by", "approved_by", "issued_by", "issued_on", "snapshot")
SIGNATORIES = ("designed_by", "drawn_by", "checked_by", "approved_by")
STATUS_CHANGES = {
    None: {"Draft", "Issued For Review"},
    "Draft": {"Issued For Review", "Superseded"},
    "Issued For Review": {"Draft", "Superseded"},
    GFC: {UNDER_REVISION, "As-Built", "Superseded"},
    UNDER_REVISION: {"Superseded"},
    "As-Built": {UNDER_REVISION, "Superseded"},
    "Superseded": set(),
}


def drawing_name(drawing_no, sheet_no=None):
    """2609-704 + sheet 24 -> 2609-704-sh24 (the drawing's own reference table spells it this way)."""
    drawing_no = (drawing_no or "").strip()
    sheet = normalise_sheet(sheet_no)
    return f"{drawing_no}-sh{sheet}" if sheet else drawing_no


def normalise_sheet(sheet_no):
    return re.sub(r"^(sheet|sh)\s*[-.]?\s*", "", (sheet_no or "").strip(), flags=re.IGNORECASE)


def snapshot(doc, working=False):
    """Design quantities of every line, as approved (or as currently drafted)."""
    result = {}
    for table, (id_field, _identity, design) in TABLES.items():
        rows = []
        for row in doc.get(table) or []:
            entry = {f: row.get(f) for f in (id_field, *design, *SNAPSHOT_TEXT)}
            entry["qty"] = number(row.qty if working else row.approved_qty)
            rows.append(entry)
        result[table] = rows
    return result


def signature(rows, fields):
    return [tuple(row.get(f) for f in fields) for row in rows or []]


def text_signature(rows, fields):
    """Compare by value: a saved form sends dates as text, the database returns date objects."""
    return [tuple("" if value is None else str(value) for value in row) for row in signature(rows, fields)]


class ProjectDrawing(Document):
    def autoname(self):
        self.name = drawing_name(self.drawing_no, self.sheet_no)

    def validate(self):
        self.drawing_no = (self.drawing_no or "").strip()
        self.sheet_no = normalise_sheet(self.sheet_no)
        validate_location(self.project, self.main_area, self.sub_area)
        before = None if self.is_new() else self.get_doc_before_save()
        validate_boq_rows(self.get("boq_items") or [], {r.boq_line_id for r in (before.get("boq_items") if before else [])})
        validate_bom_rows(self.get("bom_items") or [])
        self.validate_status(before)
        self.protect_approved_quantities(before)
        self.validate_design_lock(before)
        self.validate_line_identity(before)
        self.validate_removed_lines(before)
        self.validate_revision_history(before)
        if self.is_new():
            for table in TABLES:
                for row in self.get(table) or []:
                    for field in ("executed_qty", "fabricated_qty", "erected_qty", "draft_requested_qty",
                                  "requested_qty", "ordered_qty", "received_qty"):
                        row.set(field, 0)
        else:
            populate_operational_quantities(self)
        self.calculate_totals_and_progress()

    # ------------------------------------------------------------------ validation
    def validate_status(self, before):
        old = before.status if before else None
        restoring = self.flags.issuing_revision or self.flags.restoring_revision
        if old == self.status or (restoring and self.status == GFC):
            return
        if self.status not in STATUS_CHANGES.get(old, set()):
            hint = _("Use Issue Revision to release the drawing for construction.") if self.status == GFC else ""
            frappe.throw(_("Drawing status cannot change from {0} to {1}.").format(old or _("new"), self.status) + " " + hint)

    def protect_approved_quantities(self, before):
        # Approved quantities change only when a revision is issued (or restored); ignore any client value.
        if self.flags.issuing_revision or self.flags.restoring_revision:
            return
        for table, (id_field, _identity, _design) in TABLES.items():
            previous = {r.get(id_field): r for r in (before.get(table) if before else []) or []}
            for row in self.get(table) or []:
                old = previous.get(row.get(id_field))
                row.approved_qty = old.approved_qty if old else 0

    def validate_design_lock(self, before):
        if not before or before.status in EDITABLE_STATUSES or self.flags.issuing_revision:
            return
        for table, (id_field, _identity, design) in TABLES.items():
            fields = (id_field, *design)
            if signature(before.get(table), fields) != signature(self.get(table), fields):
                frappe.throw(_("{0} is {1}. Click Start Revision to change its BOQ or BOM.").format(self.name, before.status))

    def validate_line_identity(self, before):
        if not before:
            return
        for table, (id_field, identity, _design) in TABLES.items():
            previous = {r.get(id_field): r for r in before.get(table) or []}
            for row in self.get(table) or []:
                old = previous.get(row.get(id_field))
                if old and tuple(old.get(f) for f in identity) != tuple(row.get(f) for f in identity):
                    frappe.throw(_("Row {0}: an existing line must keep its item, UOM and discipline. Add a new row for a different activity or material.").format(row.idx))

    def validate_removed_lines(self, before):
        if not before:
            return
        for table, (id_field, _identity, _design) in TABLES.items():
            current = {r.get(id_field) for r in self.get(table) or []}
            for row in before.get(table) or []:
                line_id = row.get(id_field)
                if line_id not in current and line_has_transactions(self.name, table, line_id):
                    frappe.throw(_("{0} ({1}) has site progress or procurement recorded against it. Set its Working Qty to 0 instead of deleting the row.").format(row.item_code, _("BOQ") if table == "boq_items" else _("BOM")))

    def validate_revision_history(self, before):
        old = text_signature(before.get("revisions") if before else [], REVISION_FIELDS)
        new = text_signature(self.get("revisions"), REVISION_FIELDS)
        if new == old or (self.flags.issuing_revision and new[:len(old)] == old and len(new) == len(old) + 1):
            return
        frappe.throw(_("Revision history cannot be edited. Issue a new revision instead."))

    # ------------------------------------------------------------------ quantities
    def calculate_totals_and_progress(self):
        for row in self.get("boq_items") or []:
            row.calculate_quantities()
        for row in self.get("bom_items") or []:
            row.calculate_quantities()
        self.percent_progress = weighted_completion([
            dict(budget_qty=row.approved_qty, executed_qty=row.executed_qty, progress_weight=row.progress_weight)
            for row in self.get("boq_items") or []])

    # ------------------------------------------------------------------ revision actions
    @frappe.whitelist()
    def issue_revision(self, revision_no, revision_date, alteration=None, drawing_file=None,
                       designed_by=None, drawn_by=None, checked_by=None, approved_by=None):
        """Approve the working quantities as a new revision and release the drawing as GFC."""
        self.check_permission("write")
        if self.status not in EDITABLE_STATUSES:
            frappe.throw(_("Start a revision before issuing one."))
        revision_no = (revision_no or "").strip().upper()
        if not revision_no or not revision_date:
            frappe.throw(_("Revision No and Revision Date are required."))
        if any((r.revision_no or "").upper() == revision_no for r in self.get("revisions") or []):
            frappe.throw(_("Revision {0} has already been issued for {1}.").format(revision_no, self.name))
        for table in TABLES:
            for row in self.get(table) or []:
                row.approved_qty = number(row.qty)
        values = dict(revision_no=revision_no, revision_date=revision_date, alteration=alteration,
                      drawing_file=drawing_file or self.drawing_file,
                      designed_by=designed_by, drawn_by=drawn_by, checked_by=checked_by, approved_by=approved_by)
        self.append("revisions", dict(values, issued_by=frappe.session.user, issued_on=now_datetime(),
                                      snapshot=json.dumps(snapshot(self), sort_keys=True)))
        self.current_revision = revision_no
        self.revision_date = revision_date
        self.revision_alteration = alteration
        self.drawing_file = values["drawing_file"]
        for field in SIGNATORIES:
            self.set(field, values[field])
        self.status = GFC
        self.flags.issuing_revision = True
        self.save()
        return self.name

    @frappe.whitelist()
    def start_revision(self):
        """Open the BOQ/BOM for changes; site work and procurement continue on approved quantities."""
        self.check_permission("write")
        self.status = UNDER_REVISION
        self.save()
        return self.name

    @frappe.whitelist()
    def discard_revision(self):
        """Throw away draft changes and return to the last issued revision."""
        self.check_permission("write")
        if self.status != UNDER_REVISION or not self.get("revisions"):
            frappe.throw(_("Only a drawing Under Revision with an issued revision can discard its changes."))
        approved = json.loads(self.revisions[-1].snapshot or "{}")
        for table, (id_field, _identity, design) in TABLES.items():
            existing = {r.get(id_field): r for r in self.get(table) or []}
            rows = []
            for entry in approved.get(table, []):
                row = existing.get(entry[id_field])
                values = {f: entry.get(f) for f in (id_field, *design, *SNAPSHOT_TEXT)}
                if row:
                    row.update(values)
                    row.qty = row.approved_qty
                    rows.append(row)
                else:
                    rows.append(dict(values, qty=number(entry["qty"]), approved_qty=number(entry["qty"])))
            self.set(table, rows)
        self.status = GFC
        self.flags.restoring_revision = True  # keeps the approved values taken from the issued snapshot
        self.save()
        return self.name


def line_has_transactions(drawing, table, line_id):
    if table == "boq_items":
        return bool(frappe.db.sql("""select 1 from `tabDaily Progress Item` i
            inner join `tabDaily Progress Report` d on d.name=i.parent
            where i.drawing=%s and i.boq_line_id=%s and d.docstatus<2 limit 1""", (drawing, line_id)))
    from amp.amp.transactions import TRANSACTIONS
    for parenttype, childtype, _date in TRANSACTIONS:
        if frappe.db.sql(f"""select 1 from `tab{childtype}` i inner join `tab{parenttype}` p on p.name=i.parent
            where i.custom_amp_drawing=%s and i.custom_amp_bom_line_id=%s and p.docstatus<2 limit 1""", (drawing, line_id)):
            return True
    return bool(frappe.db.sql("""select 1 from `tabDPR Material Consumption` i
        inner join `tabDaily Progress Report` d on d.name=i.parent
        where i.drawing=%s and i.bom_line_id=%s and d.docstatus<2 limit 1""", (drawing, line_id)))
