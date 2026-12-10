// Copyright (c) 2026, PMG Team and contributors
// For license information, please see license.txt

frappe.ui.form.on('Daily Progress Report', {
	setup: function(frm) {
		frm.set_query('main_area', function() {
			return {
				filters: {
					'project': frm.doc.project || ''
				}
			};
		});

		frm.set_query('sub_area', function() {
			return {
				filters: {
					'main_area': frm.doc.main_area || ''
				}
			};
		});

		frm.set_query('source_warehouse', function() {
			return {
				filters: {
					'is_group': 0
				}
			};
		});

		frm.set_query('target_warehouse', function() {
			return {
				filters: {
					'is_group': 0
				}
			};
		});

		const drawing_query = () => ({filters: {project: frm.doc.project || '', main_area: frm.doc.main_area || '',
			status: ['in', ['Good For Construction (GFC)', 'Under Revision']]}});
		frm.set_query('drawing', 'progress_items', drawing_query);
		frm.set_query('drawing', 'material_consumptions', drawing_query);
	},

	project: function(frm) {
		// Stock posting defaults to the Project's site and WIP warehouses.
		if (!frm.doc.project) return;
		frappe.db.get_value('Project', frm.doc.project, ['custom_amp_site_warehouse', 'custom_amp_wip_warehouse']).then(r => {
			const values = r.message || {};
			if (values.custom_amp_site_warehouse && !frm.doc.source_warehouse) frm.set_value('source_warehouse', values.custom_amp_site_warehouse);
			if (values.custom_amp_wip_warehouse && !frm.doc.target_warehouse) frm.set_value('target_warehouse', values.custom_amp_wip_warehouse);
		});
	},

	refresh: function(frm) {
		frm.add_custom_button(__('Project Progress'), () => {
			frappe.route_options = {project: frm.doc.project};
			frappe.set_route('query-report', 'Project Progress Summary');
		}, __('Reports'));
		frm.add_custom_button(__('All DPRs'), () => {
			frappe.route_options = {project: frm.doc.project};
			frappe.set_route('List', 'Daily Progress Report', 'List');
		});
		if (frm.doc.docstatus === 1 && frm.doc.stock_entry) {
			frm.add_custom_button(__('View Stock Entry'), function() {
				frappe.set_route('Form', 'Stock Entry', frm.doc.stock_entry);
			}, __('Inventory'));
		}

		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__('Fetch Drawing Materials (BOM)'), function() {
				if (!frm.doc.project || !frm.doc.main_area) {
					frappe.msgprint(__('Please select Project and Main Area first.'));
					return;
				}
				const drawings = [...new Set((frm.doc.progress_items || []).map(r => r.drawing).filter(Boolean))];
				frappe.call({
					method: 'amp.amp.api.progress.get_drawing_materials',
					args: {project: frm.doc.project, main_area: frm.doc.main_area, sub_area: frm.doc.sub_area},
					callback: function(r) {
						const materials = (r.message || []).filter(m => !drawings.length || drawings.includes(m.drawing));
						const existing = new Set((frm.doc.material_consumptions || []).map(m => m.bom_line_id));
						let added = 0;
						materials.filter(m => !existing.has(m.bom_line_id)).forEach(m => {
							const row = frm.add_child('material_consumptions');
							Object.assign(row, {item_code: m.item_code, item_name: m.item_name, uom: m.uom,
								drawing: m.drawing, bom_line_id: m.bom_line_id, qty_consumed: 0});
							added++;
						});
						frm.refresh_field('material_consumptions');
						frappe.show_alert({message: __('Added {0} BOM materials. Enter the quantities used and remove the rest.', [added]), indicator: added ? 'green' : 'orange'});
					}
				});
			});

			frm.add_custom_button(__('Fetch Open Drawing Tasks'), function() {
				if (!frm.doc.project || !frm.doc.main_area) {
					frappe.msgprint(__('Please select Project and Main Area first.'));
					return;
				}

				frappe.call({
					method: 'amp.amp.api.progress.get_pending_drawing_items',
					args: {
						project: frm.doc.project,
						main_area: frm.doc.main_area,
						sub_area: frm.doc.sub_area
					},
					callback: function(r) {
						if (r.message && r.message.length > 0) {
							frm.clear_table('progress_items');
							r.message.forEach(item => {
								let row = frm.add_child('progress_items');
								row.drawing = item.drawing;
								row.discipline = item.discipline;
								row.boq_item = item.item_code;
								row.boq_line_id = item.boq_line_id;
								row.activity_description = item.description || item.item_name;
								row.uom = item.uom;
								row.drawing_budget_qty = item.approved_qty;
								row.previously_executed_qty = item.executed_qty;
								row.today_executed_qty = 0;
								row.previously_fabricated_qty = item.fabricated_qty || 0;
								row.previously_erected_qty = item.erected_qty || 0;
								row.today_fabricated_qty = 0;
								row.today_erected_qty = 0;
								row.cumulative_executed_qty = item.executed_qty;
								row.balance_qty = item.balance_to_execute;
							});
							frm.refresh_field('progress_items');
							frappe.show_alert({message: __('Loaded {0} drawing tasks', [r.message.length]), indicator: 'green'});
						} else {
							frappe.msgprint(__('No pending drawing items found for this area.'));
						}
					}
				});
			});
		}
	}
});

frappe.ui.form.on('Daily Progress Item', {
	drawing: function(frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (row.drawing) {
			frappe.db.get_doc('Project Drawing', row.drawing).then(dwg => {
				const lines = (dwg.boq_items || []).filter(b => flt(b.approved_qty) > 0);
				if (lines.length === 1) {
					let b = lines[0];
					frappe.model.set_value(cdt, cdn, 'boq_line_id', b.boq_line_id);
					frappe.model.set_value(cdt, cdn, 'discipline', b.discipline || dwg.discipline || '');
					frappe.model.set_value(cdt, cdn, 'boq_item', b.item_code);
					frappe.model.set_value(cdt, cdn, 'uom', b.uom);
					frappe.model.set_value(cdt, cdn, 'drawing_budget_qty', b.approved_qty);
					frappe.model.set_value(cdt, cdn, 'previously_executed_qty', b.executed_qty);
					frappe.model.set_value(cdt, cdn, 'previously_fabricated_qty', b.fabricated_qty || 0);
					frappe.model.set_value(cdt, cdn, 'previously_erected_qty', b.erected_qty || 0);
					frappe.model.set_value(cdt, cdn, 'balance_qty', b.balance_to_execute);
				}
			});
		}
	},
	today_executed_qty: function(frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		let prev = flt(row.previously_executed_qty || 0);
		let today = flt(row.today_executed_qty || 0);
		let budget = flt(row.drawing_budget_qty || 0);

		let cumulative = prev + today;
		frappe.model.set_value(cdt, cdn, 'cumulative_executed_qty', cumulative);
		if (budget > 0) {
			frappe.model.set_value(cdt, cdn, 'balance_qty', Math.max(0, budget - cumulative));
		}
	}
	,
	today_fabricated_qty: function(frm, cdt, cdn) {
		refresh_structural_progress(frm, cdt, cdn);
	},
	today_erected_qty: function(frm, cdt, cdn) {
		refresh_structural_progress(frm, cdt, cdn);
	}
});

function refresh_structural_progress(frm, cdt, cdn) {
	let row = locals[cdt][cdn];
	let fabricated = flt(row.previously_fabricated_qty || 0) + flt(row.today_fabricated_qty || 0);
	let erected = flt(row.previously_erected_qty || 0) + flt(row.today_erected_qty || 0);
	frappe.model.set_value(cdt, cdn, 'cumulative_fabricated_qty', fabricated);
	frappe.model.set_value(cdt, cdn, 'cumulative_erected_qty', erected);
}
