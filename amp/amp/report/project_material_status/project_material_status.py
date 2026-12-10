import frappe
from frappe import _
from amp.amp.boq import REPORTED_STATUSES, stock_factor
from amp.amp.quantities import number
from amp.amp.report.data import child_rows, column, projects_and_drawings, report_filters, submitted_dprs
from amp.amp.transactions import MEASURES, TRANSACTIONS, stock_qty

MEASURE_FIELDS = ("draft_requested_qty", "requested_qty", "ordered_qty", "received_qty", "wip_qty", "consumed_qty", "reported_qty")
APPROVED = "Approved BOM"


def execute(filters=None):
    filters = report_filters(filters)
    # Missing purchasing/stock permissions must not silently look like zero quantities.
    for doctype, _child, _date in TRANSACTIONS:
        if not frappe.has_permission(doctype, "read"):
            frappe.throw(_("Read permission for {0} is required for the Material Status report.").format(doctype), frappe.PermissionError)
    projects, drawings = projects_and_drawings(filters)
    context = Context(projects, drawings, filters)
    for row in child_rows("Drawing BOM Item", drawings, "Project Drawing"):
        drawing = drawings[row.parent]
        if drawing.status not in REPORTED_STATUSES:
            continue
        line = context.line(drawing.project, row.parent, row.bom_line_id, row.item_code)
        line["allocation"] = APPROVED
        factor = context.factor(row.item_code, row.uom)
        if factor is None:
            line["allocation"] = _("UOM conversion missing")
        else:
            line["budget_qty"] = number(row.total_budget_qty) * factor
    for parenttype, childtype, datefield in TRANSACTIONS:
        add_transactions(context, parenttype, childtype, datefield)
    dprs = submitted_dprs(filters, projects)
    for row in child_rows("DPR Material Consumption", dprs, "Daily Progress Report"):
        parent = dprs[row.parent]
        if row.drawing and row.drawing not in drawings:
            continue
        if not row.drawing and filters.get("drawing"):
            continue
        line = context.line(parent.project, row.drawing, row.bom_line_id, row.item_code)
        factor = context.factor(row.item_code, row.uom)
        if factor is None:
            line["allocation"] = _("UOM conversion missing")
            continue
        qty = number(row.qty_consumed) * factor
        line["reported_qty"] += qty
        line["details"].append(dict(source_type="Daily Progress Report", source_name=row.parent, posting_date=parent.posting_date, reported_qty=qty))
    data = []
    for _key, line in sorted(context.lines.items()):
        if filters.get("item_code") and line["item_code"] != filters.item_code:
            continue
        if filters.get("discipline") and line.get("discipline") != filters.discipline:
            continue
        allocated = line["allocation"] == APPROVED
        line["pending_request"] = max(0, line["budget_qty"] - line["requested_qty"] - line["draft_requested_qty"]) if allocated else None
        line["pending_order"] = max(0, line["requested_qty"] - line["ordered_qty"])
        line["pending_receipt"] = max(0, line["ordered_qty"] - line["received_qty"])
        line["budget_variance"] = line["consumed_qty"] - line["budget_qty"] if allocated else None
        data.append({k: v for k, v in line.items() if k != "details"} | dict(indent=0))
        if filters.get("show_transactions"):
            for detail in sorted(line["details"], key=lambda d: (str(d["posting_date"]), d["source_name"])):
                data.append(detail | dict(indent=1, project=line["project"], item_code=line["item_code"], uom=line["uom"]))
    summary = [dict(label=_("Material lines"), value=sum(r["indent"] == 0 for r in data), datatype="Int"),
        dict(label=_("Lines needing reconciliation"), value=sum(r["indent"] == 0 and r.get("allocation") != APPROVED for r in data), datatype="Int", indicator="Orange")]
    message = _("Cumulative transactions through To Date, in each item's stock UOM, against each drawing's APPROVED BOM budget (approved quantity plus wastage). Draft requests are separate reservations. Receipts are net of returns. WIP shows net transfers to the Project's WIP warehouse, not consumption. DPR-reported usage is separate from stock-posted issues. Unallocated transactions appear only where their Project is known and no area or drawing filter is set. Results respect document permissions and may cover only the transactions you can access.")
    return columns(), data, message, None, summary, True


class Context:
    def __init__(self, projects, drawings, filters):
        self.project_names = {p.name for p in projects}
        self.drawings = drawings
        self.filters = filters
        self.lines = {}
        self._factors, self._stock_uoms, self._wip = {}, {}, {}

    def factor(self, item_code, uom):
        key = (item_code, uom)
        if key not in self._factors:
            try:
                self._factors[key] = stock_factor(item_code, uom)
            except Exception:  # frappe.throw raises ValidationError; report it on the line instead
                self._factors[key] = None
        return self._factors[key]

    def wip_warehouse(self, project):
        if project not in self._wip:
            self._wip[project] = frappe.db.get_value("Project", project, "custom_amp_wip_warehouse")
        return self._wip[project]

    def line(self, project, drawing, line_id, item_code):
        key = (project, drawing or "", line_id or "", item_code)
        if key not in self.lines:
            doc = self.drawings.get(drawing)
            if item_code not in self._stock_uoms:
                self._stock_uoms[item_code] = frappe.db.get_value("Item", item_code, "stock_uom")
            allocation = _("Retired BOM line") if line_id else (_("Drawing only – not in BOM") if drawing else _("Unallocated"))
            self.lines[key] = dict(project=project, drawing=drawing or "", bom_line_id=line_id or "", item_code=item_code,
                main_area=doc.main_area if doc else None, sub_area=doc.sub_area if doc else None,
                discipline=doc.discipline if doc else None, uom=self._stock_uoms[item_code], budget_qty=0,
                allocation=allocation, details=[], **{f: 0 for f in MEASURE_FIELDS})
        return self.lines[key]


def add_transactions(context, parenttype, childtype, datefield):
    """Read only rows allocated to the selected drawings (or, unfiltered, unallocated rows of the projects)."""
    rows = []
    if context.drawings:
        rows += frappe.get_all(childtype, fields=["*"], filters={"parenttype": parenttype,
            "custom_amp_drawing": ["in", list(context.drawings)]})
    area_filtered = any(context.filters.get(f) for f in ("main_area", "sub_area", "drawing"))
    if context.project_names and not area_filtered:
        rows += frappe.get_all(childtype, fields=["*"], filters={"parenttype": parenttype,
            "custom_amp_drawing": ["is", "not set"], "project": ["in", list(context.project_names)]})
    if not rows:
        return
    conditions = {"name": ["in", list({r.parent for r in rows})], datefield: ["<=", context.filters.to_date],
                  "docstatus": ["in", [0, 1]] if parenttype == "Material Request" else 1}
    if parenttype == "Material Request":
        conditions["material_request_type"] = "Purchase"
    fields = ["name", "docstatus", datefield] + (["purpose"] if parenttype == "Stock Entry" else [])
    parents = {p.name: p for p in frappe.get_list(parenttype, filters=conditions, fields=fields, limit_page_length=0)}
    for row in rows:
        parent = parents.get(row.parent)
        if not parent:
            continue  # outside the date/status range, or not accessible to this user
        drawing = row.get("custom_amp_drawing")
        project = context.drawings[drawing].project if drawing else row.get("project")
        if project not in context.project_names:
            continue
        field = MEASURES.get(parenttype)
        if parenttype == "Material Request" and parent.docstatus == 0:
            field = "draft_requested_qty"
        wip = None
        if parenttype == "Stock Entry":
            if parent.purpose == "Material Issue":
                field = "consumed_qty"
            elif parent.purpose == "Material Transfer":
                wip = context.wip_warehouse(project)
                if not wip or wip not in (row.t_warehouse, row.s_warehouse):
                    continue
                field = "wip_qty"
            else:
                continue
        line = context.line(project, drawing, row.get("custom_amp_bom_line_id"), row.item_code)
        qty = stock_qty(dict(row, doctype=childtype))
        if wip:
            qty *= (1 if row.t_warehouse == wip else 0) - (1 if row.s_warehouse == wip else 0)
        line[field] += qty
        line["details"].append(dict(source_type=parenttype, source_name=row.parent, posting_date=parent[datefield], **{field: qty}))


def columns():
    result = [column("project", "Project", "Link", "Project", 180),
        column("main_area", "Main Area", "Link", "Project Main Area"), column("sub_area", "Sub Area", "Link", "Project Sub Area"),
        column("drawing", "Drawing", "Link", "Project Drawing"), column("discipline", "Discipline", "Data", width=110),
        column("item_code", "Material", "Link", "Item"), column("uom", "Stock UOM", "Link", "UOM", 90),
        column("budget_qty", "Approved Budget")]
    result += [column(f, label) for f, label in zip(MEASURE_FIELDS, ("Draft Requests", "Requested", "Ordered", "Net Received", "Net WIP Transfers", "Stock Consumed", "DPR Reported Usage"))]
    result += [column("pending_request", "To Request"), column("pending_order", "To Order"), column("pending_receipt", "To Receive"),
        column("budget_variance", "Consumed Minus Budget"), column("allocation", "Allocation", "Data", width=160),
        column("source_type", "Source Type", "Link", "DocType"), column("source_name", "Source Document", "Dynamic Link", "source_type", 180),
        column("posting_date", "Date", "Date"), column("bom_line_id", "BOM Reference", "Data", width=180)]
    return result
