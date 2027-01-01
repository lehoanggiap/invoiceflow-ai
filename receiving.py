from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import JSON, Column, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from inbox import Base


class Order(Base):
    __tablename__ = "orders"
    po = Column(String, primary_key=True)
    data = Column(JSON)
    receipts = relationship("Receipt", order_by="Receipt.id", lazy="selectin")

    def received(self):
        totals = [0 for _ in self.data.get("items", [])]
        for receipt in self.receipts:
            for i, qty in enumerate(receipt.quantities):
                totals[i] += qty
        return totals

    def details(self):
        return dict(
            self.data,
            received=self.received(),
            receipts=[
                {"reference": r.reference, "at": r.at, "quantities": r.quantities}
                for r in self.receipts
            ],
        )


class Receipt(Base):
    __tablename__ = "goods_receipts"
    id = Column(Integer, primary_key=True)
    __table_args__ = (UniqueConstraint("po", "reference"),)
    po = Column(String, ForeignKey("orders.po"), nullable=False)
    reference = Column(String, nullable=False)
    at = Column(String, nullable=False, default=lambda: datetime.now(UTC).isoformat())
    quantities = Column(JSON, nullable=False)


class Delivery(BaseModel):
    reference: str = Field(min_length=1, max_length=80)
    quantities: list[StrictInt] = Field(min_length=1)


def record(order, delivery):
    reference = delivery.reference.strip()
    if not reference or any(
        r.reference.casefold() == reference.casefold() for r in order.receipts
    ):
        raise ValueError("Enter a new delivery reference for this order.")
    quantities = delivery.quantities
    lines = order.data.get("items", [])
    if len(quantities) != len(lines) or min(quantities) < 0 or not any(quantities):
        raise ValueError(
            "Enter a quantity for each order line and receive at least one unit."
        )
    for line, previous, qty in zip(lines, order.received(), quantities, strict=True):
        if previous + qty > line["quantity"]:
            raise ValueError(
                f"{line['description']} has only {line['quantity'] - previous} units outstanding."
            )
    order.receipts.append(Receipt(reference=reference, quantities=quantities))


def compare(order, invoice):
    lines = order.data.get("items", [])
    if not lines:
        return ["Purchase order lines are missing. Confirm the order before approval."]
    expected = Counter()
    billed = Counter()
    issues = []

    def key(description, price):
        try:
            amount = Decimal(price)
        except InvalidOperation:
            amount = None
        return (
            " ".join(description.casefold().split()),
            amount if amount is not None and amount.is_finite() else None,
        )

    for line, received in zip(lines, order.received(), strict=True):
        expected[key(line["description"], line["unit_price"])] += line["quantity"]
        if received != line["quantity"]:
            issues.append(
                f"{line['description']} · Received {received} of {line['quantity']} ordered."
            )
    for item in invoice.items:
        billed[key(item.description, item.unit_price)] += item.quantity
    if billed != expected:
        issues.append(
            "Invoice descriptions, quantities or unit prices differ from the purchase order."
        )
    return issues
