import io
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from .database import get_conn


def generate_budget_excel() -> bytes:
    conn = get_conn()
    categories = conn.execute("SELECT * FROM categories ORDER BY sort_order, id").fetchall()
    items = conn.execute("SELECT * FROM budget_items ORDER BY sort_order, id").fetchall()
    conn.close()

    items_by_cat = {}
    for it in items:
        items_by_cat.setdefault(it["category_id"], []).append(dict(it))

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    # 스타일 정의
    header_fill = PatternFill("solid", fgColor="EFECE5")
    subtotal_fill = PatternFill("solid", fgColor="E8F0EB")
    grand_fill = PatternFill("solid", fgColor="D9E6DF")
    bold_font = Font(bold=True, size=10)
    thin_side = Side(style="thin", color="D1D5DB")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    won_fmt = '#,##0;-#,##0;"₩ -"'

    ws["B2"] = "결혼예산표"
    ws["B2"].font = Font(bold=True, size=14)

    headers = [
        "구분", "스케줄", "항목", "업체", "예산(예상)", "예약금", "중도금", "최종잔금",
        "총금액", "신랑", "신부", "공동", "실제 쓴금액", "결제 수단", "진행상황", "지출 예정액", "자세히"
    ]
    for idx, h in enumerate(headers, start=2):
        cell = ws.cell(row=3, column=idx, value=h)
        cell.font = bold_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = cell_border

    row_idx = 4
    subtotal_rows = []

    for cat in categories:
        cat_items = items_by_cat.get(cat["id"], [])
        if not cat_items:
            cat_items = [{}]
        start_row = row_idx

        for idx, it in enumerate(cat_items):
            ws.cell(row=row_idx, column=2, value=cat["name"] if idx == 0 else None)
            ws.cell(row=row_idx, column=3, value=it.get("schedule", ""))
            ws.cell(row=row_idx, column=4, value=it.get("name", ""))
            ws.cell(row=row_idx, column=5, value=it.get("vendor", ""))
            ws.cell(row=row_idx, column=6, value=it.get("budget", 0))
            ws.cell(row=row_idx, column=7, value=it.get("deposit", 0))
            ws.cell(row=row_idx, column=8, value=it.get("interim", 0))
            ws.cell(row=row_idx, column=9, value=it.get("balance", 0))
            ws.cell(row=row_idx, column=10, value=f"=SUM(G{row_idx}:I{row_idx})")  # 총금액
            ws.cell(row=row_idx, column=11, value=it.get("groom_amount", 0))
            ws.cell(row=row_idx, column=12, value=it.get("bride_amount", 0))
            ws.cell(row=row_idx, column=13, value=it.get("joint_amount", 0))
            ws.cell(row=row_idx, column=14, value=it.get("paid_amount", 0))
            ws.cell(row=row_idx, column=15, value=it.get("payment_method", ""))
            ws.cell(row=row_idx, column=16, value=it.get("status", ""))
            ws.cell(row=row_idx, column=17, value=f"=J{row_idx}-N{row_idx}")  # 지출 예정액
            ws.cell(row=row_idx, column=18, value=it.get("memo", ""))

            for c in range(2, 19):
                cell = ws.cell(row=row_idx, column=c)
                cell.border = cell_border
                if c in (6, 7, 8, 9, 10, 11, 12, 13, 14, 17):
                    cell.number_format = won_fmt
            row_idx += 1

        end_row = row_idx - 1
        ws.cell(row=row_idx, column=4, value="총 비용").font = bold_font
        for c, col_let in [(6, "F"), (7, "G"), (8, "H"), (9, "I"), (10, "J"), (11, "K"), (12, "L"), (13, "M"), (14, "N"), (17, "Q")]:
            cell = ws.cell(row=row_idx, column=c, value=f"=SUM({col_let}{start_row}:{col_let}{end_row})")
            cell.font = bold_font
            cell.number_format = won_fmt
        for c in range(2, 19):
            ws.cell(row=row_idx, column=c).fill = subtotal_fill
            ws.cell(row=row_idx, column=c).border = cell_border

        subtotal_rows.append(row_idx)
        row_idx += 1

    # 전체 합계 행
    ws.cell(row=row_idx, column=2, value="총 비용").font = bold_font
    for c, col_let in [(6, "F"), (7, "G"), (8, "H"), (9, "I"), (10, "J"), (11, "K"), (12, "L"), (13, "M"), (14, "N"), (17, "Q")]:
        refs = ",".join(f"{col_let}{r}" for r in subtotal_rows)
        cell = ws.cell(row=row_idx, column=c, value=f"=SUM({refs})" if refs else 0)
        cell.font = bold_font
        cell.number_format = won_fmt
    for c in range(2, 19):
        ws.cell(row=row_idx, column=c).fill = grand_fill
        ws.cell(row=row_idx, column=c).border = cell_border

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()