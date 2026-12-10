from collections import defaultdict
import frappe
from frappe import _
from amp.amp.boq import REPORTED_STATUSES
from amp.amp.quantities import number, progress_values, structural_progress_values, weighted_completion
from amp.amp.report.data import child_rows, column, projects_and_drawings, report_filters, submitted_dprs

APPROVED = "Approved BOQ"


def execute(filters=None):
    filters = report_filters(filters)
    projects, drawings = projects_and_drawings(filters)
    dprs = submitted_dprs(filters, projects)
    lines = {}
    for row in child_rows("Drawing BOQ Item", drawings, "Project Drawing"):
        drawing = drawings[row.parent]
        if drawing.status not in REPORTED_STATUSES:
            continue
        lines[(row.parent, row.boq_line_id)] = new_line(drawing, row.discipline or drawing.discipline, row.item_code, row.uom,
            row.description or row.item_name or row.item_code, row.boq_line_id, APPROVED,
            budget_qty=number(row.approved_qty), progress_weight=number(row.progress_weight),
            is_structural=row.discipline == "Structural",
            fabrication_progress_weight=number(row.fabrication_progress_weight),
            erection_progress_weight=number(row.erection_progress_weight))
    for row in child_rows("Daily Progress Item", dprs, "Daily Progress Report"):
        drawing = drawings.get(row.drawing)
        if not drawing:
            continue
        key = (row.drawing, row.boq_line_id or f"unallocated:{row.boq_item}:{row.uom}")
        line = lines.get(key)
        if line and line["uom"] != row.uom:
            # Never add quantities in a different UOM to an activity; show them for reconciliation.
            key = (row.drawing, f"{key[1]}:uom:{row.uom}")
            line = lines.get(key)
            allocation = _("UOM mismatch – reconcile")
        else:
            allocation = _("Retired BOQ line") if row.boq_line_id else _("Unallocated DPR row")
        if not line:
            line = lines[key] = new_line(drawing, row.discipline or drawing.discipline, row.boq_item, row.uom,
                row.activity_description or row.boq_item, row.boq_line_id, allocation)
        dpr = dprs[row.parent]
        period = "previous" if filters.get("from_date") and str(dpr.posting_date) < filters.from_date else "period"
        line[f"{period}_qty"] += number(row.today_executed_qty)
        line[f"{period}_fabricated_qty"] += number(row.today_fabricated_qty)
        line[f"{period}_erected_qty"] += number(row.today_erected_qty)
        add_work_done_details(line, row, dpr)
    for line in lines.values():
        calculate_line(line)
    data, project_rows = [], []
    selected_lines = [r for r in lines.values() if not filters.get("discipline") or r.get("discipline") == filters.discipline]
    for project in projects:
        selected = [r for r in selected_lines if r["project"] == project.name]
        if (filters.get("main_area") or filters.get("sub_area") or filters.get("drawing") or filters.get("discipline")) and not selected:
            continue
        summary = dict(activity=project.project_name or project.name, project=project.name,
            indent=0, percent_progress=weighted_completion(selected), is_group=1)
        project_rows.append(summary)
        data.append(summary)
        append_groups(data, selected, ("main_area", "sub_area", "discipline", "drawing"), 1, filters.get("show_dprs"))
    chart = dict(data=dict(labels=[r["activity"] for r in project_rows],
        datasets=[dict(name=_("Physical progress %"), values=[r["percent_progress"] for r in project_rows])]), type="bar")
    summary = [dict(label=_("Projects"), value=len(project_rows), datatype="Int"),
        dict(label=_("Weighted physical progress"), value=weighted_completion(selected_lines), datatype="Percent", indicator="Blue"),
        dict(label=_("Lines needing reconciliation"), value=sum(r["allocation"] != APPROVED for r in selected_lines), datatype="Int", indicator="Orange")]
    message = _("Progress is measured against each drawing's approved BOQ (the last issued revision); drawings Under Revision keep their approved quantities until the next revision is issued. Expand an activity to see DPR diary rows (Execution, Fabrication or Erection). Structural completion uses the configured stage weights; fabricated and erected quantities are never added together.")
    return columns(), data, message, chart, summary, True


def new_line(drawing, discipline, item_code, uom, activity, line_id, allocation, **values):
    line = dict(project=drawing.project, main_area=drawing.main_area, sub_area=drawing.sub_area,
        drawing=drawing.name, discipline=discipline, item_code=item_code, uom=uom, activity=activity,
        boq_line_id=line_id, allocation=allocation, budget_qty=0, progress_weight=0, is_structural=False,
        fabrication_progress_weight=0, erection_progress_weight=0, details=[],
        previous_qty=0, period_qty=0, previous_fabricated_qty=0, period_fabricated_qty=0,
        previous_erected_qty=0, period_erected_qty=0)
    line.update(values)
    return line


def calculate_line(line):
    line["fabricated_qty"] = line["previous_fabricated_qty"] + line["period_fabricated_qty"]
    line["erected_qty"] = line["previous_erected_qty"] + line["period_erected_qty"]
    if line["is_structural"]:
        args = (line["budget_qty"], line["fabrication_progress_weight"], line["erection_progress_weight"])
        try:
            previous = structural_progress_values(*args, line["previous_fabricated_qty"], line["previous_erected_qty"])
            current = structural_progress_values(*args, line["fabricated_qty"], line["erected_qty"])
        except ValueError:
            line["allocation"] = _("Stage quantities inconsistent – reconcile")
            line.update(progress_values(line["budget_qty"], line["previous_qty"], line["period_qty"]))
            return
        line.update(current)
        line["previous_qty"] = previous["executed_qty"]
        line["period_qty"] = current["executed_qty"] - previous["executed_qty"]
    else:
        line.update(progress_values(line["budget_qty"], line["previous_qty"], line["period_qty"]))


def append_groups(data, lines, fields, indent, show_dprs):
    if fields:
        groups = defaultdict(list)
        for line in lines:
            groups[line.get(fields[0]) or _("Not specified")].append(line)
        for label, rows in sorted(groups.items()):
            data.append(dict(activity=label, indent=indent, is_group=1, percent_progress=weighted_completion(rows)))
            append_groups(data, rows, fields[1:], indent + 1, show_dprs)
    else:
        for row in sorted(lines, key=lambda r: (r["item_code"] or "", r.get("boq_line_id") or "")):
            data.append({k: v for k, v in row.items() if k != "details"} | dict(indent=indent))
            if show_dprs:
                for detail in sorted(row["details"], key=lambda d: (str(d["posting_date"]), d["dpr"])):
                    data.append(detail | dict(indent=indent + 1))


def add_work_done_details(line, row, dpr):
    base = dict(dpr=row.parent, posting_date=dpr.posting_date, uom=row.uom, remarks=row.remarks or "")
    structural = number(row.today_fabricated_qty) or number(row.today_erected_qty)
    stages = (
        (_("Execution"), number(row.today_executed_qty), not structural),
        (_("Fabrication"), number(row.today_fabricated_qty), True),
        (_("Erection"), number(row.today_erected_qty), True),
    )
    for work_done, quantity, applicable in stages:
        if applicable and quantity:
            line["details"].append(base | dict(activity=_("{0} — {1}").format(row.parent, work_done),
                work_done=work_done, reported_qty=quantity))


def columns():
    return [column("activity", "Project / Area / Drawing / Activity", "Data", width=310),
        column("project", "Project", "Link", "Project"), column("discipline", "Discipline", "Data", width=110),
        column("work_done", "Work Done", "Data", width=110), column("item_code", "Work Item", "Link", "Item"),
        column("uom", "UOM", "Link", "UOM", 80), column("budget_qty", "Approved Qty"),
        column("reported_qty", "Recorded Qty"), column("fabricated_qty", "Fabricated To Date"),
        column("erected_qty", "Erected To Date"), column("executed_qty", "Progress Qty"),
        column("remaining_qty", "Remaining Qty"), column("percent_progress", "Progress %", "Percent"),
        column("allocation", "Allocation", "Data", width=180),
        column("dpr", "DPR", "Link", "Daily Progress Report"), column("posting_date", "Date", "Date"),
        column("remarks", "Remarks", "Data", width=180), column("boq_line_id", "BOQ Reference", "Data", width=180)]
