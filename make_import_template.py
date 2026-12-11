"""
สร้างไฟล์ template สำหรับ Import (members + plate_list)
=======================================================
รัน: python make_import_template.py  -> ได้ไฟล์ import_template.xlsx

หัวคอลัมน์ (แถวแรกของแต่ละชีต) คือ "key" ที่ระบบใช้ map ลงฐานข้อมูล
ห้ามเปลี่ยนชื่อคอลัมน์/ชื่อชีต — ค่าที่ไม่รู้จักจะถูกข้าม
"""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def style_header(ws):
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"


wb = Workbook()
wb.remove(wb.active)

# ---------------- members ----------------
ws = wb.create_sheet("members")
members_cols = [
    "code", "full_name", "room", "address", "id_card", "email", "phone",
    "member_type", "list_type", "is_active", "valid_from", "valid_to", "note",
]
ws.append(members_cols)
# ตัวอย่าง 2 แถว
ws.append([
    "MEM0001", "อภินันท์ จันนทร์สา", "1234", "99/1 ถนนสุขุมวิท", "1100700123456",
    "anan@example.com", "0812345678", "vip", "allow", "TRUE",
    "2026-01-01", "2026-12-31", "เจ้าของห้อง",
])
ws.append([
    "", "สมหญิง ผู้พักอาศัย", "1205", "", "", "", "0823456789",
    "member", "allow", "TRUE", "", "", "ปล่อย code ว่าง = ระบบออกรหัสให้",
])
# กำหนดความกว้างคอลัมน์พอประมาณ
for i, _ in enumerate(members_cols, start=1):
    ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 18
style_header(ws)

# ---------------- plate_list ----------------
ws2 = wb.create_sheet("plate_list")
plate_cols = [
    "license_plate", "member_code", "list_type", "member_type", "owner_name",
    "phone", "province", "vehicle_type", "vehicle_brand", "vehicle_color",
    "valid_from", "valid_to", "note",
]
ws2.append(plate_cols)
ws2.append([
    "4กย8948", "MEM0001", "block", "vip", "อภินันท์ จันนทร์สา",
    "0812345678", "กรุงเทพมหานคร", "car", "Toyota", "ดำ",
    "", "", "รถเจ้าของห้อง 1234",
])
ws2.append([
    "1ขข2345", "", "allow", "visitor", "ผู้มาติดต่อ",
    "", "นนทบุรี", "motorcycle", "Honda", "แดง",
    "", "", "ไม่ผูกสมาชิก (member_code ว่าง)",
])
for i, _ in enumerate(plate_cols, start=1):
    ws2.column_dimensions[ws2.cell(row=1, column=i).column_letter].width = 18
style_header(ws2)

wb.save("import_template.xlsx")
print("สร้าง import_template.xlsx เรียบร้อย")
