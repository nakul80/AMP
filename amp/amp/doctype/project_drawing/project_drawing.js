// Copyright (c) 2026, PMG Team and contributors
// For license information, please see license.txt

const AMP_GFC = 'Good For Construction (GFC)';
const AMP_EDITABLE = ['Draft', 'Issued For Review', 'Under Revision'];
const AMP_WORKING = [AMP_GFC, 'Under Revision'];

frappe.ui.form.on('Project Drawing', {
	setup(frm) {
		frm.set_query('main_area', () => ({filters: {project: frm.doc.project || ''}}));
		frm.set_query('sub_area', () => ({filters: {main_area: frm.doc.main_area || ''}}));
		// BOQ lists work (non-stock service items); BOM lists purchasable materials.
		frm.set_query('item_code', 'boq_items', () => ({filters: {is_stock_item: 0, disabled: 0}}));
		frm.set_query('item_code', 'bom_items', () => ({filters: {is_purchase_item: 1, disabled: 0}}));
		frm.set_query('drawing', 'referenced_drawings', () => ({filters: {project: frm.doc.project || ''}}));
	},

	refresh(frm) {
		const editable = frm.is_new() || AMP_EDITABLE.includes(frm.doc.status);
		for (const table of ['boq_items', 'bom_items']) {
			frm.set_df_property(table, 'read_only', editable ? 0 : 1);
		}
		show_revision_intro(frm, editable);
		if (frm.is_new()) return;

		const revisions = frm.doc.revisions || [];
		if (editable) {
			frm.add_custom_button(__('Issue Revision'), () => issue_revision_dialog(frm), __('Revisions'));
		}
		if ([AMP_GFC, 'As-Built'].includes(frm.doc.status)) {
			frm.add_custom_button(__('Start Revision'), () => {
				frappe.confirm(__('Open the BOQ and BOM for changes? Site progress and procurement continue against the approved quantities until the next revision is issued.'),
					() => frm.call('start_revision').then(() => frm.reload_doc()));
			}, __('Revisions'));
		}
		if (frm.doc.status === 'Under Revision' && revisions.length) {
			frm.add_custom_button(__('Discard Changes'), () => {
				frappe.confirm(__('Discard all changes since revision {0}?', [frm.doc.current_revision]),
					() => frm.call('discard_revision').then(() => frm.reload_doc()));
			}, __('Revisions'));
		}
		if (revisions.length) {
			frm.add_custom_button(__('Compare Revisions'), () => compare_dialog(frm), __('Revisions'));
		}
		if (AMP_WORKING.includes(frm.doc.status) && (frm.doc.bom_items || []).length) {
			frm.add_custom_button(__('Create Material Request'), () => {
				frappe.call({
					method: 'amp.amp.api.procurement.create_material_request_from_drawing',
					args: {drawing_no: frm.doc.name},
					callback: (r) => r.message && frappe.set_route('Form', 'Material Request', r.message)
				});
			}, __('Actions'));
		}
		if (AMP_WORKING.includes(frm.doc.status) && (frm.doc.boq_items || []).length) {
			frm.add_custom_button(__('Log Daily Progress'), () => {
				frappe.route_options = {project: frm.doc.project, main_area: frm.doc.main_area, drawing: frm.doc.name};
				frappe.set_route('site-progress-entry');
			}, __('Actions'));
		}
	}
});

frappe.ui.form.on('Drawing BOQ Item', {
	boq_items_add(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, 'discipline', frm.doc.discipline);
	},
	discipline(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.discipline === 'Structural' && !flt(row.fabrication_progress_weight) && !flt(row.erection_progress_weight)) {
			frappe.model.set_value(cdt, cdn, 'fabrication_progress_weight', 50);
			frappe.model.set_value(cdt, cdn, 'erection_progress_weight', 50);
		}
	}
});

function show_revision_intro(frm, editable) {
	frm.set_intro('');
	if (frm.is_new()) {
		frm.set_intro(__('Save the drawing, then use Revisions → Issue Revision to release it for construction.'), 'blue');
	} else if (frm.doc.status === 'Under Revision') {
		frm.set_intro(__('Under Revision: edit Working Qty, then Issue Revision. Site work and procurement continue against Approved Qty of revision {0}.', [frm.doc.current_revision || '']), 'orange');
	} else if (!editable) {
		frm.set_intro(__('BOQ and BOM are locked at revision {0}. Use Revisions → Start Revision to change them.', [frm.doc.current_revision || '']), 'blue');
	}
}

function next_revision(frm) {
	const current = (frm.doc.current_revision || '').trim();
	if (!current) return '0';
	if (/^\d+$/.test(current)) return String(Number(current) + 1);
	if (/^[A-Y]$/i.test(current)) return String.fromCharCode(current.toUpperCase().charCodeAt(0) + 1);
	return '';
}

function issue_revision_dialog(frm) {
	const first = !(frm.doc.revisions || []).length;
	const dialog = new frappe.ui.Dialog({
		title: __('Issue Revision of {0}', [frm.doc.name]),
		fields: [
			{fieldname: 'revision_no', fieldtype: 'Data', label: __('Rev No'), reqd: 1, default: next_revision(frm)},
			{fieldname: 'revision_date', fieldtype: 'Date', label: __('Revision Date'), reqd: 1, default: frappe.datetime.get_today()},
			{fieldname: 'alteration', fieldtype: 'Data', label: __('Alteration'), default: first ? 'RELEASED FOR CONSTRUCTION' : ''},
			{fieldname: 'drawing_file', fieldtype: 'Attach', label: __('Drawing PDF'), default: frm.doc.drawing_file},
			{fieldtype: 'Column Break'},
			{fieldname: 'designed_by', fieldtype: 'Data', label: __('Designed By'), default: frm.doc.designed_by},
			{fieldname: 'drawn_by', fieldtype: 'Data', label: __('Drawn By'), default: frm.doc.drawn_by},
			{fieldname: 'checked_by', fieldtype: 'Data', label: __('Checked By'), default: frm.doc.checked_by},
			{fieldname: 'approved_by', fieldtype: 'Data', label: __('Approved By'), default: frm.doc.approved_by},
			{fieldtype: 'Section Break'},
			{fieldname: 'note', fieldtype: 'HTML', options: `<p class="text-muted">${__('Working quantities become the approved quantities, the drawing becomes GFC, and the revision is added to the history. Issued revisions cannot be edited.')}</p>`}
		],
		primary_action_label: __('Issue Revision'),
		primary_action: async (values) => {
			if (frm.is_dirty()) await frm.save();
			await frm.call('issue_revision', values);
			dialog.hide();
			frm.reload_doc();
		}
	});
	dialog.show();
}

function compare_dialog(frm) {
	const revisions = (frm.doc.revisions || []).map(r => r.revision_no);
	const options = [...revisions, 'Working Copy'];
	const dialog = new frappe.ui.Dialog({
		title: __('Compare Revisions'),
		fields: [
			{fieldname: 'from_revision', fieldtype: 'Select', label: __('From'), options: revisions, reqd: 1,
				default: revisions.length > 1 ? revisions[revisions.length - 2] : revisions[0]},
			{fieldtype: 'Column Break'},
			{fieldname: 'to_revision', fieldtype: 'Select', label: __('To'), options, reqd: 1,
				default: frm.doc.status === 'Under Revision' ? 'Working Copy' : revisions[revisions.length - 1]}
		],
		primary_action_label: __('Compare'),
		primary_action(values) {
			frappe.call({
				method: 'amp.amp.api.revision_delta.compare_revisions',
				args: {drawing: frm.doc.name, from_revision: values.from_revision, to_revision: values.to_revision},
				callback: (r) => { dialog.hide(); if (r.message) show_delta_dialog(r.message); }
			});
		}
	});
	dialog.show();
}

function show_delta_dialog(delta) {
	const esc = frappe.utils.escape_html;
	const rows = delta.items.map(item => {
		const color = item.variance > 0 ? 'text-danger' : (item.variance < 0 ? 'text-success' : '');
		const sign = item.variance > 0 ? '+' : '';
		return `<tr>
			<td>${esc(item.table)}</td><td>${esc(item.item_code || '')}</td><td>${esc(item.item_name || '')}</td>
			<td>${esc(item.discipline || '')}</td><td>${esc(item.uom || '')}</td>
			<td class="text-right">${item.rev1_qty.toFixed(3)}</td><td class="text-right">${item.rev2_qty.toFixed(3)}</td>
			<td class="text-right font-weight-bold ${color}">${sign}${item.variance.toFixed(3)}</td><td>${esc(item.status)}</td>
		</tr>`;
	}).join('') || `<tr><td colspan="9" class="text-muted">${__('No lines.')}</td></tr>`;
	const dialog = new frappe.ui.Dialog({
		title: __('Revision Quantity Comparison'),
		size: 'extra-large',
		fields: [{fieldname: 'comparison', fieldtype: 'HTML', options: `
			<div style="max-height: 450px; overflow-y: auto;">
				<table class="table table-bordered table-sm">
					<thead><tr><th>${__('Table')}</th><th>${__('Item')}</th><th>${__('Name')}</th><th>${__('Discipline')}</th><th>${__('UOM')}</th>
						<th class="text-right">${esc(delta.rev1_title)}</th><th class="text-right">${esc(delta.rev2_title)}</th>
						<th class="text-right">${__('Change')}</th><th>${__('Status')}</th></tr></thead>
					<tbody>${rows}</tbody>
				</table>
			</div>`}],
		primary_action_label: __('Close'),
		primary_action: () => dialog.hide()
	});
	dialog.show();
}
