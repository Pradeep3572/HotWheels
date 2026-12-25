"""Resend email dispatcher with SQLite email_logs audit trail."""

import base64
import html
import os
import sqlite3

import requests

from db import get_settings, utc_now_iso

DEFAULT_ADMIN_GMAIL = "pradeeprdhoni@gmail.com"
DEFAULT_RESEND_FROM = "onboarding@resend.dev"


def _plain_to_html(body: str) -> str:
    escaped = html.escape(body)
    paragraphs = [
        "<p>" + block.replace("\n", "<br>") + "</p>"
        for block in escaped.split("\n\n")
        if block.strip()
    ]
    return (
        '<div style="font-family:Arial,sans-serif;line-height:1.5;color:#0f172a;">'
        + "".join(paragraphs)
        + "</div>"
    )


def _send_via_resend(
    api_key: str,
    from_header: str,
    recipient: str,
    reply_to: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> tuple[bool, str]:
    """Dispatch email via `resend` SDK if installed, or Resend REST API via requests."""
    html_body = _plain_to_html(body)
    attachments_rest: list[dict] = []
    attachments_sdk: list[dict] = []

    if attachment_path and os.path.isfile(attachment_path):
        with open(attachment_path, "rb") as f:
            raw = f.read()
        fname = os.path.basename(attachment_path)
        b64 = base64.b64encode(raw).decode("ascii")
        attachments_rest.append({"filename": fname, "content": b64})
        attachments_sdk.append({"filename": fname, "content": list(raw)})

    try:
        import resend  # type: ignore

        resend.api_key = api_key
        params: dict = {
            "from": from_header,
            "to": [recipient],
            "reply_to": reply_to,
            "subject": subject,
            "html": html_body,
            "text": body,
        }
        if attachments_sdk:
            params["attachments"] = attachments_sdk
        resend.Emails.send(params)
        return True, ""
    except ModuleNotFoundError:
        pass
    except Exception as exc:
        return False, str(exc)[:300]

    # Direct HTTPS REST call to Resend API (zero-dependency fallback when resend SDK isn't installed)
    payload: dict = {
        "from": from_header,
        "to": [recipient],
        "reply_to": reply_to,
        "subject": subject,
        "html": html_body,
        "text": body,
    }
    if attachments_rest:
        payload["attachments"] = attachments_rest

    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=12,
        )
        if 200 <= resp.status_code < 300:
            return True, ""
        return False, f"Resend HTTP {resp.status_code}: {resp.text[:250]}"
    except Exception as exc:
        return False, str(exc)[:300]


def send_and_log_email(
    conn: sqlite3.Connection,
    recipient: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> dict:
    """
    Send an email via Resend API when RESEND_API_KEY is configured,
    and always record the dispatch in `email_logs`.
    """
    settings = get_settings(conn)
    admin_gmail = (
        settings.get("admin_notify_email", "").strip()
        or os.environ.get("ADMIN_NOTIFY_EMAIL", DEFAULT_ADMIN_GMAIL).strip()
        or DEFAULT_ADMIN_GMAIL
    )
    from_email = (
        settings.get("resend_from_email", "").strip()
        or os.environ.get("RESEND_FROM_EMAIL", DEFAULT_RESEND_FROM).strip()
        or DEFAULT_RESEND_FROM
    )
    api_key = (
        settings.get("resend_api_key", "").strip()
        or os.environ.get("RESEND_API_KEY", "").strip()
    )
    from_header = f"HotWheels Vault <{from_email}>"

    attachment_name = os.path.basename(attachment_path) if attachment_path else ""
    status = "logged_offline"
    error_msg = ""

    if not api_key:
        error_msg = "Resend API key not configured yet."
    elif recipient:
        ok, err = _send_via_resend(
            api_key=api_key,
            from_header=from_header,
            recipient=recipient,
            reply_to=admin_gmail,
            subject=subject,
            body=body,
            attachment_path=attachment_path,
        )
        if ok:
            status = "sent"
        else:
            status = "failed"
            error_msg = err

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO email_logs (recipient, subject, body, attachment_name, delivery_status, error_message, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (recipient, subject, body, attachment_name, status, error_msg, now),
    )
    return {
        "status": status,
        "error": error_msg,
        "sender": from_email,
        "reply_to": admin_gmail,
        "recipient": recipient,
        "subject": subject,
    }


def notify_admin_new_order(
    conn: sqlite3.Connection,
    order: dict,
    items: list[dict],
    buyer: dict,
    receipt_full_path: str | None = None,
    combo_garage_items: list[dict] | None = None,
) -> dict:
    """Notify admin whenever a customer submits payment."""
    settings = get_settings(conn)
    admin_email = (
        settings.get("admin_notify_email", "").strip()
        or os.environ.get("ADMIN_NOTIFY_EMAIL", DEFAULT_ADMIN_GMAIL).strip()
        or DEFAULT_ADMIN_GMAIL
    )
    order_kind = "PRE-BOOKING ADVANCE" if order.get("order_type") == "prebook" else "STANDARD ORDER"
    d_method = order.get("delivery_method") or "within_bangalore"
    d_charge = float(order.get("delivery_charge") or 0.0)
    d_labels = {
        "within_bangalore": "Within Bangalore",
        "outside_bangalore": "Outside Bangalore",
        "hold_in_garage": "Hold in Garage Bag (Ship Later)",
    }
    lines = [
        f"New {order_kind} payment submitted on Mini Motors Market!",
        "",
        f"Order Code: {order['order_code']}",
        f"Order Type: {order_kind}",
        f"Delivery Method: {d_labels.get(d_method, d_method)} (INR {d_charge:.2f})",
        f"Placed At: {order['created_at']}",
        "",
        "--- Customer Details ---",
        f"Name: {buyer.get('name', order['shipping_name'])}",
        f"Gmail: {buyer.get('email', '')}",
        f"Phone: {order['shipping_phone']}",
        f"Shipping Address: {order['shipping_address']}",
        "",
        "--- Payment Details ---",
        f"Amount Paid Now: INR {order['total_amount']:.2f} (incl. Delivery INR {d_charge:.2f})",
        f"Paid To UPI ID: {order['upi_id_used']}",
        f"UPI App: {order['payment_app']}",
        f"UTR / Transaction Ref: {order['transaction_ref']}",
        f"Screenshot File: {order.get('receipt_filename') or 'None'}",
        f"Customer Notes: {order.get('payment_notes') or 'None'}",
        "",
        "--- Items Ordered ---",
    ]
    for it in items:
        extra = ""
        if it.get("is_prebook"):
            extra = (
                f" [PRE-BOOK: Advance Paid INR {it['line_total']:.2f}, "
                f"Full Total INR {it['full_line_total']:.2f}, "
                f"Remaining Balance INR {it['balance_due']:.2f}]"
            )
        lines.append(
            f"- {it['car_name']} ({it['category']} | {it['condition']}) x{it['quantity']} "
            f"= INR {it['line_total']:.2f}{extra}"
        )

    if d_method == "hold_in_garage":
        lines.extend([
            "",
            "--- HOLD IN GARAGE BAG NOTICE ---",
            "Customer selected HOLD IN GARAGE BAG. Keep these paid cars stored in their Garage Bag until they request shipping on a future order.",
        ])

    if combo_garage_items:
        lines.extend([
            "",
            "--- COMBINE & SHIP WITH HELD GARAGE BAG CARS ---",
            "IMPORTANT: This buyer also has previously paid cars waiting in their Hold in Garage Bag. Pack & deliver ALL of these together:",
        ])
        for g in combo_garage_items:
            lines.append(
                f"* {g['car_name']} x{g['quantity']} (Held from Order {g.get('order_code', g['order_id'])})"
            )

    lines.extend(["", "Open Admin Panel -> Transactions / Garage Bag to review screenshot and Approve or Reject."])

    subject = f"[Mini Motors Market] New Payment Received - {order['order_code']} (UTR: {order['transaction_ref']})"
    if combo_garage_items:
        subject = f"[COMBO GARAGE SHIP] {subject}"
    elif d_method == "hold_in_garage":
        subject = f"[HOLD IN GARAGE] {subject}"
    return send_and_log_email(
        conn,
        recipient=admin_email,
        subject=subject,
        body="\n".join(lines),
        attachment_path=receipt_full_path,
    )


def send_buyer_approval_email(
    conn: sqlite3.Connection,
    order: dict,
    items: list[dict],
    buyer_email: str,
    buyer_name: str,
    tracking_number: str,
    courier_name: str = "Delhivery app",
) -> dict:
    """Send order confirmation email with Delhivery app tracking."""
    lines = [
        f"Hi {buyer_name},",
        "",
        f"Great news! Your order {order['order_code']} on HotWheels Vault has been APPROVED & SHIPPED by the seller.",
        "",
        "--- Shipping & Tracking Details ---",
        f"Courier / App: {courier_name}",
        f"Tracking Number: {tracking_number or 'Will be updated shortly'}",
        f"Track via: {courier_name}",
        "",
        "--- Order & Payment Summary ---",
        f"Order Code: {order['order_code']}",
        f"UTR / Transaction Ref: {order['transaction_ref']}",
        f"Amount Paid: INR {order['total_amount']:.2f}",
        f"Shipping To: {order['shipping_name']}, {order['shipping_phone']}, {order['shipping_address']}",
        "",
        "Items:",
    ]
    for it in items:
        if it.get("is_prebook"):
            lines.append(
                f"- {it['car_name']} ({it['category']} | {it['condition']}) x{it['quantity']} "
                f"[Pre-Book Advance Confirmed: INR {it['line_total']:.2f}; Balance due on arrival: INR {it['balance_due']:.2f}]"
            )
        else:
            lines.append(
                f"- {it['car_name']} ({it['category']} | {it['condition']}) x{it['quantity']} = INR {it['line_total']:.2f}"
            )
    lines.extend(["", "Thank you for collecting with HotWheels Vault!"])

    subject = f"Order Confirmed: {order['order_code']} | Track on {courier_name}"
    return send_and_log_email(conn, recipient=buyer_email, subject=subject, body="\n".join(lines))


def send_buyer_rejection_email(
    conn: sqlite3.Connection,
    order: dict,
    buyer_email: str,
    buyer_name: str,
    rejection_reason: str = "",
) -> dict:
    """Send order rejection email with optional reason."""
    lines = [
        f"Hi {buyer_name},",
        "",
        f"We're sorry to let you know that your order {order['order_code']} (UTR: {order['transaction_ref']}) was REJECTED by the seller.",
    ]
    if rejection_reason:
        lines.extend(["", f"Reason: {rejection_reason}"])
    else:
        lines.extend(["", "No specific reason was provided. Please reply to this email if you have questions."])
    lines.extend(
        [
            "",
            "You can log in to My Orders on HotWheels Vault and resubmit your payment details / screenshot for this order.",
            "Regards,",
            "HotWheels Vault",
        ]
    )
    subject = f"Order Update: {order['order_code']} Rejected"
    return send_and_log_email(conn, recipient=buyer_email, subject=subject, body="\n".join(lines))


def send_buyer_status_notice_email(
    conn: sqlite3.Connection,
    order: dict,
    buyer_email: str,
    buyer_name: str,
    new_status: str,
    reason: str = "",
) -> dict:
    """Send Hold or Cancelled order status notification to buyer."""
    lines = [
        f"Hi {buyer_name},",
        "",
        f"Your order {order['order_code']} status has been updated to: {new_status}.",
    ]
    if reason:
        lines.extend(["", f"Note / Reason: {reason}"])
    if new_status == "Cancelled":
        lines.extend(["", "This order is now cancelled and closed. No further changes can be made."])
    elif new_status == "Hold":
        lines.extend(["", "Your order is temporarily on hold while the seller reviews your details."])
    lines.extend(["", "Regards,", "HotWheels Vault"])
    subject = f"Order Update: {order['order_code']} ({new_status})"
    return send_and_log_email(conn, recipient=buyer_email, subject=subject, body="\n".join(lines))


def send_prebook_balance_reminder(
    conn: sqlite3.Connection,
    product: dict,
    order: dict,
    item: dict,
    buyer_email: str,
    buyer_name: str,
    upi_id: str,
    payee_name: str,
) -> dict:
    """Remind selected pre-booking buyer to pay remaining balance."""
    lines = [
        f"Hi {buyer_name},",
        "",
        f"Your pre-booked Hot Wheels car is now IN STOCK: {product['car_name']} ({product['category']} | {product['condition']})!",
        "",
        "--- Pre-Booking Payment Summary ---",
        f"Pre-Book Order Code: {order['order_code']}",
        f"Quantity Reserved: {item['quantity']}",
        f"Total Car Amount: INR {item['full_line_total']:.2f}",
        f"Advance Booking Paid: INR {item['line_total']:.2f}",
        f"Remaining Balance To Pay: INR {item['balance_due']:.2f}",
        "",
        "--- Pay Remaining Balance via UPI ---",
        f"Payee Name: {payee_name}",
        f"Admin UPI ID: {upi_id}",
        "",
        "Please pay the remaining balance to the Admin UPI ID above and submit your balance UTR & screenshot in My Orders on HotWheels Vault.",
        "",
        "Thank you,",
        "HotWheels Vault",
    ]
    subject = f"In Stock Now: Pay Remaining Balance for {product['car_name']} ({order['order_code']})"
    return send_and_log_email(conn, recipient=buyer_email, subject=subject, body="\n".join(lines))
