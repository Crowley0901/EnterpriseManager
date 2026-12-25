"""Stable machine-readable operational report export."""
import csv
import io


def report_csv(report, branch, start, end):
    """Export only server-controlled labels, enums, dates and integer cents.

    No customer/product names, notes or other untrusted string cells are
    included. Amounts in cents prevent rounding and locale ambiguity.
    """
    stream = io.StringIO(newline="")
    writer = csv.writer(stream,lineterminator="\r\n")
    writer.writerow(("branch_id","period_start_utc","period_end_utc","record_type",
                     "day_utc","payment_method","metric","count","amount_cents"))
    prefix=(branch,start,end)
    def row(kind,metric,day="",method="",count="",amount=""):
        writer.writerow((*prefix,kind,day,method,metric,count,amount))
    for label,val in (
        ("gross_sales",report["sales_cents"]),("returns",report["return_cents"]),
        ("net_sales",report["net_sales_cents"]),("expenses",report["expense_cents"]),
        ("purchase_receipts",report["receipts_cents"]),
    ):
        row("period",label,amount=val)
    row("period","sale_transactions",count=report["transactions"])
    row("period","return_transactions",count=sum(x["transactions"] for x in report["returns_by_method"]))
    for group,metric in (("sales_by_method","gross_sales"),("returns_by_method","returns")):
        for item in sorted(report[group],key=lambda x:x["method"]):
            row("payment_method",metric,method=item["method"],count=item["transactions"],amount=item["total_cents"])
    for item in report["daily_activity"]:
        row("day","gross_sales",day=item["day"],count=item["sale_transactions"],amount=item["sales_cents"])
        row("day","returns",day=item["day"],count=item["return_transactions"],amount=item["return_cents"])
        row("day","net_sales",day=item["day"],amount=item["net_sales_cents"])
    return stream.getvalue()
