# AMP 0.1.0: drawings, BOQ/BOM, revisions and reporting

## Installing the update

ERPNext must be installed on the site. For a self-hosted bench, deploy the updated app, then run:

```bash
bench --site SITE migrate
bench build --app amp
bench --site SITE clear-cache
```

### Frappe Cloud deployment

1. Push the completed AMP revision to its GitHub repository.
2. Open the target **private Bench Group → Apps**. Add the repository with **Add App → Add from GitHub** if it is not already listed. The connected Frappe Cloud GitHub App must be allowed to read the repository.
3. Select **Update Available**, select a staging site first, and choose **Deploy and Update**. The bench deploy fetches the current GitHub revision and runs the app migration.
4. On a first installation only, open that site's **Apps** tab and select **Install App → AMP**. An existing AMP site only needs the deploy; reinstalling is unnecessary.
5. Review the deploy log before continuing. Refresh the Desk browser tab after it completes, then perform the site verification steps below.

The local repository has no Frappe installation, database, or connected site. The automated tests use in-memory adapters and mocks. They do not establish that migration, permissions, stock valuation, or the UI works on your particular site. Run the site verification below after installation.

## What the 0.1.0 migration changes

0.1.0 was written for sites holding **test data only**. The migration converts that data instead of guessing at history:

- **BOQ and BOM are split.** Each old mixed drawing line becomes a **BOM** line if its item is a stock item, and stays a **BOQ** line if its item is a non-stock item or if site progress (DPR rows) is already recorded against it. A stock item with progress therefore appears in both tables. The old line reference is reused in both, so existing DPR, Material Request, Purchase Order, Purchase Receipt and Stock Entry rows stay attached.
- **Working and approved quantities.** The old estimated quantity becomes the Working Qty. It also becomes the Approved Qty when the drawing was GFC, As-Built or Superseded; Draft drawings start with nothing approved.
- **Revisions move into the drawing.** Every old *Approved - GFC* or *Superseded* Drawing Revision becomes a row in the drawing's Revision History, with a snapshot of its quantities. Draft and Under Review revision records are dropped. The old Drawing Revision doctype is deleted.
- **Transaction references.** The custom field *AMP BOQ Line Reference* on Material Request, Purchase Order, Purchase Receipt and Stock Entry rows is replaced by *AMP BOM Line Reference*. *AMP Drawing Revision* (a link to the old revision record) is replaced by a text field holding the revision number.
- **Earlier compatibility code is removed.** Structural DPR rows logged before fabrication/erection were split (a "legacy" combined quantity) are no longer counted for Structural lines. Re-enter such progress as fabricated/erected quantities if it matters.
- Existing drawings keep their record names. New drawings are named from Drawing No and Sheet No.

After migrating, review each drawing: move any material that belongs in the BOM, remove BOQ rows that are pure materials (set their Working Qty to 0 if they have progress), and issue a revision.

## Drawings

- **Name.** Enter the Drawing No as printed (`2609-704`) and the Sheet No (`24`). The record is named `2609-704-sh24`. Both fields are fixed once the drawing is created.
- **Title block.** Title, Consultant, Sheet Size, Scale, Concrete/Steel Grade, General Notes and Referenced Drawings ("read in conjunction with …"). Client comes from the Project.
- **BOQ – work to be done.** Use non-stock (service) Items such as "RCC M30 concreting" (Cum) or "Reinforcement cutting, bending and fixing" (MT). Each line has a Progress Weight, and Structural lines have fabrication/erection weights that must total 100%.
- **BOM – materials.** Use purchasable Items such as "TMT Fe500 16mm" (Kg). Wastage % applies to procurement only: Budget = Approved Qty × (1 + Wastage %).

## Revisions

| Status | BOQ/BOM | Site progress and Material Requests |
|---|---|---|
| Draft / Issued For Review | editable | not allowed |
| Good For Construction (GFC) | locked | allowed, against Approved Qty |
| Under Revision | Working Qty editable | still allowed, against the last Approved Qty |
| As-Built | locked | not allowed |
| Superseded | locked | not allowed |

- **Issue Revision** (Revisions menu, Projects Manager): enter Rev No, date, alteration (e.g. *RELEASED FOR CONSTRUCTION*), signatories and the drawing PDF. Working quantities become approved, a history row with a quantity snapshot is added, and the drawing becomes GFC. Issued revisions cannot be edited.
- **Start Revision** reopens a GFC or As-Built drawing. **Discard Changes** returns an Under Revision drawing to its last issued revision.
- **Compare Revisions** shows added, removed, increased and decreased lines between two issued revisions, or between a revision and the working copy.
- An existing line keeps its item, UOM and discipline. Add a new row for a different activity or material. A line with progress or procurement cannot be deleted; set its Working Qty to 0 instead, and it becomes a retired line after the next revision.
- Progress Weight, structural stage weights and Wastage % take effect immediately; only quantities wait for the next issued revision.

## Procurement

**Create Material Request** (Actions menu) drafts a Purchase request for every BOM line with an unrequested budget, using the Project's Site Warehouse. Draft requests reserve budget. Submission, editing, deletion, cancellation and amendment update balances. Purchase Order and Purchase Receipt rows inherit the drawing, revision and BOM line reference from their upstream rows; buyers and storekeepers can read drawings (Purchase User/Manager and Stock User/Manager have read access). A Stock Entry row may reference a drawing for a material that is not in its BOM, such as binding wire; Material Requests must use a BOM line.

## Daily progress entry

Main Area is required when **creating a DPR**, because the DPR records the site location. It is optional in the reports.

- **Work done** is entered against BOQ lines with an approved quantity. Structural lines take Fabricated and Erected quantities; their combined quantity is calculated and cannot be typed.
- **Materials used** are entered separately against BOM lines (Fetch Drawing Materials), or any other item. With automatic stock posting, a Stock Entry issues them from the source warehouse or transfers them to WIP. Source and target warehouses default from the Project.
- **Site Progress Quick Entry** has the same split: a work grid (BOQ) and an optional materials grid (BOM). With a Site Warehouse selected, entered materials are issued from stock.

For structural lines, the combined completion is `fabricated completion × fabrication weight + erected completion × erection weight`. With a 100-tonne activity weighted 40% fabrication and 60% erection, 50 tonnes fabricated and 20 tonnes erected gives `50% × 40% + 20% × 60% = 32%`. Erected quantity can never exceed fabricated quantity.

## Reports

Use **AMP → Project Progress Summary** or **Project → AMP Reports**. Project, Main Area, Sub Area and Drawing are all optional.

- **Project Progress Summary** measures submitted DPRs against each GFC, Under Revision or As-Built drawing's **approved BOQ** quantity. From Date separates prior execution from execution in the period. Overall progress is `sum(weight × min(executed / approved, 1)) / sum(weight)`. Rows that cannot be matched to an approved line (retired lines, UOM mismatches, unallocated rows) are listed separately for reconciliation instead of stopping the report.
- **Project Material Status** is cumulative through To Date, in each item's stock UOM, against the **approved BOM** budget. It shows draft requests, submitted requests, orders, net receipts, net transfers to the Project's WIP warehouse, stock issues and DPR-reported usage. It reads only transaction rows allocated to the selected drawings, plus (without an area or drawing filter) unallocated rows of the selected projects. Items without a UOM conversion are flagged on their line.
- Both reports respect document permissions. The Material Status report requires read permission for Material Request, Purchase Order, Purchase Receipt and Stock Entry.

## Diagnosing a count/list mismatch on the site

1. Open `/app/daily-progress-report`, click Show All DPRs, and try the exact DPR link.
2. If the record still does not appear, an administrator can run:

```bash
bench --site SITE execute amp.amp.api.diagnostics.dpr_visibility --kwargs '{"name":"DPR-2026-00001","user":"engineer@example.com"}'
```

This read-only diagnostic reports stored docstatus, location, linked stock entry, and whether that user can read the document and see it in an unfiltered list. It does not change roles or User Permissions.

## Site verification

1. Migrate a staging copy. Open a migrated drawing: stock items are in the BOM, work items in the BOQ, issued revisions in Revision History, and existing DPRs and Material Requests still show against the same lines.
2. Create drawing `2609-704` sheet `24`. Confirm the record is named `2609-704-sh24`. Add BOQ lines (RCC M30 12.5 Cum; reinforcement 0.710 MT) and BOM lines (TMT 10mm 100 Kg; TMT 16mm 610 Kg). Issue revision `0`.
3. Log progress in Quick Entry and record material used. Confirm the DPR has separate work and material rows, and the Stock Entry carries the BOM line reference.
4. Create a Material Request from the drawing, submit it, then map it to a Purchase Order and Purchase Receipt as a user with only purchase/stock roles. Confirm the references carry over.
5. Start a revision, change a quantity and add a line. Confirm DPRs and requests still use the approved quantities. Compare the revision with the working copy, then issue revision `1` and confirm the balances follow the new approved quantities.
6. Start another revision and discard it. Confirm the drawing returns to revision `1` unchanged.
7. Try to delete a BOQ line that has progress; confirm it is refused.
8. Repeat list and report access as a Projects User with restricted Project permissions.

Local regression checks:

```bash
python -m unittest discover -s tests -v
node --test tests/ui.test.cjs
```
