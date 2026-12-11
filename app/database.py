"""
SQLite + SQLAlchemy setup
"""
import logging
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase

from app.config import DATABASE_URL

logger = logging.getLogger(__name__)

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """สร้างตาราง + seed default admin + camera configs"""
    from app import models  # noqa: F401
    from app.config import DEFAULT_CAMERAS, DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD
    from app.models import User, CameraConfig
    from app.services.auth import hash_password

    Base.metadata.create_all(bind=engine)

    # ---- lightweight migration: add missing columns to existing DB ----
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(camera_configs)"))}
        if "detection_mode" not in cols:
            conn.execute(text(
                "ALTER TABLE camera_configs ADD COLUMN detection_mode VARCHAR(16) DEFAULT 'pull'"
            ))
            logger.info("Migrated: added camera_configs.detection_mode")

        # rename legacy keys entry → car_entry, exit → car_exit
        # ทำเฉพาะกรณี car_entry/car_exit ยังไม่มี (ป้องกัน UNIQUE conflict)
        existing_keys = {row[0] for row in conn.execute(text("SELECT key FROM camera_configs"))}
        if "entry" in existing_keys and "car_entry" not in existing_keys:
            conn.execute(text("UPDATE camera_configs SET key='car_entry' WHERE key='entry'"))
            conn.execute(text("UPDATE anpr_events SET camera_key='car_entry' WHERE camera_key='entry'"))
            logger.info("Migrated camera key: entry -> car_entry")
        if "exit" in existing_keys and "car_exit" not in existing_keys:
            conn.execute(text("UPDATE camera_configs SET key='car_exit' WHERE key='exit'"))
            conn.execute(text("UPDATE anpr_events SET camera_key='car_exit' WHERE camera_key='exit'"))
            logger.info("Migrated camera key: exit -> car_exit")

        # plate_list: add missing columns
        plate_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(plate_list)"))}
        if "member_type" not in plate_cols:
            conn.execute(text(
                "ALTER TABLE plate_list ADD COLUMN member_type VARCHAR(16) DEFAULT 'member'"
            ))
            logger.info("Migrated: added plate_list.member_type")
        if "created_at" not in plate_cols:
            conn.execute(text("ALTER TABLE plate_list ADD COLUMN created_at DATETIME"))
            conn.execute(text("UPDATE plate_list SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
            logger.info("Migrated: added plate_list.created_at")
        if "updated_at" not in plate_cols:
            conn.execute(text("ALTER TABLE plate_list ADD COLUMN updated_at DATETIME"))
            conn.execute(text("UPDATE plate_list SET updated_at = CURRENT_TIMESTAMP WHERE updated_at IS NULL"))
            logger.info("Migrated: added plate_list.updated_at")
        # plate_list: member relation + รายละเอียดรถ
        for col, ddl in [
            ("member_id", "ALTER TABLE plate_list ADD COLUMN member_id INTEGER"),
            ("province", "ALTER TABLE plate_list ADD COLUMN province VARCHAR(64)"),
            ("vehicle_type", "ALTER TABLE plate_list ADD COLUMN vehicle_type VARCHAR(32)"),
            ("vehicle_brand", "ALTER TABLE plate_list ADD COLUMN vehicle_brand VARCHAR(64)"),
            ("vehicle_color", "ALTER TABLE plate_list ADD COLUMN vehicle_color VARCHAR(32)"),
        ]:
            if col not in plate_cols:
                conn.execute(text(ddl))
                logger.info("Migrated: added plate_list.%s", col)

        # anpr_events: ensure vehicle_type column (เผื่อ DB เก่ามาก)
        evt_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(anpr_events)"))}
        if "vehicle_type" not in evt_cols:
            conn.execute(text("ALTER TABLE anpr_events ADD COLUMN vehicle_type VARCHAR(32)"))
            logger.info("Migrated: added anpr_events.vehicle_type")

        # camera_configs: add rtsp_url column (ภาพสดผ่าน RTSP)
        if "rtsp_url" not in cols:
            conn.execute(text("ALTER TABLE camera_configs ADD COLUMN rtsp_url VARCHAR(256)"))
            logger.info("Migrated: added camera_configs.rtsp_url")

        # stamps: add logo_path column (รูปตราประทับร้าน บนหน้าปริ้นรายงาน)
        stamp_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(stamps)"))}
        if stamp_cols and "logo_path" not in stamp_cols:
            conn.execute(text("ALTER TABLE stamps ADD COLUMN logo_path VARCHAR(256)"))
            logger.info("Migrated: added stamps.logo_path")

        # members: add card_no column (เลขบัตร RFID ZKTeco CR20E)
        member_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(members)"))}
        if member_cols and "card_no" not in member_cols:
            conn.execute(text("ALTER TABLE members ADD COLUMN card_no VARCHAR(64)"))
            logger.info("Migrated: added members.card_no")

        # users: add shift column (กะเริ่มต้นของผู้ใช้)
        user_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        if "shift" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN shift VARCHAR(16) DEFAULT 'day'"))
            logger.info("Migrated: added users.shift")

        # parking_transactions: add shift column (กะที่เก็บเงิน) + discount/stamp/received/note
        txn_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(parking_transactions)"))}
        if txn_cols and "shift" not in txn_cols:
            conn.execute(text("ALTER TABLE parking_transactions ADD COLUMN shift VARCHAR(16)"))
            logger.info("Migrated: added parking_transactions.shift")
        if txn_cols:
            for col, ddl in [
                ("discount",   "ALTER TABLE parking_transactions ADD COLUMN discount FLOAT DEFAULT 0"),
                ("net_fee",    "ALTER TABLE parking_transactions ADD COLUMN net_fee FLOAT DEFAULT 0"),
                ("stamp_code", "ALTER TABLE parking_transactions ADD COLUMN stamp_code VARCHAR(16)"),
                ("stamp_name", "ALTER TABLE parking_transactions ADD COLUMN stamp_name VARCHAR(128)"),
                ("received",   "ALTER TABLE parking_transactions ADD COLUMN received FLOAT"),
                ("note",       "ALTER TABLE parking_transactions ADD COLUMN note TEXT"),
                ("shift_submission_id", "ALTER TABLE parking_transactions ADD COLUMN shift_submission_id INTEGER"),
                ("entry_event_id", "ALTER TABLE parking_transactions ADD COLUMN entry_event_id INTEGER"),
                ("exit_event_id", "ALTER TABLE parking_transactions ADD COLUMN exit_event_id INTEGER"),
            ]:
                if col not in txn_cols:
                    conn.execute(text(ddl))
                    logger.info("Migrated: added parking_transactions.%s", col)
            # backfill: บิลเก่าที่เก็บเงินไปแล้ว → ผูกกลับไปที่ event ขาเข้าที่ใช้ (ป้าย+เวลาเข้าตรงกัน)
            # ไม่งั้นรอบจอดที่จ่ายไปก่อนอัปเดตครั้งนี้ยังถูกเก็บซ้ำได้อยู่ (ทำซ้ำได้ปลอดภัย — เฉพาะแถวที่ยังว่าง)
            conn.execute(text(
                "UPDATE parking_transactions SET entry_event_id = ("
                "  SELECT e.id FROM anpr_events e"
                "  WHERE e.license_plate = parking_transactions.license_plate"
                "    AND e.event_time = parking_transactions.entry_time"
                "  ORDER BY e.id DESC LIMIT 1) "
                "WHERE entry_event_id IS NULL AND entry_time IS NOT NULL"
            ))
            # backfill net_fee = fee - discount สำหรับ row เก่า
            conn.execute(text(
                "UPDATE parking_transactions SET net_fee = COALESCE(fee,0) - COALESCE(discount,0) "
                "WHERE net_fee IS NULL OR net_fee = 0"
            ))

    # seed default stamps ครั้งแรก
    with SessionLocal() as db:
        from app.models import Stamp
        if db.query(Stamp).count() == 0:
            db.add(Stamp(code="01", short_name="ไม่มีตราประทับ", full_name="ไม่มีตราประทับ", free_hours=0.5))
            db.commit()
            logger.info("Seeded default stamp: 01 - ไม่มีตราประทับ")

    with SessionLocal() as db:
        # seed admin user
        if db.query(User).filter(User.username == DEFAULT_ADMIN_USERNAME).first() is None:
            admin = User(
                username=DEFAULT_ADMIN_USERNAME,
                password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
                full_name="System Administrator",
                role="admin",
            )
            db.add(admin)
            logger.warning(
                "🔐 Seeded default admin: username=%s password=%s — *** CHANGE THIS! ***",
                DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD,
            )

        # seed operator user (role=user) — ยาม/พนักงานหน้าตู้
        if db.query(User).filter(User.role == "user").first() is None:
            op = User(
                username="user",
                password_hash=hash_password("user123"),
                full_name="พนักงานเก็บเงิน",
                role="user",
            )
            db.add(op)
            logger.warning("🔐 Seeded default operator: username=user password=user123 — *** CHANGE THIS! ***")

        # seed camera configs
        for cam in DEFAULT_CAMERAS:
            exists = db.query(CameraConfig).filter(CameraConfig.key == cam["key"]).first()
            if not exists:
                db.add(CameraConfig(**cam))
                logger.info("Seeded camera config: %s", cam["key"])

        # seed pricing / receipt config (ถ้ายังไม่มี)
        import json
        from app.models import SystemSetting
        from app.services.pricing import DEFAULT_PRICING, DEFAULT_RECEIPT
        if db.query(SystemSetting).filter(SystemSetting.key == "pricing_config").first() is None:
            db.add(SystemSetting(key="pricing_config", value=json.dumps(DEFAULT_PRICING, ensure_ascii=False)))
            logger.info("Seeded default pricing_config")
        if db.query(SystemSetting).filter(SystemSetting.key == "receipt_config").first() is None:
            db.add(SystemSetting(key="receipt_config", value=json.dumps(DEFAULT_RECEIPT, ensure_ascii=False)))
            logger.info("Seeded default receipt_config")

        db.commit()
