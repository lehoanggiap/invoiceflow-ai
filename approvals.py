import secrets
from decimal import Decimal
from urllib.parse import unquote

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import JSON, Column, Integer

from inbox import Base


class Rules(BaseModel):
    automatic: bool = False
    auto_below: str = Field(default="500", pattern=r"^[0-9]{1,10}(?:\.[0-9]{1,2})?$")
    manager_above: str = Field(
        default="5000", pattern=r"^[0-9]{1,10}(?:\.[0-9]{1,2})?$"
    )
    version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def valid_limits(self):
        lower, upper = Decimal(self.auto_below), Decimal(self.manager_above)
        if min(lower, upper) <= 0 or (self.automatic and lower > upper):
            raise ValueError("Use positive, ordered approval limits.")
        return self

    def needs_manager(self, invoice):
        return invoice.currency.strip().upper() != "USD" or Decimal(
            invoice.total
        ) > Decimal(self.manager_above)

    def can_automate(self, invoice):
        return (
            self.automatic
            and not self.needs_manager(invoice)
            and Decimal(invoice.total) < Decimal(self.auto_below)
        )


class Policy(Base):
    __tablename__ = "approval_policy"
    id = Column(Integer, primary_key=True)
    settings = Column(JSON, nullable=False)


def current_rules(session, lock=False):
    row = session.get(Policy, 1, with_for_update={"read": True} if lock else None)
    return Rules(**row.settings)


def require_manager(request: Request):
    expected = request.app.state.manager_password
    supplied = unquote(request.headers.get("x-manager-password", ""))
    if not expected:
        raise HTTPException(
            403, "Set INVOICEFLOW_MANAGER_PASSWORD to enable manager approval."
        )
    if not secrets.compare_digest(expected.encode(), supplied.encode()):
        raise HTTPException(403, "Enter the manager password.")
