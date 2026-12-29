"""Strict API input validation; all monetary values are integer cents."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=120)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=80)]
Username = Annotated[str, StringConstraints(strip_whitespace=True,min_length=3,max_length=64,pattern=r"^[A-Za-z0-9_.-]+$")]
Password = Annotated[str, StringConstraints(min_length=12,max_length=128)]
Money = Annotated[int, Field(strict=True,ge=1,le=100_000_000)]
NonnegativeMoney = Annotated[int, Field(strict=True,ge=0,le=10_000_000_000)]
Quantity = Annotated[int, Field(strict=True,ge=1,le=100_000)]
Id = Annotated[int, Field(strict=True,gt=0)]
Method = Literal["cash","card","transfer"]
Role = Literal["admin","manager","cashier","viewer"]

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Login(Input):
    username: Username
    password: Annotated[str, StringConstraints(min_length=1,max_length=128)]

class Branch(Input):
    name: Text

class Account(Input):
    username: Username
    password: Password
    role: Role
    branch_id: Id | None = None

    @model_validator(mode="after")
    def branch_required(self):
        if self.role != "admin" and not self.branch_id:
            raise ValueError("Non-admin accounts require a branch.")
        return self

class AccountStatus(Input):
    active: bool = Field(strict=True)

class Product(Input):
    sku: Ref
    name: Text
    price_cents: Money
    reorder_level: Annotated[int,Field(strict=True,ge=0,le=100_000)] = 0

class Supplier(Input):
    name: Text
    contact: Annotated[str,StringConstraints(strip_whitespace=True,max_length=120)] = ""

class SaleLine(Input):
    product_id: Id
    quantity: Quantity

class ReceiptLine(SaleLine):
    cost_cents: Money

class Sale(Input):
    reference: Ref
    method: Method
    lines: Annotated[list[SaleLine],Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine duplicate product lines.")
        return self

class Receipt(Input):
    reference: Ref
    supplier_id: Id
    lines: Annotated[list[ReceiptLine],Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine duplicate product lines.")
        return self

class OpenShift(Input):
    opening_cents: NonnegativeMoney

class CloseShift(Input):
    counted_cents: NonnegativeMoney

class Expense(Input):
    reference: Ref
    description: Text
    category: Text
    method: Method
    amount_cents: Money


class Transfer(Input):
    reference: Ref
    destination_branch_id: Id
    note: Text
    lines: Annotated[list[SaleLine],Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine duplicate product lines.")
        return self

class SaleReturn(Input):
    reference: Ref
    sale_id: Id
    reason: Text
    lines: Annotated[list[SaleLine],Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine duplicate product lines.")
        return self

# IDs and quantities in count snapshots stay within JavaScript's exact integer range.
SnapshotInteger = Annotated[int, Field(strict=True, ge=0, le=2**53-1)]
CountQuantity = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]

class CountLine(Input):
    product_id: Annotated[int, Field(strict=True, gt=0, le=2**53-1)]
    expected_quantity: SnapshotInteger
    expected_movement_id: SnapshotInteger
    counted_quantity: CountQuantity

class StockCount(Input):
    reference: Ref
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=240)]
    lines: Annotated[list[CountLine], Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Count each product only once.")
        return self

class PurchaseOrder(Receipt):
    note: Annotated[str, StringConstraints(strip_whitespace=True,max_length=240)] = ""

class OrderDelivery(Input):
    reference: Ref
    lines: Annotated[list[SaleLine],Field(min_length=1,max_length=100)]

    @model_validator(mode="after")
    def unique_products(self):
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine duplicate product lines.")
        return self

class OrderCancellation(Input):
    reason: Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=240)]
