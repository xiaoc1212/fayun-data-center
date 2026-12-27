# -*- coding: utf-8 -*-
"""统一 Excel 导出层：生成标准两 Sheet（按车汇总 / 按车明细）工作簿，供安得及后续新平台复用。"""

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    HAS_XLSX = True
except Exception:
    HAS_XLSX = False

DEFAULT_COLUMNS = ["日期", "服务平台", "车牌号", "司机名字", "电话", "台数", "体积", "毛重", "cp单号", "收货地址"]
XLSX_WIDTHS = {
    "日期": 21, "服务平台": 18, "车牌号": 13, "司机名字": 11, "电话": 15,
    "台数": 9, "体积": 11, "毛重": 10, "cp单号": 30, "收货地址": 48,
}


def write_sheets(path, sheets):
    """按给定的表头写多个 Sheet：[(名称, [(列名, 宽度)], [[值]])]。平台文字一律写成文本，数字保持数字。"""
    if not HAS_XLSX:
        raise RuntimeError("缺少 openpyxl 依赖，无法生成 Excel")
    wb, thin = Workbook(), Side(style="thin", color="D5DFEE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wb.remove(wb.active)
    for title, columns, rows in sheets:
        ws = wb.create_sheet(title)
        ws.append([name for name, _ in columns])
        for i, (name, width) in enumerate(columns, 1):
            cell = ws.cell(row=1, column=i)
            cell.font, cell.fill, cell.border = Font(bold=True, color="1F3864"), PatternFill("solid", fgColor="EAF2FF"), border
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[get_column_letter(i)].width = width
        for row in rows:
            ws.append(row)
            for cell in ws[ws.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def write_xlsx(path, summary_rows, detail_rows, columns=None, widths=None, manual=None):
    """一个 Excel 工作簿两个 Sheet：按车汇总、按车明细。"""
    if not HAS_XLSX:
        raise RuntimeError("缺少 openpyxl 依赖，无法生成 Excel")
    cols = list(columns or DEFAULT_COLUMNS)
    wmap = dict(XLSX_WIDTHS)
    if widths:
        wmap.update(widths)
    wb = Workbook()
    thin = Side(style="thin", color="D5DFEE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def fill_sheet(ws, rows):
        ws.append(cols)
        for c in range(1, len(cols) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = Font(bold=True, color="1F3864")
            cell.fill = PatternFill("solid", fgColor="EAF2FF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border
        for r in rows:
            ws.append([
                r.get("日期") or "", r.get("服务平台") or "", r.get("车牌号") or "", r.get("司机名字") or "",
                str(r.get("电话") or ""), float(r.get("台数") or 0), float(r.get("体积") or 0),
                float(r.get("毛重") or 0), r.get("cp单号") or "", r.get("收货地址") or "",
            ] + [r.get(col) for col in cols[len(DEFAULT_COLUMNS):]])
        if manual:
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"  # 平台文字一律写成文本，不执行 Excel 公式
        for i, col in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(i)].width = wmap.get(col, 14)
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            for cell in row:
                cell.number_format = "@"
        for row in ws.iter_rows(min_row=2, min_col=6, max_col=8):
            for cell in row:
                cell.number_format = {6: "0", 7: "0.0000", 8: "0.000"}.get(cell.column, "General")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    ws1 = wb.active
    ws1.title = "按车汇总"
    fill_sheet(ws1, summary_rows)
    ws2 = wb.create_sheet("按车明细")
    fill_sheet(ws2, detail_rows)
    wb.save(path)
