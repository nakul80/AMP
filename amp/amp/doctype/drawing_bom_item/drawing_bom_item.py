from frappe.model.document import Document
from amp.amp.quantities import number


class DrawingBOMItem(Document):
    def calculate_quantities(self):
        """Procurement budget = approved quantity plus wastage; requests (draft or submitted) reserve it."""
        self.total_budget_qty = round(number(self.approved_qty) * (1 + number(self.wastage_percent) / 100), 3)
        self.balance_to_order = max(0, round(self.total_budget_qty - number(self.requested_qty) - number(self.draft_requested_qty), 3))
