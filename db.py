import os
import sqlite3
from datetime import datetime, timezone
from werkzeug.security import generate_password_hash

from validators import canonical_gmail

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("HOTWHEELS_DATA_DIR", "").strip() or BASE_DIR
DEFAULT_DB_PATH = os.environ.get("HOTWHEELS_DATABASE", "").strip() or os.path.join(DATA_DIR, "hotwheels.db")

FEATURED_BRANDS = (
    "Hot Wheels",
    "Mini GT",
    "Ghost Player",
    "Kinsmart",
)

DEFAULT_CATEGORIES = [
    "Hot Wheels",
    "Mini GT",
    "Ghost Player",
    "Kinsmart",
    "BMW",
    "Porsche",
    "JDM",
    "Muscle",
    "Exotics",
    "Euro",
    "Track",
    "Trucks & SUVs",
]

CAR_CONDITIONS = (
    "New/Sealed",
    "Sealed",
    "Open Piece",
    "Mint / Loose",
    "Carded (Minor Wear)",
    "Damaged Card / Blister",
    "Boxed (Opened)",
)

PACKAGING_FORMATS = (
    "Standard",
    "Box",
    "Blister",
    "Acrylic",
    "Both (Box+Blister)",
)

CAR_SCALES = ("1:64", "1:43", "1:18", "1:24", "Other")

ORDER_STATUSES = (
    "Pending Verification",
    "Hold",
    "Approved",
    "Rejected",
    "Cancelled",
)

MAX_PRODUCT_IMAGES = 8
MAX_PRODUCT_VIDEOS = 2
RESERVATION_SECONDS = 300

DELIVERY_OPTIONS = {
    "within_bangalore": {
        "key": "within_bangalore",
        "label": "Within Bangalore",
        "subtitle": "SHIPS IN 2-3 DAYS",
        "charge": 120.0,
        "badge": "₹120",
    },
    "outside_bangalore": {
        "key": "outside_bangalore",
        "label": "Outside Bangalore",
        "subtitle": "STANDARD DELIVERY (2-4 BUSINESS DAYS)",
        "charge": 150.0,
        "badge": "₹150",
    },
    "hold_in_garage": {
        "key": "hold_in_garage",
        "label": "Hold in Garage Bag",
        "subtitle": "STACK DROPS, COMBINE & SHIP LATER",
        "charge": 0.0,
        "badge": "SHIP LATER",
    },
}

STORE_THEMES = {
    "red_white": {
        "name": "Mini Motors Red & White",
        "accent": "#ef4444",
        "accent_2": "#dc2626",
        "hover": "#f87171",
        "rgb": "239, 68, 68",
        "rgb_2": "220, 38, 38",
        "bg": "#050505",
        "marquee_bg": "#120608",
        "btn_ink": "#ffffff",
    },
    "midnight_purple": {
        "name": "Violet / Midnight Purple",
        "accent": "#a855f7",
        "accent_2": "#d946ef",
        "hover": "#c084fc",
        "rgb": "168, 85, 247",
        "rgb_2": "217, 70, 239",
        "bg": "#050505",
        "marquee_bg": "#0d0814",
        "btn_ink": "#ffffff",
    },
    "racing_blue": {
        "name": "Gulf Racing Blue",
        "accent": "#3b82f6",
        "accent_2": "#06b6d4",
        "hover": "#60a5fa",
        "rgb": "59, 130, 246",
        "rgb_2": "6, 182, 212",
        "bg": "#04070e",
        "marquee_bg": "#060d1a",
        "btn_ink": "#ffffff",
    },
    "emerald_track": {
        "name": "British Racing Green",
        "accent": "#10b981",
        "accent_2": "#059669",
        "hover": "#34d399",
        "rgb": "16, 185, 129",
        "rgb_2": "5, 150, 105",
        "bg": "#040a07",
        "marquee_bg": "#05120c",
        "btn_ink": "#ffffff",
    },
    "gold_apex": {
        "name": "Apex Carbon & Gold",
        "accent": "#f59e0b",
        "accent_2": "#d97706",
        "hover": "#fbbf24",
        "rgb": "245, 158, 11",
        "rgb_2": "217, 119, 6",
        "bg": "#070604",
        "marquee_bg": "#130e04",
        "btn_ink": "#050505",
    },
    "silver_monochrome": {
        "name": "Stealth Silver & White",
        "accent": "#e5e7eb",
        "accent_2": "#9ca3af",
        "hover": "#ffffff",
        "rgb": "229, 231, 235",
        "rgb_2": "156, 163, 175",
        "bg": "#060608",
        "marquee_bg": "#0e0e12",
        "btn_ink": "#050505",
    },
}

STORE_FONTS = {
    "inter": {
        "name": "Inter (Clean Sans)",
        "stack": '"Inter", "Segoe UI", system-ui, -apple-system, sans-serif',
    },
    "poppins": {
        "name": "Poppins (Geometric)",
        "stack": '"Poppins", "Inter", system-ui, sans-serif',
    },
    "montserrat": {
        "name": "Montserrat (Motorsport)",
        "stack": '"Montserrat", "Inter", system-ui, sans-serif',
    },
    "rajdhani": {
        "name": "Rajdhani (Racing Tech)",
        "stack": '"Rajdhani", "Inter", system-ui, sans-serif',
    },
    "outfit": {
        "name": "Outfit (Editorial Modern)",
        "stack": '"Outfit", "Inter", system-ui, sans-serif',
    },
    "space_grotesk": {
        "name": "Space Grotesk (Garage)",
        "stack": '"Space Grotesk", "Inter", system-ui, sans-serif',
    },
}


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted for display/storage."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def get_availability(quantity: int) -> dict:
    """Map product stock count to availability label and badge tier."""
    qty = max(0, int(quantity or 0))
    if qty == 0:
        return {"label": "Out of Stock", "tier": "out", "in_stock": False}
    if qty <= 3:
        return {"label": "Low", "tier": "low", "in_stock": True}
    if qty <= 9:
        return {"label": "Limited", "tier": "limited", "in_stock": True}
    return {"label": "High", "tier": "high", "in_stock": True}


def get_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with row factory and foreign keys enabled."""
    conn = sqlite3.connect(db_path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """Initialize database schema, run safe migrations, and seed defaults."""
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                display_name TEXT NOT NULL DEFAULT 'Vault Admin',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                canonical_email TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                whatsapp TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                theme_key TEXT NOT NULL DEFAULT '',
                font_key TEXT NOT NULL DEFAULT '',
                deletion_status TEXT NOT NULL DEFAULT '',
                deletion_reason TEXT NOT NULL DEFAULT '',
                deletion_requested_at TEXT NOT NULL DEFAULT '',
                is_deleted INTEGER NOT NULL DEFAULT 0,
                is_vip INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_name TEXT NOT NULL,
                category TEXT NOT NULL,
                condition TEXT NOT NULL,
                packaging_format TEXT NOT NULL DEFAULT 'Standard',
                scale TEXT NOT NULL DEFAULT '1:64',
                model_number TEXT NOT NULL DEFAULT '',
                mrp REAL NOT NULL DEFAULT 0 CHECK (mrp >= 0),
                cost_price REAL NOT NULL DEFAULT 0 CHECK (cost_price >= 0),
                price REAL NOT NULL CHECK (price >= 0),
                quantity INTEGER NOT NULL CHECK (quantity >= 0),
                max_per_user INTEGER NOT NULL DEFAULT 0 CHECK (max_per_user >= 0),
                series TEXT NOT NULL DEFAULT 'Mainline',
                year INTEGER NOT NULL DEFAULT 2025,
                color TEXT NOT NULL DEFAULT 'Flame Red',
                image_url TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                is_prebook INTEGER NOT NULL DEFAULT 0,
                prebook_total_slots INTEGER NOT NULL DEFAULT 0,
                prebook_advance_amount REAL NOT NULL DEFAULT 0,
                prebook_in_stock INTEGER NOT NULL DEFAULT 0,
                eta TEXT NOT NULL DEFAULT '',
                po_deadline TEXT NOT NULL DEFAULT '',
                is_vip INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS coupons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                discount_type TEXT NOT NULL CHECK (discount_type IN ('fixed', 'percent')),
                discount_value REAL NOT NULL CHECK (discount_value > 0),
                max_uses INTEGER NOT NULL CHECK (max_uses > 0),
                used_count INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS product_media (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type IN ('image', 'video')),
                media_url TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                order_type TEXT NOT NULL DEFAULT 'standard',
                subtotal_amount REAL NOT NULL DEFAULT 0,
                discount_amount REAL NOT NULL DEFAULT 0,
                coupon_code TEXT NOT NULL DEFAULT '',
                total_amount REAL NOT NULL CHECK (total_amount >= 0),
                shipping_name TEXT NOT NULL,
                shipping_phone TEXT NOT NULL,
                shipping_address TEXT NOT NULL,
                upi_id_used TEXT NOT NULL,
                transaction_ref TEXT NOT NULL,
                payment_app TEXT NOT NULL DEFAULT 'UPI App',
                payment_notes TEXT NOT NULL DEFAULT '',
                receipt_filename TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Pending Verification',
                tracking_number TEXT NOT NULL DEFAULT '',
                courier_name TEXT NOT NULL DEFAULT 'Delhivery app',
                rejection_reason TEXT NOT NULL DEFAULT '',
                decision_at TEXT NOT NULL DEFAULT '',
                balance_paid REAL NOT NULL DEFAULT 0,
                balance_transaction_ref TEXT NOT NULL DEFAULT '',
                balance_payment_app TEXT NOT NULL DEFAULT '',
                balance_receipt_filename TEXT NOT NULL DEFAULT '',
                balance_status TEXT NOT NULL DEFAULT '',
                balance_paid_at TEXT NOT NULL DEFAULT '',
                delivery_method TEXT NOT NULL DEFAULT 'within_bangalore',
                delivery_charge REAL NOT NULL DEFAULT 0,
                combined_with_garage INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            );

            CREATE TABLE IF NOT EXISTS stock_reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                session_token TEXT NOT NULL DEFAULT '',
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, product_id),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (product_id) REFERENCES products (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS garage_bag_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                order_id INTEGER NOT NULL,
                order_item_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                car_name TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                status TEXT NOT NULL DEFAULT 'Held',
                dispatch_order_id INTEGER DEFAULT NULL,
                tracking_number TEXT NOT NULL DEFAULT '',
                courier_name TEXT NOT NULL DEFAULT 'Delhivery app',
                created_at TEXT NOT NULL,
                dispatched_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                car_name TEXT NOT NULL,
                category TEXT NOT NULL,
                condition TEXT NOT NULL,
                packaging_format TEXT NOT NULL DEFAULT 'Standard',
                scale TEXT NOT NULL DEFAULT '1:64',
                cost_unit_price REAL NOT NULL DEFAULT 0,
                cost_line_total REAL NOT NULL DEFAULT 0,
                unit_price REAL NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                line_total REAL NOT NULL,
                is_prebook INTEGER NOT NULL DEFAULT 0,
                full_unit_price REAL NOT NULL DEFAULT 0,
                full_line_total REAL NOT NULL DEFAULT 0,
                balance_due REAL NOT NULL DEFAULT 0,
                balance_reminder_sent_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE,
                FOREIGN KEY (product_id) REFERENCES products (id)
            );

            CREATE TABLE IF NOT EXISTS email_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                attachment_name TEXT NOT NULL DEFAULT '',
                delivery_status TEXT NOT NULL,
                error_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
            CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
            CREATE INDEX IF NOT EXISTS idx_orders_idem ON orders(idempotency_key);
            CREATE INDEX IF NOT EXISTS idx_media_product ON product_media(product_id);
            CREATE INDEX IF NOT EXISTS idx_res_expires ON stock_reservations(expires_at);
            CREATE INDEX IF NOT EXISTS idx_garage_user ON garage_bag_items(user_id, status);
            """
        )

        # Safe additive migrations for existing DB files
        _ensure_column(conn, "users", "canonical_email", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "phone", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "whatsapp", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "address", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "theme_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "font_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "deletion_status", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "deletion_reason", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "deletion_requested_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "is_deleted", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "users", "is_vip", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "packaging_format", "TEXT NOT NULL DEFAULT 'Standard'")
        _ensure_column(conn, "products", "scale", "TEXT NOT NULL DEFAULT '1:64'")
        _ensure_column(conn, "products", "model_number", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "products", "mrp", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "cost_price", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "max_per_user", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "is_prebook", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "prebook_total_slots", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "prebook_advance_amount", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "prebook_in_stock", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "eta", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "products", "po_deadline", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "products", "is_vip", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "order_type", "TEXT NOT NULL DEFAULT 'standard'")
        _ensure_column(conn, "orders", "subtotal_amount", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "discount_amount", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "coupon_code", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "tracking_number", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "courier_name", "TEXT NOT NULL DEFAULT 'Delhivery app'")
        _ensure_column(conn, "orders", "rejection_reason", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "decision_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "balance_paid", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "balance_transaction_ref", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "balance_payment_app", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "balance_receipt_filename", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "balance_status", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "balance_paid_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "delivery_method", "TEXT NOT NULL DEFAULT 'within_bangalore'")
        _ensure_column(conn, "orders", "delivery_charge", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "combined_with_garage", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "garage_bag_items", "tracking_number", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "garage_bag_items", "courier_name", "TEXT NOT NULL DEFAULT 'Delhivery app'")
        _ensure_column(conn, "order_items", "packaging_format", "TEXT NOT NULL DEFAULT 'Standard'")
        _ensure_column(conn, "order_items", "scale", "TEXT NOT NULL DEFAULT '1:64'")
        _ensure_column(conn, "order_items", "cost_unit_price", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "cost_line_total", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "is_prebook", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "full_unit_price", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "full_line_total", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "balance_due", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "order_items", "balance_reminder_sent_at", "TEXT NOT NULL DEFAULT ''")

        # Migrate legacy CHECK (condition IN ('Sealed', 'Open Piece')) on products table if present
        prod_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='products'"
        ).fetchone()
        if prod_sql_row and "CHECK (condition IN ('Sealed', 'Open Piece'))" in (prod_sql_row["sql"] or ""):
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.executescript(
                """
                CREATE TABLE products_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    car_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    packaging_format TEXT NOT NULL DEFAULT 'Standard',
                    scale TEXT NOT NULL DEFAULT '1:64',
                    model_number TEXT NOT NULL DEFAULT '',
                    mrp REAL NOT NULL DEFAULT 0 CHECK (mrp >= 0),
                    cost_price REAL NOT NULL DEFAULT 0 CHECK (cost_price >= 0),
                    price REAL NOT NULL CHECK (price >= 0),
                    quantity INTEGER NOT NULL CHECK (quantity >= 0),
                    series TEXT NOT NULL DEFAULT 'Mainline',
                    year INTEGER NOT NULL DEFAULT 2025,
                    color TEXT NOT NULL DEFAULT 'Flame Red',
                    image_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    is_prebook INTEGER NOT NULL DEFAULT 0,
                    prebook_total_slots INTEGER NOT NULL DEFAULT 0,
                    prebook_advance_amount REAL NOT NULL DEFAULT 0,
                    prebook_in_stock INTEGER NOT NULL DEFAULT 0,
                    eta TEXT NOT NULL DEFAULT '',
                    po_deadline TEXT NOT NULL DEFAULT '',
                    is_vip INTEGER NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                INSERT INTO products_new (
                    id, car_name, category, condition, packaging_format, scale,
                    model_number, mrp, cost_price, price, quantity, series, year,
                    color, image_url, description, is_prebook, prebook_total_slots,
                    prebook_advance_amount, prebook_in_stock, is_active, created_at, updated_at
                )
                SELECT
                    id, car_name, category, condition, packaging_format, scale,
                    model_number, mrp, cost_price, price, quantity, series, year,
                    color, image_url, description, is_prebook, prebook_total_slots,
                    prebook_advance_amount, prebook_in_stock, is_active, created_at, updated_at
                FROM products;
                DROP TABLE products;
                ALTER TABLE products_new RENAME TO products;
                CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
                """
            )
            conn.execute("PRAGMA foreign_keys = ON;")

        # Backfill canonical_email on existing users
        for u in conn.execute("SELECT id, email, canonical_email FROM users").fetchall():
            if not u["canonical_email"]:
                conn.execute(
                    "UPDATE users SET canonical_email = ? WHERE id = ?",
                    (canonical_gmail(u["email"]), u["id"]),
                )

        # Normalize any legacy Shipped orders into Approved (Approved == Shipped)
        conn.execute("UPDATE orders SET status = 'Approved' WHERE status = 'Shipped'")

        now = utc_now_iso()

        # Seed default admin if none exists
        existing_admin = conn.execute("SELECT id FROM admins LIMIT 1").fetchone()
        if not existing_admin:
            admin_id = os.environ.get("HOTWHEELS_ADMIN_ID", "admin").strip()
            admin_pass = os.environ.get("HOTWHEELS_ADMIN_PASS", "admin123")
            conn.execute(
                "INSERT INTO admins (admin_id, password_hash, display_name, created_at) VALUES (?, ?, ?, ?)",
                (admin_id, generate_password_hash(admin_pass), "Hot Wheels Vault Admin", now),
            )

        # Seed default store settings (UPI + Resend Email)
        admin_gmail = os.environ.get("ADMIN_NOTIFY_EMAIL", "pradeeprdhoni@gmail.com").strip()
        resend_from = os.environ.get("RESEND_FROM_EMAIL", "onboarding@resend.dev").strip()
        default_settings = {
            "upi_id": os.environ.get("HOTWHEELS_UPI_ID", "hotwheelsvault@okaxis"),
            "payee_name": os.environ.get("HOTWHEELS_PAYEE_NAME", "Mini Motors Market"),
            "store_note": "Pay exact order total via any UPI app and upload your UTR & payment screenshot below.",
            "admin_notify_email": admin_gmail,
            "resend_api_key": os.environ.get("RESEND_API_KEY", ""),
            "resend_from_email": resend_from,
            "whatsapp_number": os.environ.get("HOTWHEELS_WHATSAPP", "+91 81973 70851"),
            "instagram_url": os.environ.get(
                "HOTWHEELS_INSTAGRAM", "https://www.instagram.com/mini_motors_market.42/"
            ),
            "marquee_text": "WELCOME TO MINI MOTORS MARKET • SEALED, OPEN PIECE & PRE-BOOK DROPS • DELHIVERY TRACKED DISPATCH • DIRECT UPI CHECKOUT",
            "site_theme": "red_white",
            "site_font": "inter",
        }
        for key, value in default_settings.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )

        # Migrate legacy empty/placeholder admin_notify_email once without overwriting user choice
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'admin_notify_email' AND value IN ('', 'admin@hotwheelsvault.local')",
            (admin_gmail,),
        )
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'instagram_url' AND value IN ('', 'https://www.instagram.com/')",
            ("https://www.instagram.com/mini_motors_market.42/",),
        )

        # Seed initial Hot Wheels inventory if empty
        product_count = conn.execute("SELECT COUNT(*) AS c FROM products").fetchone()["c"]
        if product_count == 0:
            seed_cars = [
                (
                    "BMW M3 E46 GTR",
                    "BMW",
                    "Sealed",
                    499.0,
                    14,
                    "Car Culture: Hammer Drop",
                    2024,
                    "Laguna Seca Blue",
                    "/static/images/cars/bmw_m3_e46.svg",
                    "Mint blister card with Real Riders rubber tires and full metal/metal chassis.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "BMW M4 GT3",
                    "BMW",
                    "Open Piece",
                    249.0,
                    2,
                    "HW Race Day",
                    2025,
                    "Alpine White",
                    "/static/images/cars/bmw_m4_gt3.svg",
                    "Loose mint display piece kept in acrylic protector; crisp M-stripes tampo.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "BMW 2002 Turbo",
                    "BMW",
                    "Sealed",
                    349.0,
                    6,
                    "HW Turbo",
                    2024,
                    "Chamonix White",
                    "/static/images/cars/bmw_2002.svg",
                    "Classic Bavarian box-flare coupe on factory card.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Porsche 911 GT3 RS (992)",
                    "Porsche",
                    "Sealed",
                    599.0,
                    3,
                    "Boulevard Premium",
                    2025,
                    "Signal Yellow",
                    "/static/images/cars/porsche_gt3rs.svg",
                    "High-downforce swan-neck wing casting with detailed headlights.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Nissan Skyline GT-R (BNR34)",
                    "JDM",
                    "Sealed",
                    649.0,
                    2,
                    "Fast & Furious Premium",
                    2024,
                    "Bayside Blue",
                    "/static/images/cars/nissan_r34.svg",
                    "Collector favorite R34 casting, factory sealed J-hook card.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Honda Civic Type R (EK9)",
                    "JDM",
                    "Open Piece",
                    219.0,
                    11,
                    "HW J-Imports",
                    2024,
                    "Championship White",
                    "/static/images/cars/honda_ek9.svg",
                    "Unboxed pocket car in spotless condition with red interior.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "1969 Dodge Charger R/T",
                    "Muscle",
                    "Sealed",
                    299.0,
                    12,
                    "HW Muscle Mania",
                    2025,
                    "Gloss Black",
                    "/static/images/cars/dodge_charger.svg",
                    "Iconic blower-hood American muscle casting, sealed mainline card.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Ford Mustang Dark Horse",
                    "Muscle",
                    "Open Piece",
                    199.0,
                    5,
                    "Then and Now",
                    2025,
                    "Blue Ember",
                    "/static/images/cars/mustang_dark.svg",
                    "Loose collector piece with clean metallic flake paint.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Lamborghini Huracan Sterrato",
                    "Exotics",
                    "Sealed",
                    379.0,
                    7,
                    "HW Exotics",
                    2025,
                    "Verde Mantis",
                    "/static/images/cars/lambo_sterrato.svg",
                    "Off-road supercar casting with roof scoop and rally lights.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "McLaren F1 GTR",
                    "Exotics",
                    "Sealed",
                    549.0,
                    1,
                    "Speed Machines",
                    2024,
                    "Papaya Orange",
                    "/static/images/cars/mclaren_f1.svg",
                    "Final card in vault! Legendary Le Mans silhouette casting.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Twin Mill III",
                    "Track",
                    "Open Piece",
                    149.0,
                    18,
                    "HW Track Stars",
                    2025,
                    "Spectraflame Red",
                    "/static/images/cars/twin_mill.svg",
                    "Track-tuned twin-engine legend, smooth axles for orange track loops.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Toyota Tacoma TRD Pro",
                    "Trucks & SUVs",
                    "Sealed",
                    329.0,
                    8,
                    "HW Hot Trucks",
                    2024,
                    "Solar Octane",
                    "/static/images/cars/toyota_tacoma.svg",
                    "Lifted off-roader with bed rack detail on sealed international card.",
                    0,
                    0,
                    0.0,
                ),
                (
                    "Porsche 964 RWB Stella Artois (Pre-Book)",
                    "Porsche",
                    "Sealed",
                    1299.0,
                    10,
                    "RLC / Car Culture Collector Drop",
                    2026,
                    "Gloss Black",
                    "/static/images/cars/porsche_gt3rs.svg",
                    "Upcoming collector import drop! Pay advance booking now; pay remaining balance once shipment lands.",
                    1,
                    10,
                    399.0,
                ),
            ]
            for car in seed_cars:
                cur = conn.execute(
                    """
                    INSERT INTO products
                    (car_name, category, condition, price, quantity, series, year, color, image_url, description,
                     is_prebook, prebook_total_slots, prebook_advance_amount, prebook_in_stock, is_active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                    """,
                    (*car, now, now),
                )
                if car[8]:
                    conn.execute(
                        """
                        INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at)
                        VALUES (?, 'image', ?, 0, ?)
                        """,
                        (cur.lastrowid, car[8], now),
                    )
        else:
            # Backfill product_media for any existing products lacking a media row
            for p in conn.execute("SELECT id, image_url FROM products WHERE image_url != ''").fetchall():
                has_media = conn.execute(
                    "SELECT id FROM product_media WHERE product_id = ? LIMIT 1", (p["id"],)
                ).fetchone()
                if not has_media:
                    conn.execute(
                        """
                        INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at)
                        VALUES (?, 'image', ?, 0, ?)
                        """,
                        (p["id"], p["image_url"], now),
                    )

        # Populate 10 iconic collector drops across Mini GT, Ghost Player, Hot Wheels & Kinsmart once
        seeded_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'featured_brands_seeded'"
        ).fetchone()
        if not seeded_row:
            has_featured = conn.execute(
                "SELECT 1 FROM products WHERE category IN ('Hot Wheels', 'Mini GT', 'Ghost Player', 'Kinsmart') LIMIT 1"
            ).fetchone()
            if not has_featured:
                featured_cars = [
                    (
                        "Mini GT S0021 Porsche 911 (992.1) Rubystone Red Set",
                        "Mini GT",
                        "New/Sealed",
                        "Box",
                        "1:64",
                        "MGT-S0021",
                        3500.0,
                        4499.0,
                        6,
                        "Mini GT Box Set",
                        2025,
                        "Rubystone Red",
                        "/static/images/cars/porsche_gt3rs.svg",
                        "Collector 4-car Porsche 911 (992.1) Rubystone Red box set in 1:64 scale.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "MINI GT Porsche 911 (992) GT3 RS Weissach RingTaxi",
                        "Mini GT",
                        "New/Sealed",
                        "Blister",
                        "1:64",
                        "MGT-1178-BL",
                        1050.0,
                        1499.0,
                        8,
                        "Mini GT Blister",
                        2025,
                        "Red / White RingTaxi",
                        "/static/images/cars/porsche_gt3rs.svg",
                        "Detailed Porsche 911 (992) GT3 RS Weissach RingTaxi livery in sealed blister.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "MINI GT Porsche 911 (992) GT3 RS Weissach RingTaxi (Box)",
                        "Mini GT",
                        "New/Sealed",
                        "Box",
                        "1:64",
                        "MGT-1178-BX",
                        980.0,
                        1399.0,
                        11,
                        "Mini GT Collector Box",
                        2025,
                        "Red / White RingTaxi",
                        "/static/images/cars/porsche_gt3rs.svg",
                        "Collector box edition Porsche 911 (992) GT3 RS Weissach RingTaxi.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Nissan LB-Silhouette WORKS GT 35GT-RR Ver.1",
                        "Mini GT",
                        "New/Sealed",
                        "Box",
                        "1:64",
                        "MGT-0806",
                        980.0,
                        1399.0,
                        5,
                        "Liberty Walk",
                        2025,
                        "Stealth Matte Black",
                        "/static/images/cars/nissan_r34.svg",
                        "Widebody Liberty Walk GT-R 35GT-RR casting in factory sealed box.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Mini GT #1218 Porsche 911 GT3 R #77 Rexy",
                        "Mini GT",
                        "New/Sealed",
                        "Blister",
                        "1:64",
                        "MGT-1218",
                        1300.0,
                        1899.0,
                        0,
                        "IMSA Sebring Winner",
                        2025,
                        "AO Racing Green",
                        "/static/images/hero/hero_3.jpg",
                        "AO Racing 2025 IMSA Sebring Class Winner Rexy #77 Porsche 911 GT3 R.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Ghost Player BMW M3 GT2 - Acrylic",
                        "Ghost Player",
                        "New/Sealed",
                        "Acrylic",
                        "1:64",
                        "GP-M3GT2",
                        2200.0,
                        2999.0,
                        2,
                        "Ghost Player Acrylic",
                        2025,
                        "Silver / Blue Racing",
                        "/static/images/hero/hero_5.jpg",
                        "Iconic racing livery BMW M3 GT2 on display plinth with acrylic case.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Ghost Player Nissan Skyline GT-R R34 Z-Tune - Acrylic",
                        "Ghost Player",
                        "New/Sealed",
                        "Acrylic",
                        "1:64",
                        "GP-R34Z",
                        2300.0,
                        3199.0,
                        4,
                        "Ghost Player Acrylic",
                        2025,
                        "Midnight Purple",
                        "/static/images/hero/hero_2.jpg",
                        "Limited run R34 Z-Tune in display acrylic enclosure.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Hot Wheels Ferrari LaFerrari EuroSpeed",
                        "Hot Wheels",
                        "New/Sealed",
                        "Blister",
                        "1:64",
                        "HW-LAF01",
                        1300.0,
                        1799.0,
                        5,
                        "EuroSpeed",
                        2025,
                        "Rosso Corsa",
                        "/static/images/hero/hero_1.jpg",
                        "Rare Hot Wheels EuroSpeed Ferrari LaFerrari on factory sealed blister.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Hot Wheels El Segundo Coupé × Bully Goat",
                        "Hot Wheels",
                        "New/Sealed",
                        "Blister",
                        "1:64",
                        "HW-EL02",
                        220.0,
                        358.0,
                        14,
                        "Mainline",
                        2025,
                        "Crimson Red",
                        "/static/images/cars/twin_mill.svg",
                        "Sleek Hot Wheels Mainline coupe casting on mint card.",
                        0,
                        0,
                        0.0,
                    ),
                    (
                        "Kinsmart Land Rover Defender 110",
                        "Kinsmart",
                        "New/Sealed",
                        "Standard",
                        "1:32",
                        "KS-DEF110",
                        350.0,
                        550.0,
                        7,
                        "Kinsmart Off-Road",
                        2025,
                        "Fuji White",
                        "/static/images/hero/hero_4.jpg",
                        "1:32 diecast Land Rover Defender 110 with opening doors and pull-back action.",
                        0,
                        0,
                        0.0,
                    ),
                ]
                for fc in featured_cars:
                    cur = conn.execute(
                        """
                        INSERT INTO products
                        (car_name, category, condition, packaging_format, scale, model_number,
                         cost_price, price, quantity, series, year, color, image_url, description,
                         is_prebook, prebook_total_slots, prebook_advance_amount, prebook_in_stock,
                         is_active, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                        """,
                        (*fc, now, now),
                    )
                    conn.execute(
                        """
                        INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at)
                        VALUES (?, 'image', ?, 0, ?)
                        """,
                        (cur.lastrowid, fc[12], now),
                    )
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('featured_brands_seeded', '1')"
            )
    finally:
        conn.close()


def get_settings(conn: sqlite3.Connection) -> dict:
    """Return all store settings as a dictionary."""
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {row["key"]: row["value"] for row in rows}
