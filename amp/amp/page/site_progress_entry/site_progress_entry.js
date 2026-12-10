// Copyright (c) 2026, PMG Team and contributors
// For license information, please see license.txt

frappe.pages['site-progress-entry'].on_page_load = function(wrapper) {
	var page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __('Site Progress Quick Entry'),
		single_column: true
	});

	let me = new SiteProgressEntry(page);
	wrapper.site_progress_entry = me;
};

frappe.pages['site-progress-entry'].on_page_show = function(wrapper) {
	let params = frappe.route_options || {};
	frappe.route_options = null;
	if (wrapper.site_progress_entry && params.project) {
		wrapper.site_progress_entry.set_filters(params);
	}
};

class SiteProgressEntry {
	constructor(page) {
		this.page = page;
		this.tasks = [];
		this.materials = [];
		this.load_sequence = 0;
		this.drawing_filter = null;
		this.init_ui();
	}

	init_ui() {
		let me = this;

		this.page.set_primary_action(__('Submit Progress'), function() {
			me.submit_batch_progress();
		}, 'octicon octicon-check');

		this.page.add_button(__('Load Open Tasks'), function() {
			me.load_tasks();
		});

		this.page.add_button(__('Project Progress Report'), () => {
			frappe.route_options = {project: this.project_field.get_value()};
			frappe.set_route('query-report', 'Project Progress Summary');
		});

		this.page.main.html(`
			<div class="site-progress-container">
				<div class="site-progress-filter-card">
					<div class="row">
						<div class="col-md-3 col-sm-6 mb-2" id="filter-project"></div>
						<div class="col-md-3 col-sm-6 mb-2" id="filter-main-area"></div>
						<div class="col-md-2 col-sm-6 mb-2" id="filter-sub-area"></div>
						<div class="col-md-2 col-sm-6 mb-2" id="filter-date"></div>
						<div class="col-md-2 col-sm-6 mb-2" id="filter-warehouse"></div>
					</div>
					<div class="row mt-2">
						<div class="col-md-4 col-sm-6" id="filter-contractor"></div>
						<div class="col-md-8 col-sm-6" id="filter-remarks"></div>
					</div>
				</div>

				<h5 class="site-progress-heading">${__('Work Done (BOQ)')}</h5>
				<div class="site-progress-table-card">
					<div class="site-progress-table-wrapper" id="task-grid-container">
						<div class="text-muted text-center p-5">
							${__('Please select a Project and Main Area above, then click "Load Open Tasks".')}
						</div>
					</div>
				</div>

				<h5 class="site-progress-heading">${__('Materials Used (BOM) – optional')}</h5>
				<p class="text-muted small">${__('Record material actually used, independent of the work above. With a Site Warehouse selected, the quantities are issued from stock.')}</p>
				<div class="site-progress-table-card">
					<div class="site-progress-table-wrapper" id="material-grid-container"></div>
				</div>
			</div>
		`);
		this.setup_fields();
	}

	setup_fields() {
		let me = this;

		this.project_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Link',
				options: 'Project',
				label: __('Project'),
				fieldname: 'project',
				reqd: 1,
				change: function() {
					me.drawing_filter = null;
					me.load_sequence++;
					me.tasks = [];
					me.materials = [];
					me.render_grid();
					me.render_materials();
					me.main_area_field.set_input('');
					me.sub_area_field.set_input('');
					me.set_default_warehouse();
				}
			},
			parent: this.page.main.find('#filter-project'),
			render_input: true
		});

		this.main_area_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Link',
				options: 'Project Main Area',
				label: __('Main Area'),
				fieldname: 'main_area',
				reqd: 1,
				get_query: function() {
					return {filters: {'project': me.project_field.get_value() || ''}};
				},
				change: function() {
					me.sub_area_field.set_input('');
					if (me.project_field.get_value() && me.main_area_field.get_value()) {
						me.load_tasks();
					}
				}
			},
			parent: this.page.main.find('#filter-main-area'),
			render_input: true
		});

		this.sub_area_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Link',
				options: 'Project Sub Area',
				label: __('Sub Area (Optional)'),
				fieldname: 'sub_area',
				get_query: function() {
					return {filters: {'main_area': me.main_area_field.get_value() || ''}};
				},
				change: function() {
					if (me.project_field.get_value() && me.main_area_field.get_value()) {
						me.load_tasks();
					}
				}
			},
			parent: this.page.main.find('#filter-sub-area'),
			render_input: true
		});

		this.date_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Date',
				label: __('Posting Date'),
				default: frappe.datetime.get_today(),
				fieldname: 'posting_date'
			},
			parent: this.page.main.find('#filter-date'),
			render_input: true
		});
		this.date_field.set_input(frappe.datetime.get_today());

		this.warehouse_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Link',
				options: 'Warehouse',
				label: __('Site Warehouse (Stock Issue)'),
				fieldname: 'source_warehouse',
				get_query: function() {
					return {filters: {'is_group': 0}};
				}
			},
			parent: this.page.main.find('#filter-warehouse'),
			render_input: true
		});

		this.contractor_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Link',
				options: 'Supplier',
				label: __('Contractor / Gang (Optional)'),
				fieldname: 'contractor'
			},
			parent: this.page.main.find('#filter-contractor'),
			render_input: true
		});

		this.remarks_field = frappe.ui.form.make_control({
			df: {
				fieldtype: 'Data',
				label: __('Daily Remarks / Log Summary'),
				fieldname: 'remarks'
			},
			parent: this.page.main.find('#filter-remarks'),
			render_input: true
		});
	}

	set_default_warehouse() {
		const project = this.project_field.get_value();
		if (!project) return;
		frappe.db.get_value('Project', project, 'custom_amp_site_warehouse').then(r => {
			const warehouse = (r.message || {}).custom_amp_site_warehouse;
			if (warehouse && project === this.project_field.get_value()) this.warehouse_field.set_input(warehouse);
		});
	}

	set_filters(params) {
		if (params.project) {
			this.project_field.set_input(params.project);
			this.set_default_warehouse();
		}
		if (params.main_area) this.main_area_field.set_input(params.main_area);
		if (params.sub_area) this.sub_area_field.set_input(params.sub_area);
		this.drawing_filter = params.drawing || null;
		this.load_tasks();
	}

	filter_args() {
		return {
			project: this.project_field.get_value(),
			main_area: this.main_area_field.get_value(),
			sub_area: this.sub_area_field.get_value(),
			drawing: this.drawing_filter
		};
	}

	load_tasks() {
		let me = this;
		const args = this.filter_args();
		if (!args.project || !args.main_area) {
			frappe.msgprint(__('Please select both Project and Main Area.'));
			return;
		}

		const sequence = ++this.load_sequence;
		frappe.call({
			method: 'amp.amp.api.progress.get_pending_drawing_items',
			args: args,
			callback: function(r) {
				if (sequence !== me.load_sequence) return;
				me.tasks = r.message || [];
				me.render_grid();
				me.load_materials(sequence, args);
			}
		});
	}

	load_materials(sequence, args) {
		let me = this;
		frappe.call({
			method: 'amp.amp.api.progress.get_drawing_materials',
			args: args,
			callback: function(r) {
				if (sequence !== me.load_sequence) return;
				me.materials = r.message || [];
				me.render_materials();
			}
		});
	}

	render_grid() {
		let me = this;
		let container = this.page.main.find('#task-grid-container');
		const esc = frappe.utils.escape_html;

		if (!this.tasks || this.tasks.length === 0) {
			container.html(`
				<div class="text-muted text-center p-5">
					<i class="octicon octicon-info" style="font-size: 24px;"></i>
					<div class="mt-2">${__('No open BOQ work for this area. Drawings need an issued revision (GFC) with approved BOQ quantities.')}</div>
				</div>
			`);
			return;
		}

		let rows_html = this.tasks.map((task, idx) => {
			let pct = task.approved_qty > 0 ? ((task.executed_qty / task.approved_qty) * 100).toFixed(1) : 0;
			let disc_class = `discipline-${(task.discipline || 'Other').replace(/[^a-zA-Z0-9_-]/g, '-')}`;

			let work_entry = task.is_structural
				? `<td class="text-center text-muted">—</td>
					<td class="text-center"><input type="number" step="any" min="0" class="site-input-progress site-input-fabrication" data-idx="${idx}" placeholder="0.00" /></td>
					<td class="text-center"><input type="number" step="any" min="0" class="site-input-progress site-input-erection" data-idx="${idx}" placeholder="0.00" /></td>`
				: `<td class="text-center"><input type="number" step="any" min="0" class="site-input-progress site-input-qty" data-idx="${idx}" placeholder="0.00" /></td>
					<td class="text-center text-muted">—</td><td class="text-center text-muted">—</td>`;

			return `
				<tr data-idx="${idx}">
					<td class="font-weight-bold">
						<a href="/app/project-drawing/${encodeURIComponent(task.drawing)}" target="_blank">${esc(task.drawing)}</a>
						<span class="text-muted small">(${__('Rev')} ${esc(task.revision || '')})</span>
					</td>
					<td><span class="discipline-badge ${disc_class}">${esc(task.discipline || '')}</span></td>
					<td>
						<div class="font-weight-500">${esc(task.item_name || task.item_code)}</div>
						<div class="text-muted small">${esc(task.description || '')}</div>
					</td>
					<td><span class="badge badge-light">${esc(task.uom)}</span></td>
					<td class="text-right font-weight-500">${task.approved_qty.toFixed(2)}</td>
					<td class="text-right text-muted">${task.executed_qty.toFixed(2)}</td>
					${work_entry}
					<td class="text-nowrap">
						<div class="progress-bar-container">
							<div class="progress-bar-fill" id="progress-fill-${idx}" style="width: ${Math.min(100, pct)}%"></div>
						</div>
						<span class="small font-weight-500" id="progress-text-${idx}">${pct}%</span>
					</td>
					<td><input type="text" class="site-input-text site-input-loc" data-idx="${idx}" placeholder="e.g. Grid A-C" /></td>
					<td><input type="text" class="site-input-text site-input-rem" data-idx="${idx}" placeholder="Remarks" /></td>
				</tr>
			`;
		}).join('');

		container.html(`
			<table class="site-progress-table">
				<thead>
					<tr>
						<th>${__('Drawing')}</th>
						<th>${__('Discipline')}</th>
						<th>${__('Work Item / Activity')}</th>
						<th>${__('UOM')}</th>
						<th class="text-right">${__('Approved Qty')}</th>
						<th class="text-right">${__('Done to Date')}</th>
						<th class="text-center" style="background-color: #ecfdf5; color: #047857;">${__("Today's Executed Qty")}</th>
						<th class="text-center" style="background-color: #eff6ff; color: #1d4ed8;">${__('Today Fabricated Qty')}</th>
						<th class="text-center" style="background-color: #fef3c7; color: #92400e;">${__('Today Erected Qty')}</th>
						<th>${__('Cumulative Progress')}</th>
						<th>${__('Location / Grid')}</th>
						<th>${__('Remarks')}</th>
					</tr>
				</thead>
				<tbody>${rows_html}</tbody>
			</table>
		`);

		container.find('.site-input-progress').on('input', function() {
			let idx = parseInt($(this).data('idx'));
			let task = me.tasks[idx];
			let direct = flt(container.find(`.site-input-qty[data-idx="${idx}"]`).val() || 0);
			let fabricated = flt(container.find(`.site-input-fabrication[data-idx="${idx}"]`).val() || 0);
			let erected = flt(container.find(`.site-input-erection[data-idx="${idx}"]`).val() || 0);
			let val = task.is_structural
				? fabricated * flt(task.fabrication_progress_weight || 0) / 100 + erected * flt(task.erection_progress_weight || 0) / 100
				: direct;
			let cumulative = task.executed_qty + val;
			let pct = task.approved_qty > 0 ? ((cumulative / task.approved_qty) * 100).toFixed(1) : 0;
			$(`#progress-fill-${idx}`).css('width', `${Math.min(100, pct)}%`);
			$(`#progress-text-${idx}`).text(`${pct}%`);
			$(`#progress-fill-${idx}`).css('background-color', pct > 100 ? '#ef4444' : '#10b981');
		});

		this.bind_keyboard(container, '.site-input-progress');
	}

	render_materials() {
		let container = this.page.main.find('#material-grid-container');
		const esc = frappe.utils.escape_html;
		if (!this.materials || this.materials.length === 0) {
			container.html(`<div class="text-muted text-center p-4">${__('No approved BOM materials for the loaded drawings.')}</div>`);
			return;
		}
		const rows = this.materials.map((m, idx) => `
			<tr>
				<td><a href="/app/project-drawing/${encodeURIComponent(m.drawing)}" target="_blank">${esc(m.drawing)}</a></td>
				<td><div class="font-weight-500">${esc(m.item_name || m.item_code)}</div><div class="text-muted small">${esc(m.item_code)}</div></td>
				<td><span class="badge badge-light">${esc(m.uom)}</span></td>
				<td class="text-right">${flt(m.budget_qty).toFixed(2)}</td>
				<td class="text-right text-muted">${flt(m.received_qty).toFixed(2)}</td>
				<td class="text-center"><input type="number" step="any" min="0" class="site-input-progress site-input-material" data-idx="${idx}" placeholder="0.00" /></td>
				<td class="small text-muted">${m.is_stock_item ? '' : __('Non-stock: recorded only')}</td>
			</tr>`).join('');
		container.html(`
			<table class="site-progress-table">
				<thead><tr>
					<th>${__('Drawing')}</th><th>${__('Material')}</th><th>${__('UOM')}</th>
					<th class="text-right">${__('Budget')}</th><th class="text-right">${__('Received')}</th>
					<th class="text-center">${__('Used Today')}</th><th></th>
				</tr></thead>
				<tbody>${rows}</tbody>
			</table>`);
		this.bind_keyboard(container, '.site-input-material');
	}

	bind_keyboard(container, selector) {
		// Arrow up/down and Enter move between quantity inputs (spreadsheet-style entry).
		container.find(selector).on('keydown', function(e) {
			const inputs = container.find(selector);
			const current = inputs.index(this);
			let target = null;
			if (e.key === 'ArrowDown' || e.key === 'Enter') target = inputs.eq(current + 1);
			else if (e.key === 'ArrowUp' && current > 0) target = inputs.eq(current - 1);
			if (target) {
				e.preventDefault();
				if (target.length) target.focus().select();
			}
		});
	}

	submit_batch_progress() {
		let me = this;
		const main = this.page.main;
		const args = this.filter_args();
		if (!args.project || !args.main_area) {
			frappe.msgprint(__('Please select Project and Main Area.'));
			return;
		}

		let items_to_log = [];
		this.tasks.forEach((task, idx) => {
			let qty = flt(main.find(`.site-input-qty[data-idx="${idx}"]`).val() || 0);
			let fabricated = flt(main.find(`.site-input-fabrication[data-idx="${idx}"]`).val() || 0);
			let erected = flt(main.find(`.site-input-erection[data-idx="${idx}"]`).val() || 0);
			if (qty > 0 || fabricated > 0 || erected > 0) {
				items_to_log.push({
					drawing: task.drawing,
					item_code: task.item_code,
					boq_line_id: task.boq_line_id,
					item_name: task.item_name,
					description: task.description,
					uom: task.uom,
					today_qty: qty,
					fabricated_qty: fabricated,
					erected_qty: erected,
					location_grid: main.find(`.site-input-loc[data-idx="${idx}"]`).val() || '',
					remarks: main.find(`.site-input-rem[data-idx="${idx}"]`).val() || ''
				});
			}
		});

		let materials = [];
		this.materials.forEach((m, idx) => {
			const qty = flt(main.find(`.site-input-material[data-idx="${idx}"]`).val() || 0);
			if (qty > 0) {
				materials.push({drawing: m.drawing, bom_line_id: m.bom_line_id, item_code: m.item_code,
					item_name: m.item_name, uom: m.uom, qty: qty});
			}
		});

		if (items_to_log.length === 0) {
			frappe.msgprint(__('Enter executed, fabricated, or erected quantity for at least one item.'));
			return;
		}

		const source_warehouse = this.warehouse_field.get_value();
		const stock_note = materials.length
			? (source_warehouse ? __('{0} materials will be issued from {1}.', [materials.length, source_warehouse]) : __('{0} materials will be recorded without a stock issue.', [materials.length]))
			: '';
		frappe.confirm(__('Submit progress for {0} activities?', [items_to_log.length]) + ' ' + stock_note, function() {
			frappe.call({
				method: 'amp.amp.api.progress.submit_quick_progress',
				args: {
					payload: Object.assign({}, args, {
						posting_date: me.date_field.get_value(),
						source_warehouse: source_warehouse,
						contractor: me.contractor_field.get_value(),
						remarks: me.remarks_field.get_value(),
						items: items_to_log,
						materials: materials
					})
				},
				freeze: true,
				freeze_message: __('Recording daily progress...'),
				callback: function(r) {
					if (r.message && r.message.status === 'success') {
						let msg = __('Daily Progress Report {0} created and submitted successfully.', [
							frappe.utils.get_link_to_form('Daily Progress Report', r.message.dpr_name)
						]);
						if (r.message.stock_entry) {
							msg += '<br>' + __('ERPNext Stock Entry {0} generated.', [
								frappe.utils.get_link_to_form('Stock Entry', r.message.stock_entry)
							]);
						}
						frappe.msgprint({
							title: __('Progress Saved'),
							message: msg,
							indicator: 'green',
							primary_action: {
								label: __('View Submitted DPR'),
								action() { frappe.set_route('Form', 'Daily Progress Report', r.message.dpr_name); }
							}
						});
						me.load_tasks();
					}
				}
			});
		});
	}
}
