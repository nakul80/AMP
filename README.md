# AMP — App for Managing Projects

A Frappe / ERPNext construction and engineering app for drawing BOQs, procurement and daily site execution. AMP extends ERPNext's existing **Project** master with custom Main Areas, Sub Areas, drawings and reports.

## Features

- **Drawing register** named by drawing number and sheet (`2609-704` sheet 24 → `2609-704-sh24`), with the title block fields: title, consultant, sheet size, scale, concrete/steel grade, notes, signatories and referenced drawings.
- **BOQ and BOM kept separate.** A drawing can have either or both:
  - **BOQ – work to be done** (non-stock service items): measured by Daily Progress Reports and used for physical progress.
  - **BOM – materials** (purchasable items): budget = approved quantity × (1 + wastage %), procured through Material Requests, Purchase Orders and Receipts, and issued through Stock Entries.
- **Revisions inside the drawing.** Every line has a *Working Qty* and an *Approved Qty*. **Issue Revision** approves the working quantities, records the revision (number, date, alteration, signatories, PDF and a quantity snapshot) and releases the drawing as GFC. **Start Revision** reopens it; site work and procurement continue against the approved quantities until the next revision is issued. Links never break because revisions are not separate records.
- Revision comparison between any two issued revisions, or against the working copy.
- Stable line references (`boq_line_id`, `bom_line_id`) carried from Material Request rows to Purchase Order, Purchase Receipt and Stock Entry rows; transaction events rebuild drawing counters. Draft and submitted Material Requests share one BOM budget, enforced server-side.
- Daily Progress Reports with contractor, weather and photographs. Work done is recorded against BOQ lines; materials used are recorded separately against BOM lines (or any item), with optional stock issue or transfer to WIP.
- Structural BOQ lines record fabrication and erection separately; configurable stage weights (50% / 50% by default) produce one combined physical completion.
- **Site Progress Quick Entry:** keyboard-friendly work grid (BOQ) plus an optional materials grid (BOM); the stock warehouse defaults from the Project.
- **Project Progress Summary:** weighted physical completion against approved BOQ quantities, with DPR drill-down.
- **Project Material Status:** draft requests, requests, orders, net receipts, WIP transfers, stock issues and DPR-reported usage against the approved BOM budget.

The material report is a quantity-status report; it does not yet link materials to activities through consumption norms.

## Installation

ERPNext must already be installed on the site.

```bash
bench get-app <your-amp-repository-url>
bench --site SITE install-app amp
bench --site SITE migrate
bench build --app amp
```

### Frappe Cloud

1. Push this revision to the GitHub repository connected to Frappe Cloud.
2. In the private Bench Group, open **Apps → Add App → Add from GitHub** and select the AMP repository. Ensure the Frappe Cloud GitHub App has access to that repository.
3. Select **Update Available**, choose the target site, then use **Deploy and Update**. Frappe Cloud fetches the repository and runs the migration as part of this deploy.
4. When the deploy succeeds, open the site's **Apps** tab and select **Install App → AMP** if this is the first AMP installation. For an existing AMP installation, do not reinstall it.
5. Hard-refresh the Desk browser tab, then open a Project Drawing and check the BOQ, BOM and Revision History sections.

Use a staging site first when existing DPRs, drawing revisions, stock entries, or procurement records are present. Do not run `bench` commands on a Frappe Cloud production site; use the Bench Group and Site dashboard instead.

For an existing installation, deploy the code and run `bench --site SITE migrate`, `bench build --app amp`, and `bench --site SITE clear-cache`.

See [report definitions, migration behavior and site verification](docs/reporting-and-upgrade.md) before upgrading existing records. The guide also includes a read-only diagnostic for a DPR count/list visibility mismatch.

## Local checks

```bash
python -m unittest discover -s tests -v
node --test tests/ui.test.cjs
```

These regression tests use in-memory adapters/mocks; validate migration, document lifecycle, permissions and stock posting on a Frappe/ERPNext test site. ERPNext v16 is the intended deployment target; local tests are not a framework compatibility certification.

## License

MIT
