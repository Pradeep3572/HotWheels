import os
import re
import secrets
import sqlite3
import string
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote, urlencode

import requests
from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from car_svg import ensure_seed_car_svgs, render_car_svg
from db import (
    BASE_DIR,
    CAR_CONDITIONS,
    CAR_SCALES,
    DEFAULT_CATEGORIES,
    DEFAULT_DB_PATH,
    DELIVERY_OPTIONS,
    FEATURED_BRANDS,
    MAX_PRODUCT_IMAGES,
    MAX_PRODUCT_VIDEOS,
    ORDER_STATUSES,
    PACKAGING_FORMATS,
    RESERVATION_SECONDS,
    STORE_FONTS,
    STORE_THEMES,
    get_availability,
    get_connection,
    get_settings,
    init_db,
    utc_now_iso,
)
from mailer import (
    DEFAULT_ADMIN_GMAIL,
    DEFAULT_RESEND_FROM,
    notify_admin_new_order,
    send_and_log_email,
    send_buyer_approval_email,
    send_buyer_rejection_email,
    send_buyer_status_notice_email,
    send_prebook_balance_reminder,
)
from qr import generate_qr_svg
from validators import canonical_gmail, validate_non_temp_gmail

ALLOWED_RECEIPT_EXTS = {"png", "jpg", "jpeg", "webp", "pdf"}
ALLOWED_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_VIDEO_EXTS = {"mp4", "webm", "mov"}


def allowed_file(filename: str, allowed_exts: set[str]) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed_exts


def is_safe_next_url(target: str | None) -> bool:
    if not target:
        return False
    return target.startswith("/") and not target.startswith("//")


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, static_folder="static", template_folder="templates")
    data_root = os.environ.get("HOTWHEELS_DATA_DIR", "").strip()
    default_receipt_dir = (
        os.path.join(data_root, "uploads", "receipts")
        if data_root
        else os.path.join(BASE_DIR, "static", "uploads", "receipts")
    )
    default_product_dir = (
        os.path.join(data_root, "uploads", "products")
        if data_root
        else os.path.join(BASE_DIR, "static", "uploads", "products")
    )

    app.config.from_mapping(
        SECRET_KEY=os.environ.get("HOTWHEELS_SECRET_KEY", "dev-hotwheels-secret-change-in-prod"),
        DATABASE=DEFAULT_DB_PATH,
        RECEIPT_UPLOAD_DIR=default_receipt_dir,
        PRODUCT_UPLOAD_DIR=default_product_dir,
        MAX_CONTENT_LENGTH=64 * 1024 * 1024,
        SEND_FILE_MAX_AGE_DEFAULT=86400,
        CSRF_ENABLED=True,
    )
    if test_config:
        app.config.update(test_config)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    @app.after_request
    def _apply_cache_headers(response):
        if request.path.startswith("/static/") or request.path.startswith("/car-art/"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        elif response.content_type and "text/html" in response.content_type:
            response.headers["Cache-Control"] = "no-store"
        return response

    os.makedirs(app.config["RECEIPT_UPLOAD_DIR"], exist_ok=True)
    os.makedirs(app.config["PRODUCT_UPLOAD_DIR"], exist_ok=True)
    ensure_seed_car_svgs(BASE_DIR)
    init_db(app.config["DATABASE"])

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = get_connection(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc=None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def get_csrf_token() -> str:
        if "_csrf_token" not in session:
            session["_csrf_token"] = uuid.uuid4().hex
        return session["_csrf_token"]

    @app.before_request
    def check_csrf() -> None:
        if request.method == "POST" and app.config.get("CSRF_ENABLED", True):
            token = session.get("_csrf_token")
            submitted = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
            if not token or not submitted or token != submitted:
                abort(400, description="Invalid or missing CSRF token.")

    def get_cart_dict() -> dict[str, int]:
        raw = session.get("cart")
        if not isinstance(raw, dict):
            return {}
        cleaned: dict[str, int] = {}
        for k, v in raw.items():
            try:
                pid = str(int(k))
                qty = int(v)
                if qty > 0:
                    cleaned[pid] = qty
            except (TypeError, ValueError):
                continue
        return cleaned

    def save_cart_dict(cart: dict[str, int]) -> None:
        session["cart"] = {str(k): int(v) for k, v in cart.items() if int(v) > 0}
        session.modified = True

    def compute_product_pricing(prod: sqlite3.Row | dict) -> dict:
        full_price = round(float(prod["price"]), 2)
        is_prebook = bool(prod["is_prebook"])
        if is_prebook:
            advance_unit = round(float(prod["prebook_advance_amount"] or 0), 2)
            payable_unit = advance_unit if advance_unit > 0 else full_price
            balance_unit = round(max(0.0, full_price - payable_unit), 2)
        else:
            payable_unit = full_price
            balance_unit = 0.0
        return {
            "is_prebook": is_prebook,
            "full_unit_price": full_price,
            "payable_unit_price": payable_unit,
            "balance_unit": balance_unit,
        }

    def is_current_vip(db: sqlite3.Connection) -> bool:
        role = session.get("role")
        if role == "admin":
            return True
        if role == "buyer" and session.get("user_id"):
            row = db.execute(
                "SELECT is_vip, is_deleted FROM users WHERE id = ?", (session["user_id"],)
            ).fetchone()
            return bool(row and not row["is_deleted"] and row["is_vip"])
        return False

    def purge_expired_reservations(db: sqlite3.Connection) -> None:
        """Delete expired 5-minute checkout stock holds without altering inventory."""
        db.execute(
            "DELETE FROM stock_reservations WHERE expires_at <= ?",
            (utc_now_iso(),),
        )

    def available_stock_for_user(
        db: sqlite3.Connection, product_id: int, raw_stock: int, user_id: int | None
    ) -> int:
        """Return stock available to this user after subtracting active 5-min holds by other buyers."""
        purge_expired_reservations(db)
        now_iso = utc_now_iso()
        if user_id:
            row = db.execute(
                """
                SELECT COALESCE(SUM(quantity), 0) AS locked_qty
                FROM stock_reservations
                WHERE product_id = ? AND expires_at > ? AND user_id != ?
                """,
                (product_id, now_iso, user_id),
            ).fetchone()
        else:
            row = db.execute(
                """
                SELECT COALESCE(SUM(quantity), 0) AS locked_qty
                FROM stock_reservations
                WHERE product_id = ? AND expires_at > ?
                """,
                (product_id, now_iso),
            ).fetchone()
        locked = int(row["locked_qty"] or 0) if row else 0
        return max(0, int(raw_stock or 0) - locked)

    def get_user_held_garage_items(db: sqlite3.Connection, user_id: int) -> list[dict]:
        """Return previously paid cars sitting in Hold in Garage Bag ready to combine & ship."""
        rows = db.execute(
            """
            SELECT g.*, o.order_code, o.status AS order_status
            FROM garage_bag_items g
            JOIN orders o ON o.id = g.order_id
            WHERE g.user_id = ? AND g.status = 'Held' AND o.status NOT IN ('Rejected', 'Cancelled')
            ORDER BY g.id ASC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def remaining_customer_limit(db: sqlite3.Connection, prod: sqlite3.Row | dict, user_id: int | None) -> int | None:
        """Return max units this customer may purchase now (None if unlimited)."""
        cap = int((prod["max_per_user"] if "max_per_user" in prod.keys() else 0) or 0)
        if cap <= 0:
            return None
        prior_qty = 0
        if user_id:
            row = db.execute(
                """
                SELECT COALESCE(SUM(oi.quantity), 0) AS qty
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE o.user_id = ? AND oi.product_id = ? AND o.status NOT IN ('Rejected', 'Cancelled')
                """,
                (user_id, prod["id"]),
            ).fetchone()
            prior_qty = int(row["qty"] or 0) if row else 0
        return max(0, cap - prior_qty)

    def build_cart_details(db: sqlite3.Connection) -> tuple[list[dict], float, bool]:
        cart = get_cart_dict()
        if not cart:
            return [], 0.0, False
        vip_ok = is_current_vip(db)
        user_id = session.get("user_id") if session.get("role") == "buyer" else None
        ids = [int(pid) for pid in cart.keys()]
        placeholders = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT * FROM products WHERE id IN ({placeholders}) AND is_active = 1",
            ids,
        ).fetchall()
        products_by_id = {
            row["id"]: row for row in rows if not row["is_vip"] or vip_ok
        }
        items = []
        total = 0.0
        has_stock_issue = False
        cleaned_cart: dict[str, int] = {}
        for pid_str, req_qty in cart.items():
            pid = int(pid_str)
            prod = products_by_id.get(pid)
            if not prod:
                continue
            cleaned_cart[pid_str] = req_qty
            avail_qty = available_stock_for_user(db, pid, prod["quantity"], user_id)
            avail = get_availability(avail_qty)
            rem_limit = remaining_customer_limit(db, prod, user_id)
            effective_max = avail_qty if rem_limit is None else min(avail_qty, rem_limit)
            stock_ok = avail_qty >= req_qty and avail_qty > 0 and req_qty <= effective_max
            if not stock_ok:
                has_stock_issue = True

            pricing = compute_product_pricing(prod)
            line_total = round(pricing["payable_unit_price"] * req_qty, 2)
            full_line_total = round(pricing["full_unit_price"] * req_qty, 2)
            balance_due = round(pricing["balance_unit"] * req_qty, 2)
            total += line_total
            items.append(
                {
                    "product": dict(prod),
                    "available_qty": avail_qty,
                    "availability": avail,
                    "requested_qty": req_qty,
                    "effective_max": effective_max,
                    "max_per_user": int((prod["max_per_user"] if "max_per_user" in prod.keys() else 0) or 0),
                    "unit_payable": pricing["payable_unit_price"],
                    "full_unit_price": pricing["full_unit_price"],
                    "is_prebook": pricing["is_prebook"],
                    "line_total": line_total,
                    "full_line_total": full_line_total,
                    "balance_due": balance_due,
                    "stock_ok": stock_ok,
                }
            )
        if cleaned_cart != cart:
            save_cart_dict(cleaned_cart)
        return items, round(total, 2), has_stock_issue

    def fetch_product_media(db: sqlite3.Connection, product_id: int) -> tuple[list[dict], list[dict]]:
        rows = db.execute(
            "SELECT * FROM product_media WHERE product_id = ? ORDER BY sort_order ASC, id ASC",
            (product_id,),
        ).fetchall()
        images = [dict(r) for r in rows if r["media_type"] == "image"]
        videos = [dict(r) for r in rows if r["media_type"] == "video"]
        return images, videos

    def save_uploaded_media(
        db: sqlite3.Connection,
        product_id: int,
        image_files: list,
        video_files: list,
    ) -> list[str]:
        """Validate & save uploaded images (max 8 total) and videos (max 2 total) for a product."""
        warnings: list[str] = []
        existing_imgs, existing_vids = fetch_product_media(db, product_id)
        img_count = len(existing_imgs)
        vid_count = len(existing_vids)
        now = utc_now_iso()
        sort_idx = img_count + vid_count

        valid_imgs = [f for f in image_files if f and getattr(f, "filename", "")]
        valid_vids = [f for f in video_files if f and getattr(f, "filename", "")]

        if img_count + len(valid_imgs) > MAX_PRODUCT_IMAGES:
            warnings.append(
                f"Maximum {MAX_PRODUCT_IMAGES} photos allowed per car (currently {img_count}). Extra photos skipped."
            )
        if vid_count + len(valid_vids) > MAX_PRODUCT_VIDEOS:
            warnings.append(
                f"Maximum {MAX_PRODUCT_VIDEOS} videos allowed per car (currently {vid_count}). Extra videos skipped."
            )

        first_image_url = ""
        for f in valid_imgs:
            if img_count >= MAX_PRODUCT_IMAGES:
                break
            if not allowed_file(f.filename, ALLOWED_IMAGE_EXTS):
                warnings.append(f"Skipped invalid photo format: {f.filename}")
                continue
            ext = f.filename.rsplit(".", 1)[1].lower()
            safe_name = secure_filename(f.filename.rsplit(".", 1)[0])[:24] or "car"
            filename = f"{uuid.uuid4().hex[:10]}_{safe_name}.{ext}"
            f.save(os.path.join(app.config["PRODUCT_UPLOAD_DIR"], filename))
            media_url = f"/static/uploads/products/{filename}"
            if not first_image_url:
                first_image_url = media_url
            db.execute(
                """
                INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at)
                VALUES (?, 'image', ?, ?, ?)
                """,
                (product_id, media_url, sort_idx, now),
            )
            img_count += 1
            sort_idx += 1

        for f in valid_vids:
            if vid_count >= MAX_PRODUCT_VIDEOS:
                break
            if not allowed_file(f.filename, ALLOWED_VIDEO_EXTS):
                warnings.append(f"Skipped invalid video format: {f.filename}")
                continue
            ext = f.filename.rsplit(".", 1)[1].lower()
            safe_name = secure_filename(f.filename.rsplit(".", 1)[0])[:24] or "video"
            filename = f"{uuid.uuid4().hex[:10]}_{safe_name}.{ext}"
            f.save(os.path.join(app.config["PRODUCT_UPLOAD_DIR"], filename))
            media_url = f"/static/uploads/products/{filename}"
            db.execute(
                """
                INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at)
                VALUES (?, 'video', ?, ?, ?)
                """,
                (product_id, media_url, sort_idx, now),
            )
            vid_count += 1
            sort_idx += 1

        if first_image_url:
            prod = db.execute("SELECT image_url FROM products WHERE id = ?", (product_id,)).fetchone()
            if prod and (not prod["image_url"] or prod["image_url"].startswith("/car-art/")):
                db.execute(
                    "UPDATE products SET image_url = ? WHERE id = ?",
                    (first_image_url, product_id),
                )

        return warnings

    def buyer_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("role") != "buyer" or not session.get("user_id"):
                flash("Please sign in with any non-temporary Gmail account to continue to checkout.", "warning")
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)

        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("role") != "admin" or not session.get("admin_id"):
                flash("Seller / Admin login required.", "warning")
                return redirect(url_for("login", tab="admin", next=request.path))
            return view(*args, **kwargs)

        return wrapped

    @app.context_processor
    def inject_globals() -> dict:
        cart = get_cart_dict()
        db = get_db()
        settings = get_settings(db)
        user_row = None
        if session.get("role") == "buyer" and session.get("user_id"):
            user_row = db.execute(
                "SELECT id, name, email, phone, whatsapp, address, theme_key, font_key, "
                "deletion_status, deletion_requested_at, is_vip, is_deleted FROM users WHERE id = ?",
                (session["user_id"],),
            ).fetchone()
            if not user_row or user_row["is_deleted"]:
                for k in ("role", "user_id", "user_name", "user_email"):
                    session.pop(k, None)
                user_row = None
            else:
                session["user_name"] = user_row["name"]
                session["user_email"] = user_row["email"]

        raw_theme = (
            (user_row["theme_key"] if user_row and user_row["theme_key"] in STORE_THEMES else "")
            or settings.get("site_theme", "red_white")
        ).strip()
        active_theme_key = raw_theme if raw_theme in STORE_THEMES else "red_white"
        raw_font = (
            (user_row["font_key"] if user_row and user_row["font_key"] in STORE_FONTS else "")
            or settings.get("site_font", "inter")
        ).strip()
        active_font_key = raw_font if raw_font in STORE_FONTS else "inter"

        disp_name = (user_row["name"] if user_row else (session.get("user_name") or "")).strip()
        first_name = (disp_name.split()[0] if disp_name else "")
        initial = first_name[:1].upper() if first_name else (session.get("user_email") or "U")[:1].upper()

        raw_wa = (settings.get("whatsapp_number") or "+91 81973 70851").strip()
        wa_digits = re.sub(r"\D", "", raw_wa)
        if len(wa_digits) == 10:
            wa_digits = "91" + wa_digits
        wa_text = quote(
            "Hey Minimotors, I was looking through your website. I have some queries regarding that."
        )
        whatsapp_href = f"https://wa.me/{wa_digits}?text={wa_text}" if wa_digits else ""
        instagram_url = (
            settings.get("instagram_url") or "https://www.instagram.com/mini_motors_market.42/"
        ).strip()
        ig_slug = instagram_url.rstrip("/").rsplit("/", 1)[-1].split("?")[0].lstrip("@")
        instagram_handle = f"@{ig_slug}" if ig_slug and "." not in ig_slug.split("/")[0][:4] else "@mini_motors_market.42"
        if not ig_slug or ig_slug in ("instagram.com", "www.instagram.com"):
            instagram_handle = "@mini_motors_market.42"
        else:
            instagram_handle = f"@{ig_slug}"
        cart_product_ids = {int(k) for k, v in cart.items() if int(v or 0) > 0}
        marquee_raw = (
            settings.get("marquee_text")
            or "WELCOME TO MINI MOTORS MARKET • SEALED, OPEN PIECE & PRE-BOOK DROPS • DELHIVERY TRACKED DISPATCH • DIRECT UPI CHECKOUT"
        ).strip()
        marquee_items = [part.strip() for part in marquee_raw.split("•") if part.strip()] or [marquee_raw]
        css_path = os.path.join(BASE_DIR, "static", "css", "style.css")
        js_path = os.path.join(BASE_DIR, "static", "js", "main.js")
        asset_v = str(
            int(
                max(
                    os.path.getmtime(css_path) if os.path.exists(css_path) else 0,
                    os.path.getmtime(js_path) if os.path.exists(js_path) else 0,
                )
            )
        )
        return {
            "csrf_token": get_csrf_token,
            "asset_v": asset_v,
            "cart_count": sum(cart.values()),
            "cart_product_ids": cart_product_ids,
            "delivery_options": DELIVERY_OPTIONS,
            "current_role": session.get("role"),
            "current_user_name": session.get("user_name"),
            "current_user_email": session.get("user_email"),
            "current_user_first_name": first_name,
            "current_user_initial": initial,
            "current_user_profile": dict(user_row) if user_row else None,
            "current_admin_name": session.get("admin_name"),
            "store_settings": settings,
            "active_theme_key": active_theme_key,
            "active_theme": STORE_THEMES[active_theme_key],
            "active_font_key": active_font_key,
            "active_font": STORE_FONTS[active_font_key],
            "store_themes": STORE_THEMES,
            "store_fonts": STORE_FONTS,
            "whatsapp_display": raw_wa,
            "whatsapp_href": whatsapp_href,
            "instagram_url": instagram_url,
            "instagram_handle": instagram_handle,
            "marquee_items": marquee_items,
            "current_user_is_vip": is_current_vip(db),
            "get_availability": get_availability,
        }

    # ------------------------------------------------------------------
    # Storefront, Product Detail Page & Car Artwork
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        db = get_db()
        vip_access = is_current_vip(db)
        q = request.args.get("q", "").strip()
        category = request.args.get("category", "All").strip()
        condition = request.args.get("condition", "All").strip()
        availability_filter = request.args.get("availability", "all").strip().lower()
        listing_type = request.args.get("type", "all").strip().lower()
        sort = request.args.get("sort", "newest").strip()
        view_mode = request.args.get("view", "").strip().lower()
        try:
            page = max(1, int(request.args.get("page", "1") or "1"))
        except ValueError:
            page = 1

        is_brands_view = (view_mode == "brands")
        is_filtered = bool(
            q
            or (category and category != "All")
            or condition in CAR_CONDITIONS
            or listing_type != "all"
            or availability_filter != "all"
            or view_mode in ("all", "brands")
            or sort != "newest"
        )
        hide_nav_search = bool(is_filtered and not is_brands_view)

        query = "SELECT * FROM products WHERE is_active = 1"
        if not vip_access:
            query += " AND is_vip = 0"
        params: list = []

        if q:
            tokens = [tok.strip().lower() for tok in q.split() if tok.strip()]
            for tok in tokens:
                like_tok = f"%{tok}%"
                clean_tok = f"%{re.sub(r'[-\s()]+', '', tok)}%"
                query += (
                    " AND (LOWER(car_name) LIKE ?"
                    " OR LOWER(model_number) LIKE ?"
                    " OR REPLACE(REPLACE(REPLACE(REPLACE(LOWER(car_name), '-', ''), ' ', ''), '(', ''), ')', '') LIKE ?)"
                )
                params.extend([like_tok, like_tok, clean_tok])

        if category and category != "All":
            query += " AND category = ?"
            params.append(category)

        if condition in CAR_CONDITIONS:
            if condition in ("Sealed", "New/Sealed"):
                query += " AND condition IN ('Sealed', 'New/Sealed')"
            else:
                query += " AND condition = ?"
                params.append(condition)

        if listing_type == "prebook":
            query += " AND is_prebook = 1"
        elif listing_type == "standard":
            query += " AND is_prebook = 0"

        if availability_filter == "high":
            query += " AND quantity >= 10"
        elif availability_filter == "limited":
            query += " AND quantity >= 4 AND quantity <= 9"
        elif availability_filter == "low":
            query += " AND quantity >= 1 AND quantity <= 3"
        elif availability_filter == "out":
            query += " AND quantity = 0"
        elif availability_filter == "in_stock":
            query += " AND quantity > 0"

        order_map = {
            "newest": "CASE WHEN quantity > 0 THEN 0 ELSE 1 END, id DESC",
            "oldest": "CASE WHEN quantity > 0 THEN 0 ELSE 1 END, id ASC",
            "price_asc": "price ASC, id DESC",
            "price_desc": "price DESC, id DESC",
            "qty_desc": "quantity DESC, id DESC",
        }
        query += f" ORDER BY {order_map.get(sort, order_map['newest'])}"

        rows = db.execute(query, params).fetchall()
        media_counts_rows = db.execute(
            """
            SELECT product_id,
                   SUM(CASE WHEN media_type='image' THEN 1 ELSE 0 END) AS img_cnt,
                   SUM(CASE WHEN media_type='video' THEN 1 ELSE 0 END) AS vid_cnt
            FROM product_media
            GROUP BY product_id
            """
        ).fetchall()
        media_map = {
            r["product_id"]: (int(r["img_cnt"] or 0), int(r["vid_cnt"] or 0))
            for r in media_counts_rows
        }
        user_id = session.get("user_id") if session.get("role") == "buyer" else None
        purge_expired_reservations(db)
        products = []
        for row in rows:
            item = dict(row)
            avail_qty = available_stock_for_user(db, row["id"], row["quantity"], user_id)
            item["quantity"] = avail_qty
            item["availability"] = get_availability(avail_qty)
            item["pricing"] = compute_product_pricing(row)
            img_cnt, vid_cnt = media_map.get(row["id"], (0, 0))
            item["photo_count"] = img_cnt
            item["video_count"] = vid_cnt
            products.append(item)

        categories = list(FEATURED_BRANDS)

        inhand_preview = []
        inhand_remaining = 0
        brand_sections = []
        brand_directory = []
        total_count = len(products)
        per_page = 10
        total_pages = 1
        show_start = 1 if total_count else 0
        show_end = total_count

        if is_brands_view:
            cnt_sql = (
                "SELECT category, COUNT(*) AS cnt, MAX(image_url) AS sample_img "
                "FROM products WHERE is_active = 1"
            )
            if not vip_access:
                cnt_sql += " AND is_vip = 0"
            cnt_sql += " GROUP BY category"
            cnt_rows = db.execute(cnt_sql).fetchall()
            counts_by_cat = {r["category"]: (int(r["cnt"] or 0), r["sample_img"] or "") for r in cnt_rows}
            for bname in FEATURED_BRANDS:
                bcnt, bimg = counts_by_cat.get(bname, (0, ""))
                brand_directory.append({"name": bname, "count": bcnt, "sample_img": bimg})
            products = []
            total_count = len(brand_directory)
        elif not is_filtered:
            inhand_preview = products[:10]
            inhand_remaining = max(0, len(products) - len(inhand_preview))
            by_cat: dict[str, list[dict]] = {}
            for p in products:
                if p["category"] in FEATURED_BRANDS:
                    by_cat.setdefault(p["category"], []).append(p)
            for brand_name in FEATURED_BRANDS:
                items_for_brand = by_cat.get(brand_name, [])
                brand_sections.append(
                    {
                        "name": brand_name,
                        "items": items_for_brand[:10],
                        "total": len(items_for_brand),
                    }
                )
        else:
            total_pages = max(1, (total_count + per_page - 1) // per_page)
            page = max(1, min(page, total_pages))
            start_idx = (page - 1) * per_page
            products = products[start_idx : start_idx + per_page]
            show_start = start_idx + 1 if total_count else 0
            show_end = start_idx + len(products)

        hero_slides = []
        if not is_filtered:
            seen_urls = set()
            for p in products:
                url = (p.get("image_url") or "").strip()
                if p.get("quantity", 0) > 0 and url and not url.endswith(".svg") and url not in seen_urls:
                    seen_urls.add(url)
                    hero_slides.append({"url": url, "alt": p["car_name"]})
            for idx_h, alt_h in (
                (1, "Mini Motors Market Garage"),
                (2, "Skyline Turbo Silhouette"),
                (3, "Mini GT Roxy #80"),
                (4, "Land Rover Defender 110"),
                (5, "Ghost Player BMW M3 GTR"),
            ):
                static_u = url_for("static", filename=f"images/hero/hero_{idx_h}.jpg")
                if static_u not in seen_urls:
                    seen_urls.add(static_u)
                    hero_slides.append({"url": static_u, "alt": alt_h})

        return render_template(
            "index.html",
            products=products,
            hero_slides=hero_slides[:8],
            inhand_preview=inhand_preview,
            inhand_remaining=inhand_remaining,
            brand_sections=brand_sections,
            brand_directory=brand_directory,
            featured_brands=FEATURED_BRANDS,
            is_filtered=is_filtered,
            is_brands_view=is_brands_view,
            hide_nav_search=hide_nav_search,
            total_count=total_count,
            page=page,
            total_pages=total_pages,
            show_start=show_start,
            show_end=show_end,
            categories=categories,
            conditions=CAR_CONDITIONS,
            filters={
                "q": q,
                "category": category,
                "condition": condition,
                "availability": availability_filter,
                "type": listing_type,
                "sort": sort,
                "view": view_mode,
            },
        )

    @app.route("/product/<int:product_id>")
    def product_detail(product_id: int):
        db = get_db()
        vip_access = is_current_vip(db)
        row = db.execute(
            "SELECT * FROM products WHERE id = ? AND is_active = 1", (product_id,)
        ).fetchone()
        if not row:
            abort(404)
        if row["is_vip"] and not vip_access:
            flash("This collectible is a VIP-only drop. Ask Admin to enable VIP access on your account.", "warning")
            return redirect(url_for("index"))
        product = dict(row)
        user_id = session.get("user_id") if session.get("role") == "buyer" else None
        avail_qty = available_stock_for_user(db, row["id"], row["quantity"], user_id)
        product["quantity"] = avail_qty
        product["availability"] = get_availability(avail_qty)
        product["pricing"] = compute_product_pricing(row)
        rem_limit = remaining_customer_limit(db, row, user_id)
        product["max_per_user"] = int((row["max_per_user"] if "max_per_user" in row.keys() else 0) or 0)
        product["remaining_limit"] = rem_limit
        product["effective_max"] = (
            avail_qty if rem_limit is None else min(avail_qty, rem_limit)
        )
        images, videos = fetch_product_media(db, product_id)
        if not images:
            fallback = product["image_url"] or url_for("car_art_svg", product_id=product_id)
            images = [{"id": 0, "media_type": "image", "media_url": fallback}]

        rel_sql = "SELECT * FROM products WHERE is_active = 1 AND id != ? AND category = ?"
        if not vip_access:
            rel_sql += " AND is_vip = 0"
        rel_sql += " ORDER BY id DESC LIMIT 4"
        related_rows = db.execute(rel_sql, (product_id, product["category"])).fetchall()
        related = []
        for r in related_rows:
            d = dict(r)
            d["availability"] = get_availability(r["quantity"])
            d["pricing"] = compute_product_pricing(r)
            related.append(d)

        return render_template(
            "product_detail.html",
            product=product,
            images=images,
            videos=videos,
            related=related,
        )

    @app.route("/car-art/<int:product_id>.svg")
    def car_art_svg(product_id: int):
        db = get_db()
        row = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not row:
            abort(404)
        svg = render_car_svg(row["car_name"], row["category"], row["color"], row["condition"])
        return Response(svg, mimetype="image/svg+xml")

    # ------------------------------------------------------------------
    # Cart (Free for anyone without login)
    # ------------------------------------------------------------------
    @app.route("/cart")
    def cart_view():
        db = get_db()
        items, total, has_stock_issue = build_cart_details(db)
        return render_template(
            "cart.html",
            items=items,
            total=total,
            has_stock_issue=has_stock_issue,
        )

    @app.route("/cart/add", methods=["POST"])
    def cart_add():
        db = get_db()
        try:
            product_id = int(request.form.get("product_id", "0"))
            qty_to_add = max(1, int(request.form.get("quantity", "1")))
        except ValueError:
            flash("Invalid product selection.", "danger")
            return redirect(url_for("index"))

        prod = db.execute(
            "SELECT * FROM products WHERE id = ? AND is_active = 1", (product_id,)
        ).fetchone()
        if prod and prod["is_vip"] and not is_current_vip(db):
            msg = "VIP access is required to purchase this collectible."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": msg}), 403
            flash(msg, "warning")
            return redirect(request.referrer or url_for("index"))
        user_id = session.get("user_id") if session.get("role") == "buyer" else None
        avail_qty = available_stock_for_user(db, product_id, prod["quantity"], user_id) if prod else 0
        if not prod or avail_qty <= 0:
            msg = "Sorry, this car is currently out of stock or reserved in another buyer's checkout."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": msg}), 400
            flash(msg, "warning")
            return redirect(request.referrer or url_for("index"))

        cart = get_cart_dict()
        key = str(product_id)
        current_qty = cart.get(key, 0)
        rem_limit = remaining_customer_limit(db, prod, user_id)
        effective_max = avail_qty if rem_limit is None else min(avail_qty, rem_limit)
        cap_val = int((prod["max_per_user"] if "max_per_user" in prod.keys() else 0) or 0)

        if effective_max <= 0:
            msg = f"Purchase limit reached: maximum {cap_val} unit(s) of {prod['car_name']} per customer."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": msg}), 400
            flash(msg, "warning")
            return redirect(request.referrer or url_for("index"))

        new_qty = min(effective_max, current_qty + qty_to_add)
        cart[key] = new_qty
        save_cart_dict(cart)
        session["checkout_idempotency_key"] = str(uuid.uuid4())

        if new_qty < current_qty + qty_to_add:
            if cap_val > 0 and (rem_limit is not None and rem_limit <= avail_qty):
                msg = f"Limit applied: maximum {cap_val} unit(s) of {prod['car_name']} allowed per customer."
            else:
                msg = f"Added maximum available stock ({avail_qty}) of {prod['car_name']} to cart."
        else:
            msg = f"Added {prod['car_name']} to cart."

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": True, "message": msg, "cart_count": sum(cart.values()), "product_id": product_id})

        flash(msg, "success")
        next_url = request.form.get("next")
        if is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(request.referrer or url_for("index"))

    @app.route("/cart/update", methods=["POST"])
    def cart_update():
        db = get_db()
        try:
            product_id = int(request.form.get("product_id", "0"))
            qty = int(request.form.get("quantity", "0"))
        except ValueError:
            flash("Invalid quantity.", "danger")
            return redirect(url_for("cart_view"))

        cart = get_cart_dict()
        key = str(product_id)
        if qty <= 0:
            cart.pop(key, None)
            save_cart_dict(cart)
            session["checkout_idempotency_key"] = str(uuid.uuid4())
            flash("Item removed from cart.", "info")
            return redirect(url_for("cart_view"))

        prod = db.execute(
            "SELECT * FROM products WHERE id = ? AND is_active = 1", (product_id,)
        ).fetchone()
        if prod and prod["is_vip"] and not is_current_vip(db):
            msg = "VIP access is required to purchase this collectible."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": msg}), 403
            flash(msg, "warning")
            return redirect(request.referrer or url_for("index"))
        user_id = session.get("user_id") if session.get("role") == "buyer" else None
        avail_qty = available_stock_for_user(db, product_id, prod["quantity"], user_id) if prod else 0
        if not prod or avail_qty <= 0:
            cart.pop(key, None)
            save_cart_dict(cart)
            if user_id:
                db.execute("DELETE FROM stock_reservations WHERE user_id = ? AND product_id = ?", (user_id, product_id))
            flash("Item is no longer available and was removed.", "warning")
            return redirect(url_for("cart_view"))

        rem_limit = remaining_customer_limit(db, prod, user_id)
        effective_max = avail_qty if rem_limit is None else min(avail_qty, rem_limit)
        cap_val = int((prod["max_per_user"] if "max_per_user" in prod.keys() else 0) or 0)

        if effective_max <= 0:
            cart.pop(key, None)
            save_cart_dict(cart)
            session["checkout_idempotency_key"] = str(uuid.uuid4())
            flash(f"Purchase limit reached: maximum {cap_val} unit(s) of {prod['car_name']} per customer.", "warning")
            return redirect(url_for("cart_view"))

        if qty > effective_max:
            qty = effective_max
            if cap_val > 0 and (rem_limit is not None and rem_limit <= avail_qty):
                flash(f"Limit applied: maximum {cap_val} unit(s) of {prod['car_name']} allowed per customer.", "warning")
            else:
                flash(f"Adjusted {prod['car_name']} to max available stock ({qty}).", "warning")
        else:
            flash(f"Updated {prod['car_name']} quantity to {qty}.", "success")

        cart[key] = qty
        save_cart_dict(cart)
        session["checkout_idempotency_key"] = str(uuid.uuid4())
        return redirect(url_for("cart_view"))

    @app.route("/cart/remove", methods=["POST"])
    def cart_remove():
        product_id = str(request.form.get("product_id", ""))
        cart = get_cart_dict()
        if product_id in cart:
            cart.pop(product_id)
            save_cart_dict(cart)
            if session.get("role") == "buyer" and session.get("user_id") and product_id.isdigit():
                get_db().execute(
                    "DELETE FROM stock_reservations WHERE user_id = ? AND product_id = ?",
                    (session["user_id"], int(product_id)),
                )
            session["checkout_idempotency_key"] = str(uuid.uuid4())
            flash("Removed car from your cart.", "info")
        return redirect(url_for("cart_view"))

    @app.route("/cart/clear", methods=["POST"])
    def cart_clear():
        save_cart_dict({})
        if session.get("role") == "buyer" and session.get("user_id"):
            get_db().execute(
                "DELETE FROM stock_reservations WHERE user_id = ?",
                (session["user_id"],),
            )
        session["checkout_idempotency_key"] = str(uuid.uuid4())
        flash("Cart cleared.", "info")
        return redirect(url_for("cart_view"))

    # ------------------------------------------------------------------
    # Authentication (Non-Temp Gmail Buyer + Admin ID/Password)
    # ------------------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        next_url = request.args.get("next") or request.form.get("next") or ""
        tab = request.args.get("tab") or request.form.get("tab") or "buyer"

        if request.method == "GET":
            if session.get("role") == "admin":
                return redirect(url_for("admin_dashboard"))
            return render_template("login.html", next_url=next_url, active_tab=tab)

        db = get_db()
        mode = request.form.get("login_mode", "buyer_login").strip()

        if mode == "admin_login":
            admin_id = request.form.get("admin_id", "").strip()
            password = request.form.get("password", "")
            admin = db.execute(
                "SELECT * FROM admins WHERE admin_id = ?", (admin_id,)
            ).fetchone()
            if not admin or not check_password_hash(admin["password_hash"], password):
                flash("Invalid Admin ID or Password.", "danger")
                return render_template("login.html", next_url=next_url, active_tab="admin"), 401

            for key in ("user_id", "user_name", "user_email"):
                session.pop(key, None)
            session["role"] = "admin"
            session["admin_id"] = admin["admin_id"]
            session["admin_name"] = admin["display_name"]
            flash(f"Welcome back, {admin['display_name']}!", "success")
            if is_safe_next_url(next_url) and next_url.startswith("/admin"):
                return redirect(next_url)
            return redirect(url_for("admin_dashboard"))

        raw_email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        name = request.form.get("name", "").strip()

        # Role-based unified login: checks admin credentials seamlessly via the single Sign In form
        if mode != "buyer_register" and raw_email:
            admin = db.execute(
                "SELECT * FROM admins WHERE LOWER(admin_id) = LOWER(?)", (raw_email,)
            ).fetchone()
            if admin and check_password_hash(admin["password_hash"], password):
                for key in ("user_id", "user_name", "user_email"):
                    session.pop(key, None)
                session["role"] = "admin"
                session["admin_id"] = admin["admin_id"]
                session["admin_name"] = admin["display_name"]
                flash(f"Welcome back, {admin['display_name']}!", "success")
                if is_safe_next_url(next_url) and next_url.startswith("/admin"):
                    return redirect(next_url)
                return redirect(url_for("admin_dashboard"))

        is_valid_gmail, email, gmail_err = validate_non_temp_gmail(raw_email)
        if not is_valid_gmail:
            flash(gmail_err, "danger")
            target_tab = "register" if mode == "buyer_register" else "buyer"
            return (
                render_template(
                    "login.html", next_url=next_url, active_tab=target_tab, prefill_email=raw_email
                ),
                400,
            )

        canon = canonical_gmail(email)

        if mode == "buyer_register":
            if len(name) < 2:
                flash("Please enter your full name (at least 2 characters).", "danger")
                return render_template("login.html", next_url=next_url, active_tab="register", prefill_email=email), 400
            if len(password) < 6:
                flash("Please choose a password of at least 6 characters.", "danger")
                return render_template("login.html", next_url=next_url, active_tab="register", prefill_email=email), 400

            existing = db.execute(
                "SELECT id FROM users WHERE email = ? OR canonical_email = ?",
                (email, canon),
            ).fetchone()
            if existing:
                flash("This Gmail account (or dot-alias) is already registered. Please sign in instead.", "warning")
                return render_template("login.html", next_url=next_url, active_tab="buyer", prefill_email=email), 409

            now = utc_now_iso()
            cur = db.execute(
                "INSERT INTO users (name, email, canonical_email, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, email, canon, generate_password_hash(password), now),
            )
            user_id = cur.lastrowid
            session.pop("admin_id", None)
            session.pop("admin_name", None)
            session["role"] = "buyer"
            session["user_id"] = user_id
            session["user_name"] = name
            session["user_email"] = email
            flash(f"Registered & signed in as {email}!", "success")
        else:
            user = db.execute("SELECT * FROM users WHERE email = ? AND is_deleted = 0", (email,)).fetchone()
            if not user:
                flash(
                    "No buyer account found for that Gmail yet. Please create an account below.",
                    "warning",
                )
                return (
                    render_template(
                        "login.html", next_url=next_url, active_tab="register", prefill_email=email
                    ),
                    401,
                )
            if not check_password_hash(user["password_hash"], password):
                flash("Incorrect password for this Gmail account.", "danger")
                return (
                    render_template(
                        "login.html", next_url=next_url, active_tab="buyer", prefill_email=email
                    ),
                    401,
                )

            session.pop("admin_id", None)
            session.pop("admin_name", None)
            session["role"] = "buyer"
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            flash(f"Signed in as {user['email']}.", "success")

        if is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for("index"))

    def _get_google_oauth_config(db: sqlite3.Connection) -> tuple[str, str]:
        settings = get_settings(db)
        client_id = (
            settings.get("google_client_id", "").strip()
            or os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        )
        client_secret = (
            settings.get("google_client_secret", "").strip()
            or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
        )
        return client_id, client_secret

    @app.route("/auth/google")
    def google_auth_start():
        db = get_db()
        next_url = request.args.get("next", "")
        if not is_safe_next_url(next_url):
            next_url = ""
        client_id, client_secret = _get_google_oauth_config(db)
        if not client_id or not client_secret:
            flash(
                "Google Sign-In is not configured on this server yet. Please sign in or create an account using your Gmail & password below (Admin can configure Google OAuth in Admin Settings).",
                "warning",
            )
            return redirect(url_for("login", next=next_url))

        oauth_state = secrets.token_urlsafe(24)
        session["google_oauth_state"] = oauth_state
        session["google_oauth_next"] = next_url
        redirect_uri = url_for("google_auth_callback", _external=True)
        params = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": oauth_state,
                "prompt": "select_account",
            }
        )
        return redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")

    @app.route("/auth/google/callback")
    def google_auth_callback():
        db = get_db()
        next_url = session.pop("google_oauth_next", "")
        expected_state = session.pop("google_oauth_state", None)
        state = request.args.get("state", "")
        error = request.args.get("error", "").strip()
        code = request.args.get("code", "").strip()

        if error:
            flash("Google Sign-In was cancelled or denied.", "warning")
            return redirect(url_for("login", next=next_url))

        if not expected_state or not state or not secrets.compare_digest(expected_state, state):
            flash("Invalid Google Sign-In state. Please try again.", "danger")
            return redirect(url_for("login", next=next_url))

        if not code:
            flash("Missing authorization code from Google.", "danger")
            return redirect(url_for("login", next=next_url))

        client_id, client_secret = _get_google_oauth_config(db)
        if not client_id or not client_secret:
            flash("Google Sign-In is not configured.", "danger")
            return redirect(url_for("login", next=next_url))

        redirect_uri = url_for("google_auth_callback", _external=True)
        try:
            tok_resp = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=10,
            )
            tok_data = tok_resp.json() if tok_resp.ok else {}
            access_token = tok_data.get("access_token", "")
            if not access_token:
                raise ValueError("Token exchange failed")

            info_resp = requests.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            info = info_resp.json() if info_resp.ok else {}
        except Exception:
            flash("Unable to complete Google Sign-In right now. Please sign in with Gmail & password.", "danger")
            return redirect(url_for("login", next=next_url))

        raw_email = (info.get("email") or "").strip().lower()
        if not raw_email or not info.get("email_verified"):
            flash("Your Google account must have a verified Gmail address.", "danger")
            return redirect(url_for("login", next=next_url))

        # Check if this verified email matches an admin account
        admin = db.execute(
            "SELECT * FROM admins WHERE LOWER(admin_id) = LOWER(?)", (raw_email,)
        ).fetchone()
        if admin:
            for key in ("user_id", "user_name", "user_email"):
                session.pop(key, None)
            session["role"] = "admin"
            session["admin_id"] = admin["admin_id"]
            session["admin_name"] = admin["display_name"]
            flash(f"Welcome back, {admin['display_name']}!", "success")
            if is_safe_next_url(next_url) and next_url.startswith("/admin"):
                return redirect(next_url)
            return redirect(url_for("admin_dashboard"))

        is_valid_gmail, email, gmail_err = validate_non_temp_gmail(raw_email)
        if not is_valid_gmail:
            flash(gmail_err, "danger")
            return redirect(url_for("login", next=next_url))

        canon = canonical_gmail(email)
        existing_any = db.execute(
            "SELECT * FROM users WHERE email = ? OR canonical_email = ?",
            (email, canon),
        ).fetchone()
        if existing_any and existing_any["is_deleted"]:
            flash("This account has been deactivated. Please contact support.", "danger")
            return redirect(url_for("login"))

        if existing_any:
            user_id = existing_any["id"]
            user_name = existing_any["name"]
            user_email = existing_any["email"]
        else:
            display_name = (info.get("name") or email.split("@", 1)[0]).strip()[:80]
            if len(display_name) < 2:
                display_name = "Collector"
            now = utc_now_iso()
            cur = db.execute(
                "INSERT INTO users (name, email, canonical_email, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (display_name, email, canon, generate_password_hash(secrets.token_urlsafe(32)), now),
            )
            user_id = cur.lastrowid
            user_name = display_name
            user_email = email

        session.pop("admin_id", None)
        session.pop("admin_name", None)
        session["role"] = "buyer"
        session["user_id"] = user_id
        session["user_name"] = user_name
        session["user_email"] = user_email
        flash(f"Signed in with Google as {user_email}.", "success")
        if is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for("index"))

    @app.route("/logout", methods=["POST"])
    def logout():
        for key in ("role", "user_id", "user_name", "user_email", "admin_id", "admin_name"):
            session.pop(key, None)
        flash("You have been logged out.", "info")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # Registered Buyer Profile, Theme/Font Settings & Account Deletion
    # ------------------------------------------------------------------
    @app.route("/profile", methods=["GET", "POST"])
    @buyer_required
    def user_profile():
        db = get_db()
        user_id = session["user_id"]
        user = db.execute(
            "SELECT * FROM users WHERE id = ? AND is_deleted = 0", (user_id,)
        ).fetchone()
        if not user:
            for key in ("role", "user_id", "user_name", "user_email"):
                session.pop(key, None)
            flash("Account not found.", "warning")
            return redirect(url_for("login"))

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            phone = request.form.get("phone", "").strip()
            whatsapp = request.form.get("whatsapp", "").strip()
            address = request.form.get("address", "").strip()
            theme_key = request.form.get("theme_key", "").strip()
            font_key = request.form.get("font_key", "").strip()

            if len(name) < 2:
                flash("Full name must be at least 2 characters.", "danger")
                return redirect(url_for("user_profile"))
            if theme_key and theme_key not in STORE_THEMES:
                theme_key = ""
            if font_key and font_key not in STORE_FONTS:
                font_key = ""

            db.execute(
                """
                UPDATE users
                SET name = ?, phone = ?, whatsapp = ?, address = ?, theme_key = ?, font_key = ?
                WHERE id = ?
                """,
                (name, phone, whatsapp, address, theme_key, font_key, user_id),
            )
            session["user_name"] = name
            flash("Saved your profile details and theme preferences!", "success")
            return redirect(url_for("user_profile"))

        return render_template("profile.html", user=dict(user))

    @app.route("/profile/request-delete", methods=["POST"])
    @buyer_required
    def request_account_deletion():
        db = get_db()
        user_id = session["user_id"]
        user = db.execute(
            "SELECT * FROM users WHERE id = ? AND is_deleted = 0", (user_id,)
        ).fetchone()
        if not user:
            abort(404)

        reason = request.form.get("deletion_reason", "").strip()
        now = utc_now_iso()
        db.execute(
            """
            UPDATE users
            SET deletion_status = 'Pending', deletion_reason = ?, deletion_requested_at = ?
            WHERE id = ?
            """,
            (reason, now, user_id),
        )
        settings = get_settings(db)
        admin_email = settings.get("admin_notify_email") or DEFAULT_ADMIN_GMAIL
        send_and_log_email(
            db,
            recipient=admin_email,
            subject=f"[Mini Motors Market] Account Deletion Request — {user['name']}",
            body=(
                f"Buyer account deletion requested:\n"
                f"Name: {user['name']}\n"
                f"Gmail: {user['email']}\n"
                f"Requested At: {now}\n"
                f"Reason: {reason or 'Not specified'}\n\n"
                f"Review and approve deletion in Admin -> Users."
            ),
        )
        flash(
            "Your account deletion request has been sent to Admin. "
            "Your account will be deleted in 4-5 business days once approved.",
            "warning",
        )
        return redirect(url_for("user_profile"))

    # ------------------------------------------------------------------
    # Checkout, Coupons & Idempotent Order Submission
    # ------------------------------------------------------------------
    def _compute_coupon_discount(coupon_row: sqlite3.Row | dict, subtotal: float) -> float:
        if not coupon_row or subtotal <= 0:
            return 0.0
        val = float(coupon_row["discount_value"] or 0)
        if coupon_row["discount_type"] == "percent":
            disc = round(subtotal * (min(100.0, val) / 100.0), 2)
        else:
            disc = round(min(subtotal, val), 2)
        return max(0.0, min(subtotal, disc))

    def _active_session_coupon(db: sqlite3.Connection, subtotal: float) -> tuple[dict | None, float, str]:
        raw_code = (session.get("applied_coupon_code") or "").strip().upper()
        if not raw_code:
            return None, 0.0, ""
        row = db.execute("SELECT * FROM coupons WHERE code = ?", (raw_code,)).fetchone()
        if not row or not row["is_active"] or row["used_count"] >= row["max_uses"]:
            session.pop("applied_coupon_code", None)
            return None, 0.0, "Coupon code has expired or reached its usage limit."
        disc = _compute_coupon_discount(row, subtotal)
        return dict(row), disc, ""

    @app.route("/checkout/apply-coupon", methods=["POST"])
    @buyer_required
    def checkout_apply_coupon():
        db = get_db()
        code = request.form.get("coupon_code", "").strip().upper()
        if not code:
            session.pop("applied_coupon_code", None)
            flash("Please enter a coupon code.", "warning")
            return redirect(url_for("checkout"))

        row = db.execute("SELECT * FROM coupons WHERE code = ?", (code,)).fetchone()
        if not row or not row["is_active"]:
            session.pop("applied_coupon_code", None)
            flash("Invalid or inactive coupon code.", "danger")
            return redirect(url_for("checkout"))
        if row["used_count"] >= row["max_uses"]:
            session.pop("applied_coupon_code", None)
            flash(f"Coupon {code} has expired (all {row['max_uses']} uses claimed).", "warning")
            return redirect(url_for("checkout"))

        session["applied_coupon_code"] = code
        session["checkout_idempotency_key"] = str(uuid.uuid4())
        desc = (
            f"{row['discount_value']:.0f}% OFF"
            if row["discount_type"] == "percent"
            else f"₹{row['discount_value']:.2f} OFF"
        )
        flash(f"Coupon {code} applied ({desc})!", "success")
        return redirect(url_for("checkout"))

    @app.route("/checkout/remove-coupon", methods=["POST"])
    @buyer_required
    def checkout_remove_coupon():
        session.pop("applied_coupon_code", None)
        session["checkout_idempotency_key"] = str(uuid.uuid4())
        flash("Coupon removed.", "info")
        return redirect(url_for("checkout"))

    @app.route("/checkout/release-expired", methods=["POST"])
    @buyer_required
    def checkout_release_expired():
        db = get_db()
        db.execute("DELETE FROM stock_reservations WHERE user_id = ?", (session["user_id"],))
        session.pop("checkout_expires_at", None)
        return jsonify({"ok": True})

    @app.route("/checkout", methods=["GET", "POST"])
    @buyer_required
    def checkout():
        db = get_db()
        user_id = session["user_id"]
        settings = get_settings(db)
        upi_id = settings.get("upi_id", "hotwheelsvault@okaxis")
        payee_name = settings.get("payee_name", "Mini Motors Market")
        held_garage_items = get_user_held_garage_items(db, user_id)

        if request.method == "GET":
            items, subtotal, has_stock_issue = build_cart_details(db)
            if not items:
                flash("Your cart is empty. Browse cars and add items first.", "info")
                return redirect(url_for("index"))
            if has_stock_issue:
                flash("Some items in your cart exceed available stock or are currently reserved by another buyer.", "warning")
                return redirect(url_for("cart_view"))

            delivery_method = request.args.get("delivery_method", "within_bangalore").strip().lower()
            if delivery_method not in DELIVERY_OPTIONS:
                delivery_method = "within_bangalore"
            delivery_charge = float(DELIVERY_OPTIONS[delivery_method]["charge"])

            coupon, discount_amount, coupon_err = _active_session_coupon(db, subtotal)
            if coupon_err:
                flash(coupon_err, "warning")
            final_total = round(max(0.0, subtotal - discount_amount) + delivery_charge, 2)

            idem_key = session.get("checkout_idempotency_key")
            if not idem_key:
                idem_key = str(uuid.uuid4())
                session["checkout_idempotency_key"] = idem_key

            # Lock stock exclusively for this buyer for 5 minutes without resetting timer on page refresh
            now_dt = datetime.now(timezone.utc)
            now_iso = now_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
            sess_exp = session.get("checkout_expires_at", "")
            db.execute("BEGIN IMMEDIATE")
            try:
                if sess_exp and sess_exp <= now_iso:
                    db.execute("DELETE FROM stock_reservations WHERE user_id = ?", (user_id,))
                    db.execute("COMMIT")
                    session.pop("checkout_expires_at", None)
                    flash(
                        "Your 5-minute payment timer expired and the transaction was cancelled. No inventory was modified.",
                        "warning",
                    )
                    return redirect(url_for("cart_view"))

                purge_expired_reservations(db)
                existing_res = db.execute(
                    "SELECT MIN(expires_at) AS min_exp FROM stock_reservations WHERE user_id = ? AND expires_at > ?",
                    (user_id, now_iso),
                ).fetchone()

                candidate_dates: list[datetime] = []
                if existing_res and existing_res["min_exp"]:
                    try:
                        candidate_dates.append(
                            datetime.strptime(existing_res["min_exp"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
                        )
                    except ValueError:
                        pass
                if sess_exp and sess_exp > now_iso:
                    try:
                        candidate_dates.append(
                            datetime.strptime(sess_exp, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
                        )
                    except ValueError:
                        pass

                expires_dt = min(candidate_dates) if candidate_dates else (now_dt + timedelta(seconds=RESERVATION_SECONDS))
                expires_iso = expires_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
                session["checkout_expires_at"] = expires_iso

                cart_pids = []
                for entry in items:
                    pid = entry["product"]["id"]
                    req_qty = entry["requested_qty"]
                    cart_pids.append(pid)
                    fresh = db.execute("SELECT quantity FROM products WHERE id = ? AND is_active = 1", (pid,)).fetchone()
                    avail_now = available_stock_for_user(db, pid, fresh["quantity"] if fresh else 0, user_id)
                    if not fresh or avail_now < req_qty:
                        raise ValueError(
                            f"{entry['product']['car_name']} is currently reserved by another buyer or out of stock."
                        )
                    db.execute(
                        """
                        INSERT INTO stock_reservations (user_id, product_id, quantity, session_token, expires_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, product_id) DO UPDATE SET
                            quantity = excluded.quantity,
                            session_token = excluded.session_token,
                            expires_at = excluded.expires_at
                        """,
                        (user_id, pid, req_qty, idem_key, expires_iso, now_iso),
                    )
                if cart_pids:
                    placeholders = ",".join("?" for _ in cart_pids)
                    db.execute(
                        f"DELETE FROM stock_reservations WHERE user_id = ? AND product_id NOT IN ({placeholders})",
                        [user_id] + cart_pids,
                    )
                db.execute("COMMIT")
            except ValueError as res_err:
                db.execute("ROLLBACK")
                flash(str(res_err), "warning")
                return redirect(url_for("cart_view"))
            except Exception:
                db.execute("ROLLBACK")
                raise

            upi_uri = (
                f"upi://pay?pa={quote(upi_id)}&pn={quote(payee_name)}"
                f"&am={final_total:.2f}&cu=INR&tn={quote('MiniMotors Order')}"
            )
            qr_svg = generate_qr_svg(upi_uri)
            u_prof = db.execute(
                "SELECT name, phone, whatsapp, address FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            prefill = {
                "shipping_name": (u_prof["name"] if u_prof and u_prof["name"] else session.get("user_name", "")),
                "shipping_phone": (u_prof["phone"] or u_prof["whatsapp"] or "") if u_prof else "",
                "shipping_address": (u_prof["address"] or "") if u_prof else "",
                "delivery_method": delivery_method,
            }
            return render_template(
                "checkout.html",
                items=items,
                subtotal=subtotal,
                discount_amount=discount_amount,
                applied_coupon=coupon,
                delivery_method=delivery_method,
                delivery_charge=delivery_charge,
                total=final_total,
                upi_id=upi_id,
                payee_name=payee_name,
                upi_uri=upi_uri,
                qr_svg=qr_svg,
                idempotency_key=idem_key,
                form_data=prefill,
                reservation_expires_epoch=int(expires_dt.timestamp()),
                held_garage_items=held_garage_items,
            )

        submitted_idem = request.form.get("idempotency_key", "").strip()
        if not submitted_idem:
            submitted_idem = session.get("checkout_idempotency_key", "")
        if not submitted_idem:
            flash("Missing checkout idempotency token. Please try again.", "danger")
            return redirect(url_for("checkout"))

        # Check idempotency BEFORE validating cart/files so duplicate retries return existing receipt
        existing_order = db.execute(
            "SELECT * FROM orders WHERE idempotency_key = ?", (submitted_idem,)
        ).fetchone()
        if existing_order:
            if existing_order["user_id"] != user_id:
                abort(409, description="Idempotency key belongs to another user.")
            enriched = _enrich_order_for_view(db, existing_order)
            save_cart_dict({})
            session.pop("applied_coupon_code", None)
            session["checkout_idempotency_key"] = str(uuid.uuid4())
            return render_template(
                "order_confirm.html",
                order=enriched,
                order_items=enriched["line_items"],
                idempotent_replay=True,
            )

        # Enforce 5-minute checkout timeout BEFORE purging expired locks so late payments always cancel cleanly
        now_check = utc_now_iso()
        expired_lock = db.execute(
            "SELECT id FROM stock_reservations WHERE user_id = ? AND expires_at <= ? LIMIT 1",
            (user_id, now_check),
        ).fetchone()
        sess_exp = session.get("checkout_expires_at", "")
        if expired_lock or (sess_exp and sess_exp <= now_check):
            db.execute("DELETE FROM stock_reservations WHERE user_id = ?", (user_id,))
            session.pop("checkout_expires_at", None)
            flash(
                "Your 5-minute payment timer expired and the transaction was cancelled. No inventory was modified.",
                "warning",
            )
            return redirect(url_for("cart_view"))

        items, subtotal, has_stock_issue = build_cart_details(db)
        if not items:
            flash("Your cart is empty.", "warning")
            return redirect(url_for("index"))
        if has_stock_issue:
            flash("Stock changed while checking out. Please adjust your cart.", "warning")
            return redirect(url_for("cart_view"))

        delivery_method = request.form.get("delivery_method", "within_bangalore").strip().lower()
        if delivery_method not in DELIVERY_OPTIONS:
            delivery_method = "within_bangalore"
        delivery_charge = float(DELIVERY_OPTIONS[delivery_method]["charge"])

        # Accept either session-applied coupon or inline form coupon_code
        form_coupon = request.form.get("coupon_code", "").strip().upper()
        requested_coupon = form_coupon or (session.get("applied_coupon_code") or "").strip().upper()
        coupon_row, discount_amount, coupon_err = _active_session_coupon(db, subtotal)
        if form_coupon and form_coupon != (session.get("applied_coupon_code") or "").strip().upper():
            c_row = db.execute("SELECT * FROM coupons WHERE code = ?", (form_coupon,)).fetchone()
            if not c_row or not c_row["is_active"] or c_row["used_count"] >= c_row["max_uses"]:
                coupon_row = None
                discount_amount = 0.0
                coupon_err = f"Coupon {form_coupon} is invalid or expired."
            else:
                coupon_row = dict(c_row)
                discount_amount = _compute_coupon_discount(c_row, subtotal)
                coupon_err = ""
        final_total = round(max(0.0, subtotal - discount_amount) + delivery_charge, 2)

        shipping_name = request.form.get("shipping_name", "").strip()
        shipping_phone = request.form.get("shipping_phone", "").strip()
        shipping_address = request.form.get("shipping_address", "").strip()
        transaction_ref = request.form.get("transaction_ref", "").strip()
        payment_app = request.form.get("payment_app", "").strip()
        payment_notes = request.form.get("payment_notes", "").strip()

        errors = []
        if coupon_err and requested_coupon:
            errors.append(coupon_err)
        if len(shipping_name) < 2:
            errors.append("Recipient full name is required.")
        if len(shipping_phone) < 7:
            errors.append("Valid contact phone number is required.")
        if len(shipping_address) < 6:
            errors.append("Complete delivery address is required.")
        if len(transaction_ref) < 4:
            errors.append("UPI Transaction ID / UTR reference number is required.")
        if not payment_app:
            errors.append("Please select the UPI app used for payment.")

        receipt_file = request.files.get("receipt_file")
        receipt_filename = ""
        saved_receipt_path = ""
        if not receipt_file or not receipt_file.filename:
            errors.append("Payment screenshot / proof (SS) is required to place your order.")
        elif not allowed_file(receipt_file.filename, ALLOWED_RECEIPT_EXTS):
            errors.append("Payment screenshot must be PNG, JPG, JPEG, WEBP, or PDF.")
        else:
            ext = receipt_file.filename.rsplit(".", 1)[1].lower()
            safe_name = secure_filename(receipt_file.filename.rsplit(".", 1)[0])[:30] or "receipt"
            receipt_filename = f"{uuid.uuid4().hex[:12]}_{safe_name}.{ext}"

        if errors:
            for err in errors:
                flash(err, "danger")
            upi_uri = (
                f"upi://pay?pa={quote(upi_id)}&pn={quote(payee_name)}"
                f"&am={final_total:.2f}&cu=INR&tn={quote('MiniMotors Order')}"
            )
            res_row_err = db.execute(
                "SELECT expires_at FROM stock_reservations WHERE user_id = ? ORDER BY expires_at ASC LIMIT 1",
                (user_id,),
            ).fetchone()
            if res_row_err:
                try:
                    res_exp_epoch = int(
                        datetime.strptime(res_row_err["expires_at"], "%Y-%m-%d %H:%M:%S UTC")
                        .replace(tzinfo=timezone.utc)
                        .timestamp()
                    )
                except ValueError:
                    res_exp_epoch = int((datetime.now(timezone.utc) + timedelta(seconds=RESERVATION_SECONDS)).timestamp())
            else:
                res_exp_epoch = int((datetime.now(timezone.utc) + timedelta(seconds=RESERVATION_SECONDS)).timestamp())
            return (
                render_template(
                    "checkout.html",
                    items=items,
                    subtotal=subtotal,
                    discount_amount=discount_amount,
                    applied_coupon=coupon_row,
                    delivery_method=delivery_method,
                    delivery_charge=delivery_charge,
                    total=final_total,
                    upi_id=upi_id,
                    payee_name=payee_name,
                    upi_uri=upi_uri,
                    qr_svg=generate_qr_svg(upi_uri),
                    idempotency_key=submitted_idem,
                    form_data=request.form,
                    reservation_expires_epoch=res_exp_epoch,
                    held_garage_items=held_garage_items,
                ),
                400,
            )

        saved_receipt_path = os.path.join(app.config["RECEIPT_UPLOAD_DIR"], receipt_filename)
        receipt_file.save(saved_receipt_path)

        now = utc_now_iso()
        order_code = f"HW-{uuid.uuid4().hex[:8].upper()}"

        try:
            db.execute("BEGIN IMMEDIATE")

            locked_existing = db.execute(
                "SELECT * FROM orders WHERE idempotency_key = ?", (submitted_idem,)
            ).fetchone()
            if locked_existing:
                db.execute("ROLLBACK")
                if saved_receipt_path and os.path.exists(saved_receipt_path):
                    os.remove(saved_receipt_path)
                if locked_existing["user_id"] != user_id:
                    abort(409, description="Idempotency key belongs to another user.")
                enriched = _enrich_order_for_view(db, locked_existing)
                save_cart_dict({})
                session.pop("applied_coupon_code", None)
                session["checkout_idempotency_key"] = str(uuid.uuid4())
                return render_template(
                    "order_confirm.html",
                    order=enriched,
                    order_items=enriched["line_items"],
                    idempotent_replay=True,
                )

            verified_items = []
            computed_subtotal = 0.0
            has_prebook = False
            has_standard = False

            for entry in items:
                pid = entry["product"]["id"]
                req_qty = entry["requested_qty"]
                res_row = db.execute(
                    "SELECT * FROM stock_reservations WHERE user_id = ? AND product_id = ?",
                    (user_id, pid),
                ).fetchone()
                if res_row and res_row["expires_at"] <= now:
                    db.execute("DELETE FROM stock_reservations WHERE user_id = ?", (user_id,))
                    db.execute("COMMIT")
                    if saved_receipt_path and os.path.exists(saved_receipt_path):
                        os.remove(saved_receipt_path)
                    flash(
                        "Your 5-minute payment timer expired and the transaction was cancelled. No inventory was modified.",
                        "warning",
                    )
                    return redirect(url_for("cart_view"))

                fresh_prod = db.execute(
                    "SELECT * FROM products WHERE id = ? AND is_active = 1", (pid,)
                ).fetchone()
                avail_now = (
                    available_stock_for_user(db, pid, fresh_prod["quantity"], user_id)
                    if fresh_prod
                    else 0
                )
                if not fresh_prod or avail_now < req_qty:
                    raise ValueError(
                        f"Insufficient stock or active reservation for {entry['product']['car_name']}. Please update your cart."
                    )
                rem_limit = remaining_customer_limit(db, fresh_prod, user_id)
                if rem_limit is not None and req_qty > rem_limit:
                    cap_val = int(fresh_prod["max_per_user"] or 0)
                    raise ValueError(
                        f"Purchase limit reached for {fresh_prod['car_name']}: max {cap_val} unit(s) per customer (you can buy {rem_limit} more)."
                    )
                cur = db.execute(
                    """
                    UPDATE products
                    SET quantity = quantity - ?, updated_at = ?
                    WHERE id = ? AND quantity >= ? AND is_active = 1
                    """,
                    (req_qty, now, pid, req_qty),
                )
                if cur.rowcount != 1:
                    raise ValueError(
                        f"Could not reserve stock for {entry['product']['car_name']}."
                    )
                pricing = compute_product_pricing(fresh_prod)
                if pricing["is_prebook"]:
                    has_prebook = True
                else:
                    has_standard = True

                unit_payable = pricing["payable_unit_price"]
                line_total = round(unit_payable * req_qty, 2)
                full_line_total = round(pricing["full_unit_price"] * req_qty, 2)
                balance_due = round(pricing["balance_unit"] * req_qty, 2)
                cost_unit = round(float(fresh_prod["cost_price"] or 0), 2)
                cost_line = round(cost_unit * req_qty, 2)
                computed_subtotal += line_total

                verified_items.append(
                    {
                        "product_id": pid,
                        "car_name": fresh_prod["car_name"],
                        "category": fresh_prod["category"],
                        "condition": fresh_prod["condition"],
                        "packaging_format": fresh_prod["packaging_format"] or "Standard",
                        "scale": fresh_prod["scale"] or "1:64",
                        "cost_unit_price": cost_unit,
                        "cost_line_total": cost_line,
                        "unit_price": unit_payable,
                        "quantity": req_qty,
                        "line_total": line_total,
                        "is_prebook": 1 if pricing["is_prebook"] else 0,
                        "full_unit_price": pricing["full_unit_price"],
                        "full_line_total": full_line_total,
                        "balance_due": balance_due,
                    }
                )

            computed_subtotal = round(computed_subtotal, 2)
            applied_code = ""
            applied_discount = 0.0
            if requested_coupon:
                c_locked = db.execute(
                    "SELECT * FROM coupons WHERE code = ?", (requested_coupon,)
                ).fetchone()
                if not c_locked or not c_locked["is_active"] or c_locked["used_count"] >= c_locked["max_uses"]:
                    raise ValueError(
                        f"Coupon {requested_coupon} has expired (maximum redemptions reached)."
                    )
                c_upd = db.execute(
                    """
                    UPDATE coupons
                    SET used_count = used_count + 1
                    WHERE id = ? AND is_active = 1 AND used_count < max_uses
                    """,
                    (c_locked["id"],),
                )
                if c_upd.rowcount != 1:
                    raise ValueError(f"Coupon {requested_coupon} has expired.")
                applied_code = c_locked["code"]
                applied_discount = _compute_coupon_discount(c_locked, computed_subtotal)

            computed_total = round(max(0.0, computed_subtotal - applied_discount) + delivery_charge, 2)
            order_type = "mixed" if (has_prebook and has_standard) else ("prebook" if has_prebook else "standard")
            combo_items = [] if delivery_method == "hold_in_garage" else get_user_held_garage_items(db, user_id)
            combined_with_garage = 1 if combo_items else 0

            order_cur = db.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, idempotency_key, order_type,
                    subtotal_amount, discount_amount, coupon_code, total_amount,
                    delivery_method, delivery_charge, combined_with_garage,
                    shipping_name, shipping_phone, shipping_address,
                    upi_id_used, transaction_ref, payment_app, payment_notes,
                    receipt_filename, status, courier_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending Verification', 'Delhivery app', ?)
                """,
                (
                    order_code,
                    user_id,
                    submitted_idem,
                    order_type,
                    computed_subtotal,
                    applied_discount,
                    applied_code,
                    computed_total,
                    delivery_method,
                    delivery_charge,
                    combined_with_garage,
                    shipping_name,
                    shipping_phone,
                    shipping_address,
                    upi_id,
                    transaction_ref,
                    payment_app,
                    payment_notes,
                    receipt_filename,
                    now,
                ),
            )
            order_id = order_cur.lastrowid
            for vi in verified_items:
                oi_cur = db.execute(
                    """
                    INSERT INTO order_items (
                        order_id, product_id, car_name, category, condition,
                        packaging_format, scale, cost_unit_price, cost_line_total,
                        unit_price, quantity, line_total,
                        is_prebook, full_unit_price, full_line_total, balance_due
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        vi["product_id"],
                        vi["car_name"],
                        vi["category"],
                        vi["condition"],
                        vi["packaging_format"],
                        vi["scale"],
                        vi["cost_unit_price"],
                        vi["cost_line_total"],
                        vi["unit_price"],
                        vi["quantity"],
                        vi["line_total"],
                        vi["is_prebook"],
                        vi["full_unit_price"],
                        vi["full_line_total"],
                        vi["balance_due"],
                    ),
                )
                if delivery_method == "hold_in_garage":
                    db.execute(
                        """
                        INSERT INTO garage_bag_items (
                            user_id, order_id, order_item_id, product_id, car_name, quantity, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'Held', ?)
                        """,
                        (user_id, order_id, oi_cur.lastrowid, vi["product_id"], vi["car_name"], vi["quantity"], now),
                    )

            if combo_items:
                combo_ids = [g["id"] for g in combo_items]
                placeholders = ",".join("?" for _ in combo_ids)
                db.execute(
                    f"UPDATE garage_bag_items SET status = 'Dispatch Requested', dispatch_order_id = ? WHERE id IN ({placeholders})",
                    [order_id] + combo_ids,
                )

            # Release 5-min exclusive lock after converting reservation into confirmed order
            db.execute("DELETE FROM stock_reservations WHERE user_id = ?", (user_id,))
            # Save shipping details onto profile if not yet stored
            db.execute(
                """
                UPDATE users
                SET phone = CASE WHEN phone = '' THEN ? ELSE phone END,
                    address = CASE WHEN address = '' THEN ? ELSE address END
                WHERE id = ?
                """,
                (shipping_phone, shipping_address, user_id),
            )
            db.execute("COMMIT")
        except ValueError as stock_err:
            db.execute("ROLLBACK")
            if saved_receipt_path and os.path.exists(saved_receipt_path):
                os.remove(saved_receipt_path)
            session.pop("applied_coupon_code", None)
            flash(str(stock_err), "danger")
            return redirect(url_for("checkout" if "Coupon" in str(stock_err) else "cart_view"))
        except Exception:
            db.execute("ROLLBACK")
            if saved_receipt_path and os.path.exists(saved_receipt_path):
                os.remove(saved_receipt_path)
            raise

        created_row = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        created_order = _enrich_order_for_view(db, created_row)
        created_items = created_order["line_items"]
        buyer_row = dict(
            db.execute("SELECT id, name, email FROM users WHERE id = ?", (user_id,)).fetchone()
        )

        notify_admin_new_order(
            db,
            order=created_order,
            items=created_items,
            buyer=buyer_row,
            receipt_full_path=saved_receipt_path,
            combo_garage_items=combo_items,
        )

        save_cart_dict({})
        session.pop("applied_coupon_code", None)
        session.pop("checkout_expires_at", None)
        session["checkout_idempotency_key"] = str(uuid.uuid4())
        flash(
            "Payment details & screenshot submitted! Admin has been notified and will email your confirmation.",
            "success",
        )
        return render_template(
            "order_confirm.html",
            order=created_order,
            order_items=created_items,
            idempotent_replay=False,
        )

    def _enrich_order_for_view(db: sqlite3.Connection, order_row: sqlite3.Row) -> dict:
        o = dict(order_row)
        rows = db.execute(
            """
            SELECT oi.*, COALESCE(p.prebook_in_stock, 0) AS product_in_stock,
                   COALESCE(p.is_prebook, 0) AS product_is_prebook
            FROM order_items oi
            LEFT JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id = ?
            """,
            (o["id"],),
        ).fetchall()
        items = [dict(r) for r in rows]
        o["line_items"] = items

        d_charge = round(float(o.get("delivery_charge") or 0.0), 2)
        advance_paid = round(max(0.0, float(o["total_amount"]) - d_charge), 2)
        full_total = round(
            sum(float(i["full_line_total"] or i["line_total"]) for i in items), 2
        )
        total_balance_due = round(sum(float(i["balance_due"] or 0) for i in items), 2)
        balance_paid = round(float(o.get("balance_paid") or 0), 2)
        balance_status = o.get("balance_status") or ""

        if balance_status == "Approved":
            balance_remaining = 0.0
        else:
            balance_remaining = round(max(0.0, total_balance_due - balance_paid), 2)

        balance_requested = bool(
            total_balance_due > 0
            and o["status"] not in ("Rejected", "Cancelled")
            and any(
                (i.get("product_in_stock") == 1 or bool(i.get("balance_reminder_sent_at")))
                for i in items
            )
        )

        o["advance_paid"] = advance_paid
        o["full_order_total"] = full_total
        o["total_balance_due"] = total_balance_due
        o["balance_paid_amount"] = balance_paid
        o["balance_remaining"] = balance_remaining
        o["balance_payment_requested"] = balance_requested
        o["total_paid_so_far"] = round(advance_paid + balance_paid, 2)
        o["grand_paid_so_far"] = round(float(o["total_amount"]) + balance_paid, 2)
        d_method = o.get("delivery_method") or "within_bangalore"
        o["delivery_label"] = DELIVERY_OPTIONS.get(d_method, {}).get("label", d_method)
        o["delivery_charge"] = d_charge
        o["combo_garage_items"] = [
            dict(g)
            for g in db.execute(
                """
                SELECT g.*, orig.order_code AS orig_order_code
                FROM garage_bag_items g
                JOIN orders orig ON orig.id = g.order_id
                WHERE g.dispatch_order_id = ?
                ORDER BY g.id ASC
                """,
                (o["id"],),
            ).fetchall()
        ]
        return o

    @app.route("/orders")
    @buyer_required
    def buyer_orders():
        db = get_db()
        rows = db.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC",
            (session["user_id"],),
        ).fetchall()
        orders = [_enrich_order_for_view(db, row) for row in rows]
        held_garage_items = [
            dict(r)
            for r in db.execute(
                """
                SELECT g.*, o.order_code, o.status AS order_status
                FROM garage_bag_items g
                JOIN orders o ON o.id = g.order_id
                WHERE g.user_id = ? AND g.status IN ('Held', 'Dispatch Requested')
                      AND o.status NOT IN ('Rejected', 'Cancelled')
                ORDER BY g.id ASC
                """,
                (session["user_id"],),
            ).fetchall()
        ]
        return render_template("orders.html", orders=orders, held_garage_items=held_garage_items)

    @app.route("/orders/<order_code>")
    @buyer_required
    def buyer_order_detail(order_code: str):
        db = get_db()
        row = db.execute(
            "SELECT * FROM orders WHERE order_code = ? AND user_id = ?",
            (order_code, session["user_id"]),
        ).fetchone()
        if not row:
            abort(404)
        order = _enrich_order_for_view(db, row)
        settings = get_settings(db)
        upi_id = settings.get("upi_id", "hotwheelsvault@okaxis")
        payee_name = settings.get("payee_name", "HotWheels Diecast Vault")
        balance_upi_uri = ""
        balance_qr_svg = ""
        if order["balance_payment_requested"] and order["balance_remaining"] > 0:
            balance_upi_uri = (
                f"upi://pay?pa={quote(upi_id)}&pn={quote(payee_name)}"
                f"&am={order['balance_remaining']:.2f}&cu=INR&tn={quote('Balance ' + order['order_code'])}"
            )
            balance_qr_svg = generate_qr_svg(balance_upi_uri)

        return render_template(
            "order_confirm.html",
            order=order,
            order_items=order["line_items"],
            idempotent_replay=False,
            balance_upi_id=upi_id,
            balance_payee_name=payee_name,
            balance_upi_uri=balance_upi_uri,
            balance_qr_svg=balance_qr_svg,
        )

    @app.route("/orders/<order_code>/pay-balance", methods=["POST"])
    @buyer_required
    def buyer_pay_balance(order_code: str):
        db = get_db()
        user_id = session["user_id"]
        row = db.execute(
            "SELECT * FROM orders WHERE order_code = ? AND user_id = ?",
            (order_code, user_id),
        ).fetchone()
        if not row:
            abort(404)

        order = _enrich_order_for_view(db, row)
        if not order["balance_payment_requested"] or order["balance_remaining"] <= 0:
            flash("No remaining balance is currently due for this order.", "warning")
            return redirect(url_for("buyer_order_detail", order_code=order_code))

        if order.get("balance_status") in ("Pending Verification", "Approved"):
            flash("Balance payment has already been submitted for this order.", "info")
            return redirect(url_for("buyer_order_detail", order_code=order_code))

        transaction_ref = request.form.get("balance_transaction_ref", "").strip()
        payment_app = request.form.get("balance_payment_app", "").strip()
        receipt_file = request.files.get("balance_receipt_file")

        errors = []
        if len(transaction_ref) < 4:
            errors.append("Please enter a valid UPI Transaction ID / UTR for the balance payment.")
        if not payment_app:
            errors.append("Please select the UPI app used.")
        if not receipt_file or not receipt_file.filename:
            errors.append("Payment screenshot / proof (SS) is required for the balance payment.")
        elif not allowed_file(receipt_file.filename, ALLOWED_RECEIPT_EXTS):
            errors.append("Screenshot must be PNG, JPG, JPEG, WEBP, or PDF.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return redirect(url_for("buyer_order_detail", order_code=order_code))

        ext = receipt_file.filename.rsplit(".", 1)[1].lower()
        safe_name = secure_filename(receipt_file.filename.rsplit(".", 1)[0])[:30] or "balance"
        receipt_filename = f"bal_{uuid.uuid4().hex[:10]}_{safe_name}.{ext}"
        saved_path = os.path.join(app.config["RECEIPT_UPLOAD_DIR"], receipt_filename)
        receipt_file.save(saved_path)

        now = utc_now_iso()
        amount_paid = order["balance_remaining"]
        db.execute(
            """
            UPDATE orders
            SET balance_paid = ?, balance_transaction_ref = ?, balance_payment_app = ?,
                balance_receipt_filename = ?, balance_status = 'Pending Verification',
                balance_paid_at = ?
            WHERE id = ?
            """,
            (amount_paid, transaction_ref, payment_app, receipt_filename, now, order["id"]),
        )

        buyer_row = db.execute("SELECT name, email FROM users WHERE id = ?", (user_id,)).fetchone()
        admin_alert_email = get_settings(db).get("admin_notify_email", "").strip() or DEFAULT_ADMIN_GMAIL
        send_and_log_email(
            db,
            recipient=admin_alert_email,
            subject=f"[HotWheels Vault] Pre-Book Balance Payment Received - {order['order_code']}",
            body=(
                f"Customer {buyer_row['name']} ({buyer_row['email']}) submitted the remaining balance for pre-book order {order['order_code']}.\n\n"
                f"Advance Paid Earlier: INR {order['advance_paid']:.2f}\n"
                f"Remaining Balance Paid Now: INR {amount_paid:.2f}\n"
                f"Full Order Total: INR {order['full_order_total']:.2f}\n"
                f"Balance UTR: {transaction_ref}\n"
                f"UPI App: {payment_app}\n"
                f"Screenshot: {receipt_filename}\n"
            ),
            attachment_path=saved_path,
        )
        flash(
            f"Remaining balance of ₹{amount_paid:.2f} submitted! Seller will verify your screenshot.",
            "success",
        )
        return redirect(url_for("buyer_order_detail", order_code=order_code))

    @app.route("/orders/<order_code>/resubmit", methods=["POST"])
    @buyer_required
    def buyer_resubmit_order(order_code: str):
        db = get_db()
        user_id = session["user_id"]
        order = db.execute(
            "SELECT * FROM orders WHERE order_code = ? AND user_id = ?",
            (order_code, user_id),
        ).fetchone()
        if not order:
            abort(404)

        if order["status"] != "Rejected":
            flash(
                "Only Rejected orders can be resubmitted. Cancelled or Approved orders cannot be changed.",
                "danger",
            )
            return redirect(url_for("buyer_order_detail", order_code=order_code))

        transaction_ref = request.form.get("transaction_ref", "").strip()
        payment_app = request.form.get("payment_app", "").strip()
        payment_notes = request.form.get("payment_notes", "").strip()
        receipt_file = request.files.get("receipt_file")

        errors = []
        if len(transaction_ref) < 4:
            errors.append("Please enter a valid UPI Transaction ID / UTR reference number.")
        if not payment_app:
            errors.append("Please select the UPI app used.")
        if not receipt_file or not receipt_file.filename:
            errors.append("A new payment screenshot / proof (SS) is required to resubmit.")
        elif not allowed_file(receipt_file.filename, ALLOWED_RECEIPT_EXTS):
            errors.append("Screenshot must be PNG, JPG, JPEG, WEBP, or PDF.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return redirect(url_for("buyer_order_detail", order_code=order_code))

        ext = receipt_file.filename.rsplit(".", 1)[1].lower()
        safe_name = secure_filename(receipt_file.filename.rsplit(".", 1)[0])[:30] or "receipt"
        receipt_filename = f"{uuid.uuid4().hex[:12]}_{safe_name}.{ext}"
        saved_receipt_path = os.path.join(app.config["RECEIPT_UPLOAD_DIR"], receipt_filename)
        receipt_file.save(saved_receipt_path)

        now = utc_now_iso()
        try:
            db.execute("BEGIN IMMEDIATE")
            fresh_order = db.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order["id"], user_id),
            ).fetchone()
            if not fresh_order or fresh_order["status"] != "Rejected":
                raise ValueError("Order is no longer in Rejected state.")

            items = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM order_items WHERE order_id = ?", (order["id"],)
                ).fetchall()
            ]
            # Re-reserve stock for the resubmitted order
            for item in items:
                cur = db.execute(
                    "UPDATE products SET quantity = quantity - ?, updated_at = ? WHERE id = ? AND quantity >= ? AND is_active = 1",
                    (item["quantity"], now, item["product_id"], item["quantity"]),
                )
                if cur.rowcount != 1:
                    raise ValueError(
                        f"Insufficient stock to resubmit order for {item['car_name']}."
                    )

            db.execute(
                """
                UPDATE orders
                SET transaction_ref = ?, payment_app = ?, payment_notes = ?,
                    receipt_filename = ?, status = 'Pending Verification',
                    rejection_reason = '', decision_at = ''
                WHERE id = ?
                """,
                (
                    transaction_ref,
                    payment_app,
                    payment_notes,
                    receipt_filename,
                    order["id"],
                ),
            )
            db.execute("COMMIT")
        except ValueError as err:
            db.execute("ROLLBACK")
            if os.path.exists(saved_receipt_path):
                os.remove(saved_receipt_path)
            flash(str(err), "danger")
            return redirect(url_for("buyer_order_detail", order_code=order_code))
        except Exception:
            db.execute("ROLLBACK")
            if os.path.exists(saved_receipt_path):
                os.remove(saved_receipt_path)
            raise

        updated_order = dict(db.execute("SELECT * FROM orders WHERE id = ?", (order["id"],)).fetchone())
        buyer_row = dict(db.execute("SELECT id, name, email FROM users WHERE id = ?", (user_id,)).fetchone())
        notify_admin_new_order(
            db,
            order=updated_order,
            items=items,
            buyer=buyer_row,
            receipt_full_path=saved_receipt_path,
        )
        flash("Updated payment details & screenshot resubmitted for seller verification!", "success")
        return redirect(url_for("buyer_order_detail", order_code=order_code))

    @app.route("/static/uploads/products/<path:filename>")
    def serve_product_media(filename: str):
        return send_from_directory(app.config["PRODUCT_UPLOAD_DIR"], filename)

    @app.route("/uploads/receipts/<path:filename>")
    def serve_receipt(filename: str):
        role = session.get("role")
        if role not in ("admin", "buyer"):
            abort(403)
        db = get_db()
        if role == "buyer":
            owned = db.execute(
                "SELECT id FROM orders WHERE (receipt_filename = ? OR balance_receipt_filename = ?) AND user_id = ?",
                (filename, filename, session.get("user_id")),
            ).fetchone()
            if not owned:
                abort(403)
        return send_from_directory(app.config["RECEIPT_UPLOAD_DIR"], filename)

    # ------------------------------------------------------------------
    # Admin / Seller Multi-Page Panel
    # ------------------------------------------------------------------
    def _admin_stats(db: sqlite3.Connection) -> dict:
        prods = db.execute("SELECT quantity, is_prebook FROM products WHERE is_active = 1").fetchall()
        total_units = sum(int(p["quantity"]) for p in prods)
        low_or_out = sum(1 for p in prods if int(p["quantity"]) <= 3)
        prebook_cnt = sum(1 for p in prods if int(p["is_prebook"]) == 1)
        total_users = db.execute("SELECT COUNT(*) AS c FROM users WHERE is_deleted = 0").fetchone()["c"]
        pending_deletions = db.execute(
            "SELECT COUNT(*) AS c FROM users WHERE is_deleted = 0 AND deletion_status = 'Pending'"
        ).fetchone()["c"]
        garage_bag_count = db.execute(
            """
            SELECT COALESCE(SUM(g.quantity), 0) AS c
            FROM garage_bag_items g
            JOIN orders o ON o.id = g.order_id
            WHERE g.status IN ('Held', 'Dispatch Requested') AND o.status NOT IN ('Rejected', 'Cancelled')
            """
        ).fetchone()["c"]
        orders = db.execute(
            "SELECT id, status, discount_amount, total_amount, delivery_charge, balance_paid, balance_status FROM orders"
        ).fetchall()
        pending_orders = sum(1 for o in orders if o["status"] == "Pending Verification")
        active_coupons = db.execute(
            "SELECT COUNT(*) AS c FROM coupons WHERE is_active = 1 AND used_count < max_uses"
        ).fetchone()["c"]

        total_revenue = 0.0
        total_cost = 0.0
        for o in orders:
            if o["status"] in ("Cancelled", "Rejected"):
                continue
            product_init = max(0.0, float(o["total_amount"]) - float(o["delivery_charge"] or 0.0))
            collected = product_init + (
                float(o["balance_paid"] or 0) if o["balance_status"] != "Rejected" else 0.0
            )
            total_revenue += collected
            oi_agg = db.execute(
                """
                SELECT COALESCE(SUM(cost_line_total), 0) AS c_sum,
                       COALESCE(SUM(CASE WHEN full_line_total > 0 THEN full_line_total ELSE line_total END), 0) AS f_sum
                FROM order_items WHERE order_id = ?
                """,
                (o["id"],),
            ).fetchone()
            order_cost = float(oi_agg["c_sum"] or 0)
            net_full_val = max(0.0, float(oi_agg["f_sum"] or 0) - float(o["discount_amount"] or 0))
            if order_cost > 0:
                if net_full_val > 0:
                    ratio = min(1.0, collected / net_full_val)
                    total_cost += order_cost * ratio
                else:
                    total_cost += order_cost

        total_revenue = round(total_revenue, 2)
        total_cost = round(total_cost, 2)
        total_profit = round(total_revenue - total_cost, 2)
        return {
            "total_products": len(prods),
            "total_units": total_units,
            "low_or_out": low_or_out,
            "prebook_count": prebook_cnt,
            "total_users": total_users,
            "pending_deletions": pending_deletions,
            "garage_bag_count": int(garage_bag_count or 0),
            "total_orders": len(orders),
            "pending_orders": pending_orders,
            "active_coupons": active_coupons,
            "total_revenue": total_revenue,
            "total_cost": total_cost,
            "total_profit": total_profit,
        }

    def _all_categories(db: sqlite3.Connection) -> list[str]:
        db_cats = [
            r["category"]
            for r in db.execute("SELECT DISTINCT category FROM products ORDER BY category").fetchall()
        ]
        return list(dict.fromkeys(DEFAULT_CATEGORIES + db_cats))

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        db = get_db()
        settings = get_settings(db)
        resend_ready = bool(
            (settings.get("resend_api_key") or os.environ.get("RESEND_API_KEY") or "").strip()
        )
        return render_template(
            "admin/dashboard.html",
            stats=_admin_stats(db),
            settings=settings,
            admin_gmail=settings.get("admin_notify_email") or DEFAULT_ADMIN_GMAIL,
            resend_from=settings.get("resend_from_email") or DEFAULT_RESEND_FROM,
            resend_ready=resend_ready,
        )

    @app.route("/admin/add-car")
    @admin_required
    def admin_add_car():
        db = get_db()
        mode = request.args.get("mode", "single").strip().lower()
        if mode not in ("single", "bulk"):
            mode = "single"
        return render_template(
            "admin/add_car.html",
            stats=_admin_stats(db),
            mode=mode,
            categories=_all_categories(db),
            conditions=CAR_CONDITIONS,
            packaging_formats=PACKAGING_FORMATS,
            car_scales=CAR_SCALES,
            max_images=MAX_PRODUCT_IMAGES,
            max_videos=MAX_PRODUCT_VIDEOS,
        )

    @app.route("/admin/payment")
    @admin_required
    def admin_payment_settings():
        db = get_db()
        settings = get_settings(db)
        resend_ready = bool(
            (settings.get("resend_api_key") or os.environ.get("RESEND_API_KEY") or "").strip()
        )
        return render_template(
            "admin/payment.html",
            stats=_admin_stats(db),
            settings=settings,
            admin_gmail=settings.get("admin_notify_email") or DEFAULT_ADMIN_GMAIL,
            resend_from=settings.get("resend_from_email") or DEFAULT_RESEND_FROM,
            resend_ready=resend_ready,
        )

    def _generate_random_coupon_code(db: sqlite3.Connection, length: int = 6) -> str:
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(25):
            suffix = "".join(secrets.choice(alphabet) for _ in range(length))
            candidate = f"HW-{suffix}"
            exists = db.execute("SELECT id FROM coupons WHERE code = ?", (candidate,)).fetchone()
            if not exists:
                return candidate
        return f"HW-{uuid.uuid4().hex[:6].upper()}"

    @app.route("/admin/coupons")
    @admin_required
    def admin_coupons():
        db = get_db()
        coupons = [
            dict(c)
            for c in db.execute("SELECT * FROM coupons ORDER BY id DESC").fetchall()
        ]
        return render_template(
            "admin/coupons.html",
            stats=_admin_stats(db),
            coupons=coupons,
        )

    @app.route("/admin/coupons/create", methods=["POST"])
    @admin_required
    def admin_create_coupon():
        db = get_db()
        discount_type = request.form.get("discount_type", "fixed").strip().lower()
        if discount_type not in ("fixed", "percent"):
            flash("Discount type must be fixed amount (₹) or percentage (%).", "danger")
            return redirect(url_for("admin_coupons"))

        try:
            discount_value = round(float(request.form.get("discount_value", "0")), 2)
            max_uses = int(request.form.get("max_uses", "1"))
        except ValueError:
            flash("Discount value and number of coupons must be valid numbers.", "danger")
            return redirect(url_for("admin_coupons"))

        if discount_value <= 0:
            flash("Discount value must be greater than 0.", "danger")
            return redirect(url_for("admin_coupons"))
        if discount_type == "percent" and discount_value > 100:
            flash("Percentage discount cannot exceed 100%.", "danger")
            return redirect(url_for("admin_coupons"))
        if max_uses <= 0:
            flash("Number of coupons (max uses) must be at least 1.", "danger")
            return redirect(url_for("admin_coupons"))

        code = _generate_random_coupon_code(db)
        db.execute(
            """
            INSERT INTO coupons (code, discount_type, discount_value, max_uses, used_count, is_active, created_at)
            VALUES (?, ?, ?, ?, 0, 1, ?)
            """,
            (code, discount_type, discount_value, max_uses, utc_now_iso()),
        )
        desc = f"{discount_value:.0f}%" if discount_type == "percent" else f"₹{discount_value:.2f}"
        flash(f"Created random coupon {code} ({desc} off, valid for first {max_uses} customers)!", "success")
        return redirect(url_for("admin_coupons"))

    @app.route("/admin/coupons/<int:coupon_id>/toggle", methods=["POST"])
    @admin_required
    def admin_toggle_coupon(coupon_id: int):
        db = get_db()
        row = db.execute("SELECT id, code, is_active FROM coupons WHERE id = ?", (coupon_id,)).fetchone()
        if not row:
            abort(404)
        new_state = 0 if row["is_active"] else 1
        db.execute("UPDATE coupons SET is_active = ? WHERE id = ?", (new_state, coupon_id))
        flash(
            f"Coupon {row['code']} {'activated' if new_state else 'deactivated'}.",
            "info",
        )
        return redirect(url_for("admin_coupons"))

    @app.route("/admin/coupons/<int:coupon_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_coupon(coupon_id: int):
        db = get_db()
        row = db.execute("SELECT id, code FROM coupons WHERE id = ?", (coupon_id,)).fetchone()
        if not row:
            abort(404)
        db.execute("DELETE FROM coupons WHERE id = ?", (coupon_id,))
        flash(f"Deleted coupon {row['code']}.", "warning")
        return redirect(url_for("admin_coupons"))

    @app.route("/admin/transactions")
    @admin_required
    def admin_transactions():
        db = get_db()
        status_filter = request.args.get("status", "All").strip()
        q = request.args.get("q", "").strip()
        days_filter = request.args.get("days", "all").strip().lower()
        if days_filter not in ("all", "1", "7", "30", "90"):
            days_filter = "all"

        query = """
            SELECT o.*, u.name AS buyer_name, u.email AS buyer_email
            FROM orders o
            JOIN users u ON u.id = o.user_id
            WHERE 1 = 1
        """
        params: list = []
        if status_filter and status_filter != "All":
            query += " AND o.status = ?"
            params.append(status_filter)

        if days_filter in ("1", "7", "30", "90"):
            cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days_filter))).strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
            query += " AND o.created_at >= ?"
            params.append(cutoff)

        if q:
            like_q = f"%{q.lower()}%"
            raw_pid = q.lstrip("#").strip()
            if raw_pid.isdigit():
                query += """
                    AND (
                        LOWER(u.name) LIKE ?
                        OR LOWER(o.shipping_name) LIKE ?
                        OR LOWER(u.email) LIKE ?
                        OR LOWER(o.order_code) LIKE ?
                        OR EXISTS (
                            SELECT 1 FROM order_items oi
                            WHERE oi.order_id = o.id AND (oi.product_id = ? OR LOWER(oi.car_name) LIKE ?)
                        )
                    )
                """
                params.extend([like_q, like_q, like_q, like_q, int(raw_pid), like_q])
            else:
                query += """
                    AND (
                        LOWER(u.name) LIKE ?
                        OR LOWER(o.shipping_name) LIKE ?
                        OR LOWER(u.email) LIKE ?
                        OR LOWER(o.order_code) LIKE ?
                        OR EXISTS (
                            SELECT 1 FROM order_items oi
                            WHERE oi.order_id = o.id AND LOWER(oi.car_name) LIKE ?
                        )
                    )
                """
                params.extend([like_q, like_q, like_q, like_q, like_q])

        query += " ORDER BY o.id DESC"

        orders = [_enrich_order_for_view(db, row) for row in db.execute(query, params).fetchall()]

        return render_template(
            "admin/transactions.html",
            stats=_admin_stats(db),
            orders=orders,
            order_statuses=ORDER_STATUSES,
            status_filter=status_filter,
            filters={"q": q, "status": status_filter, "days": days_filter},
        )

    @app.route("/admin/prebookings")
    @admin_required
    def admin_prebookings():
        db = get_db()
        prebook_products = []
        for row in db.execute(
            "SELECT * FROM products WHERE is_active = 1 AND (is_prebook = 1 OR prebook_in_stock = 1) ORDER BY id DESC"
        ).fetchall():
            p = dict(row)
            p["availability"] = get_availability(p["quantity"])
            p["pricing"] = compute_product_pricing(row)
            p["bookers"] = [
                dict(b)
                for b in db.execute(
                    """
                    SELECT oi.id AS order_item_id, oi.quantity, oi.line_total AS advance_paid,
                           oi.full_line_total, oi.balance_due, oi.balance_reminder_sent_at,
                           o.id AS order_id, o.order_code, o.status AS order_status,
                           o.balance_paid, o.balance_status, o.balance_transaction_ref,
                           o.transaction_ref, u.name AS buyer_name, u.email AS buyer_email
                    FROM order_items oi
                    JOIN orders o ON o.id = oi.order_id
                    JOIN users u ON u.id = o.user_id
                    WHERE oi.product_id = ? AND oi.is_prebook = 1
                          AND o.status NOT IN ('Rejected', 'Cancelled')
                    ORDER BY o.id DESC
                    """,
                    (p["id"],),
                ).fetchall()
            ]
            prebook_products.append(p)

        return render_template(
            "admin/prebookings.html",
            stats=_admin_stats(db),
            prebook_products=prebook_products,
        )

    @app.route("/admin/inventory")
    @admin_required
    def admin_inventory():
        db = get_db()
        q = request.args.get("q", "").strip()
        availability_filter = request.args.get("availability", "all").strip().lower()
        category = request.args.get("category", "All").strip()
        listing_type = request.args.get("type", "all").strip().lower()

        query = "SELECT * FROM products WHERE is_active = 1"
        params: list = []
        if q:
            like_q = f"%{q}%"
            query += " AND (car_name LIKE ? OR category LIKE ? OR series LIKE ? OR color LIKE ?)"
            params.extend([like_q, like_q, like_q, like_q])
        if category and category != "All":
            query += " AND category = ?"
            params.append(category)
        if listing_type == "prebook":
            query += " AND is_prebook = 1"
        elif listing_type == "standard":
            query += " AND is_prebook = 0"
        if availability_filter == "high":
            query += " AND quantity >= 10"
        elif availability_filter == "limited":
            query += " AND quantity >= 4 AND quantity <= 9"
        elif availability_filter == "low":
            query += " AND quantity >= 1 AND quantity <= 3"
        elif availability_filter == "out":
            query += " AND quantity = 0"
        query += " ORDER BY quantity ASC, id DESC"

        groups = {
            "low": {"title": "Low Stock (1–3 left)", "tier": "low", "items": [], "open": True},
            "out": {"title": "Out of Stock (0 left)", "tier": "out", "items": [], "open": True},
            "limited": {"title": "Limited Stock (4–9 left)", "tier": "limited", "items": [], "open": False},
            "high": {"title": "High Stock (10+ left)", "tier": "high", "items": [], "open": False},
        }
        has_active_filter = bool(
            q or availability_filter != "all" or category != "All" or listing_type != "all"
        )

        filtered_products = []
        for row in db.execute(query, params).fetchall():
            p = dict(row)
            p["availability"] = get_availability(p["quantity"])
            p["pricing"] = compute_product_pricing(row)
            imgs, vids = fetch_product_media(db, p["id"])
            p["photo_count"] = len(imgs)
            p["video_count"] = len(vids)
            filtered_products.append(p)
            tier = p["availability"]["tier"]
            if tier in groups:
                if has_active_filter:
                    groups[tier]["open"] = True
                groups[tier]["items"].append(p)

        return render_template(
            "admin/inventory.html",
            stats=_admin_stats(db),
            products=filtered_products,
            groups=groups,
            categories=_all_categories(db),
            filters={
                "q": q,
                "availability": availability_filter,
                "category": category,
                "type": listing_type,
            },
            has_active_filter=has_active_filter,
        )

    @app.route("/admin/revenue")
    @admin_required
    def admin_revenue():
        db = get_db()
        selected_month = request.args.get("month", "all").strip()
        rows = db.execute(
            """
            SELECT o.*, u.name AS buyer_name, u.email AS buyer_email
            FROM orders o
            JOIN users u ON u.id = o.user_id
            WHERE o.status NOT IN ('Cancelled', 'Rejected')
            ORDER BY o.id DESC
            """
        ).fetchall()

        ledger = []
        monthly_map: dict[str, dict] = {}

        def _ensure_month(ym: str) -> dict:
            if ym not in monthly_map:
                monthly_map[ym] = {
                    "month": ym,
                    "standard_total": 0.0,
                    "advance_total": 0.0,
                    "balance_total": 0.0,
                    "total": 0.0,
                    "cost_total": 0.0,
                    "profit_total": 0.0,
                    "payments_count": 0,
                }
            return monthly_map[ym]

        for row in rows:
            oi_agg = db.execute(
                """
                SELECT COALESCE(SUM(cost_line_total), 0) AS c_sum,
                       COALESCE(SUM(CASE WHEN full_line_total > 0 THEN full_line_total ELSE line_total END), 0) AS f_sum
                FROM order_items WHERE order_id = ?
                """,
                (row["id"],),
            ).fetchone()
            order_cost = float(oi_agg["c_sum"] or 0)
            full_val = max(0.0, float(oi_agg["f_sum"] or 0) - float(row["discount_amount"] or 0))

            def _calc_cost_share(amt: float) -> float:
                if order_cost <= 0:
                    return 0.0
                if full_val > 0:
                    return round(order_cost * min(1.0, amt / full_val), 2)
                return round(order_cost, 2)

            init_month = (row["created_at"] or "")[:7] or "Unknown"
            init_amt = round(max(0.0, float(row["total_amount"]) - float(row["delivery_charge"] or 0.0)), 2)
            init_cost = _calc_cost_share(init_amt)
            init_profit = round(init_amt - init_cost, 2)
            is_pb = row["order_type"] in ("prebook", "mixed")
            kind = "Pre-Book Advance" if is_pb else "Standard Order"

            m_entry = _ensure_month(init_month)
            if is_pb:
                m_entry["advance_total"] = round(m_entry["advance_total"] + init_amt, 2)
            else:
                m_entry["standard_total"] = round(m_entry["standard_total"] + init_amt, 2)
            m_entry["total"] = round(m_entry["total"] + init_amt, 2)
            m_entry["cost_total"] = round(m_entry["cost_total"] + init_cost, 2)
            m_entry["profit_total"] = round(m_entry["profit_total"] + init_profit, 2)
            m_entry["payments_count"] += 1

            ledger.append(
                {
                    "month": init_month,
                    "paid_at": row["created_at"],
                    "order_code": row["order_code"],
                    "buyer_name": row["buyer_name"],
                    "buyer_email": row["buyer_email"],
                    "payment_kind": kind,
                    "utr": row["transaction_ref"],
                    "status": row["status"],
                    "amount": init_amt,
                    "cost": init_cost,
                    "profit": init_profit,
                }
            )

            bal_amt = round(float(row["balance_paid"] or 0), 2)
            if bal_amt > 0 and row["balance_status"] != "Rejected":
                bal_month = (row["balance_paid_at"] or row["created_at"] or "")[:7] or init_month
                bal_cost = _calc_cost_share(bal_amt)
                bal_profit = round(bal_amt - bal_cost, 2)
                b_entry = _ensure_month(bal_month)
                b_entry["balance_total"] = round(b_entry["balance_total"] + bal_amt, 2)
                b_entry["total"] = round(b_entry["total"] + bal_amt, 2)
                b_entry["cost_total"] = round(b_entry["cost_total"] + bal_cost, 2)
                b_entry["profit_total"] = round(b_entry["profit_total"] + bal_profit, 2)
                b_entry["payments_count"] += 1

                ledger.append(
                    {
                        "month": bal_month,
                        "paid_at": row["balance_paid_at"] or row["created_at"],
                        "order_code": row["order_code"],
                        "buyer_name": row["buyer_name"],
                        "buyer_email": row["buyer_email"],
                        "payment_kind": "Pre-Book Balance",
                        "utr": row["balance_transaction_ref"],
                        "status": row["balance_status"] or "Submitted",
                        "amount": bal_amt,
                        "cost": bal_cost,
                        "profit": bal_profit,
                    }
                )

        available_months = sorted(monthly_map.keys(), reverse=True)
        monthly_summary = [monthly_map[m] for m in available_months]

        if selected_month and selected_month != "all":
            filtered_ledger = [e for e in ledger if e["month"] == selected_month]
        else:
            selected_month = "all"
            filtered_ledger = ledger

        filtered_ledger.sort(key=lambda x: x["paid_at"], reverse=True)

        summary = {
            "total": round(sum(e["amount"] for e in filtered_ledger), 2),
            "cost": round(sum(e["cost"] for e in filtered_ledger), 2),
            "profit": round(sum(e["profit"] for e in filtered_ledger), 2),
            "standard": round(sum(e["amount"] for e in filtered_ledger if e["payment_kind"] == "Standard Order"), 2),
            "advance": round(sum(e["amount"] for e in filtered_ledger if e["payment_kind"] == "Pre-Book Advance"), 2),
            "balance": round(sum(e["amount"] for e in filtered_ledger if e["payment_kind"] == "Pre-Book Balance"), 2),
            "count": len(filtered_ledger),
        }

        return render_template(
            "admin/revenue.html",
            stats=_admin_stats(db),
            selected_month=selected_month,
            available_months=available_months,
            monthly_summary=monthly_summary,
            ledger=filtered_ledger,
            summary=summary,
        )

    @app.route("/admin/users")
    @admin_required
    def admin_users():
        db = get_db()
        q = request.args.get("q", "").strip()
        sort = request.args.get("sort", "spent_desc").strip().lower()
        if sort not in ("spent_desc", "orders_desc", "newest"):
            sort = "spent_desc"

        sql = """
            SELECT u.id, u.name, u.email, u.phone, u.whatsapp, u.address,
                   u.is_vip, u.deletion_status, u.deletion_reason, u.deletion_requested_at, u.created_at,
                   COUNT(o.id) AS order_count,
                   COALESCE(SUM(
                       CASE WHEN o.status NOT IN ('Cancelled', 'Rejected')
                       THEN o.total_amount + (CASE WHEN o.balance_status != 'Rejected' THEN COALESCE(o.balance_paid, 0) ELSE 0 END)
                       ELSE 0 END
                   ), 0) AS total_spent
            FROM users u
            LEFT JOIN orders o ON o.user_id = u.id
            WHERE u.is_deleted = 0
        """
        params: list = []
        if q:
            like_q = f"%{q.lower()}%"
            sql += " AND (LOWER(u.email) LIKE ? OR LOWER(u.canonical_email) LIKE ? OR LOWER(u.name) LIKE ?)"
            params.extend([like_q, like_q, like_q])

        order_clause_map = {
            "spent_desc": "total_spent DESC, order_count DESC, u.id DESC",
            "orders_desc": "order_count DESC, total_spent DESC, u.id DESC",
            "newest": "u.id DESC",
        }
        sql += f" GROUP BY u.id ORDER BY {order_clause_map[sort]}"

        users = [dict(r) for r in db.execute(sql, params).fetchall()]
        pending_deletions = [u for u in users if u.get("deletion_status") == "Pending"]
        return render_template(
            "admin/users.html",
            stats=_admin_stats(db),
            users=users,
            pending_deletions=pending_deletions,
            filters={"q": q, "sort": sort},
        )

    @app.route("/admin/settings")
    @admin_required
    def admin_settings():
        db = get_db()
        settings = get_settings(db)
        pending_deletions = [
            dict(r)
            for r in db.execute(
                """
                SELECT id, name, email, phone, whatsapp, deletion_status, deletion_reason, deletion_requested_at
                FROM users
                WHERE is_deleted = 0 AND deletion_status = 'Pending'
                ORDER BY id DESC
                """
            ).fetchall()
        ]
        return render_template(
            "admin/settings.html",
            stats=_admin_stats(db),
            settings=settings,
            pending_deletions=pending_deletions,
        )

    @app.route("/admin/garage-bag")
    @admin_required
    def admin_garage_bag():
        db = get_db()
        rows = db.execute(
            """
            SELECT g.*, o.order_code, o.status AS order_status, o.created_at AS order_created_at,
                   d.order_code AS dispatch_order_code, d.delivery_method AS dispatch_delivery_method,
                   u.name AS buyer_name, u.email AS buyer_email, u.phone AS buyer_phone,
                   u.whatsapp AS buyer_whatsapp, u.address AS buyer_address
            FROM garage_bag_items g
            JOIN orders o ON o.id = g.order_id
            JOIN users u ON u.id = g.user_id
            LEFT JOIN orders d ON d.id = g.dispatch_order_id
            WHERE g.status IN ('Held', 'Dispatch Requested')
                  AND o.status NOT IN ('Rejected', 'Cancelled')
            ORDER BY CASE WHEN g.status = 'Dispatch Requested' THEN 0 ELSE 1 END, u.id DESC, g.id ASC
            """
        ).fetchall()
        grouped: dict[int, dict] = {}
        for r in rows:
            uid = r["user_id"]
            if uid not in grouped:
                grouped[uid] = {
                    "user_id": uid,
                    "buyer_name": r["buyer_name"],
                    "buyer_email": r["buyer_email"],
                    "buyer_phone": r["buyer_phone"] or r["buyer_whatsapp"] or "",
                    "buyer_address": r["buyer_address"] or "",
                    "has_dispatch_request": False,
                    "total_qty": 0,
                    "items": [],
                }
            item = dict(r)
            if item["status"] == "Dispatch Requested":
                grouped[uid]["has_dispatch_request"] = True
            grouped[uid]["total_qty"] += int(item["quantity"] or 0)
            grouped[uid]["items"].append(item)

        return render_template(
            "admin/garage_bag.html",
            stats=_admin_stats(db),
            user_bags=list(grouped.values()),
        )

    @app.route("/admin/garage-bag/<int:user_id>/dispatch", methods=["POST"])
    @admin_required
    def admin_dispatch_garage_bag(user_id: int):
        db = get_db()
        now = utc_now_iso()
        tracking_number = request.form.get("tracking_number", "").strip()
        courier_name = request.form.get("courier_name", "Delhivery app").strip() or "Delhivery app"

        items_to_dispatch = [
            dict(r)
            for r in db.execute(
                """
                SELECT g.*, o.order_code, d.order_code AS dispatch_order_code
                FROM garage_bag_items g
                JOIN orders o ON o.id = g.order_id
                LEFT JOIN orders d ON d.id = g.dispatch_order_id
                WHERE g.user_id = ? AND g.status IN ('Held', 'Dispatch Requested')
                      AND o.status NOT IN ('Rejected', 'Cancelled')
                ORDER BY g.id ASC
                """,
                (user_id,),
            ).fetchall()
        ]
        if not items_to_dispatch:
            flash("No active Garage Bag items found for this user.", "info")
            return redirect(url_for("admin_garage_bag"))

        buyer = db.execute("SELECT name, email FROM users WHERE id = ?", (user_id,)).fetchone()
        cur = db.execute(
            """
            UPDATE garage_bag_items
            SET status = 'Dispatched', tracking_number = ?, courier_name = ?, dispatched_at = ?
            WHERE user_id = ? AND status IN ('Held', 'Dispatch Requested')
            """,
            (tracking_number, courier_name, now, user_id),
        )
        if tracking_number:
            linked_order_ids = {
                int(it["dispatch_order_id"]) for it in items_to_dispatch if it.get("dispatch_order_id")
            }
            if not linked_order_ids:
                linked_order_ids = {int(it["order_id"]) for it in items_to_dispatch}
            for oid in linked_order_ids:
                db.execute(
                    """
                    UPDATE orders
                    SET tracking_number = ?, courier_name = ?
                    WHERE id = ? AND tracking_number = ''
                    """,
                    (tracking_number, courier_name, oid),
                )

        if buyer and buyer["email"]:
            lines = [
                f"Hi {buyer['name']},",
                "",
                "Your Garage Bag drop(s) on Mini Motors Market have been DISPATCHED!",
                "",
                "--- Tracking Details ---",
                f"Courier / App: {courier_name}",
                f"Tracking Number: {tracking_number or 'Will be updated shortly'}",
                "",
                "Dispatched Cars:",
            ]
            for it in items_to_dispatch:
                lines.append(f"- {it['car_name']} x{it['quantity']} (Order {it['order_code']})")
            lines.extend(["", "Thank you for collecting with Mini Motors Market!"])
            send_and_log_email(
                db,
                recipient=buyer["email"],
                subject=f"Garage Bag Dispatched | Track on {courier_name}",
                body="\n".join(lines),
            )

        track_note = f" Tracking #{tracking_number} ({courier_name}) emailed." if tracking_number else ""
        flash(
            f"Dispatched {cur.rowcount} Garage Bag item(s) for {buyer['name'] if buyer else f'user #{user_id}'}.{track_note}",
            "success",
        )
        return redirect(url_for("admin_garage_bag"))

    @app.route("/admin/users/<int:user_id>/toggle-vip", methods=["POST"])
    @admin_required
    def admin_toggle_user_vip(user_id: int):
        db = get_db()
        user = db.execute(
            "SELECT id, name, email, is_vip FROM users WHERE id = ? AND is_deleted = 0", (user_id,)
        ).fetchone()
        if not user:
            abort(404)
        new_vip = 0 if user["is_vip"] else 1
        db.execute("UPDATE users SET is_vip = ? WHERE id = ?", (new_vip, user_id))
        if new_vip:
            flash(f"Granted VIP access to {user['name']} ({user['email']}).", "success")
        else:
            flash(f"Removed VIP access for {user['name']}.", "info")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<int:user_id>/approve-delete", methods=["POST"])
    @admin_required
    def admin_approve_user_delete(user_id: int):
        db = get_db()
        user = db.execute(
            "SELECT id, name, email FROM users WHERE id = ? AND is_deleted = 0", (user_id,)
        ).fetchone()
        if not user:
            abort(404)

        orig_name = user["name"]
        orig_email = user["email"]
        order_cnt_row = db.execute(
            "SELECT COUNT(*) AS cnt FROM orders WHERE user_id = ?", (user_id,)
        ).fetchone()
        has_orders = bool(order_cnt_row and order_cnt_row["cnt"] > 0)

        send_and_log_email(
            db,
            recipient=orig_email,
            subject="[Mini Motors Market] Account Deletion Approved",
            body=(
                f"Hi {orig_name},\n\n"
                "Your Mini Motors Market account deletion request has been approved by Admin. "
                "Your account data is scheduled for removal and is completed within 4-5 business days.\n\n"
                "Thank you for collecting with Mini Motors Market."
            ),
        )

        if has_orders:
            db.execute(
                """
                UPDATE users
                SET name = 'Deleted User',
                    email = ?,
                    canonical_email = '',
                    password_hash = '',
                    phone = '',
                    whatsapp = '',
                    address = '',
                    theme_key = '',
                    font_key = '',
                    is_vip = 0,
                    is_deleted = 1,
                    deletion_status = 'Approved'
                WHERE id = ?
                """,
                (f"deleted_{user_id}_{uuid.uuid4().hex[:6]}@deleted.local", user_id),
            )
        else:
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))

        flash(f"Approved deletion for {orig_name} ({orig_email}).", "success")
        next_target = request.form.get("next", "").strip()
        if next_target and is_safe_next_url(next_target):
            return redirect(next_target)
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<int:user_id>/reject-delete", methods=["POST"])
    @admin_required
    def admin_reject_user_delete(user_id: int):
        db = get_db()
        user = db.execute(
            "SELECT id, name FROM users WHERE id = ? AND is_deleted = 0", (user_id,)
        ).fetchone()
        if not user:
            abort(404)
        db.execute(
            "UPDATE users SET deletion_status = 'Rejected' WHERE id = ?", (user_id,)
        )
        flash(f"Marked deletion request for {user['name']} as Rejected.", "info")
        next_target = request.form.get("next", "").strip()
        if next_target and is_safe_next_url(next_target):
            return redirect(next_target)
        return redirect(url_for("admin_users"))

    @app.route("/admin/settings/appearance", methods=["POST"])
    @admin_required
    def admin_update_appearance():
        db = get_db()
        site_theme = request.form.get("site_theme", "red_white").strip()
        site_font = request.form.get("site_font", "inter").strip()
        if site_theme not in STORE_THEMES:
            site_theme = "red_white"
        if site_font not in STORE_FONTS:
            site_font = "inter"
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('site_theme', ?)",
            (site_theme,),
        )
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('site_font', ?)",
            (site_font,),
        )
        flash(
            f"Updated storefront theme to {STORE_THEMES[site_theme]['name']} & font to {STORE_FONTS[site_font]['name']}.",
            "success",
        )
        next_target = request.form.get("next", "").strip()
        if next_target and is_safe_next_url(next_target):
            return redirect(next_target)
        return redirect(url_for("admin_payment_settings"))

    @app.route("/admin/settings/marquee", methods=["POST"])
    @admin_required
    def admin_update_marquee():
        db = get_db()
        marquee_text = request.form.get("marquee_text", "").strip()
        next_target = request.form.get("next", "").strip()
        target_url = next_target if (next_target and is_safe_next_url(next_target)) else url_for("admin_dashboard")
        if not marquee_text:
            flash("Please enter marquee announcement text.", "warning")
            return redirect(target_url)
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('marquee_text', ?)",
            (marquee_text,),
        )
        flash("Updated top marquee banner text.", "success")
        return redirect(target_url)

    @app.route("/admin/settings/google", methods=["POST"])
    @admin_required
    def admin_update_google_oauth():
        db = get_db()
        client_id = request.form.get("google_client_id", "").strip()
        client_secret = request.form.get("google_client_secret", "").strip()
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('google_client_id', ?)",
            (client_id,),
        )
        if client_secret:
            db.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('google_client_secret', ?)",
                (client_secret,),
            )
        flash("Saved Google Sign-In OAuth settings.", "success")
        return redirect(url_for("admin_settings"))

    @app.route("/admin/logs")
    @admin_required
    def admin_logs():
        db = get_db()
        settings = get_settings(db)
        email_logs = [
            dict(e)
            for e in db.execute(
                "SELECT * FROM email_logs ORDER BY id DESC LIMIT 60"
            ).fetchall()
        ]
        return render_template(
            "admin/logs.html",
            stats=_admin_stats(db),
            email_logs=email_logs,
            admin_gmail=settings.get("admin_notify_email") or DEFAULT_ADMIN_GMAIL,
            resend_from=settings.get("resend_from_email") or DEFAULT_RESEND_FROM,
        )

    @app.route("/admin/settings/upi", methods=["POST"])
    @admin_required
    def admin_update_upi():
        db = get_db()
        upi_id = request.form.get("upi_id", "").strip()
        payee_name = request.form.get("payee_name", "").strip()
        store_note = request.form.get("store_note", "").strip()
        admin_notify_email = request.form.get("admin_notify_email", "").strip() or DEFAULT_ADMIN_GMAIL
        resend_from_email = request.form.get("resend_from_email", "").strip() or DEFAULT_RESEND_FROM
        resend_api_key = request.form.get("resend_api_key", "").strip()

        if "@" not in upi_id or len(upi_id) < 5:
            flash("Please enter a valid UPI ID (example: yourname@okaxis).", "danger")
            return redirect(url_for("admin_payment_settings"))
        if not payee_name:
            payee_name = "HotWheels Diecast Vault"

        updates = {
            "upi_id": upi_id,
            "payee_name": payee_name,
            "store_note": store_note,
            "admin_notify_email": admin_notify_email,
            "resend_from_email": resend_from_email,
        }
        if "whatsapp_number" in request.form:
            updates["whatsapp_number"] = request.form.get("whatsapp_number", "").strip()
        if "instagram_url" in request.form:
            updates["instagram_url"] = request.form.get("instagram_url", "").strip()
        if "marquee_text" in request.form:
            updates["marquee_text"] = request.form.get("marquee_text", "").strip()
        if resend_api_key:
            updates["resend_api_key"] = resend_api_key

        for k, v in updates.items():
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))

        flash(f"Saved UPI ID ({upi_id}) & Resend settings (From: {resend_from_email}).", "success")
        return redirect(url_for("admin_payment_settings"))

    @app.route("/admin/settings/test-email", methods=["POST"])
    @admin_required
    def admin_send_test_email():
        db = get_db()
        settings = get_settings(db)
        target_email = (
            request.form.get("test_recipient", "").strip()
            or settings.get("admin_notify_email", "").strip()
            or DEFAULT_ADMIN_GMAIL
        )
        res_sender = settings.get("resend_from_email") or DEFAULT_RESEND_FROM
        res = send_and_log_email(
            db,
            recipient=target_email,
            subject="[HotWheels Vault] Test Email via Resend",
            body=(
                f"This is a test email from HotWheels Vault sent via Resend ({res_sender}).\n"
                f"Reply-To is set to {settings.get('admin_notify_email') or DEFAULT_ADMIN_GMAIL}."
            ),
        )
        if res["status"] == "sent":
            flash(f"Test email sent via Resend ({res_sender}) to {target_email}!", "success")
        elif res["status"] == "failed":
            flash(f"Resend API error: {res['error']} (Check Email Logs).", "danger")
        else:
            flash(
                "Test email logged offline because Resend API Key is not configured yet.",
                "warning",
            )
        return redirect(url_for("admin_payment_settings"))

    @app.route("/admin/products/add", methods=["POST"])
    @admin_required
    def admin_add_product():
        db = get_db()
        car_name = request.form.get("car_name", "").strip()
        category = request.form.get("category", "").strip()
        custom_category = request.form.get("custom_category", "").strip()
        if category == "__custom__" or not category:
            category = custom_category
        condition = request.form.get("condition", "Sealed").strip()
        packaging_format = request.form.get("packaging_format", "Standard").strip() or "Standard"
        if packaging_format not in PACKAGING_FORMATS:
            packaging_format = "Standard"
        scale = request.form.get("scale", "1:64").strip() or "1:64"
        custom_scale = request.form.get("custom_scale", "").strip()
        if scale == "Other" and custom_scale:
            scale = custom_scale
        model_number = request.form.get("model_number", "").strip()
        eta = request.form.get("eta", "").strip()
        po_deadline = request.form.get("po_deadline", "").strip()
        series = request.form.get("series", "Mainline").strip() or "Mainline"
        color = request.form.get("color", "Flame Red").strip() or "Flame Red"
        description = request.form.get("description", "").strip()
        is_prebook = 1 if request.form.get("is_prebook") == "1" else 0
        is_vip = 1 if request.form.get("is_vip") == "1" else 0

        try:
            price = round(float(request.form.get("price", "0")), 2)
            cost_price = round(float(request.form.get("cost_price", "0") or 0), 2)
            mrp = round(float(request.form.get("mrp", "0") or 0), 2)
            quantity = int(request.form.get("quantity", "0"))
            max_per_user = max(0, int(request.form.get("max_per_user", "0") or 0))
            year = int(request.form.get("year", "2025") or 2025)
            advance_amt = round(float(request.form.get("prebook_advance_amount", "0") or 0), 2)
        except ValueError:
            flash("Price, cost price, quantity, purchase limit, advance amount, and year must be valid numbers.", "danger")
            return redirect(url_for("admin_add_car", mode="single"))

        if not car_name or not category:
            flash("Car name and category are required.", "danger")
            return redirect(url_for("admin_add_car", mode="single"))
        if condition not in CAR_CONDITIONS:
            flash("Please choose a valid car condition.", "danger")
            return redirect(url_for("admin_add_car", mode="single"))
        if price < 0 or cost_price < 0 or mrp < 0 or quantity < 0:
            flash("Prices and quantity cannot be negative.", "danger")
            return redirect(url_for("admin_add_car", mode="single"))
        if is_prebook:
            if quantity <= 0:
                flash("Pre-booking total number of cars must be greater than 0.", "danger")
                return redirect(url_for("admin_add_car", mode="single"))
            if advance_amt <= 0 or advance_amt >= price:
                flash("Pre-booking advance amount must be > 0 and less than total car price.", "danger")
                return redirect(url_for("admin_add_car", mode="single"))

        image_files = request.files.getlist("product_images")
        single_img = request.files.get("product_image")
        if single_img and single_img.filename:
            image_files = [single_img] + list(image_files)
        video_files = request.files.getlist("product_videos")

        now = utc_now_iso()
        cur = db.execute(
            """
            INSERT INTO products (
                car_name, category, condition, packaging_format, scale,
                model_number, mrp, cost_price, price, quantity, max_per_user,
                eta, po_deadline,
                series, year, color, image_url, description,
                is_prebook, prebook_total_slots, prebook_advance_amount, prebook_in_stock,
                is_vip, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, 0, ?, 1, ?, ?)
            """,
            (
                car_name,
                category,
                condition,
                packaging_format,
                scale,
                model_number,
                mrp,
                cost_price,
                price,
                quantity,
                max_per_user,
                eta,
                po_deadline,
                series,
                year,
                color,
                description,
                is_prebook,
                quantity if is_prebook else 0,
                advance_amt if is_prebook else 0.0,
                is_vip,
                now,
                now,
            ),
        )
        new_id = cur.lastrowid

        media_warnings = save_uploaded_media(db, new_id, image_files, video_files)
        for w in media_warnings:
            flash(w, "warning")

        prod_row = db.execute("SELECT image_url FROM products WHERE id = ?", (new_id,)).fetchone()
        if not prod_row["image_url"]:
            fallback_url = url_for("car_art_svg", product_id=new_id)
            db.execute("UPDATE products SET image_url = ? WHERE id = ?", (fallback_url, new_id))
            db.execute(
                "INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at) VALUES (?, 'image', ?, 0, ?)",
                (new_id, fallback_url, now),
            )

        kind_label = "Pre-Booking" if is_prebook else "Storefront"
        flash(f"Added {car_name} ({category} · {condition}) to {kind_label}.", "success")
        return redirect(url_for("admin_add_car", mode="single"))

    @app.route("/admin/products/bulk-add", methods=["POST"])
    @admin_required
    def admin_bulk_add_products():
        db = get_db()
        names = request.form.getlist("bulk_car_name")
        categories = request.form.getlist("bulk_category")
        custom_categories = request.form.getlist("bulk_custom_category")
        packagings = request.form.getlist("bulk_packaging_format")
        scales = request.form.getlist("bulk_scale")
        custom_scales = request.form.getlist("bulk_custom_scale")
        conditions = request.form.getlist("bulk_condition")
        model_numbers = request.form.getlist("bulk_model_number")
        prices = request.form.getlist("bulk_price")
        cost_prices = request.form.getlist("bulk_cost_price")
        quantities = request.form.getlist("bulk_quantity")
        max_per_users = request.form.getlist("bulk_max_per_user")
        etas = request.form.getlist("bulk_eta")
        po_deadlines = request.form.getlist("bulk_po_deadline")
        vip_flags = request.form.getlist("bulk_is_vip")
        series_list = request.form.getlist("bulk_series")
        years = request.form.getlist("bulk_year")
        colors = request.form.getlist("bulk_color")
        descriptions = request.form.getlist("bulk_description")

        count = len(names)
        if count == 0:
            flash("Please add at least one car in Bulk Drop.", "warning")
            return redirect(url_for("admin_add_car", mode="bulk"))

        prepared = []
        for idx in range(count):
            car_name = (names[idx] if idx < len(names) else "").strip()
            cat = (categories[idx] if idx < len(categories) else "").strip()
            c_cat = (custom_categories[idx] if idx < len(custom_categories) else "").strip()
            if cat == "__custom__" or not cat:
                cat = c_cat
            cond = (conditions[idx] if idx < len(conditions) else "New/Sealed").strip()
            if cond not in CAR_CONDITIONS:
                cond = "New/Sealed"
            pkg = (packagings[idx] if idx < len(packagings) else "Standard").strip() or "Standard"
            if pkg not in PACKAGING_FORMATS:
                pkg = "Standard"
            sc = (scales[idx] if idx < len(scales) else "1:64").strip() or "1:64"
            c_sc = (custom_scales[idx] if idx < len(custom_scales) else "").strip()
            if sc == "Other" and c_sc:
                sc = c_sc
            m_num = (model_numbers[idx] if idx < len(model_numbers) else "").strip()
            eta_val = (etas[idx] if idx < len(etas) else "").strip()
            po_val = (po_deadlines[idx] if idx < len(po_deadlines) else "").strip()
            vip_val = 1 if (vip_flags[idx] if idx < len(vip_flags) else "0") == "1" else 0
            ser = (series_list[idx] if idx < len(series_list) else "Mainline").strip() or "Mainline"
            col = (colors[idx] if idx < len(colors) else "Flame Red").strip() or "Flame Red"
            desc = (descriptions[idx] if idx < len(descriptions) else "").strip()

            try:
                pr = round(float(prices[idx] if idx < len(prices) else "0"), 2)
                cp = round(float((cost_prices[idx] if idx < len(cost_prices) else "0") or 0), 2)
                qty = int(quantities[idx] if idx < len(quantities) else "0")
                mpu = max(0, int((max_per_users[idx] if idx < len(max_per_users) else "0") or 0))
                yr = int((years[idx] if idx < len(years) else "2025") or 2025)
            except ValueError:
                flash(f"Car #{idx + 1}: price, cost price, quantity, purchase limit, and year must be valid numbers.", "danger")
                return redirect(url_for("admin_add_car", mode="bulk"))

            if not car_name or not cat:
                flash(f"Car #{idx + 1}: car name and category are required.", "danger")
                return redirect(url_for("admin_add_car", mode="bulk"))
            if pr < 0 or cp < 0 or qty < 0:
                flash(f"Car #{idx + 1}: prices and quantity cannot be negative.", "danger")
                return redirect(url_for("admin_add_car", mode="bulk"))

            imgs = request.files.getlist(f"bulk_images_{idx}")
            prepared.append(
                {
                    "car_name": car_name,
                    "category": cat,
                    "condition": cond,
                    "packaging_format": pkg,
                    "scale": sc,
                    "model_number": m_num,
                    "eta": eta_val,
                    "po_deadline": po_val,
                    "is_vip": vip_val,
                    "cost_price": cp,
                    "price": pr,
                    "quantity": qty,
                    "max_per_user": mpu,
                    "series": ser,
                    "year": yr,
                    "color": col,
                    "description": desc,
                    "images": imgs,
                }
            )

        now = utc_now_iso()
        inserted_ids = []
        db.execute("BEGIN IMMEDIATE")
        try:
            for item in prepared:
                cur = db.execute(
                    """
                    INSERT INTO products (
                        car_name, category, condition, packaging_format, scale,
                        model_number, mrp, cost_price, price, quantity, max_per_user,
                        eta, po_deadline,
                        series, year, color, image_url, description,
                        is_prebook, prebook_total_slots, prebook_advance_amount, prebook_in_stock,
                        is_vip, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 0, 0, 0, 0, ?, 1, ?, ?)
                    """,
                    (
                        item["car_name"],
                        item["category"],
                        item["condition"],
                        item["packaging_format"],
                        item["scale"],
                        item["model_number"],
                        item["cost_price"],
                        item["price"],
                        item["quantity"],
                        item["max_per_user"],
                        item["eta"],
                        item["po_deadline"],
                        item["series"],
                        item["year"],
                        item["color"],
                        item["description"],
                        item["is_vip"],
                        now,
                        now,
                    ),
                )
                inserted_ids.append((cur.lastrowid, item["images"]))
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

        for new_id, imgs in inserted_ids:
            warnings = save_uploaded_media(db, new_id, imgs, [])
            for w in warnings:
                flash(w, "warning")
            prod_row = db.execute("SELECT image_url FROM products WHERE id = ?", (new_id,)).fetchone()
            if not prod_row["image_url"]:
                fallback_url = url_for("car_art_svg", product_id=new_id)
                db.execute("UPDATE products SET image_url = ? WHERE id = ?", (fallback_url, new_id))
                db.execute(
                    "INSERT INTO product_media (product_id, media_type, media_url, sort_order, created_at) VALUES (?, 'image', ?, 0, ?)",
                    (new_id, fallback_url, now),
                )

        flash(f"Bulk Drop complete! Pushed {len(inserted_ids)} car(s) live to the storefront.", "success")
        return redirect(url_for("admin_inventory"))

    @app.route("/admin/products/<int:product_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_edit_product(product_id: int):
        db = get_db()
        prod = db.execute(
            "SELECT * FROM products WHERE id = ? AND is_active = 1", (product_id,)
        ).fetchone()
        if not prod:
            abort(404)

        if request.method == "POST":
            car_name = request.form.get("car_name", "").strip()
            category = request.form.get("category", "").strip()
            custom_category = request.form.get("custom_category", "").strip()
            if category == "__custom__" or not category:
                category = custom_category
            condition = request.form.get("condition", "Sealed").strip()
            packaging_format = request.form.get("packaging_format", "Standard").strip() or "Standard"
            if packaging_format not in PACKAGING_FORMATS:
                packaging_format = "Standard"
            scale = request.form.get("scale", "1:64").strip() or "1:64"
            custom_scale = request.form.get("custom_scale", "").strip()
            if scale == "Other" and custom_scale:
                scale = custom_scale
            model_number = request.form.get("model_number", "").strip()
            eta = request.form.get("eta", "").strip()
            po_deadline = request.form.get("po_deadline", "").strip()
            series = request.form.get("series", "Mainline").strip() or "Mainline"
            color = request.form.get("color", "Flame Red").strip() or "Flame Red"
            description = request.form.get("description", "").strip()
            is_prebook = 1 if request.form.get("is_prebook") == "1" else 0
            prebook_in_stock = 1 if request.form.get("prebook_in_stock") == "1" else 0
            is_vip = 1 if request.form.get("is_vip") == "1" else 0

            try:
                price = round(float(request.form.get("price", "0")), 2)
                cost_price = round(float(request.form.get("cost_price", "0") or 0), 2)
                mrp = round(float(request.form.get("mrp", "0") or 0), 2)
                quantity = int(request.form.get("quantity", "0"))
                max_per_user = max(0, int(request.form.get("max_per_user", "0") or 0))
                year = int(request.form.get("year", "2025") or 2025)
                advance_amt = round(float(request.form.get("prebook_advance_amount", "0") or 0), 2)
                total_slots = int(request.form.get("prebook_total_slots", str(quantity)) or quantity)
            except ValueError:
                flash("Price, cost price, MRP, quantity, purchase limit, advance amount, and year must be valid numbers.", "danger")
                return redirect(url_for("admin_edit_product", product_id=product_id))

            if not car_name or not category:
                flash("Car name and category are required.", "danger")
                return redirect(url_for("admin_edit_product", product_id=product_id))
            if condition not in CAR_CONDITIONS:
                flash("Please choose a valid car condition.", "danger")
                return redirect(url_for("admin_edit_product", product_id=product_id))
            if price < 0 or cost_price < 0 or mrp < 0 or quantity < 0:
                flash("Prices and quantity cannot be negative.", "danger")
                return redirect(url_for("admin_edit_product", product_id=product_id))
            if prebook_in_stock:
                is_prebook = 0
            if is_prebook and (advance_amt <= 0 or advance_amt >= price):
                flash("Pre-booking advance amount must be > 0 and less than total car price.", "danger")
                return redirect(url_for("admin_edit_product", product_id=product_id))

            db.execute(
                """
                UPDATE products
                SET car_name = ?, category = ?, condition = ?, packaging_format = ?, scale = ?,
                    model_number = ?, mrp = ?, cost_price = ?, price = ?, quantity = ?, max_per_user = ?,
                    eta = ?, po_deadline = ?,
                    series = ?, year = ?, color = ?, description = ?,
                    is_prebook = ?, prebook_total_slots = ?, prebook_advance_amount = ?,
                    prebook_in_stock = ?, is_vip = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    car_name,
                    category,
                    condition,
                    packaging_format,
                    scale,
                    model_number,
                    mrp,
                    cost_price,
                    price,
                    quantity,
                    max_per_user,
                    eta,
                    po_deadline,
                    series,
                    year,
                    color,
                    description,
                    is_prebook,
                    total_slots if (is_prebook or prebook_in_stock) else 0,
                    advance_amt if (is_prebook or prebook_in_stock) else 0.0,
                    prebook_in_stock,
                    is_vip,
                    utc_now_iso(),
                    product_id,
                ),
            )

            image_files = request.files.getlist("product_images")
            video_files = request.files.getlist("product_videos")
            warnings = save_uploaded_media(db, product_id, image_files, video_files)
            for w in warnings:
                flash(w, "warning")

            flash(f"Updated {car_name} successfully.", "success")
            return redirect(url_for("admin_edit_product", product_id=product_id))

        product = dict(prod)
        product["availability"] = get_availability(prod["quantity"])
        images, videos = fetch_product_media(db, product_id)
        return render_template(
            "admin/edit_product.html",
            stats=_admin_stats(db),
            product=product,
            images=images,
            videos=videos,
            categories=_all_categories(db),
            conditions=CAR_CONDITIONS,
            packaging_formats=PACKAGING_FORMATS,
            car_scales=CAR_SCALES,
            max_images=MAX_PRODUCT_IMAGES,
            max_videos=MAX_PRODUCT_VIDEOS,
        )

    @app.route("/admin/products/<int:product_id>/media", methods=["POST"])
    @admin_required
    def admin_add_product_media(product_id: int):
        db = get_db()
        prod = db.execute("SELECT id, car_name FROM products WHERE id = ?", (product_id,)).fetchone()
        if not prod:
            abort(404)
        image_files = request.files.getlist("product_images")
        video_files = request.files.getlist("product_videos")
        warnings = save_uploaded_media(db, product_id, image_files, video_files)
        for w in warnings:
            flash(w, "warning")
        flash(f"Updated media gallery for {prod['car_name']}.", "success")
        return redirect(url_for("admin_edit_product", product_id=product_id))

    @app.route("/admin/media/<int:media_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_media(media_id: int):
        db = get_db()
        media = db.execute("SELECT * FROM product_media WHERE id = ?", (media_id,)).fetchone()
        if not media:
            abort(404)
        pid = media["product_id"]
        db.execute("DELETE FROM product_media WHERE id = ?", (media_id,))
        remaining_img = db.execute(
            "SELECT media_url FROM product_media WHERE product_id = ? AND media_type = 'image' ORDER BY sort_order, id LIMIT 1",
            (pid,),
        ).fetchone()
        new_thumb = remaining_img["media_url"] if remaining_img else url_for("car_art_svg", product_id=pid)
        db.execute("UPDATE products SET image_url = ? WHERE id = ?", (new_thumb, pid))
        flash("Removed media item.", "info")
        return redirect(url_for("admin_edit_product", product_id=pid))

    @app.route("/admin/products/<int:product_id>/update", methods=["POST"])
    @admin_required
    def admin_update_product(product_id: int):
        db = get_db()
        prod = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not prod:
            abort(404)

        next_url = request.form.get("next", "").strip()
        redirect_target = next_url if (next_url and is_safe_next_url(next_url)) else url_for("admin_inventory")

        try:
            price = round(float(request.form.get("price", "0")), 2)
            quantity = int(request.form.get("quantity", "0"))
            if "cost_price" in request.form:
                raw_cp = request.form.get("cost_price", "").strip()
                cost_price = round(float(raw_cp or 0), 2)
            else:
                cost_price = float(prod["cost_price"] or 0)
            if "max_per_user" in request.form:
                raw_mpu = request.form.get("max_per_user", "").strip()
                max_per_user = max(0, int(raw_mpu or 0))
            else:
                max_per_user = int((prod["max_per_user"] if "max_per_user" in prod.keys() else 0) or 0)
        except ValueError:
            flash("Price, cost price, quantity, and max per customer must be numeric.", "danger")
            return redirect(redirect_target)

        eta = request.form.get("eta", "").strip() if "eta" in request.form else (prod["eta"] or "")
        po_deadline = (
            request.form.get("po_deadline", "").strip()
            if "po_deadline" in request.form
            else (prod["po_deadline"] or "")
        )
        condition = request.form.get("condition", "").strip()
        new_condition = condition if condition in CAR_CONDITIONS else prod["condition"]

        if price < 0 or cost_price < 0 or quantity < 0 or max_per_user < 0:
            flash("Prices, quantity, and purchase limit cannot be negative.", "danger")
            return redirect(redirect_target)

        db.execute(
            """
            UPDATE products
            SET price = ?, cost_price = ?, quantity = ?, max_per_user = ?, eta = ?, po_deadline = ?,
                condition = ?, updated_at = ?
            WHERE id = ?
            """,
            (price, cost_price, quantity, max_per_user, eta, po_deadline, new_condition, utc_now_iso(), product_id),
        )
        flash(f"Updated {prod['car_name']} (₹{price:.2f} · Qty {quantity}).", "success")
        return redirect(redirect_target)

    @app.route("/admin/products/<int:product_id>/delist", methods=["POST"])
    @admin_required
    def admin_delist_product(product_id: int):
        db = get_db()
        prod = db.execute("SELECT car_name FROM products WHERE id = ? AND is_active = 1", (product_id,)).fetchone()
        if not prod:
            abort(404)
        db.execute(
            "UPDATE products SET quantity = 0, updated_at = ? WHERE id = ?",
            (utc_now_iso(), product_id),
        )
        flash(f"Delisted {prod['car_name']} (marked as Sold Out).", "warning")
        next_url = request.form.get("next", "").strip()
        if next_url and is_safe_next_url(next_url):
            return redirect(next_url)
        return redirect(url_for("admin_inventory"))

    @app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_product(product_id: int):
        db = get_db()
        prod = db.execute("SELECT car_name FROM products WHERE id = ?", (product_id,)).fetchone()
        car_name = prod["car_name"] if prod else "Product"
        ref = db.execute(
            "SELECT 1 FROM order_items WHERE product_id = ? LIMIT 1", (product_id,)
        ).fetchone()
        if ref:
            db.execute(
                "UPDATE products SET is_active = 0, quantity = 0, updated_at = ? WHERE id = ?",
                (utc_now_iso(), product_id),
            )
        else:
            db.execute("DELETE FROM product_media WHERE product_id = ?", (product_id,))
            db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        flash(f"Deleted {car_name} completely.", "info")
        return redirect(url_for("admin_inventory"))

    def _apply_order_status_change(
        db: sqlite3.Connection,
        order_id: int,
        new_status: str,
        tracking_number: str = "",
        courier_name: str = "Delhivery app",
        reason: str = "",
    ) -> None:
        if new_status not in ORDER_STATUSES:
            flash("Invalid order status.", "danger")
            return

        now = utc_now_iso()
        db.execute("BEGIN IMMEDIATE")
        try:
            order = db.execute(
                """
                SELECT o.*, u.email AS buyer_email, u.name AS buyer_name
                FROM orders o
                JOIN users u ON u.id = o.user_id
                WHERE o.id = ?
                """,
                (order_id,),
            ).fetchone()
            if not order:
                db.execute("ROLLBACK")
                abort(404)

            old_status = order["status"]

            items = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM order_items WHERE order_id = ?", (order_id,)
                ).fetchall()
            ]
            inactive_statuses = ("Cancelled", "Rejected")

            # Stock transition rules
            if old_status not in inactive_statuses and new_status in inactive_statuses:
                for item in items:
                    db.execute(
                        "UPDATE products SET quantity = quantity + ?, updated_at = ? WHERE id = ?",
                        (item["quantity"], now, item["product_id"]),
                    )
            elif old_status in inactive_statuses and new_status not in inactive_statuses:
                for item in items:
                    cur = db.execute(
                        "UPDATE products SET quantity = quantity - ?, updated_at = ? WHERE id = ? AND quantity >= ?",
                        (item["quantity"], now, item["product_id"], item["quantity"]),
                    )
                    if cur.rowcount != 1:
                        raise ValueError(
                            f"Not enough stock to move order back to {new_status} for {item['car_name']}."
                        )

            # Re-consume coupon usage if restoring a Cancelled order
            if old_status == "Cancelled" and new_status != "Cancelled" and order["coupon_code"]:
                db.execute(
                    "UPDATE coupons SET used_count = used_count + 1 WHERE code = ?",
                    (order["coupon_code"],),
                )

            if new_status == "Approved":
                db.execute(
                    """
                    UPDATE orders
                    SET status = 'Approved', tracking_number = ?, courier_name = ?,
                        rejection_reason = '', decision_at = ?
                    WHERE id = ?
                    """,
                    (tracking_number, courier_name, now, order_id),
                )
                db.execute(
                    """
                    UPDATE garage_bag_items
                    SET status = 'Dispatched', dispatched_at = ?
                    WHERE dispatch_order_id = ? AND status = 'Dispatch Requested'
                    """,
                    (now, order_id),
                )
                db.execute("COMMIT")
                updated_order = dict(order)
                updated_order["tracking_number"] = tracking_number
                updated_order["courier_name"] = courier_name
                send_buyer_approval_email(
                    db,
                    order=updated_order,
                    items=items,
                    buyer_email=order["buyer_email"],
                    buyer_name=order["buyer_name"],
                    tracking_number=tracking_number,
                    courier_name=courier_name,
                )
                flash(
                    f"Order {order['order_code']} Approved & Shipped ({courier_name}). Order is now locked.",
                    "success",
                )
            elif new_status == "Rejected":
                db.execute(
                    """
                    UPDATE orders
                    SET status = 'Rejected', rejection_reason = ?, decision_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, order_id),
                )
                db.execute(
                    """
                    UPDATE garage_bag_items
                    SET status = 'Held', dispatch_order_id = NULL
                    WHERE dispatch_order_id = ? AND status = 'Dispatch Requested'
                    """,
                    (order_id,),
                )
                db.execute("COMMIT")
                send_buyer_rejection_email(
                    db,
                    order=dict(order),
                    buyer_email=order["buyer_email"],
                    buyer_name=order["buyer_name"],
                    rejection_reason=reason,
                )
                flash(
                    f"Order {order['order_code']} Rejected; buyer notified and may resubmit details.",
                    "warning",
                )
            elif new_status == "Cancelled":
                if old_status != "Cancelled" and order["coupon_code"]:
                    db.execute(
                        "UPDATE coupons SET used_count = MAX(0, used_count - 1) WHERE code = ?",
                        (order["coupon_code"],),
                    )
                db.execute(
                    """
                    UPDATE orders
                    SET status = 'Cancelled', rejection_reason = ?, decision_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, order_id),
                )
                db.execute(
                    """
                    UPDATE garage_bag_items
                    SET status = 'Held', dispatch_order_id = NULL
                    WHERE dispatch_order_id = ? AND status = 'Dispatch Requested'
                    """,
                    (order_id,),
                )
                db.execute("COMMIT")
                send_buyer_status_notice_email(
                    db,
                    order=dict(order),
                    buyer_email=order["buyer_email"],
                    buyer_name=order["buyer_name"],
                    new_status="Cancelled",
                    reason=reason,
                )
                flash(
                    f"Order {order['order_code']} marked Cancelled and buyer notified.",
                    "info",
                )
            else:
                db.execute(
                    """
                    UPDATE orders
                    SET status = ?, rejection_reason = ?, decision_at = ?
                    WHERE id = ?
                    """,
                    (new_status, reason if new_status == "Hold" else "", now, order_id),
                )
                db.execute("COMMIT")
                if new_status == "Hold":
                    send_buyer_status_notice_email(
                        db,
                        order=dict(order),
                        buyer_email=order["buyer_email"],
                        buyer_name=order["buyer_name"],
                        new_status="Hold",
                        reason=reason,
                    )
                flash(f"Order {order['order_code']} updated to {new_status}.", "success")
        except ValueError as err:
            db.execute("ROLLBACK")
            flash(str(err), "danger")

    @app.route("/admin/orders/<int:order_id>/decision", methods=["POST"])
    @admin_required
    def admin_order_decision(order_id: int):
        db = get_db()
        action = request.form.get("action", "").strip().lower()
        tracking_number = request.form.get("tracking_number", "").strip()
        courier_name = request.form.get("courier_name", "Delhivery app").strip() or "Delhivery app"
        rejection_reason = request.form.get("rejection_reason", "").strip()

        if action == "approve":
            _apply_order_status_change(
                db, order_id, "Approved", tracking_number=tracking_number, courier_name=courier_name
            )
        elif action == "reject":
            _apply_order_status_change(db, order_id, "Rejected", reason=rejection_reason)
        else:
            flash("Invalid order decision action.", "danger")
        return redirect(url_for("admin_transactions"))

    @app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
    @admin_required
    def admin_update_order_status(order_id: int):
        db = get_db()
        new_status = request.form.get("status", "").strip()
        tracking_number = request.form.get("tracking_number", "").strip()
        courier_name = request.form.get("courier_name", "Delhivery app").strip() or "Delhivery app"
        reason = request.form.get("rejection_reason", "").strip()
        _apply_order_status_change(
            db,
            order_id,
            new_status,
            tracking_number=tracking_number,
            courier_name=courier_name,
            reason=reason,
        )
        return redirect(url_for("admin_transactions"))

    @app.route("/admin/orders/<int:order_id>/balance-status", methods=["POST"])
    @admin_required
    def admin_update_balance_status(order_id: int):
        db = get_db()
        decision = request.form.get("balance_decision", "").strip().lower()
        row = db.execute(
            """
            SELECT o.*, u.email AS buyer_email, u.name AS buyer_name
            FROM orders o
            JOIN users u ON u.id = o.user_id
            WHERE o.id = ?
            """,
            (order_id,),
        ).fetchone()
        if not row:
            abort(404)

        if decision == "approve":
            db.execute(
                "UPDATE orders SET balance_status = 'Approved' WHERE id = ?",
                (order_id,),
            )
            send_and_log_email(
                db,
                recipient=row["buyer_email"],
                subject=f"Balance Payment Verified: {row['order_code']} | {row['courier_name'] or 'Delhivery app'}",
                body=(
                    f"Hi {row['buyer_name']},\n\n"
                    f"Your remaining balance payment (UTR: {row['balance_transaction_ref']}) for order {row['order_code']} "
                    f"has been VERIFIED.\n\n"
                    f"Your pre-booked order is ready for dispatch via {row['courier_name'] or 'Delhivery app'}.\n"
                    "Thank you for collecting with HotWheels Vault!"
                ),
            )
            flash(f"Verified remaining balance payment for {row['order_code']}.", "success")
        elif decision == "reject":
            db.execute(
                "UPDATE orders SET balance_status = 'Rejected', balance_paid = 0 WHERE id = ?",
                (order_id,),
            )
            send_and_log_email(
                db,
                recipient=row["buyer_email"],
                subject=f"Balance Payment Rejected: {row['order_code']}",
                body=(
                    f"Hi {row['buyer_name']},\n\n"
                    f"Your remaining balance payment submission (UTR: {row['balance_transaction_ref']}) for order {row['order_code']} "
                    "could not be verified. Please log in to My Orders and submit a clear payment screenshot."
                ),
            )
            flash(f"Rejected balance payment for {row['order_code']}; buyer can resubmit.", "warning")
        else:
            flash("Invalid balance decision.", "danger")

        return redirect(url_for("admin_transactions"))

    @app.route("/admin/prebook/<int:product_id>/notify", methods=["POST"])
    @admin_required
    def admin_notify_prebook_customers(product_id: int):
        db = get_db()
        prod = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not prod:
            abort(404)

        mark_in_stock = request.form.get("mark_in_stock") == "1"
        raw_in_stock_qty = request.form.get("in_stock_quantity", "").strip()
        selected_ids = request.form.getlist("selected_order_item_ids")
        now = utc_now_iso()

        if mark_in_stock:
            if raw_in_stock_qty != "":
                try:
                    new_qty = max(0, int(raw_in_stock_qty))
                    db.execute(
                        "UPDATE products SET is_prebook = 0, prebook_in_stock = 1, quantity = ?, updated_at = ? WHERE id = ?",
                        (new_qty, now, product_id),
                    )
                except ValueError:
                    db.execute(
                        "UPDATE products SET is_prebook = 0, prebook_in_stock = 1, updated_at = ? WHERE id = ?",
                        (now, product_id),
                    )
            else:
                db.execute(
                    "UPDATE products SET is_prebook = 0, prebook_in_stock = 1, updated_at = ? WHERE id = ?",
                    (now, product_id),
                )

        if not selected_ids:
            if mark_in_stock:
                flash(f"Marked {prod['car_name']} as in stock (no customers selected for email).", "info")
            else:
                flash("Please select at least one pre-booking customer to email.", "warning")
            return redirect(url_for("admin_prebookings"))

        settings = get_settings(db)
        upi_id = settings.get("upi_id", "hotwheelsvault@okaxis")
        payee_name = settings.get("payee_name", "HotWheels Diecast Vault")

        sent_count = 0
        for raw_id in selected_ids:
            try:
                oi_id = int(raw_id)
            except ValueError:
                continue
            row = db.execute(
                """
                SELECT oi.*, o.order_code, o.id AS ord_id, u.email AS buyer_email, u.name AS buyer_name
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN users u ON u.id = o.user_id
                WHERE oi.id = ? AND oi.product_id = ? AND o.status NOT IN ('Rejected', 'Cancelled')
                """,
                (oi_id, product_id),
            ).fetchone()
            if not row:
                continue

            send_prebook_balance_reminder(
                db,
                product=dict(prod),
                order={"order_code": row["order_code"], "id": row["ord_id"]},
                item=dict(row),
                buyer_email=row["buyer_email"],
                buyer_name=row["buyer_name"],
                upi_id=upi_id,
                payee_name=payee_name,
            )
            db.execute(
                "UPDATE order_items SET balance_reminder_sent_at = ? WHERE id = ?",
                (now, oi_id),
            )
            sent_count += 1

        flash(
            f"Dispatched balance payment reminder email to {sent_count} selected pre-booking customer(s) for {prod['car_name']}.",
            "success",
        )
        return redirect(url_for("admin_prebookings"))

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug, host="0.0.0.0", port=port)
