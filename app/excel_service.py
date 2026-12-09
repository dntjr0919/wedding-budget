import io
from datetime import date, datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from .database import get_conn, utc_now


def generate_budget_excel(workspace_id: int) -> bytes:
    conn = get_conn()
    categories = conn.execute(
        "SELECT * FROM categories WHERE workspace_id = ? ORDER BY sort_order, id",
        (workspace_id,),
    ).fetchall()
    items = conn.execute(
        "SELECT * FROM budget_items WHERE workspace_id = ? ORDER BY sort_order, id",
        (workspace_id,),
    ).fetchall()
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


def _to_int(val) -> int:
    if val is None or val == "":
        return 0
    if isinstance(val, (int, float)):
        return int(round(val))
    s = str(val).strip().replace(",", "").replace("₩", "").replace("원", "").strip()
    if not s or s == "-":
        return 0
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


def _to_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    return str(val).strip()


def import_budget_excel(file_bytes: bytes, actor_role: str, workspace_id: int) -> tuple[int, int]:
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb.active

    # '구분'과 '항목'이 포함된 헤더 행 자동 탐지
    header_row_idx = None
    col_offset = 1  # 기본 B열(0-based index 1) 시작
    for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        texts = [_to_str(c) for c in row]
        if "구분" in texts and "항목" in texts:
            header_row_idx = r_idx
            col_offset = texts.index("구분")
            break

    if header_row_idx is None:
        raise ValueError("올바른 결혼예산표 엑셀 형식이 아닙니다. ('구분', '항목' 헤더를 찾을 수 없습니다.)")

    def cell_at(row_vals, offset: int):
        idx = col_offset + offset
        return row_vals[idx] if idx < len(row_vals) else None

    categories_order: list[str] = []
    items_by_cat: dict[str, list[dict]] = {}
    current_cat: str | None = None

    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        cat_val = _to_str(cell_at(row, 0))      # B열: 구분
        schedule_val = _to_str(cell_at(row, 1)) # C열: 스케줄
        name_val = _to_str(cell_at(row, 2))     # D열: 항목

        # '총 비용' 소계/합계 행 건너뛰기
        if cat_val == "총 비용" or name_val == "총 비용":
            continue

        # 완전 빈 행 건너뛰기
        if not cat_val and not name_val and not schedule_val and not _to_str(cell_at(row, 3)):
            continue

        if cat_val:
            current_cat = cat_val
            if current_cat not in items_by_cat:
                categories_order.append(current_cat)
                items_by_cat[current_cat] = []

        if not name_val:
            # 카테고리만 있고 항목명이 비어 있는 행(빈 카테고리 export 등)은 카테고리만 유지
            continue

        if current_cat is None:
            current_cat = "기타"
            categories_order.append(current_cat)
            items_by_cat[current_cat] = []

        items_by_cat[current_cat].append({
            "schedule": schedule_val,
            "name": name_val,
            "vendor": _to_str(cell_at(row, 3)),                  # E열: 업체
            "budget": _to_int(cell_at(row, 4)),                  # F열: 예산(예상)
            "deposit": _to_int(cell_at(row, 5)),                 # G열: 예약금
            "interim": _to_int(cell_at(row, 6)),                 # H열: 중도금
            "balance": _to_int(cell_at(row, 7)),                 # I열: 최종잔금
            # J열(offset 8): 총금액 (자동 계산)
            "groom_amount": _to_int(cell_at(row, 9)),            # K열: 신랑
            "bride_amount": _to_int(cell_at(row, 10)),           # L열: 신부
            "joint_amount": _to_int(cell_at(row, 11)),           # M열: 공동
            "paid_amount": _to_int(cell_at(row, 12)),            # N열: 실제 쓴금액
            "payment_method": _to_str(cell_at(row, 13)) or "미정", # O열: 결제 수단
            "status": _to_str(cell_at(row, 14)) or "미정",        # P열: 진행상황
            # Q열(offset 15): 지출 예정액 (자동 계산)
            "memo": _to_str(cell_at(row, 16)),                   # R열: 자세히
        })

    if not categories_order:
        raise ValueError("가져올 수 있는 카테고리 또는 항목이 없습니다.")

    now = utc_now()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM budget_items WHERE workspace_id = ?", (workspace_id,))
    cur.execute("DELETE FROM categories WHERE workspace_id = ?", (workspace_id,))

    total_items = 0
    for c_idx, cat_name in enumerate(categories_order):
        cur.execute(
            "INSERT INTO categories (workspace_id, name, sort_order) VALUES (?, ?, ?)",
            (workspace_id, cat_name, c_idx),
        )
        cat_id = cur.lastrowid
        for i_idx, it in enumerate(items_by_cat[cat_name]):
            cur.execute(
                """
                INSERT INTO budget_items (
                    workspace_id, category_id, schedule, name, vendor,
                    budget, deposit, interim, balance,
                    groom_amount, bride_amount, joint_amount, paid_amount,
                    payment_method, status, memo,
                    sort_order, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    cat_id,
                    it["schedule"],
                    it["name"],
                    it["vendor"],
                    it["budget"],
                    it["deposit"],
                    it["interim"],
                    it["balance"],
                    it["groom_amount"],
                    it["bride_amount"],
                    it["joint_amount"],
                    it["paid_amount"],
                    it["payment_method"],
                    it["status"],
                    it["memo"],
                    i_idx,
                    actor_role,
                    now,
                ),
            )
            total_items += 1

    conn.commit()
    conn.close()
    return len(categories_order), total_items