import io
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app import create_app
from db import get_availability, get_connection


class HotWheelsEcommerceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_hotwheels.db")
        self.receipt_dir = os.path.join(self.tmp_dir.name, "receipts")
        self.product_dir = os.path.join(self.tmp_dir.name, "products")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.db_path,
                "RECEIPT_UPLOAD_DIR": self.receipt_dir,
                "PRODUCT_UPLOAD_DIR": self.product_dir,
                "CSRF_ENABLED": True,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _extract_csrf(self, html_bytes: bytes) -> str:
        html = html_bytes.decode("utf-8")
        m = re.search(r'name="_csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(m, "CSRF token should be present in rendered form")
        return m.group(1)

    def _extract_idempotency_key(self, html_bytes: bytes) -> str:
        html = html_bytes.decode("utf-8")
        m = re.search(r'name="idempotency_key"\s+value="([^"]+)"', html)
        self.assertIsNotNone(m, "idempotency_key should be present in checkout form")
        return m.group(1)

    def _get_product_by_name(self, name: str):
        conn = get_connection(self.db_path)
        try:
            return conn.execute(
                "SELECT * FROM products WHERE car_name = ?", (name,)
            ).fetchone()
        finally:
            conn.close()

    def _register_and_login_buyer(self, client, name: str, email: str, next_url: str = "/"):
        page = client.get(f"/login?next={next_url}")
        csrf = self._extract_csrf(page.data)
        return client.post(
            "/login",
            data={
                "_csrf_token": csrf,
                "login_mode": "buyer_register",
                "name": name,
                "email": email,
                "password": "password123",
                "next": next_url,
            },
            follow_redirects=True,
        )

    def _login_admin(self, client):
        page = client.get("/login?tab=admin")
        csrf = self._extract_csrf(page.data)
        return client.post(
            "/login",
            data={
                "_csrf_token": csrf,
                "login_mode": "admin_login",
                "admin_id": "admin",
                "password": "admin123",
            },
            follow_redirects=True,
        )

    def test_availability_tiers(self):
        self.assertEqual(get_availability(15)["label"], "High")
        self.assertEqual(get_availability(10)["label"], "High")
        self.assertEqual(get_availability(9)["label"], "Limited")
        self.assertEqual(get_availability(4)["label"], "Limited")
        self.assertEqual(get_availability(3)["label"], "Low")
        self.assertEqual(get_availability(1)["label"], "Low")
        self.assertEqual(get_availability(0)["label"], "Out of Stock")

    def test_browse_search_filter_new_tab_links_and_free_cart(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Mini Motors Market", res.data)
        self.assertIn(b"mini_motors_dp.png", res.data)
        self.assertIn(b"images/hero/hero_1.jpg", res.data)
        self.assertIn(b"images/hero/hero_2.jpg", res.data)
        self.assertIn(b"mini_motors_market.42", res.data)
        self.assertIn(b"Mini GT S0021 Porsche 911", res.data)
        self.assertIn(b"/product/", res.data)
        # Internal product links stay in same tab (no target="_blank" on mm-card-title)
        self.assertNotIn(b'target="_blank" rel="noopener" class="mm-card-title"', res.data)

        res_all = self.client.get("/?view=all")
        self.assertIn(b"mm-pagination", res_all.data)
        self.assertIn(b"mm-collection-header", res_all.data)
        self.assertNotIn(b"nav-search-form", res_all.data)
        self.assertNotIn(b"mm-filter-panel", res_all.data)

        res_oldest = self.client.get("/?view=all&sort=oldest")
        self.assertIn(b"BMW M3 E46 GTR", res_oldest.data)

        res_brands = self.client.get("/?view=brands")
        self.assertEqual(res_brands.status_code, 200)
        self.assertIn(b"All Brands", res_brands.data)
        self.assertIn(b"Hot Wheels", res_brands.data)
        self.assertIn(b"Mini GT", res_brands.data)
        self.assertNotIn(b"mm-card-title", res_brands.data)

        res_bmw = self.client.get("/?category=BMW")
        self.assertIn(b"BMW Models", res_bmw.data)
        self.assertIn(b"collection-filter-toggle", res_bmw.data)
        self.assertIn(b"collection-filter-drawer", res_bmw.data)
        self.assertIn(b"SORT: OLDEST", res_bmw.data)
        self.assertIn(b"SORT: PRICE HIGH TO LOW", res_bmw.data)
        self.assertIn(b"SORT: PRICE LOW TO HIGH", res_bmw.data)
        self.assertIn(b"BMW M3 E46 GTR", res_bmw.data)
        self.assertNotIn(b"1969 Dodge Charger R/T", res_bmw.data)

        res_search = self.client.get("/?q=M4&condition=Open+Piece")
        self.assertIn(b"BMW M4 GT3", res_search.data)
        self.assertNotIn(b"BMW M3 E46 GTR", res_search.data)

        # Model-name partial / multi-token matching (not exact match)
        res_partial = self.client.get("/?q=skyline+r34")
        self.assertIn(b"Nissan Skyline GT-R (BNR34)", res_partial.data)
        res_gtr = self.client.get("/?q=gtr")
        self.assertIn(b"BMW M3 E46 GTR", res_gtr.data)
        self.assertIn(b"Nissan Skyline GT-R (BNR34)", res_gtr.data)
        # Non-model words in description shouldn't falsely match unrelated cars
        res_desc_only = self.client.get("/?q=flames")
        self.assertNotIn(b"BMW M3 E46 GTR", res_desc_only.data)

        res_low = self.client.get("/?availability=low")
        self.assertIn(b"McLaren F1 GTR", res_low.data)
        self.assertNotIn(b"BMW M3 E46 GTR", res_low.data)

        csrf = self._extract_csrf(res.data)
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        self.client.post(
            "/cart/add",
            data={"_csrf_token": csrf, "product_id": bmw["id"], "quantity": 2},
            follow_redirects=True,
        )
        cart_res = self.client.get("/cart")
        self.assertIn(b"BMW M3 E46 GTR", cart_res.data)
        self.assertIn(b"998.00", cart_res.data)

        chk_res = self.client.get("/checkout", follow_redirects=False)
        self.assertEqual(chk_res.status_code, 302)
        self.assertIn("/login", chk_res.headers["Location"])

    def test_reject_temporary_and_disposable_emails(self):
        page = self.client.get("/login")
        csrf = self._extract_csrf(page.data)
        bad_emails = [
            "collector@tempmail.com",
            "buyer@mailinator.com",
            "alex+temp@gmail.com",
            "tempmail99@gmail.com",
            "12345678@gmail.com",
            "a.b.c.d.e@gmail.com",
        ]
        for bad in bad_emails:
            res = self.client.post(
                "/login",
                data={
                    "_csrf_token": csrf,
                    "login_mode": "buyer_register",
                    "name": "Test User",
                    "email": bad,
                    "password": "password123",
                },
            )
            self.assertEqual(res.status_code, 400, f"Expected {bad} to be rejected")

        # Register genuine Gmail, then verify dot-alias duplicate is blocked
        ok_res = self._register_and_login_buyer(self.client, "Alex Racer", "alex.racer@gmail.com")
        self.assertEqual(ok_res.status_code, 200)
        csrf = self._extract_csrf(ok_res.data)
        self.client.post("/logout", data={"_csrf_token": csrf})

        page2 = self.client.get("/login")
        csrf2 = self._extract_csrf(page2.data)
        dup_res = self.client.post(
            "/login",
            data={
                "_csrf_token": csrf2,
                "login_mode": "buyer_register",
                "name": "Alex Clone",
                "email": "alexracer@gmail.com",
                "password": "password123",
            },
        )
        self.assertEqual(dup_res.status_code, 409)

    def test_checkout_requires_screenshot_idempotency_and_admin_email(self):
        home = self.client.get("/")
        csrf = self._extract_csrf(home.data)
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        initial_qty = bmw["quantity"]

        self.client.post(
            "/cart/add",
            data={"_csrf_token": csrf, "product_id": bmw["id"], "quantity": 2},
        )
        chk_page = self._register_and_login_buyer(
            self.client, "Racer Alex", "racer.alex@gmail.com", next_url="/checkout"
        )
        idem_key = self._extract_idempotency_key(chk_page.data)
        csrf = self._extract_csrf(chk_page.data)

        # Missing screenshot must fail validation with 400 and NOT reduce stock
        missing_ss = self.client.post(
            "/checkout",
            data={
                "_csrf_token": csrf,
                "idempotency_key": idem_key,
                "shipping_name": "Racer Alex",
                "shipping_phone": "9876543210",
                "shipping_address": "42 Track Lane, Bengaluru 560001",
                "transaction_ref": "UTR434912883920",
                "payment_app": "Google Pay",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(missing_ss.status_code, 400)
        self.assertIn(b"screenshot", missing_ss.data.lower())
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], initial_qty)

        # Valid checkout with screenshot succeeds
        ok_submit = self.client.post(
            "/checkout",
            data={
                "_csrf_token": csrf,
                "idempotency_key": idem_key,
                "shipping_name": "Racer Alex",
                "shipping_phone": "9876543210",
                "shipping_address": "42 Track Lane, Bengaluru 560001",
                "transaction_ref": "UTR434912883920",
                "payment_app": "Google Pay",
                "payment_notes": "Protector please",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nfake"), "upi_proof.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ok_submit.status_code, 200)
        self.assertIn(b"UTR434912883920", ok_submit.data)
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], initial_qty - 2)

        # Idempotent replay does NOT deduct stock again
        replay = self.client.post("/checkout", data={"_csrf_token": csrf, "idempotency_key": idem_key})
        self.assertEqual(replay.status_code, 200)
        self.assertIn(b"Duplicate checkout submission detected via idempotency key", replay.data)
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], initial_qty - 2)

        # Verify Admin notification email was logged to pradeeprdhoni@gmail.com with all details
        conn = get_connection(self.db_path)
        try:
            log = conn.execute(
                "SELECT * FROM email_logs WHERE recipient = 'pradeeprdhoni@gmail.com' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(log)
            self.assertIn("UTR434912883920", log["body"])
            self.assertIn("racer.alex@gmail.com", log["body"])
            self.assertIn("BMW M3 E46 GTR", log["body"])
            self.assertTrue(log["attachment_name"].endswith("upi_proof.png"))
        finally:
            conn.close()

    def test_admin_approve_delhivery_tracking_and_reject_with_reason(self):
        # Buyer 1 places order (to be approved)
        c1 = self.app.test_client()
        home = c1.get("/")
        csrf = self._extract_csrf(home.data)
        porsche = self._get_product_by_name("Porsche 911 GT3 RS (992)")
        start_qty = porsche["quantity"]

        c1.post("/cart/add", data={"_csrf_token": csrf, "product_id": porsche["id"], "quantity": 1})
        chk1 = self._register_and_login_buyer(c1, "Priya Patel", "priya.patel@gmail.com", "/checkout")
        idem1 = self._extract_idempotency_key(chk1.data)
        csrf1 = self._extract_csrf(chk1.data)
        c1.post(
            "/checkout",
            data={
                "_csrf_token": csrf1,
                "idempotency_key": idem1,
                "shipping_name": "Priya Patel",
                "shipping_phone": "9988776655",
                "shipping_address": "101 MG Road, Pune",
                "transaction_ref": "UTR111122223333",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\np1"), "p1.png"),
            },
            content_type="multipart/form-data",
        )

        # Buyer 2 places order (to be rejected)
        c2 = self.app.test_client()
        home2 = c2.get("/")
        csrf2 = self._extract_csrf(home2.data)
        c2.post("/cart/add", data={"_csrf_token": csrf2, "product_id": porsche["id"], "quantity": 1})
        chk2 = self._register_and_login_buyer(c2, "Karan Rao", "karan.rao@gmail.com", "/checkout")
        idem2 = self._extract_idempotency_key(chk2.data)
        csrf2 = self._extract_csrf(chk2.data)
        c2.post(
            "/checkout",
            data={
                "_csrf_token": csrf2,
                "idempotency_key": idem2,
                "shipping_name": "Karan Rao",
                "shipping_phone": "9123456789",
                "shipping_address": "55 Marine Drive, Mumbai",
                "transaction_ref": "UTR999900001111",
                "payment_app": "Paytm",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\np2"), "p2.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(self._get_product_by_name("Porsche 911 GT3 RS (992)")["quantity"], start_qty - 2)

        # Admin logs in
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        csrf_a = self._extract_csrf(dash.data)

        conn = get_connection(self.db_path)
        try:
            orders = conn.execute("SELECT id, transaction_ref FROM orders ORDER BY id ASC").fetchall()
            ord1_id, ord2_id = orders[0]["id"], orders[1]["id"]
        finally:
            conn.close()

        # Approve order 1 with Delhivery app tracking number
        app_res = admin_c.post(
            f"/admin/orders/{ord1_id}/decision",
            data={
                "_csrf_token": csrf_a,
                "action": "approve",
                "tracking_number": "DLV-987654321",
                "courier_name": "Delhivery app",
            },
            follow_redirects=True,
        )
        self.assertEqual(app_res.status_code, 200)
        self.assertIn(b"DLV-987654321", app_res.data)

        # Reject order 2 with optional reason -> stock restored by 1
        csrf_a = self._extract_csrf(app_res.data)
        rej_res = admin_c.post(
            f"/admin/orders/{ord2_id}/decision",
            data={
                "_csrf_token": csrf_a,
                "action": "reject",
                "rejection_reason": "UTR could not be matched in bank statement",
            },
            follow_redirects=True,
        )
        self.assertEqual(rej_res.status_code, 200)
        self.assertEqual(self._get_product_by_name("Porsche 911 GT3 RS (992)")["quantity"], start_qty - 1)

        # Verify confirmation & rejection emails logged for respective buyers
        conn = get_connection(self.db_path)
        try:
            mail1 = conn.execute(
                "SELECT * FROM email_logs WHERE recipient = 'priya.patel@gmail.com' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(mail1)
            self.assertIn("DLV-987654321", mail1["body"])
            self.assertIn("Delhivery app", mail1["body"])

            mail2 = conn.execute(
                "SELECT * FROM email_logs WHERE recipient = 'karan.rao@gmail.com' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(mail2)
            self.assertIn("UTR could not be matched in bank statement", mail2["body"])
        finally:
            conn.close()

    def test_prebook_workflow_and_balance_reminder_emails(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        csrf_a = self._extract_csrf(dash.data)

        # Admin adds a Pre-Booking Hot Wheels car (5 cars, INR 1000 total, INR 300 advance)
        add_pb = admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": csrf_a,
                "car_name": "Nissan Skyline R34 Kaido Prebook",
                "category": "JDM",
                "condition": "Sealed",
                "price": "1000",
                "quantity": "5",
                "is_prebook": "1",
                "prebook_advance_amount": "300",
                "series": "Kaido House",
                "year": "2026",
                "color": "Bayside Blue",
                "description": "Pre-booking import drop.",
            },
            follow_redirects=True,
        )
        self.assertEqual(add_pb.status_code, 200)
        pb_prod = self._get_product_by_name("Nissan Skyline R34 Kaido Prebook")
        self.assertEqual(pb_prod["is_prebook"], 1)
        self.assertEqual(pb_prod["prebook_total_slots"], 5)
        self.assertEqual(pb_prod["prebook_advance_amount"], 300.0)

        # Buyer A pre-books 1 car (pays 300 advance now)
        b1 = self.app.test_client()
        pdp = b1.get(f"/product/{pb_prod['id']}")
        self.assertEqual(pdp.status_code, 200)
        self.assertIn(b"300.00", pdp.data)
        self.assertIn(b"700.00", pdp.data)
        csrf_b1 = self._extract_csrf(pdp.data)
        b1.post("/cart/add", data={"_csrf_token": csrf_b1, "product_id": pb_prod["id"], "quantity": 1})
        chk1 = self._register_and_login_buyer(b1, "Buyer One", "buyer.one@gmail.com", "/checkout")
        self.assertIn(b"300.00", chk1.data)
        b1.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk1.data),
                "idempotency_key": self._extract_idempotency_key(chk1.data),
                "shipping_name": "Buyer One",
                "shipping_phone": "9000011111",
                "shipping_address": "11 Race St, Delhi",
                "transaction_ref": "UTRPREBOOK01",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\npb1"), "pb1.png"),
            },
            content_type="multipart/form-data",
        )

        # Buyer B pre-books 1 car
        b2 = self.app.test_client()
        pdp2 = b2.get(f"/product/{pb_prod['id']}")
        b2.post("/cart/add", data={"_csrf_token": self._extract_csrf(pdp2.data), "product_id": pb_prod["id"], "quantity": 1})
        chk2 = self._register_and_login_buyer(b2, "Buyer Two", "buyer.two@gmail.com", "/checkout")
        b2.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk2.data),
                "idempotency_key": self._extract_idempotency_key(chk2.data),
                "shipping_name": "Buyer Two",
                "shipping_phone": "9000022222",
                "shipping_address": "22 Drift Ave, Kochi",
                "transaction_ref": "UTRPREBOOK02",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\npb2"), "pb2.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(self._get_product_by_name("Nissan Skyline R34 Kaido Prebook")["quantity"], 3)

        # Admin marks in stock & selects ONLY Buyer One to receive remaining balance email
        conn = get_connection(self.db_path)
        try:
            oi1 = conn.execute(
                """
                SELECT oi.id FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN users u ON u.id = o.user_id
                WHERE u.email = 'buyer.one@gmail.com' AND oi.product_id = ?
                """,
                (pb_prod["id"],),
            ).fetchone()["id"]
        finally:
            conn.close()

        dash2 = admin_c.get("/admin/prebookings")
        csrf_a2 = self._extract_csrf(dash2.data)
        notify_res = admin_c.post(
            f"/admin/prebook/{pb_prod['id']}/notify",
            data={
                "_csrf_token": csrf_a2,
                "mark_in_stock": "1",
                "selected_order_item_ids": [str(oi1)],
            },
            follow_redirects=True,
        )
        self.assertEqual(notify_res.status_code, 200)
        self.assertIn(b"Converted to In Stock", notify_res.data)

        conn = get_connection(self.db_path)
        try:
            rem1 = conn.execute(
                "SELECT * FROM email_logs WHERE recipient = 'buyer.one@gmail.com' AND subject LIKE 'In Stock Now:%'"
            ).fetchone()
            rem2 = conn.execute(
                "SELECT * FROM email_logs WHERE recipient = 'buyer.two@gmail.com' AND subject LIKE 'In Stock Now:%'"
            ).fetchone()
            self.assertIsNotNone(rem1)
            self.assertIn("INR 700.00", rem1["body"])
            self.assertIn("hotwheelsvault@okaxis", rem1["body"])
            self.assertIsNone(rem2)
        finally:
            conn.close()

    def test_product_detail_page_and_multi_media_limits(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        csrf_a = self._extract_csrf(dash.data)

        # Upload 9 photos + 3 videos -> server must cap at 8 photos and 2 videos
        photos = [(io.BytesIO(b"\x89PNG\r\n\x1a\nimg"), f"car_{i}.png") for i in range(9)]
        videos = [(io.BytesIO(b"\x00\x00\x00\x18ftypmp42"), f"vid_{i}.mp4") for i in range(3)]

        res = admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": csrf_a,
                "car_name": "Ferrari F40 Competizione",
                "category": "__custom__",
                "custom_category": "Ferrari",
                "condition": "Sealed",
                "price": "899",
                "quantity": "6",
                "series": "Collector Elite",
                "year": "2025",
                "color": "Rosso Corsa",
                "description": "Full detailed description with opening rear clamshell.",
                "product_images": photos,
                "product_videos": videos,
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        prod = self._get_product_by_name("Ferrari F40 Competizione")
        self.assertIsNotNone(prod)

        conn = get_connection(self.db_path)
        try:
            img_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM product_media WHERE product_id = ? AND media_type = 'image'",
                (prod["id"],),
            ).fetchone()["c"]
            vid_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM product_media WHERE product_id = ? AND media_type = 'video'",
                (prod["id"],),
            ).fetchone()["c"]
            self.assertEqual(img_cnt, 8)
            self.assertEqual(vid_cnt, 2)
        finally:
            conn.close()

        # Product detail page renders all 8 photos, 2 videos, and full description
        pdp = self.client.get(f"/product/{prod['id']}")
        self.assertEqual(pdp.status_code, 200)
        self.assertIn(b"Full detailed description with opening rear clamshell.", pdp.data)
        self.assertIn(b"8 photos", pdp.data)
        self.assertIn(b"2 videos", pdp.data)
        self.assertIn(b"VIDEO 1", pdp.data)
        self.assertIn(b"VIDEO 2", pdp.data)

    def test_split_admin_pages_collapsible_inventory_edit_page_and_gmail_settings(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"Total Revenue", dash.data)
        self.assertIn(b"Total Profit", dash.data)
        # Dashboard should NOT cram inventory or email log tables onto /admin
        self.assertNotIn(b"Email Notification Logs (Last 60)", dash.data)

        # Save UPI + Resend API settings on Payment Setup page
        pay_page = admin_c.get("/admin/payment")
        self.assertEqual(pay_page.status_code, 200)
        csrf = self._extract_csrf(pay_page.data)
        save_res = admin_c.post(
            "/admin/settings/upi",
            data={
                "_csrf_token": csrf,
                "upi_id": "pradeep@okaxis",
                "payee_name": "Pradeep HotWheels",
                "store_note": "Pay exact amount",
                "admin_notify_email": "pradeeprdhoni@gmail.com",
                "resend_from_email": "onboarding@resend.dev",
                "resend_api_key": "re_test_dummy_key_123",
            },
            follow_redirects=True,
        )
        self.assertEqual(save_res.status_code, 200)
        self.assertIn(b"Resend Ready", save_res.data)
        conn = get_connection(self.db_path)
        try:
            key_val = conn.execute("SELECT value FROM settings WHERE key = 'resend_api_key'").fetchone()["value"]
            self.assertEqual(key_val, "re_test_dummy_key_123")
        finally:
            conn.close()

        # Check all dedicated admin pages render cleanly
        for route in (
            "/admin/add-car",
            "/admin/add-car?mode=bulk",
            "/admin/payment",
            "/admin/coupons",
            "/admin/transactions",
            "/admin/prebookings",
            "/admin/inventory",
            "/admin/revenue",
            "/admin/users",
            "/admin/logs",
        ):
            r = admin_c.get(route)
            self.assertEqual(r.status_code, 200, f"Route {route} failed")

        # Inventory has collapsible <details>, filters work, and NO inline file inputs
        inv_all = admin_c.get("/admin/inventory")
        self.assertIn(b"<details", inv_all.data)
        self.assertNotIn(b'type="file"', inv_all.data)
        self.assertIn(b"Edit / Media", inv_all.data)
        self.assertIn(b"Quick Edit", inv_all.data)

        inv_low = admin_c.get("/admin/inventory?availability=low")
        self.assertIn(b"McLaren F1 GTR", inv_low.data)
        self.assertNotIn(b"BMW M3 E46 GTR", inv_low.data)

        inv_high = admin_c.get("/admin/inventory?availability=high")
        self.assertIn(b"BMW M3 E46 GTR", inv_high.data)
        self.assertNotIn(b"McLaren F1 GTR", inv_high.data)

        # Dedicated Edit Product page updates price, stock, description, and media
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        edit_page = admin_c.get(f"/admin/products/{bmw['id']}/edit")
        self.assertEqual(edit_page.status_code, 200)
        csrf_e = self._extract_csrf(edit_page.data)
        upd = admin_c.post(
            f"/admin/products/{bmw['id']}/edit",
            data={
                "_csrf_token": csrf_e,
                "car_name": "BMW M3 E46 GTR",
                "category": "BMW",
                "condition": "Sealed",
                "price": "599",
                "quantity": "15",
                "series": "Car Culture",
                "year": "2024",
                "color": "Laguna Seca Blue",
                "description": "Updated collector description from edit page.",
                "product_images": [(io.BytesIO(b"\x89PNG\r\n\x1a\nnew"), "extra.png")],
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(upd.status_code, 200)
        self.assertIn(b"Updated collector description from edit page.", upd.data)
        updated_bmw = self._get_product_by_name("BMW M3 E46 GTR")
        self.assertEqual(updated_bmw["price"], 599.0)
        self.assertEqual(updated_bmw["quantity"], 15)

    def test_dropdown_status_hold_lock_reject_resubmit_and_cancel_lock(self):
        # Buyer 1 places order -> Hold -> Approved (locked)
        b1 = self.app.test_client()
        home = b1.get("/")
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        start_qty = bmw["quantity"]
        b1.post("/cart/add", data={"_csrf_token": self._extract_csrf(home.data), "product_id": bmw["id"], "quantity": 1})
        chk1 = self._register_and_login_buyer(b1, "Buyer Hold", "buyer.hold@gmail.com", "/checkout")
        b1.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk1.data),
                "idempotency_key": self._extract_idempotency_key(chk1.data),
                "shipping_name": "Buyer Hold",
                "shipping_phone": "9888877777",
                "shipping_address": "10 Pit Lane, Chennai",
                "transaction_ref": "UTRHOLD001",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nh1"), "h1.png"),
            },
            content_type="multipart/form-data",
        )

        # Buyer 2 places order -> Rejected ("Improper screenshot") -> Buyer Resubmits -> Cancelled (locked)
        b2 = self.app.test_client()
        home2 = b2.get("/")
        b2.post("/cart/add", data={"_csrf_token": self._extract_csrf(home2.data), "product_id": bmw["id"], "quantity": 1})
        chk2 = self._register_and_login_buyer(b2, "Buyer Retry", "buyer.retry@gmail.com", "/checkout")
        b2.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk2.data),
                "idempotency_key": self._extract_idempotency_key(chk2.data),
                "shipping_name": "Buyer Retry",
                "shipping_phone": "9777766666",
                "shipping_address": "20 Drift Rd, Pune",
                "transaction_ref": "UTRBAD002",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nbad"), "bad.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], start_qty - 2)

        conn = get_connection(self.db_path)
        try:
            ords = conn.execute("SELECT id, order_code FROM orders ORDER BY id ASC").fetchall()
            ord1_id, ord1_code = ords[0]["id"], ords[0]["order_code"]
            ord2_id, ord2_code = ords[1]["id"], ords[1]["order_code"]
        finally:
            conn.close()

        admin_c = self.app.test_client()
        self._login_admin(admin_c)
        tx = admin_c.get("/admin/transactions")
        csrf_a = self._extract_csrf(tx.data)

        # 1. Move Order 1 to Hold via dropdown (stock stays deducted)
        hold_res = admin_c.post(
            f"/admin/orders/{ord1_id}/status",
            data={
                "_csrf_token": csrf_a,
                "status": "Hold",
                "rejection_reason": "Verifying bank statement",
            },
            follow_redirects=True,
        )
        self.assertEqual(hold_res.status_code, 200)
        self.assertIn(b"Hold", hold_res.data)
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], start_qty - 2)

        # 2. Approve Order 1 via dropdown -> automatically shipped via Delhivery app (Admin can still update tracking anytime)
        csrf_a = self._extract_csrf(hold_res.data)
        app_res = admin_c.post(
            f"/admin/orders/{ord1_id}/status",
            data={
                "_csrf_token": csrf_a,
                "status": "Approved",
                "tracking_number": "DLV-555111222",
                "courier_name": "Delhivery app",
            },
            follow_redirects=True,
        )
        self.assertIn(b"DLV-555111222", app_res.data)
        self.assertIn(b"Save / Send Tracking", app_res.data)

        # 3. Admin can update tracking number or change order status anytime without lock
        csrf_a = self._extract_csrf(app_res.data)
        retrack_res = admin_c.post(
            f"/admin/orders/{ord1_id}/status",
            data={
                "_csrf_token": csrf_a,
                "status": "Approved",
                "tracking_number": "DLV-999888777",
                "courier_name": "Delhivery app",
            },
            follow_redirects=True,
        )
        self.assertIn(b"DLV-999888777", retrack_res.data)
        conn = get_connection(self.db_path)
        try:
            row1 = conn.execute("SELECT status, tracking_number FROM orders WHERE id = ?", (ord1_id,)).fetchone()
            self.assertEqual(row1["status"], "Approved")
            self.assertEqual(row1["tracking_number"], "DLV-999888777")
        finally:
            conn.close()

        # 4. Reject Order 2 with reason "Improper screenshot" -> stock restored
        csrf_a = self._extract_csrf(retrack_res.data)
        rej_res = admin_c.post(
            f"/admin/orders/{ord2_id}/status",
            data={
                "_csrf_token": csrf_a,
                "status": "Rejected",
                "rejection_reason": "Improper screenshot",
            },
            follow_redirects=True,
        )
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], start_qty - 1)

        # Buyer 2 sees rejection reason and resubmits valid UTR & screenshot
        orders_b2 = b2.get("/orders")
        self.assertIn(b"Improper screenshot", orders_b2.data)
        detail_b2 = b2.get(f"/orders/{ord2_code}")
        self.assertIn(b"Resubmit Payment Details", detail_b2.data)
        resub = b2.post(
            f"/orders/{ord2_code}/resubmit",
            data={
                "_csrf_token": self._extract_csrf(detail_b2.data),
                "transaction_ref": "UTRGOOD999",
                "payment_app": "PhonePe",
                "payment_notes": "Uploaded clear SS now",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\ngood"), "good.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(resub.status_code, 200)
        self.assertIn(b"UTRGOOD999", resub.data)
        self.assertIn(b"Pending Verification", resub.data)
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], start_qty - 2)

        # 5. Admin cancels Order 2 -> stock restored; buyer still locked out, admin can reopen if needed
        tx2 = admin_c.get("/admin/transactions")
        can_res = admin_c.post(
            f"/admin/orders/{ord2_id}/status",
            data={
                "_csrf_token": self._extract_csrf(tx2.data),
                "status": "Cancelled",
                "rejection_reason": "Buyer requested cancel",
            },
            follow_redirects=True,
        )
        self.assertEqual(can_res.status_code, 200)
        self.assertIn(b"Cancelled", can_res.data)
        self.assertEqual(self._get_product_by_name("BMW M3 E46 GTR")["quantity"], start_qty - 1)

        # Buyer 2 cannot resubmit or change a Cancelled order
        detail_cancelled = b2.get(f"/orders/{ord2_code}")
        self.assertNotIn(b"Resubmit Payment Details &amp; Screenshot", detail_cancelled.data)
        blocked_resub = b2.post(
            f"/orders/{ord2_code}/resubmit",
            data={
                "_csrf_token": self._extract_csrf(detail_cancelled.data),
                "transaction_ref": "UTRTRYAGAIN",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nx"), "x.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Cancelled or Approved orders cannot be changed", blocked_resub.data)

    def test_prebook_switches_to_instock_and_shows_balance_in_my_orders(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        csrf_a = self._extract_csrf(dash.data)

        # Admin adds Pre-Booking car: price=500, advance=400, slots=6
        admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": csrf_a,
                "car_name": "Mazda RX7 FD Prebook",
                "category": "JDM",
                "condition": "Sealed",
                "price": "500",
                "quantity": "6",
                "is_prebook": "1",
                "prebook_advance_amount": "400",
                "series": "Boulevard",
                "year": "2026",
                "color": "Yellow",
                "description": "Pre-book drop.",
            },
            follow_redirects=True,
        )
        pb_prod = self._get_product_by_name("Mazda RX7 FD Prebook")

        # Buyer pre-books 2 cars -> pays 800 advance now, balance = 200 (full = 1000)
        buyer_c = self.app.test_client()
        pdp = buyer_c.get(f"/product/{pb_prod['id']}")
        self.assertIn(b"PRE-BOOKING", pdp.data)
        buyer_c.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(pdp.data), "product_id": pb_prod["id"], "quantity": 2},
        )
        chk = self._register_and_login_buyer(buyer_c, "Racer Two", "racer.two@gmail.com", "/checkout")
        self.assertIn(b"800.00", chk.data)
        confirm = buyer_c.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk.data),
                "idempotency_key": self._extract_idempotency_key(chk.data),
                "shipping_name": "Racer Two",
                "shipping_phone": "9888811111",
                "shipping_address": "88 Apex Rd, Mumbai",
                "transaction_ref": "UTRADV800",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nadv"), "adv.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(confirm.status_code, 200)

        # Admin marks car In Stock (setting quantity=2 -> Low availability) and notifies buyer
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT oi.id AS oi_id, o.id AS ord_id, o.order_code FROM order_items oi JOIN orders o ON o.id = oi.order_id WHERE oi.product_id = ?",
                (pb_prod["id"],),
            ).fetchone()
            oi_id, ord_id, order_code = row["oi_id"], row["ord_id"], row["order_code"]
        finally:
            conn.close()

        pb_page = admin_c.get("/admin/prebookings")
        admin_c.post(
            f"/admin/prebook/{pb_prod['id']}/notify",
            data={
                "_csrf_token": self._extract_csrf(pb_page.data),
                "mark_in_stock": "1",
                "in_stock_quantity": "2",
                "selected_order_item_ids": [str(oi_id)],
            },
            follow_redirects=True,
        )

        # Verify car switched from Pre-Order to regular In Stock (Low) on Product Detail & Storefront
        updated_prod = self._get_product_by_name("Mazda RX7 FD Prebook")
        self.assertEqual(updated_prod["is_prebook"], 0)
        self.assertEqual(updated_prod["prebook_in_stock"], 1)
        self.assertEqual(updated_prod["quantity"], 2)
        pdp_after = buyer_c.get(f"/product/{pb_prod['id']}")
        self.assertNotIn(b"PRE-BOOKING OPEN", pdp_after.data)
        self.assertIn(b"Low", pdp_after.data)
        self.assertIn(b"500.00", pdp_after.data)

        # Verify Buyer's My Orders page displays Paid 800.00, Balance 200.00, Total 1000.00
        my_orders = buyer_c.get("/orders")
        self.assertEqual(my_orders.status_code, 200)
        self.assertIn(b"800.00", my_orders.data)
        self.assertIn(b"200.00", my_orders.data)
        self.assertIn(b"1000.00", my_orders.data)
        self.assertIn(b"Pay Remaining", my_orders.data)

        # Buyer opens order detail and submits remaining 200.00 balance payment
        ord_detail = buyer_c.get(f"/orders/{order_code}")
        self.assertIn(b"Pay Remaining Pre-Booking Balance", ord_detail.data)
        bal_res = buyer_c.post(
            f"/orders/{order_code}/pay-balance",
            data={
                "_csrf_token": self._extract_csrf(ord_detail.data),
                "balance_transaction_ref": "UTRBAL200",
                "balance_payment_app": "PhonePe",
                "balance_receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nbal"), "bal.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(bal_res.status_code, 200)
        self.assertIn(b"UTRBAL200", bal_res.data)
        self.assertIn(b"Pending Verification", bal_res.data)

        # Admin verifies balance payment -> fully paid, balance remaining = 0.00
        tx_page = admin_c.get("/admin/transactions")
        self.assertIn(b"Verify Balance", tx_page.data)
        admin_c.post(
            f"/admin/orders/{ord_id}/balance-status",
            data={"_csrf_token": self._extract_csrf(tx_page.data), "balance_decision": "approve"},
            follow_redirects=True,
        )
        final_orders = buyer_c.get("/orders")
        self.assertIn(b"Balance Payment Verified", final_orders.data)
        self.assertIn(b"1000.00 paid", final_orders.data)

        # Verify total revenue on Admin Dashboard & Revenue page includes both 800 advance + 200 balance = 1000.00
        dash_after = admin_c.get("/admin")
        self.assertIn(b"1000.00", dash_after.data)
        rev_page = admin_c.get("/admin/revenue")
        self.assertIn(b"1000.00", rev_page.data)
        self.assertIn(b"800.00", rev_page.data)
        self.assertIn(b"200.00", rev_page.data)

    def test_resend_dispatch_and_monthly_revenue_filtering(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        admin_c.post(
            "/admin/settings/upi",
            data={
                "_csrf_token": self._extract_csrf(dash.data),
                "upi_id": "8197370851@ybl",
                "payee_name": "HotWheels Vault",
                "store_note": "Pay exact",
                "admin_notify_email": "pradeeprdhoni@gmail.com",
                "resend_from_email": "onboarding@resend.dev",
                "resend_api_key": "re_test_key_mock",
            },
        )

        # Verify Resend API call sends from onboarding@resend.dev with reply_to=pradeeprdhoni@gmail.com
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("mailer.requests.post", return_value=mock_resp) as mock_post:
            dash2 = admin_c.get("/admin")
            test_res = admin_c.post(
                "/admin/settings/test-email",
                data={
                    "_csrf_token": self._extract_csrf(dash2.data),
                    "test_recipient": "pradeer2004@gmail.com",
                },
                follow_redirects=True,
            )
            self.assertEqual(test_res.status_code, 200)
            self.assertIn(b"Test email sent via Resend", test_res.data)
            self.assertTrue(mock_post.called)
            sent_json = mock_post.call_args.kwargs["json"]
            self.assertEqual(sent_json["from"], "HotWheels Vault <onboarding@resend.dev>")
            self.assertEqual(sent_json["reply_to"], "pradeeprdhoni@gmail.com")
            self.assertEqual(sent_json["to"], ["pradeer2004@gmail.com"])

        # Seed a buyer + pre-book order across two months: 200 advance in 2026-11, 800 balance in 2026-12
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "INSERT INTO users (name, email, canonical_email, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                ("Month Buyer", "month.buyer@gmail.com", "monthbuyer@gmail.com", "hash", "2026-11-05 10:00:00 UTC"),
            )
            uid = conn.execute("SELECT id FROM users WHERE email = 'month.buyer@gmail.com'").fetchone()["id"]
            conn.execute(
                """
                INSERT INTO orders (
                    order_code, user_id, idempotency_key, order_type, total_amount,
                    shipping_name, shipping_phone, shipping_address, upi_id_used,
                    transaction_ref, payment_app, receipt_filename, status,
                    balance_paid, balance_transaction_ref, balance_status, balance_paid_at, created_at
                ) VALUES (?, ?, ?, 'prebook', 200.0, 'Month Buyer', '9999900000', 'Address 1', '8197370851@ybl',
                          'UTR200NOV', 'GPay', 'r.png', 'Approved',
                          800.0, 'UTR800DEC', 'Approved', '2026-12-10 12:00:00 UTC', '2026-11-15 09:00:00 UTC')
                """,
                ("HW-MONTH01", uid, "idem-month-01"),
            )
        finally:
            conn.close()

        rev_all = admin_c.get("/admin/revenue?month=all")
        self.assertIn(b"1000.00", rev_all.data)

        rev_nov = admin_c.get("/admin/revenue?month=2026-11")
        self.assertIn(b"200.00", rev_nov.data)
        self.assertNotIn(b"UTR800DEC", rev_nov.data)

        rev_dec = admin_c.get("/admin/revenue?month=2026-12")
        self.assertIn(b"800.00", rev_dec.data)
        self.assertNotIn(b"UTR200NOV", rev_dec.data)

    def test_packaging_scale_cost_price_profit_and_mobile_ui(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        self.assertIn(b"mobile-bottom-nav", dash.data)

        add_page = admin_c.get("/admin/add-car?mode=single")
        self.assertEqual(add_page.status_code, 200)
        self.assertIn(b"PACKAGING FORMAT", add_page.data)
        self.assertIn(b"COST PRICE", add_page.data)
        self.assertIn(b"PRICE (", add_page.data)
        self.assertNotIn(b"MRP (", add_page.data)
        self.assertIn(b"New/Sealed", add_page.data)
        self.assertIn(b"Mint / Loose", add_page.data)
        self.assertIn(b"Damaged Card / Blister", add_page.data)

        # Add car bought at cost_price=200, selling at price=300, Both (Box+Blister), scale=1:43, condition=New/Sealed
        csrf_a = self._extract_csrf(add_page.data)
        add_res = admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": csrf_a,
                "car_name": "MiniGT Nissan GT-R Liberty Walk",
                "category": "JDM",
                "packaging_format": "Both (Box+Blister)",
                "scale": "1:43",
                "condition": "New/Sealed",
                "model_number": "MGT00123",
                "price": "300",
                "cost_price": "200",
                "quantity": "4",
                "series": "Kaido",
                "year": "2026",
                "color": "White",
                "description": "Collector scale model.",
            },
            follow_redirects=True,
        )
        self.assertEqual(add_res.status_code, 200)
        car = self._get_product_by_name("MiniGT Nissan GT-R Liberty Walk")
        self.assertEqual(car["packaging_format"], "Both (Box+Blister)")
        self.assertEqual(car["scale"], "1:43")
        self.assertEqual(car["condition"], "New/Sealed")
        self.assertEqual(car["cost_price"], 200.0)
        self.assertEqual(car["price"], 300.0)
        self.assertEqual(car["model_number"], "MGT00123")

        # Storefront & Product Detail show packaging, scale, and mobile bottom nav
        buyer_c = self.app.test_client()
        home = buyer_c.get("/")
        self.assertIn(b"mobile-bottom-nav", home.data)
        self.assertIn(b"Both (Box+Blister)", home.data)
        self.assertIn(b"1:43", home.data)

        pdp = buyer_c.get(f"/product/{car['id']}")
        self.assertIn(b"Both (Box+Blister)", pdp.data)
        self.assertIn(b"1:43", pdp.data)
        self.assertIn(b"MGT00123", pdp.data)

        # Cart uses card layout (no squished data-table) and checkout calculates profit
        buyer_c.post("/cart/add", data={"_csrf_token": self._extract_csrf(pdp.data), "product_id": car["id"], "quantity": 1})
        cart_page = buyer_c.get("/cart")
        self.assertIn(b"cart-item-card", cart_page.data)
        self.assertNotIn(b"data-table", cart_page.data)

        chk = self._register_and_login_buyer(buyer_c, "Profit Buyer", "profit.buyer@gmail.com", "/checkout")
        buyer_c.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk.data),
                "idempotency_key": self._extract_idempotency_key(chk.data),
                "shipping_name": "Profit Buyer",
                "shipping_phone": "9876500000",
                "shipping_address": "10 Profit Street, Bengaluru",
                "transaction_ref": "UTRPROFIT300",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\np"), "p.png"),
            },
            content_type="multipart/form-data",
        )

        # Admin Dashboard & Revenue show Revenue=300.00, Cost=200.00, Net Profit=100.00
        dash2 = admin_c.get("/admin")
        self.assertIn(b"300.00", dash2.data)
        self.assertIn(b"100.00", dash2.data)
        rev = admin_c.get("/admin/revenue")
        self.assertIn(b"300.00", rev.data)
        self.assertIn(b"200.00", rev.data)
        self.assertIn(b"100.00", rev.data)

        # Edit page supports custom scale via 'Other'
        edit_p = admin_c.get(f"/admin/products/{car['id']}/edit")
        admin_c.post(
            f"/admin/products/{car['id']}/edit",
            data={
                "_csrf_token": self._extract_csrf(edit_p.data),
                "car_name": "MiniGT Nissan GT-R Liberty Walk",
                "category": "JDM",
                "packaging_format": "Acrylic",
                "scale": "Other",
                "custom_scale": "1:32",
                "condition": "Open Piece",
                "price": "300",
                "cost_price": "200",
                "quantity": "3",
                "series": "Kaido",
                "year": "2026",
                "color": "White",
                "description": "Updated scale & acrylic.",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        car_after = self._get_product_by_name("MiniGT Nissan GT-R Liberty Walk")
        self.assertEqual(car_after["packaging_format"], "Acrylic")
        self.assertEqual(car_after["scale"], "1:32")
        self.assertEqual(car_after["condition"], "Open Piece")

    def test_bulk_drop_and_coupon_limit_expiration(self):
        admin_c = self.app.test_client()
        self._login_admin(admin_c)

        # 1. Bulk Drop adds multiple cars at once
        bulk_page = admin_c.get("/admin/add-car?mode=bulk")
        self.assertEqual(bulk_page.status_code, 200)
        csrf_b = self._extract_csrf(bulk_page.data)
        bulk_res = admin_c.post(
            "/admin/products/bulk-add",
            data={
                "_csrf_token": csrf_b,
                "bulk_car_name": ["Bulk Porsche 935", "Bulk Supra MK4"],
                "bulk_category": ["Porsche", "JDM"],
                "bulk_custom_category": ["", ""],
                "bulk_packaging_format": ["Box", "Blister"],
                "bulk_scale": ["1:64", "1:43"],
                "bulk_custom_scale": ["", ""],
                "bulk_condition": ["New/Sealed", "Mint / Loose"],
                "bulk_model_number": ["B01", "B02"],
                "bulk_price": ["400", "500"],
                "bulk_cost_price": ["250", "350"],
                "bulk_quantity": ["10", "10"],
                "bulk_series": ["Car Culture", "Boulevard"],
                "bulk_year": ["2025", "2025"],
                "bulk_color": ["Red", "Orange"],
                "bulk_description": ["Bulk 1", "Bulk 2"],
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(bulk_res.status_code, 200)
        self.assertIn(b"Bulk Porsche 935", bulk_res.data)
        self.assertIn(b"Bulk Supra MK4", bulk_res.data)

        # 2. Admin creates random coupon with Rs 50 discount for max 5 customers
        c_page = admin_c.get("/admin/coupons")
        c_res = admin_c.post(
            "/admin/coupons/create",
            data={
                "_csrf_token": self._extract_csrf(c_page.data),
                "discount_type": "fixed",
                "discount_value": "50",
                "max_uses": "5",
            },
            follow_redirects=True,
        )
        self.assertEqual(c_res.status_code, 200)

        conn = get_connection(self.db_path)
        try:
            coupon = conn.execute("SELECT * FROM coupons ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIsNotNone(coupon)
            self.assertTrue(coupon["code"].startswith("HW-"))
            self.assertEqual(coupon["max_uses"], 5)
            code = coupon["code"]
        finally:
            conn.close()

        car1 = self._get_product_by_name("Bulk Porsche 935")

        # First 5 buyers redeem the coupon successfully (pay 350 instead of 400)
        for i in range(5):
            bc = self.app.test_client()
            home = bc.get("/")
            bc.post("/cart/add", data={"_csrf_token": self._extract_csrf(home.data), "product_id": car1["id"], "quantity": 1})
            chk = self._register_and_login_buyer(bc, f"User {i}", f"coupon.user{i}@gmail.com", "/checkout")
            app_res = bc.post(
                "/checkout/apply-coupon",
                data={"_csrf_token": self._extract_csrf(chk.data), "coupon_code": code},
                follow_redirects=True,
            )
            self.assertIn(b"350.00", app_res.data)
            ord_res = bc.post(
                "/checkout",
                data={
                    "_csrf_token": self._extract_csrf(app_res.data),
                    "idempotency_key": self._extract_idempotency_key(app_res.data),
                    "coupon_code": code,
                    "shipping_name": f"User {i}",
                    "shipping_phone": "9999900001",
                    "shipping_address": "100 Speed Way",
                    "transaction_ref": f"UTRCOUP{i}",
                    "payment_app": "Google Pay",
                    "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), f"c{i}.png"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(ord_res.status_code, 200)
            self.assertIn(b"50.00", ord_res.data)

        # 6th customer tries to apply the same coupon -> expired!
        bc6 = self.app.test_client()
        home6 = bc6.get("/")
        bc6.post("/cart/add", data={"_csrf_token": self._extract_csrf(home6.data), "product_id": car1["id"], "quantity": 1})
        chk6 = self._register_and_login_buyer(bc6, "User Six", "coupon.user6@gmail.com", "/checkout")
        exp_res = bc6.post(
            "/checkout/apply-coupon",
            data={"_csrf_token": self._extract_csrf(chk6.data), "coupon_code": code},
            follow_redirects=True,
        )
        self.assertIn(b"expired", exp_res.data.lower())
        self.assertIn(b"400.00", exp_res.data)

    def test_quick_edit_unified_drop_toggle_and_mobile_filters(self):
        # 1. Default homepage keeps header search clean (no congested filter box); collection view has filter-scroll-row
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"mobile-search-toggle", home.data)
        self.assertIn(b"bnav-4", home.data)
        self.assertNotIn(b"mm-filter-panel", home.data)

        all_view = self.client.get("/?view=all")
        self.assertEqual(all_view.status_code, 200)
        self.assertIn(b"filter-scroll-row", all_view.data)

        # 2. Admin /admin/add-car contains both Single Drop and Bulk Drop panels on the same page
        admin_c = self.app.test_client()
        self._login_admin(admin_c)
        add_page = admin_c.get("/admin/add-car")
        self.assertEqual(add_page.status_code, 200)
        self.assertIn(b"single-drop-panel", add_page.data)
        self.assertIn(b"bulk-drop-panel", add_page.data)
        self.assertIn(b"filter-scroll-row", admin_c.get("/admin/inventory").data)

        # 3. Quick Edit updates price, cost_price, quantity, eta, po_deadline and renders on PDP
        car = self._get_product_by_name("Nissan Skyline GT-R (BNR34)")
        inv_page = admin_c.get("/admin/inventory")
        self.assertIn(b"quick-edit-modal", inv_page.data)
        self.assertIn(b"COST PRICE (&#8377;) OPTIONAL", inv_page.data)

        qe_res = admin_c.post(
            f"/admin/products/{car['id']}/update",
            data={
                "_csrf_token": self._extract_csrf(inv_page.data),
                "price": "4499",
                "cost_price": "3200",
                "quantity": "3",
                "eta": "Q4 2025",
                "po_deadline": "2025-11-30",
                "next": "/admin/inventory",
            },
            follow_redirects=True,
        )
        self.assertEqual(qe_res.status_code, 200)
        updated = self._get_product_by_name("Nissan Skyline GT-R (BNR34)")
        self.assertEqual(updated["price"], 4499.0)
        self.assertEqual(updated["cost_price"], 3200.0)
        self.assertEqual(updated["quantity"], 3)
        self.assertEqual(updated["eta"], "Q4 2025")
        self.assertEqual(updated["po_deadline"], "2025-11-30")

        pdp = self.client.get(f"/product/{car['id']}")
        self.assertIn(b"Q4 2025", pdp.data)
        self.assertIn(b"2025-11-30", pdp.data)

        # Low stock badge (< 5 left) appears on storefront card
        search_low = self.client.get("/?q=BNR34")
        self.assertEqual(search_low.status_code, 200)
        self.assertIn(b"Low Stock (3 left)", search_low.data)

    def test_featured_brands_horizontal_scroll_delist_delete_and_social_links(self):
        # 1. Homepage renders Featured Brands, Horizontal In-Hand Stock (10 + Remaining), & WhatsApp/Instagram links
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        for brand in (b"Hot Wheels", b"Mini GT", b"Ghost Player", b"Kinsmart"):
            self.assertIn(brand, home.data)
        self.assertIn(b"mm-carousel-scroller", home.data)
        self.assertIn(b"In-Hand Stock", home.data)
        self.assertIn(b"More Drops", home.data)
        self.assertIn(b"Mini GT S0021 Porsche 911", home.data)
        self.assertIn(b"Hot Wheels Ferrari LaFerrari EuroSpeed", home.data)
        self.assertIn(b"Ghost Player BMW M3 GT2 - Acrylic", home.data)
        self.assertIn(b"Kinsmart Land Rover Defender 110", home.data)
        self.assertNotIn(b"Trucks &amp; SUVs", home.data)
        self.assertIn(b"https://wa.me/", home.data)
        self.assertIn(b"Hey%20Minimotors", home.data)
        self.assertIn(b"Instagram", home.data)
        self.assertNotIn(b"LIVE STOCK TIERS", home.data)
        self.assertNotIn(b'id="nav-cart-count"', home.data)

        # Adding an item to cart shows the cart badge count (> 0)
        sample_car = self._get_product_by_name("BMW M4 GT3")
        cart_res = self.client.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(home.data), "product_id": sample_car["id"], "quantity": 1},
            follow_redirects=True,
        )
        self.assertEqual(cart_res.status_code, 200)
        self.assertIn(b'id="nav-cart-count"', cart_res.data)

        # Static caching header check
        css_res = self.client.get("/static/css/style.css")
        try:
            self.assertIn("max-age=86400", css_res.headers.get("Cache-Control", ""))
        finally:
            css_res.close()

        # 2. Admin can configure WhatsApp, Instagram, & Marquee Text in Payment Settings
        admin_c = self.app.test_client()
        self._login_admin(admin_c)
        pay_page = admin_c.get("/admin/payment")
        upd_social = admin_c.post(
            "/admin/settings/upi",
            data={
                "_csrf_token": self._extract_csrf(pay_page.data),
                "upi_id": "hotwheelsvault@okaxis",
                "payee_name": "Mini Motors Market",
                "store_note": "Fast dispatch",
                "admin_notify_email": "pradeeprdhoni@gmail.com",
                "resend_from_email": "onboarding@resend.dev",
                "whatsapp_number": "+91 98765 43210",
                "instagram_url": "https://www.instagram.com/mini_motors_market.42/",
                "marquee_text": "SUNDAY MEGA DROP • FREE STICKERS ON ALL ORDERS",
            },
            follow_redirects=True,
        )
        self.assertEqual(upd_social.status_code, 200)
        home_social = self.client.get("/")
        self.assertIn(b"https://wa.me/919876543210?text=Hey%20Minimotors", home_social.data)
        self.assertIn(b"https://www.instagram.com/mini_motors_market.42/", home_social.data)
        self.assertIn(b"SUNDAY MEGA DROP", home_social.data)
        self.assertIn(b"FREE STICKERS ON ALL ORDERS", home_social.data)

        # Logged-in buyer sees Name (not raw email) and red Logout button
        buyer_nav = self.app.test_client()
        self._register_and_login_buyer(buyer_nav, "Pradeep Collector", "pradeep.buyer@gmail.com", "/")
        logged_home = buyer_nav.get("/")
        self.assertIn(b"Pradeep Collector", logged_home.data)
        self.assertNotIn(b">pradeep.buyer@gmail.com<", logged_home.data)
        self.assertIn(b"btn-logout-red", logged_home.data)

        # 3. Inventory renders mobile individual cards plus Delist (Sold Out grey) and Delete
        inv = admin_c.get("/admin/inventory")
        self.assertIn(b"inv-mobile-cards", inv.data)
        self.assertIn(b"Delist", inv.data)
        self.assertIn(b"Delete", inv.data)

        car_delist = self._get_product_by_name("BMW M4 GT3")
        delist_res = admin_c.post(
            f"/admin/products/{car_delist['id']}/delist",
            data={"_csrf_token": self._extract_csrf(inv.data)},
            follow_redirects=True,
        )
        self.assertEqual(delist_res.status_code, 200)
        self.assertEqual(self._get_product_by_name("BMW M4 GT3")["quantity"], 0)
        view_all = self.client.get("/?category=BMW")
        self.assertIn(b"is-sold-out", view_all.data)
        self.assertIn(b"Sold Out", view_all.data)

        # Delete removes product completely
        car_delete = self._get_product_by_name("Twin Mill III")
        inv2 = admin_c.get("/admin/inventory")
        del_res = admin_c.post(
            f"/admin/products/{car_delete['id']}/delete",
            data={"_csrf_token": self._extract_csrf(inv2.data)},
            follow_redirects=True,
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertIsNone(self._get_product_by_name("Twin Mill III"))

    def test_vip_members_vip_only_cars_and_dashboard_marquee(self):
        admin_c = self.app.test_client()
        dash = self._login_admin(admin_c)
        self.assertIn(b"Top Announcement Marquee", dash.data)

        # 1. Admin updates marquee directly from Overview dashboard
        m_res = admin_c.post(
            "/admin/settings/marquee",
            data={
                "_csrf_token": self._extract_csrf(dash.data),
                "marquee_text": "VIP EARLY ACCESS • FLASH DROP LIVE",
            },
            follow_redirects=True,
        )
        self.assertEqual(m_res.status_code, 200)
        self.assertIn(b"VIP EARLY ACCESS", self.client.get("/").data)

        # 2. Admin adds a VIP-only car
        add_pg = admin_c.get("/admin/add-car")
        vip_add = admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": self._extract_csrf(add_pg.data),
                "car_name": "Mini GT VIP Chase Chrome R34",
                "category": "Mini GT",
                "condition": "New/Sealed",
                "packaging_format": "Box",
                "scale": "1:64",
                "price": "5999",
                "quantity": "3",
                "is_vip": "1",
            },
            follow_redirects=True,
        )
        self.assertEqual(vip_add.status_code, 200)
        vip_car = self._get_product_by_name("Mini GT VIP Chase Chrome R34")
        self.assertEqual(vip_car["is_vip"], 1)

        # 3. Guest & non-VIP buyer cannot see or open or add VIP car to cart
        guest_home = self.client.get("/")
        self.assertNotIn(b"Mini GT VIP Chase Chrome R34", guest_home.data)
        guest_pdp = self.client.get(f"/product/{vip_car['id']}", follow_redirects=True)
        self.assertIn(b"VIP-only drop", guest_pdp.data)

        buyer_c = self.app.test_client()
        self._register_and_login_buyer(buyer_c, "VIP Collector", "vip.collector@gmail.com", "/")
        nonvip_home = buyer_c.get("/")
        self.assertNotIn(b"Mini GT VIP Chase Chrome R34", nonvip_home.data)
        blocked_cart = buyer_c.post(
            "/cart/add",
            data={
                "_csrf_token": self._extract_csrf(nonvip_home.data),
                "product_id": vip_car["id"],
                "quantity": 1,
            },
            follow_redirects=True,
        )
        self.assertIn(b"VIP access is required", blocked_cart.data)

        # 4. Admin grants VIP access to buyer on /admin/users
        users_pg = admin_c.get("/admin/users")
        self.assertIn(b"Make VIP", users_pg.data)
        conn = get_connection(self.db_path)
        try:
            u_row = conn.execute("SELECT id FROM users WHERE email = 'vip.collector@gmail.com'").fetchone()
            uid = u_row["id"]
        finally:
            conn.close()

        grant_res = admin_c.post(
            f"/admin/users/{uid}/toggle-vip",
            data={"_csrf_token": self._extract_csrf(users_pg.data)},
            follow_redirects=True,
        )
        self.assertEqual(grant_res.status_code, 200)
        self.assertIn(b"VIP MEMBER", grant_res.data)

        # 5. VIP buyer now sees VIP badge, sees VIP car, and can add it to cart
        vip_home = buyer_c.get("/")
        self.assertIn(b"Mini GT VIP Chase Chrome R34", vip_home.data)
        self.assertIn(b"VIP ONLY", vip_home.data)
        vip_pdp = buyer_c.get(f"/product/{vip_car['id']}")
        self.assertEqual(vip_pdp.status_code, 200)
        ok_cart = buyer_c.post(
            "/cart/add",
            data={
                "_csrf_token": self._extract_csrf(vip_pdp.data),
                "product_id": vip_car["id"],
                "quantity": 1,
            },
            follow_redirects=True,
        )
        self.assertIn(b"Added Mini GT VIP Chase Chrome R34 to cart.", ok_cart.data)

    def test_purchase_limit_max_per_user_and_removed_availability_filter(self):
        # 1. Guest sees Sign In placed AFTER cart-pill, and /login highlights nav-signin-btn active
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        cart_pos = home.data.find(b"cart-pill")
        signin_pos = home.data.find(b"nav-signin-btn")
        self.assertGreater(cart_pos, 0)
        self.assertGreater(signin_pos, cart_pos)

        login_pg = self.client.get("/login")
        self.assertIn(b"nav-signin-btn active", login_pg.data)

        # Storefront filter drawer must NOT expose the availability dropdown
        all_pg = self.client.get("/?view=all")
        self.assertNotIn(b'name="availability"', all_pg.data)

        # 2. Admin drops a limited-per-buyer car (qty=6, max_per_user=2)
        admin_c = self.app.test_client()
        self._login_admin(admin_c)
        add_pg = admin_c.get("/admin/add-car")
        admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": self._extract_csrf(add_pg.data),
                "car_name": "Hot Wheels RLC Limited Skyline",
                "category": "Hot Wheels",
                "condition": "New/Sealed",
                "packaging_format": "Acrylic",
                "scale": "1:64",
                "price": "1999",
                "quantity": "6",
                "max_per_user": "2",
            },
            follow_redirects=True,
        )
        car = self._get_product_by_name("Hot Wheels RLC Limited Skyline")
        self.assertEqual(car["max_per_user"], 2)

        # PDP shows restriction in description and sets max="2"
        pdp = self.client.get(f"/product/{car['id']}")
        self.assertIn(b"Maximum 2 units allowed per customer", pdp.data)
        self.assertIn(b'max="2"', pdp.data)

        # 3. Buyer tries adding 4 -> clamped to 2; updating to 3 -> clamped to 2
        b1 = self.app.test_client()
        self._register_and_login_buyer(b1, "Collector One", "col.one@gmail.com", f"/product/{car['id']}")
        pdp_b1 = b1.get(f"/product/{car['id']}")
        add_res = b1.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(pdp_b1.data), "product_id": car["id"], "quantity": 4},
            follow_redirects=True,
        )
        self.assertIn(b"Limit applied: maximum 2 unit(s)", add_res.data)

        cart_pg = b1.get("/cart")
        upd_res = b1.post(
            "/cart/update",
            data={"_csrf_token": self._extract_csrf(cart_pg.data), "product_id": car["id"], "quantity": 3},
            follow_redirects=True,
        )
        self.assertIn(b"Limit applied: maximum 2 unit(s)", upd_res.data)

        # 4. Buyer buys 2 -> then cannot buy a 3rd unit in a new order
        chk = b1.get("/checkout")
        ord_res = b1.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk.data),
                "idempotency_key": self._extract_idempotency_key(chk.data),
                "shipping_name": "Collector One",
                "shipping_phone": "9876543210",
                "shipping_address": "12 Race Rd, Bengaluru 560001",
                "transaction_ref": "UTRLIMIT1001",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "ss.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ord_res.status_code, 200)

        pdp_after = b1.get(f"/product/{car['id']}")
        self.assertIn(b"Purchase Limit Reached", pdp_after.data)
        blocked_res = b1.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(pdp_after.data), "product_id": car["id"], "quantity": 1},
            follow_redirects=True,
        )
        self.assertIn(b"Purchase limit reached", blocked_res.data)

        # 5. Another buyer can still buy up to 2 units
        b2 = self.app.test_client()
        self._register_and_login_buyer(b2, "Collector Two", "col.two@gmail.com", "/")
        h2 = b2.get(f"/product/{car['id']}")
        ok2 = b2.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(h2.data), "product_id": car["id"], "quantity": 2},
            follow_redirects=True,
        )
        self.assertIn(b"Added Hot Wheels RLC Limited Skyline to cart.", ok2.data)

    def test_themes_fonts_buyer_profile_and_account_deletion_workflow(self):
        # 1. Guest has no /profile access
        guest_prof = self.client.get("/profile", follow_redirects=False)
        self.assertEqual(guest_prof.status_code, 302)

        # 2. Admin sets storefront default theme & font
        admin_c = self.app.test_client()
        self._login_admin(admin_c)
        pay_pg = admin_c.get("/admin/payment")
        app_res = admin_c.post(
            "/admin/settings/appearance",
            data={
                "_csrf_token": self._extract_csrf(pay_pg.data),
                "site_theme": "racing_blue",
                "site_font": "montserrat",
            },
            follow_redirects=True,
        )
        self.assertEqual(app_res.status_code, 200)
        guest_home = self.client.get("/")
        self.assertIn(b'data-theme="racing_blue" data-font="montserrat"', guest_home.data)

        # 3. Registered buyer sees round profile toggle (not raw logout pill) and can customize profile + theme/font
        b = self.app.test_client()
        self._register_and_login_buyer(b, "Rohan Kapoor", "rohan.kapoor@gmail.com", "/")
        b_home = b.get("/")
        self.assertIn(b"user-profile-toggle", b_home.data)
        self.assertIn(b"user-avatar-circle", b_home.data)
        self.assertIn(b">R<", b_home.data)

        prof_pg = b.get("/profile")
        self.assertEqual(prof_pg.status_code, 200)
        upd = b.post(
            "/profile",
            data={
                "_csrf_token": self._extract_csrf(prof_pg.data),
                "name": "Rohan Kapoor",
                "phone": "9988776655",
                "whatsapp": "9988776655",
                "address": "88 MG Road, Bengaluru 560001",
                "theme_key": "emerald_track",
                "font_key": "rajdhani",
            },
            follow_redirects=True,
        )
        self.assertEqual(upd.status_code, 200)
        self.assertIn(b'data-theme="emerald_track" data-font="rajdhani"', upd.data)

        # Guest still gets Admin's default theme
        self.assertIn(b'data-theme="racing_blue" data-font="montserrat"', self.client.get("/").data)

        # Checkout pre-fills saved profile details
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        b.post("/cart/add", data={"_csrf_token": self._extract_csrf(upd.data), "product_id": bmw["id"], "quantity": 1})
        chk = b.get("/checkout")
        self.assertIn(b"9988776655", chk.data)
        self.assertIn(b"88 MG Road, Bengaluru 560001", chk.data)

        # 4. Buyer submits deletion request -> notified 4-5 business days, Admin sees & approves
        prof2 = b.get("/profile")
        del_req = b.post(
            "/profile/request-delete",
            data={
                "_csrf_token": self._extract_csrf(prof2.data),
                "deletion_reason": "Moving abroad",
            },
            follow_redirects=True,
        )
        self.assertEqual(del_req.status_code, 200)
        self.assertIn(b"4-5 business days", del_req.data)

        users_pg = admin_c.get("/admin/users")
        self.assertIn(b"Account Deletion Requests", users_pg.data)
        self.assertIn(b"Moving abroad", users_pg.data)

        conn = get_connection(self.db_path)
        try:
            uid = conn.execute("SELECT id FROM users WHERE email = 'rohan.kapoor@gmail.com'").fetchone()["id"]
        finally:
            conn.close()

        app_del = admin_c.post(
            f"/admin/users/{uid}/approve-delete",
            data={"_csrf_token": self._extract_csrf(users_pg.data)},
            follow_redirects=True,
        )
        self.assertEqual(app_del.status_code, 200)
        self.assertIn(b"Approved deletion for Rohan Kapoor", app_del.data)

        # Deleted user can no longer sign in
        c_after = self.app.test_client()
        login_after = c_after.post(
            "/login",
            data={
                "_csrf_token": self._extract_csrf(c_after.get("/login").data),
                "login_mode": "buyer_login",
                "email": "rohan.kapoor@gmail.com",
                "password": "password123",
            },
        )
        self.assertEqual(login_after.status_code, 401)

    def test_admin_settings_transactions_search_days_coupon_delete_and_users_sort(self):
        admin_c = self.app.test_client()
        self._login_admin(admin_c)

        # 1. /admin/settings has Violet theme, Marquee, and Account Deletion queue
        set_pg = admin_c.get("/admin/settings")
        self.assertEqual(set_pg.status_code, 200)
        self.assertIn(b"Violet / Midnight Purple", set_pg.data)
        self.assertIn(b"Top Announcement Marquee", set_pg.data)
        self.assertIn(b"Account Deletion Requests", set_pg.data)

        t_res = admin_c.post(
            "/admin/settings/appearance",
            data={
                "_csrf_token": self._extract_csrf(set_pg.data),
                "site_theme": "midnight_purple",
                "site_font": "inter",
                "next": "/admin/settings",
            },
            follow_redirects=True,
        )
        self.assertEqual(t_res.status_code, 200)
        self.assertIn(b'data-theme="midnight_purple"', self.client.get("/").data)

        m_res = admin_c.post(
            "/admin/settings/marquee",
            data={
                "_csrf_token": self._extract_csrf(t_res.data),
                "marquee_text": "SETTINGS TEST DROP LIVE",
                "next": "/admin/settings",
            },
            follow_redirects=True,
        )
        self.assertIn(b"SETTINGS TEST DROP LIVE", self.client.get("/").data)

        # 2. Inventory uses updated pill search + filter drawer (no old filter-panel)
        inv_pg = admin_c.get("/admin/inventory")
        self.assertIn(b"mm-collection-search-pill", inv_pg.data)
        self.assertIn(b"collection-filter-toggle", inv_pg.data)
        self.assertNotIn(b'<section class="filter-panel">', inv_pg.data)

        # 3. Create 2 buyers with different total spend -> /admin/users sorts highest spent first & searches by email
        b_low = self.app.test_client()
        self._register_and_login_buyer(b_low, "Low Spender", "low.buyer@gmail.com", "/")
        car_cheap = self._get_product_by_name("Twin Mill III")
        b_low.post("/cart/add", data={"_csrf_token": self._extract_csrf(b_low.get("/").data), "product_id": car_cheap["id"], "quantity": 1})
        chk_l = b_low.get("/checkout")
        b_low.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk_l.data),
                "idempotency_key": self._extract_idempotency_key(chk_l.data),
                "shipping_name": "Low Spender",
                "shipping_phone": "9876500001",
                "shipping_address": "10 Low St, Delhi",
                "transaction_ref": "UTRLOW001",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "low.png"),
            },
            content_type="multipart/form-data",
        )

        b_high = self.app.test_client()
        self._register_and_login_buyer(b_high, "High Spender", "high.buyer@gmail.com", "/")
        car_pricy = self._get_product_by_name("BMW M3 E46 GTR")
        b_high.post("/cart/add", data={"_csrf_token": self._extract_csrf(b_high.get("/").data), "product_id": car_pricy["id"], "quantity": 2})
        chk_h = b_high.get("/checkout")
        b_high.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk_h.data),
                "idempotency_key": self._extract_idempotency_key(chk_h.data),
                "shipping_name": "High Spender",
                "shipping_phone": "9876500002",
                "shipping_address": "20 High St, Mumbai",
                "transaction_ref": "UTRHIGH002",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "high.png"),
            },
            content_type="multipart/form-data",
        )

        users_pg = admin_c.get("/admin/users")
        pos_high = users_pg.data.find(b"high.buyer@gmail.com")
        pos_low = users_pg.data.find(b"low.buyer@gmail.com")
        self.assertGreater(pos_high, 0)
        self.assertGreater(pos_low, pos_high)

        users_search = admin_c.get("/admin/users?q=low.buyer@gmail.com")
        self.assertIn(b"low.buyer@gmail.com", users_search.data)
        self.assertNotIn(b"high.buyer@gmail.com", users_search.data)

        # 4. Transactions search by user name, product ID, and days filter
        tx_by_name = admin_c.get("/admin/transactions?q=High+Spender")
        self.assertIn(b"UTRHIGH002", tx_by_name.data)
        self.assertNotIn(b"UTRLOW001", tx_by_name.data)

        tx_by_pid = admin_c.get(f"/admin/transactions?q={car_cheap['id']}")
        self.assertIn(b"UTRLOW001", tx_by_pid.data)
        self.assertNotIn(b"UTRHIGH002", tx_by_pid.data)

        tx_days = admin_c.get("/admin/transactions?days=7")
        self.assertIn(b"UTRHIGH002", tx_days.data)

        # 5. Coupons show mobile cards & can be deleted
        cp_pg = admin_c.get("/admin/coupons")
        admin_c.post(
            "/admin/coupons/create",
            data={
                "_csrf_token": self._extract_csrf(cp_pg.data),
                "discount_type": "fixed",
                "discount_value": "50",
                "max_uses": "3",
            },
            follow_redirects=True,
        )
        cp_list = admin_c.get("/admin/coupons")
        self.assertIn(b"coupon-mobile-card", cp_list.data)
        self.assertIn(b"coupon-code-pill", cp_list.data)

        conn = get_connection(self.db_path)
        try:
            cid = conn.execute("SELECT id FROM coupons ORDER BY id DESC LIMIT 1").fetchone()["id"]
        finally:
            conn.close()

        del_cp = admin_c.post(
            f"/admin/coupons/{cid}/delete",
            data={"_csrf_token": self._extract_csrf(cp_list.data)},
            follow_redirects=True,
        )
        self.assertEqual(del_cp.status_code, 200)
        self.assertIn(b"Deleted coupon", del_cp.data)

    def test_fixed_header_unified_login_5min_lock_delivery_garage_bag_and_ajax_cart(self):
        # 1. Fixed top bar, no 1:64 subtitle, @mini_motors_market.42 IG handle in hero & footer
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"top-fixed-shell", home.data)
        self.assertNotIn(b"1:64 Collector Garage", home.data)
        self.assertIn(b"@mini_motors_market.42", home.data)
        self.assertIn(b"CONTACT US", home.data)

        # 2. Unified Login page hides disposable warning note, enforces 6-char password, and provides Google OAuth
        login_pg = self.client.get("/login")
        self.assertNotIn(b'data-tab="admin"', login_pg.data)
        self.assertNotIn(b"no temporary emails", login_pg.data)
        self.assertIn(b'minlength="6"', login_pg.data)
        self.assertIn(b"/auth/google", login_pg.data)
        self.assertIn(b"Create Profile", login_pg.data)

        # Short 5-char password rejected cleanly on registration
        short_pw_res = self.client.post(
            "/login",
            data={
                "_csrf_token": self._extract_csrf(login_pg.data),
                "login_mode": "buyer_register",
                "name": "Short Pass",
                "email": "short.pass.user@gmail.com",
                "password": "12345",
            },
            follow_redirects=True,
        )
        self.assertIn(b"at least 6 characters", short_pw_res.data)

        role_admin_c = self.app.test_client()
        lp = role_admin_c.get("/login")
        adm_res = role_admin_c.post(
            "/login",
            data={
                "_csrf_token": self._extract_csrf(lp.data),
                "login_mode": "buyer_login",
                "email": "admin",
                "password": "admin123",
            },
            follow_redirects=False,
        )
        self.assertEqual(adm_res.status_code, 302)
        self.assertIn("/admin", adm_res.headers["Location"])

        # Configure Google OAuth in Admin Settings & test Continue with Google end-to-end
        sett_pg = role_admin_c.get("/admin/settings")
        role_admin_c.post(
            "/admin/settings/google",
            data={
                "_csrf_token": self._extract_csrf(sett_pg.data),
                "google_client_id": "test-google-client-id",
                "google_client_secret": "test-google-secret",
            },
        )
        g_client = self.app.test_client()
        g_start = g_client.get("/auth/google", follow_redirects=False)
        self.assertEqual(g_start.status_code, 302)
        self.assertIn("accounts.google.com/o/oauth2/v2/auth", g_start.headers["Location"])
        with g_client.session_transaction() as gs:
            g_state = gs.get("google_oauth_state")
        mock_tok = MagicMock(ok=True)
        mock_tok.json.return_value = {"access_token": "mock_tok"}
        mock_info = MagicMock(ok=True)
        mock_info.json.return_value = {
            "email": "oauth.collector@gmail.com",
            "email_verified": True,
            "name": "OAuth Collector",
        }
        with patch("app.requests.post", return_value=mock_tok), patch("app.requests.get", return_value=mock_info):
            g_cb = g_client.get(f"/auth/google/callback?code=abc&state={g_state}", follow_redirects=True)
            self.assertEqual(g_cb.status_code, 200)
            self.assertIn(b"oauth.collector@gmail.com", g_cb.data)

        # Add Car has Pre-Booking checkbox as first slot
        add_pg = role_admin_c.get("/admin/add-car")
        pb_pos = add_pg.data.find(b"is-prebook-checkbox")
        name_pos = add_pg.data.find(b'id="car_name"')
        self.assertGreater(pb_pos, 0)
        self.assertGreater(name_pos, pb_pos)

        # 3. AJAX Add to Cart returns JSON without reload & renders Added to Cart state on storefront
        ajax_c = self.app.test_client()
        h_ajax = ajax_c.get("/")
        bmw = self._get_product_by_name("BMW M3 E46 GTR")
        defender = self._get_product_by_name("Kinsmart Land Rover Defender 110")
        ajax_res = ajax_c.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(h_ajax.data), "product_id": defender["id"], "quantity": 1},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(ajax_res.status_code, 200)
        payload = ajax_res.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["cart_count"], 1)
        h_after_ajax = ajax_c.get("/")
        self.assertIn(b"Added to Cart", h_after_ajax.data)

        # 4. Drop a 1-of-1 car & verify exclusive 5-minute checkout lock blocks 2nd buyer until expired
        role_admin_c.post(
            "/admin/products/add",
            data={
                "_csrf_token": self._extract_csrf(add_pg.data),
                "car_name": "One-of-One Ferrari F40",
                "category": "Mini GT",
                "condition": "New/Sealed",
                "packaging_format": "Acrylic",
                "scale": "1:64",
                "price": "2500",
                "quantity": "1",
            },
            follow_redirects=True,
        )
        f40 = self._get_product_by_name("One-of-One Ferrari F40")

        b1 = self.app.test_client()
        self._register_and_login_buyer(b1, "First Locker", "lock.one@gmail.com", "/")
        b1.post("/cart/add", data={"_csrf_token": self._extract_csrf(b1.get("/").data), "product_id": f40["id"], "quantity": 1})
        chk1 = b1.get("/checkout")
        self.assertEqual(chk1.status_code, 200)
        # Checkout removes Open in UPI App and visible Idempotency Key; shows 5-min timer & delivery cards
        self.assertNotIn(b"Open in UPI App", chk1.data)
        self.assertNotIn(b"Idempotency Key:", chk1.data)
        self.assertIn(b"checkout-timer-banner", chk1.data)
        self.assertIn(b"Within Bangalore", chk1.data)
        self.assertIn(b"Outside Bangalore", chk1.data)
        self.assertIn(b"Hold in Garage Bag", chk1.data)

        # Buyer 2 CANNOT book or add that locked last unit while Buyer 1 holds the 5-min lock
        b2 = self.app.test_client()
        self._register_and_login_buyer(b2, "Second Buyer", "lock.two@gmail.com", "/")
        b2_try = b2.post(
            "/cart/add",
            data={"_csrf_token": self._extract_csrf(b2.get("/").data), "product_id": f40["id"], "quantity": 1},
            follow_redirects=True,
        )
        self.assertIn(b"reserved in another buyer", b2_try.data)

        # Refreshing /checkout MUST NOT reset or extend the 5-minute stock lock timer
        with b1.session_transaction() as b1s:
            orig_exp = (datetime.now(timezone.utc) + timedelta(seconds=120)).strftime("%Y-%m-%d %H:%M:%S UTC")
            b1s["checkout_expires_at"] = orig_exp
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "UPDATE stock_reservations SET expires_at = ? WHERE product_id = ?",
                (orig_exp, f40["id"]),
            )
            chk1_refresh = b1.get("/checkout")
            self.assertEqual(chk1_refresh.status_code, 200)
            after_exp = conn.execute(
                "SELECT expires_at FROM stock_reservations WHERE product_id = ?",
                (f40["id"],),
            ).fetchone()["expires_at"]
            self.assertEqual(after_exp, orig_exp)
        finally:
            conn.close()

        # Simulate 5-minute timeout expiring -> Buyer 1 submission cancels & inventory stays 1
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "UPDATE stock_reservations SET expires_at = '2020-01-01 00:00:00 UTC' WHERE product_id = ?",
                (f40["id"],),
            )
        finally:
            conn.close()

        expired_post = b1.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk1.data),
                "idempotency_key": self._extract_idempotency_key(chk1.data),
                "delivery_method": "within_bangalore",
                "shipping_name": "First Locker",
                "shipping_phone": "9876500011",
                "shipping_address": "10 Lock Rd, Bengaluru",
                "transaction_ref": "UTREXP1",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "e.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"5-minute payment timer expired", expired_post.data)
        self.assertEqual(self._get_product_by_name("One-of-One Ferrari F40")["quantity"], 1)

        # Now Buyer 2 CAN purchase the released car with Hold in Garage Bag (Rs 0 delivery)
        b2.post("/cart/add", data={"_csrf_token": self._extract_csrf(b2.get("/").data), "product_id": f40["id"], "quantity": 1})
        chk2 = b2.get("/checkout")
        ord_hold = b2.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk2.data),
                "idempotency_key": self._extract_idempotency_key(chk2.data),
                "delivery_method": "hold_in_garage",
                "shipping_name": "Second Buyer",
                "shipping_phone": "9876500022",
                "shipping_address": "22 Indiranagar, Bengaluru",
                "transaction_ref": "UTRHOLD1",
                "payment_app": "PhonePe",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "h1.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ord_hold.status_code, 200)
        self.assertNotIn(b"Idempotency Key", ord_hold.data)
        self.assertIn(b"2500.00", ord_hold.data)
        self.assertIn(b"Hold in Garage Bag", ord_hold.data)

        # Admin Garage Bag lists Buyer 2's held F40
        gbag = role_admin_c.get("/admin/garage-bag")
        self.assertEqual(gbag.status_code, 200)
        self.assertIn(b"One-of-One Ferrari F40", gbag.data)
        self.assertIn(b"Second Buyer", gbag.data)

        # 5. Later order by Buyer 2 selecting Within Bangalore (+120) combines F40 & notifies Admin
        b2.post("/cart/add", data={"_csrf_token": self._extract_csrf(b2.get("/").data), "product_id": bmw["id"], "quantity": 1})
        chk2_ship = b2.get("/checkout")
        self.assertIn(b"1 car in Garage Bag", chk2_ship.data)
        self.assertIn(b"Transaction must be completed within", chk2_ship.data)
        ord_ship = b2.post(
            "/checkout",
            data={
                "_csrf_token": self._extract_csrf(chk2_ship.data),
                "idempotency_key": self._extract_idempotency_key(chk2_ship.data),
                "delivery_method": "within_bangalore",
                "shipping_name": "Second Buyer",
                "shipping_phone": "9876500022",
                "shipping_address": "22 Indiranagar, Bengaluru",
                "transaction_ref": "UTRSHIP2",
                "payment_app": "Google Pay",
                "receipt_file": (io.BytesIO(b"\x89PNG\r\n\x1a\nc"), "s2.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ord_ship.status_code, 200)
        self.assertIn(b"619.00", ord_ship.data)  # 499 BMW + 120 Within Bangalore delivery
        self.assertIn(b"Combined Garage Bag", ord_ship.data)

        # Admin sees DISPATCH REQUESTED in Garage Bag, sends tracking details, and checks Transactions breakdown
        gbag2 = role_admin_c.get("/admin/garage-bag")
        self.assertIn(b"DISPATCH REQUESTED", gbag2.data)
        b2_row = role_admin_c.get("/admin/transactions")
        self.assertNotIn(b"Buyer Transactions &amp; Orders (", b2_row.data)
        self.assertIn(b"COMBO GARAGE: Pack 1 Held Car(s)", b2_row.data)
        self.assertIn(b"499.00 &times; 1 = &#8377;499.00", b2_row.data)
        self.assertIn(b"+ &#8377;120.00 (Within Bangalore)", b2_row.data)
        self.assertIn(b"Total: &#8377;619.00", b2_row.data)

        conn = get_connection(self.db_path)
        try:
            log = conn.execute("SELECT subject, body FROM email_logs ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIn("COMBO GARAGE SHIP", log["subject"])
            self.assertIn("One-of-One Ferrari F40", log["body"])
            b2_uid = conn.execute("SELECT id FROM users WHERE email = 'lock.two@gmail.com'").fetchone()["id"]
        finally:
            conn.close()

        gb_disp = role_admin_c.post(
            f"/admin/garage-bag/{b2_uid}/dispatch",
            data={
                "_csrf_token": self._extract_csrf(gbag2.data),
                "courier_name": "Delhivery app",
                "tracking_number": "DLV-GB-999",
            },
            follow_redirects=True,
        )
        self.assertEqual(gb_disp.status_code, 200)
        self.assertIn(b"DLV-GB-999", gb_disp.data)


if __name__ == "__main__":
    unittest.main()
