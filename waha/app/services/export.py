"""تصدير التقارير إلى Excel (xlsx) بتنسيق عربي من اليمين لليسار."""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..util import SHIFT_NAMES

NAVY = "0B1A33"
GOLD = "D4A843"


def _sheet(wb, title: str, headers: list[str], rows: list[list], first: bool = False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title[:31]
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(horizontal="center")
    for r in rows:
        ws.append(r)
    for i, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r)] + [8])
        ws.column_dimensions[get_column_letter(i)].width = min(width + 4, 60)
    return ws


def _p(c):
    return round((c or 0) / 100, 2)


def summary_workbook(title: str, s: dict, items: list[dict], daily: list[dict] | None = None,
                     transactions: list[dict] | None = None) -> bytes:
    wb = Workbook()
    rows = [
        ["الفترة", f"{s['period']['from']} إلى {s['period']['to']}"],
        ["الإيرادات", _p(s["revenue"])],
        ["المصروفات النقدية", _p(s["expenses"])],
        ["المشتريات والتوريدات (إجمالي)", _p(s["purchases"])],
        ["المدفوع من المشتريات", _p(s["purchases_paid"])],
        ["آجل للموردين", _p(s["supplier_credit"])],
        ["السلف", _p(s["advances"])],
        ["الرواتب", _p(s["salaries"])],
        ["توريد نقدية للخزنة", _p(s["cash_drops"])],
        ["إجمالي المنصرف النقدي", _p(s["cash_out"])],
        ["النتيجة", s["result"]["text"]],
        ["قيمة الاستهلاك الداخلي من المخزن (غير نقدي)", _p(s["internal_consumption_value"])],
    ]
    ws = _sheet(wb, "الملخص", [title, ""], rows, first=True)
    ws["A1"].fill = PatternFill("solid", fgColor=GOLD)
    _sheet(wb, "الأقسام", ["القسم", "الإيرادات", "المصروفات", "المشتريات", "مدفوع للعمال", "إجمالي المنصرف", "النتيجة"],
           [[d["name"], _p(d["revenue"]), _p(d["expense"]), _p(d["purchases"]), _p(d["workers_paid"]), _p(d["cash_out"]),
             d["result"]["text"]] for d in s["departments"]])
    _sheet(wb, "الشفتات", ["الشفت", "الإيرادات", "المنصرف", "النتيجة"],
           [[x["name"], _p(x["revenue"]), _p(x["cash_out"]), x["result"]["text"]] for x in s["shifts"]])
    _sheet(wb, "الأصناف", ["الصنف", "القسم", "الكمية", "الوحدة", "عدد المرات", "الإجمالي"],
           [[i["name"], i["department"], i["quantity"] or "", i["unit"] or "", i["times"], _p(i["total"])] for i in items])
    if daily:
        _sheet(wb, "يومي", ["التاريخ", "اليوم", "الإيرادات", "المنصرف", "الصافي"],
               [[d["date"], d["weekday"], _p(d["revenue"]), _p(d["cash_out"]), _p(d["net"])] for d in daily])
    if transactions:
        _sheet(wb, "العمليات", ["رقم", "التاريخ", "الشفت", "القسم", "النوع", "الإجمالي", "المدفوع", "البيان", "الأصناف"],
               [[t["id"], t["txn_date"], SHIFT_NAMES[t["shift_type"]], t["department_name"], t["kind_name"], _p(t["total"]),
                 _p(t["paid_amount"]), t.get("description") or "",
                 "، ".join(f"{i['name']} {_p(i['total'])}" for i in t.get("items", []))] for t in transactions])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def table_workbook(title: str, headers: list[str], rows: list[list]) -> bytes:
    wb = Workbook()
    _sheet(wb, title, headers, rows, first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
