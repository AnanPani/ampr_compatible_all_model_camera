"""Generate the Thai operator guide; requires ReportLab + uharfbuzz."""
from pathlib import Path
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
from reportlab.lib.enums import TA_LEFT

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output' / 'pdf' / 'ANPR_Archive_Admin_Guide_TH.pdf'
OUT.parent.mkdir(parents=True, exist_ok=True)
pdfmetrics.registerFont(TTFont('Thai', 'C:/Windows/Fonts/tahoma.ttf'))
pdfmetrics.registerFont(TTFont('ThaiBold', 'C:/Windows/Fonts/tahomabd.ttf'))
styles = {
    'title': ParagraphStyle('title', fontName='ThaiBold', fontSize=25, leading=35, textColor=colors.HexColor('#103b55'), shaping=1),
    'h': ParagraphStyle('h', fontName='ThaiBold', fontSize=15, leading=22, spaceBefore=12, spaceAfter=7, textColor=colors.HexColor('#087e8b'), shaping=1, keepWithNext=True),
    'body': ParagraphStyle('body', fontName='Thai', fontSize=11, leading=19, spaceAfter=8, shaping=1),
    'small': ParagraphStyle('small', fontName='Thai', fontSize=9, leading=15, spaceAfter=5, shaping=1),
}
story = []
def p(text, kind='body'):
    story.append(Paragraph(text, styles[kind]))
def page(title, subtitle):
    if story:
        story.append(PageBreak())
    p('ANPR / ADMIN OPERATIONS', 'small')
    p(title, 'title')
    p(subtitle, 'small')
    story.append(Spacer(1, 12))

page('ระบบ Archive ข้อมูล', 'คู่มือผู้ดูแลระบบ • รุ่นเริ่มต้น • 27 ตุลาคม 2026')
p('เป้าหมาย', 'h')
p('ลดประวัติการจับทะเบียนและภาพ Snapshot เก่าที่ไม่จำเป็นในระบบใช้งาน<br/>โดยสร้างไฟล์สำรองและตรวจสอบให้ผ่านก่อนที่แอดมินจะยืนยันลบ')
p('ตั้งเก็บย้อนหลัง 3 / 6 เดือน หรือกำหนดเอง 1-120 เดือน<br/>นับเป็นเดือนปฏิทินตามเวลาเครื่อง Server ไม่ใช่เดือนละ 30 วัน')
p('ขอบเขตที่นำออกจากระบบ', 'h')
p('ประวัติ ANPR ที่เก่ากว่าวันตัดและผ่านเงื่อนไข พร้อมภาพรถและภาพทะเบียน<br/>ลบรูปเป็นรายไฟล์เฉพาะชุดที่สำรองแล้ว ไม่ลบทั้งโฟลเดอร์ Snapshot')
p('ข้อมูลที่ยังเก็บไว้', 'h')
p('สมาชิก ทะเบียนที่ลงทะเบียน การชำระเงิน บิล กะ รายงาน และการตั้งค่า<br/>รวมถึงเหตุการณ์ล่าสุดของแต่ละทะเบียน เหตุการณ์เข้าล่าสุด<br/>และเหตุการณ์ที่บิลยังอ้างอิง เพื่อรักษาการคำนวณรถคงค้างและค่าจอด')
p('ดังนั้นรายการและรูปที่ผูกกับบิลยังไม่ถูกลบในรุ่นนี้<br/>ไฟล์กำพร้าที่ไม่มีประวัติอ้างอิงไม่ถูกกวาดลบอัตโนมัติ')
p('หลักการทำงาน', 'h')
p('ตรวจรายการ → สำรอง Excel + DB + รูป → ตรวจไฟล์<br/>→ ดาวน์โหลดไปเก็บ → แอดมินยืนยันลบ → ตรวจผลในประวัติ')
p('ค่าเริ่มต้นปิดการแจ้งเตือน เก็บย้อนหลัง 6 เดือน<br/>ไม่มีการลบข้อมูลเองตามเวลา และยังไม่ได้รันลบกับฐานข้อมูลจริง')

page('การใช้งานของแอดมิน', 'เปิดหน้า /settings แล้วไปหัวข้อ Archive ประวัติและ Snapshot')
p('1. ตั้งนโยบายเก็บข้อมูล', 'h')
p('เข้าสู่ระบบด้วยสิทธิ์ admin เปิดการแจ้งเตือน เลือก 3 หรือ 6 เดือน<br/>หรือกรอกจำนวนเดือนเอง แล้วกด “บันทึก”<br/>หน้าจอจะแสดงวันตัด จำนวนรายการที่พร้อม และที่เก็บไฟล์สำรอง')
p('2. รับแจ้งเตือนเมื่อมีข้อมูลเกินอายุ', 'h')
p('เมื่อเปิดหน้าหลักหรือหน้าตั้งค่าด้วยบัญชี admin ระบบจะตรวจทันที<br/>และตรวจซ้ำทุก 5 นาทีขณะหน้าเว็บเปิดอยู่ เมื่อพบรายการจะแสดง Modal<br/>เลือกเปิดจัดการ Archive หรือเลื่อนเตือนอีก 24 ชั่วโมงบนเบราว์เซอร์นี้')
p('3. สร้างชุดสำรอง', 'h')
p('กด “สร้างชุดสำรอง Excel + DB + Snapshot” แล้วรอจนพร้อม<br/>ระบบสำรองฐานข้อมูลทั้งระบบ เลือกประวัติเก่าออกเป็น Excel<br/>และรวมภาพของชุดนั้นเป็น ZIP พร้อมบันทึกผลตรวจสอบ')
p('4. ดาวน์โหลดและยืนยันลบ', 'h')
p('ดาวน์โหลดไฟล์ไปเก็บอีกไดรฟ์หรืออุปกรณ์สำรอง ตรวจว่าเปิดได้<br/>กด “ยืนยันลบชุดนี้ / ลองต่อ” แล้วพิมพ์ ARCHIVE<br/>ระบบจะตรวจไฟล์สำรองซ้ำและตรวจว่าข้อมูลยังเข้าเงื่อนไขก่อนลบ')
p('5. ตรวจผล', 'h')
p('ประวัติแสดงจำนวนรายการและรูปที่ลบแล้ว หากลบได้บางส่วน<br/>ให้แก้ปัญหาสิทธิ์ไฟล์หรือไฟล์ถูกใช้งาน แล้วลองต่อจากชุดเดิม<br/>หากการเชื่อมต่อขาด ให้เปิดหน้าใหม่และตรวจประวัติก่อนสร้างชุดซ้ำ')

page('ไฟล์สำรองและพื้นที่จัดเก็บ', 'ตำแหน่งบน Server: anpr_systemv2/archives/&lt;รหัสชุด&gt;/')
p('ไฟล์ในแต่ละชุด', 'h')
p('events.xlsx — ประวัติ ANPR เฉพาะชุดที่เลือก มีหัวคอลัมน์<br/>แบ่งแผ่นงานเมื่อถึง 1,000,000 รายการ และเก็บข้อความเป็นข้อความ')
p('database.db — ฐานข้อมูลทั้งระบบ ณ เวลาที่เริ่มสำรอง<br/>เก็บสมาชิก การตั้งค่า และรายการอื่นด้วย แต่ไม่ได้เก็บภาพอยู่ใน DB')
p('snapshots.zip — ภาพของประวัติในชุด Archive เท่านั้น<br/>คงชื่อไฟล์และโฟลเดอร์ย่อยไว้ ไม่ใช่สำรองภาพทั้งหมดของระบบ')
p('selection.db — รายการที่เลือกและค่าต้นฉบับ ใช้ตรวจซ้ำก่อนลบ<br/>manifest.json — ผู้ทำรายการ วันตัด สถานะ จำนวน และ SHA-256')
p('คืนพื้นที่อย่างไร', 'h')
p('ภาพ JPEG บีบอัดมาแล้ว ZIP จึงใช้พื้นที่ใกล้เคียงภาพต้นฉบับ<br/>ระหว่างสำรองต้องมีพื้นที่สำหรับ DB, Excel, ZIP และข้อมูลคัดเลือก<br/>หากพื้นที่ไม่พอ ขั้นตอนสำรองจะล้มเหลวและไม่เริ่มลบ')
p('หลังตรวจว่าสำเร็จ ควรย้ายชุดสำรองไปอีกไดรฟ์หรือ NAS<br/>การเก็บทั้งชุดไว้ไดรฟ์เดิมยังใช้พื้นที่อยู่ แม้โฟลเดอร์ Snapshot เล็กลง<br/>หากย้ายทั้งโฟลเดอร์ออก ประวัติชุดนั้นจะไม่ปรากฏในหน้าเว็บ')
p('SQLite จะใช้พื้นที่ว่างภายในไฟล์ต่อไป ขนาด .db อาจไม่ลดทันที<br/>รุ่นนี้ไม่สั่ง VACUUM อัตโนมัติ เพื่อลดการหยุดรอของระบบใช้งาน')
p('การค้นย้อนหลังและกู้คืน', 'h')
p('เปิด Excel และ ZIP เพื่อตรวจประวัติเก่าได้โดยไม่เปลี่ยนฐานข้อมูลจริง<br/>การกู้คืน database.db ทั้งก้อนจะย้อนข้อมูลทั้งระบบไปเวลาสำรอง<br/>ให้ผู้ดูแลเทคนิคทำในช่วงปิดบริการและสำรองสถานะปัจจุบันก่อน<br/>ภาพใน ZIP ครอบคลุมเฉพาะชุด Archive ไม่ใช่ภาพทุกเหตุการณ์')

page('ติดตั้งและข้อควรทราบ', 'สำหรับผู้ดูแลเทคนิค')
p('ไฟล์โปรแกรมที่เพิ่ม', 'h')
for line in ['app/services/archive.py', 'app/routers/archive.py', 'app/static/archive.js']:
    p(line, 'small')
p('ไฟล์เดิมที่เชื่อมต่อฟังก์ชัน', 'h')
for line in ['app/main.py — ลงทะเบียน API', 'app/templates/settings.html — ส่วนจัดการ Archive',
             'app/templates/index.html — Modal สำหรับแอดมิน', '.gitignore — ไม่เก็บชุดสำรองเข้า Git']:
    p(line, 'small')
p('ติดตั้ง openpyxl ตาม requirements.txt บน Python ที่รัน Server<br/>คัดลอกไฟล์ข้างต้น รีสตาร์ท Server และรีเฟรชหน้าเว็บ<br/>ค่าตั้งเก็บใน system_settings ไม่ต้องเพิ่มตารางฐานข้อมูล')
p('พฤติกรรมเมื่อมีปัญหา', 'h')
p('สำรองไม่ผ่าน / hash เปลี่ยน: ไม่เริ่มลบ<br/>ข้อมูลเปลี่ยนหรือมีบิลอ้างอิงหลังสำรอง: ข้ามรายการนั้น<br/>รูปใช้ร่วมกับประวัติที่ยังเก็บ: ไม่ลบรูป<br/>รูปหายตั้งแต่ก่อนสำรอง: แสดงจำนวนในประวัติและ manifest<br/>รูปเปลี่ยนหลังสำรอง / ลบไม่ได้: เก็บรูปไว้และแจ้งลบได้บางส่วน')
p('ข้อจำกัดการใช้งาน', 'h')
p('แนะนำทำช่วงรถน้อย เพราะช่วงตรวจและลบจะล็อกการเขียน SQLite<br/>งานสำรองขนาดใหญ่ใช้เวลาหลายนาที หาก Server หยุดระหว่างสำรอง<br/>ชุดสถานะกำลังสำรองต้องสร้างใหม่ ส่วนชุดกำลังลบให้ลองต่อชุดเดิม<br/>การคืนข้อมูลบางแถวและการกวาดรูปกำพร้ายังไม่มีในรุ่นนี้')
p('การตรวจสอบ', 'h')
p('มีชุดทดสอบแยกจากฐานข้อมูลจริง: tests/test_archive.py<br/>ทดสอบวันตัด สำรอง/ลบ ไฟล์เสีย ไฟล์หาย รูปใช้ร่วมกัน<br/>ข้อมูลเปลี่ยนหลังสำรอง และเส้นทางไฟล์ที่ไม่ปลอดภัย', 'small')

def footer(canvas, doc):
    canvas.setStrokeColor(colors.HexColor('#d8e3e9'))
    canvas.line(44, 44, 551, 44)
    canvas.setFont('Thai', 9)
    canvas.setFillColor(colors.HexColor('#5c7380'))
    canvas.drawString(44, 28, 'ANPR  |  Archive administration')
    canvas.drawRightString(551, 28, str(doc.page))

doc = SimpleDocTemplate(str(OUT), pagesize=(595.28, 841.89), rightMargin=44,
                        leftMargin=44, topMargin=38, bottomMargin=60,
                        title='ANPR Archive - คู่มือผู้ดูแลระบบ', author='ANPR System')
doc.build(story, onFirstPage=footer, onLaterPages=footer)
print(OUT)
