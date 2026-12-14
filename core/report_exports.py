from datetime import date, datetime
from decimal import Decimal
from html import escape
from io import BytesIO

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.templatetags.rupiah import format_rupiah


def _period_text(context):
    start, end = context.get("date_from"), context.get("date_to")
    if start and end:
        return f"{start:%d/%m/%Y} – {end:%d/%m/%Y} (Asia/Jakarta)"
    return "Semua periode yang dipilih"


def report_export_data(report_type, context):
    """Convert the same report context used by HTML into exportable tables."""
    if report_type == "sales":
        title = "Laporan Penjualan"
        summary = [("Penjualan bersih", context["net_sales"]),
                   ("Total diskon", context["total_discounts"]),
                   ("Transaksi selesai", context["completed_count"]),
                   ("Transaksi void", context["void_count"])]
        rows = [[row["sale"].number, timezone.localtime(row["sale"].created_at),
                 row["sale"].cashier.username, row["sale"].total, row["discount"],
                 row["payment_methods"], row["sale"].get_status_display()] for row in context["rows"]]
        return title, summary, [("Rincian penjualan", ["Nomor transaksi", "Tanggal", "Kasir", "Total", "Diskon", "Metode pembayaran", "Status"], rows)]

    if report_type in ("profit", "best_sellers"):
        title = "Laporan Keuntungan" if report_type == "profit" else "Laporan Produk Terlaris"
        summary = [("Penjualan bersih", context["net_sales"]),
                   ("HPP snapshot", context["hpp_total"]),
                   ("Laba kotor", context["gross_profit"]),
                   ("Pengeluaran operasional", context["operating_expenses"]),
                   ("Laba bersih sederhana", context["net_profit"])]
        rows = [[item["name"], item["quantity"], item["revenue"], item["hpp"], item["gross_profit"]]
                for item in context["best_sellers"]]
        rows.append(["Total", "—", context["net_sales"], context["hpp_total"], context["gross_profit"]])
        table = ("Produk terlaris", ["Produk", "Jumlah terjual", "Omzet bersih", "HPP snapshot", "Laba kotor"], rows)
        return title, summary, [table]

    if report_type == "stock":
        title = "Laporan Stok"
        summary = [("Total nilai persediaan saat ini", context["inventory_value"])]
        product_rows = [[row["product"].name, row["product"].sku, row["product"].category.name,
                         "Arsip" if row["product"].is_archived else "Aktif", row["product"].stock,
                         row["product"].minimum_stock, row["product"].average_cost, row["inventory_value"]]
                        for row in context["products"]]
        product_rows.append(["Total nilai persediaan", "", "", "", "", "", "", context["inventory_value"]])
        movement_rows = [[movement.movement_date, movement.get_movement_type_display(),
                          movement.product.name, movement.quantity, movement.stock_before,
                          movement.stock_after, movement.reason, movement.actor_username]
                         for movement in context["movements"]]
        return title, summary, [
            ("Persediaan per produk", ["Produk", "SKU", "Kategori", "Status", "Stok saat ini", "Stok minimum", "HPP rata-rata", "Nilai persediaan"], product_rows),
            ("Riwayat masuk/keluar", ["Tanggal", "Jenis pergerakan", "Produk", "Perubahan", "Stok sebelum", "Stok sesudah", "Alasan", "Pengguna"], movement_rows),
        ]

    if report_type == "cash":
        title = "Laporan Kas"
        totals = context["totals"]
        summary = [("Total arus masuk tunai", totals["cash_in"]),
                   ("Total arus keluar tunai", totals["cash_out"]),
                   ("Arus kas bersih periode", totals["net_flow"])]
        rows = [[timezone.localtime(row["session"].opened_at), row["session"].opened_by.username,
                 "Terbuka" if row["session"].is_open else "Ditutup", row["session"].opening_balance,
                 row["summary"]["sales_net"], row["summary"]["refunds"], row["summary"]["incomes"],
                 row["summary"]["expenses"], row["expected_balance"], row["physical_cash"], row["difference"]]
                for row in context["rows"]]
        return title, summary, [("Kas per sesi", ["Sesi (dibuka)", "Kasir", "Status", "Saldo awal",
            "Penjualan tunai bersih", "Refund tunai", "Pemasukan tunai", "Pengeluaran tunai",
            "Saldo akhir seharusnya", "Uang fisik", "Selisih"], rows)]
    raise ValueError("Jenis laporan tidak dikenal.")


def _localize_cell(value):
    if isinstance(value, datetime) and timezone.is_aware(value):
        return timezone.localtime(value).replace(tzinfo=None)
    return value


def make_xlsx(*, store, title, period, summary, tables, created_at):
    workbook = Workbook()
    overview = workbook.active
    overview.title = "Ringkasan"
    overview.append([store.name])
    overview.append([store.address])
    overview.append([store.phone])
    overview.append([title])
    overview.append(["Periode", period])
    overview.append(["Dibuat", _localize_cell(created_at)])
    overview.append([])
    overview.append(["Ringkasan", "Nilai"])
    for label, value in summary:
        overview.append([label, value])

    for title_text, headers, rows in tables:
        invalid_sheet_chars = str.maketrans({character: "-" for character in "[]:*?/\\"})
        sheet_name = title_text.translate(invalid_sheet_chars)[:31] or "Data"
        sheet = workbook.create_sheet(sheet_name)
        sheet.append([store.name])
        sheet.append([title_text])
        sheet.append(["Periode", period])
        sheet.append(headers)
        for row in rows:
            sheet.append([_localize_cell(value) for value in row])

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="0D6EFD")
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    # openpyxl normally treats a leading '=' as a formula. Force every
                    # string cell to literal text so imported labels cannot execute.
                    cell.data_type = "s"
                elif isinstance(cell.value, Decimal):
                    cell.number_format = '"Rp" #,##0'
                elif isinstance(cell.value, datetime):
                    cell.number_format = "dd/mm/yyyy hh:mm"
                elif isinstance(cell.value, date):
                    cell.number_format = "dd/mm/yyyy"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for column in sheet.columns:
            width = min(max(max((len(str(cell.value or "")) for cell in column), default=10) + 2, 12), 42)
            sheet.column_dimensions[column[0].column_letter].width = width
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def make_pdf(*, store, title, period, summary, tables, created_at):
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=12 * mm,
        rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
        title=title, author=store.name, pageCompression=0)
    styles = getSampleStyleSheet()
    story = [Paragraph(escape(store.name), styles["Title"])]
    identity = "<br/>".join(escape(part) for part in (store.address, store.phone) if part)
    if identity:
        story.extend([Paragraph(identity, styles["Normal"]), Spacer(1, 4 * mm)])
    story.extend([Paragraph(escape(title), styles["Heading1"]),
                  Paragraph(f"Periode: {escape(period)}", styles["Normal"]),
                  Paragraph(f"Tanggal pembuatan: {timezone.localtime(created_at):%d/%m/%Y %H:%M} (Asia/Jakarta)", styles["Normal"]),
                  Spacer(1, 4 * mm)])
    if summary:
        summary_rows = [[Paragraph("Ringkasan", styles["BodyText"]), Paragraph("Nilai", styles["BodyText"])]]
        summary_rows.extend([[Paragraph(escape(str(label)), styles["BodyText"]),
                              Paragraph(escape(_pdf_value(value)), styles["BodyText"])] for label, value in summary])
        summary_table = Table(summary_rows, colWidths=[65 * mm, 40 * mm], repeatRows=1, hAlign="LEFT")
        summary_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0d6efd")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), .25, colors.grey),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("VALIGN", (0, 0), (-1, -1), "TOP")] ))
        story.extend([summary_table, Spacer(1, 5 * mm)])
    for section, headers, rows in tables:
        story.append(Paragraph(escape(section), styles["Heading2"]))
        data = [[Paragraph(escape(str(value)), styles["BodyText"]) for value in headers]]
        data.extend([[Paragraph(escape(_pdf_value(value)), styles["BodyText"])
                      for value in row] for row in rows])
        widths = [(document.width / len(headers))] * len(headers)
        table = Table(data, colWidths=widths, repeatRows=1, splitByRow=1, hAlign="LEFT")
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0d6efd")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), .25, colors.grey),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        story.extend([table, Spacer(1, 4 * mm)])
    document.build(story)
    return output.getvalue()


def _pdf_value(value):
    if value is None:
        return "—"
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, Decimal):
        return f"Rp{format_rupiah(value)}"
    return str(value)
