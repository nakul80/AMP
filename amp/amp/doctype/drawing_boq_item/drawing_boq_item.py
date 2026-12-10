from frappe.model.document import Document
from amp.amp.quantities import number


class DrawingBOQItem(Document):
    def calculate_quantities(self):
        """Balances against the approved quantity; executed_qty is rebuilt from submitted DPRs."""
        approved = number(self.approved_qty)
        if self.discipline == "Structural":
            self.fabrication_balance_qty = max(0, round(approved - number(self.fabricated_qty), 3))
            self.erection_balance_qty = max(0, round(approved - number(self.erected_qty), 3))
        else:
            self.fabricated_qty = self.erected_qty = 0
            self.fabrication_balance_qty = self.erection_balance_qty = 0
        self.executed_qty = round(number(self.executed_qty), 3)
        self.balance_to_execute = max(0, round(approved - self.executed_qty, 3))
