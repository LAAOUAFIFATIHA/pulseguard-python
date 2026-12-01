"""Writes every shirt order to an Excel file for the PulseGuard team.

    python -m pulseguard.export_orders            -> orders/pulseguard-orders.xlsx
    python -m pulseguard.export_orders out.xlsx
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import db, order

ROOT = Path(__file__).resolve().parent.parent
HEADERS = ["Order", "Date", "Customer", "Email", "Phone", "Address", "City", "Postal code", "Shirt", "Size",
           "On-shirt AI", "Quantity", "Unit (MAD)", "Shipping (MAD)", "Total (MAD)", "Status"]


def export(con, path: Path) -> int:
    orders = db.rows(con.execute(
        "SELECT o.*, u.email FROM orders o JOIN users u ON u.id = o.user_id ORDER BY o.created_at"))
    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="69212D")
    for o in orders:
        d, dl = o["design"], o["delivery"]
        ws.append([o["id"], o["created_at"][:16].replace("T", " "), dl["full_name"], o["email"], dl["phone"],
                   dl["address"], dl["city"], dl["postal_code"], order.describe(d), d["size"],
                   "Yes" if d["edge_ai"] else "No", o["quantity"], o["unit"], o["shipping"], o["total"],
                   order.STATUS[o["status"]]])
    for i, h in enumerate(HEADERS, 1):
        ws.column_dimensions[get_column_letter(i)].width = max(12, len(h) + 2)
    ws.column_dimensions["I"].width = 70
    ws.freeze_panes = "A2"

    summary = wb.create_sheet("Summary")
    active = [o for o in orders if o["status"] != "cancelled"]
    summary.append(["Orders (not cancelled)", len(active)])
    summary.append(["Shirts", sum(o["quantity"] for o in active)])
    summary.append(["With on-shirt AI", sum(o["quantity"] for o in active if o["design"]["edge_ai"])])
    summary.append(["Revenue (MAD)", sum(o["total"] for o in active)])
    summary.column_dimensions["A"].width = 26
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return len(orders)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "orders" / "pulseguard-orders.xlsx"
    n = export(db.connect(ROOT / "instance" / "pulseguard.db"), out)
    print(f"{n} orders written to {out}")
