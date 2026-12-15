"""Gmail SMTP email dispatcher (from pradeeprdhoni@gmail.com) with SQLite email_logs."""

import mimetypes
import os
import smtplib
import sqlite3
import ssl
from email.message import EmailMessage

from db import get_settings, utc_now_iso

DEFAULT_ADMIN_GMAIL = "pradeeprdhoni@gmail.com"


def send_and_log_email(
    conn: sqlite3.Connection,
    recipient: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> dict:
    """
    Send an email via Gmail SMTP from `pradeeprdhoni@gmail.com` when the Gmail App
    Password is configured, and always record the dispatch in `email_logs`.
    """
    settings = get_settings(conn)
    admin_gmail = (
        settings.get("admin_notify_email", "").strip()
        or os.environ.get("ADMIN_NOTIFY_EMAIL", DEFAULT_ADMIN_GMAIL).strip()
        or DEFAULT_ADMIN_GMAIL
    )
    smtp_host = settings.get("smtp_host", "").strip() or os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port_raw = settings.get("smtp_port", "").strip() or os.environ.get("SMTP_PORT", "587").strip()
    smtp_user = (
        settings.get("smtp_user", "").strip()
        or os.environ.get("SMTP_USER", "").strip()
        or admin_gmail
    )
    raw_pass = (
        settings.get("smtp_pass", "")
        or os.environ.get("HOTWHEELS_GMAIL_APP_PASSWORD", "")
        or os.environ.get("SMTP_PASS", "")
    )
    # Strip spaces so pasted 16-char Google App Passwords ("xxxx xxxx xxxx xxxx") work reliably
    smtp_pass = raw_pass.replace(" ", "").strip()
    sender_email = settings.get("smtp_from", "").strip() or smtp_user or DEFAULT_ADMIN_GMAIL

    attachment_name = os.path.basename(attachment_path) if attachment_path else ""
    status = "logged_offline"
    error_msg = ""

    if not smtp_pass:
        error_msg = "Gmail App Password not set yet (configured for " + sender_email + ")."
    elif smtp_host and smtp_user and recipient:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"HotWheels Vault <{sender_email}>"
        msg["To"] = recipient
        msg["Reply-To"] = sender_email
        msg.set_content(body)

        if attachment_path and os.path.isfile(attachment_path):
            ctype, _ = mimetypes.guess_type(attachment_path)
            maintype, subtype = (
                ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream")
            )
            with open(attachment_path, "rb") as f:
                msg.add_attachment(
                    f.read(),
                    maintype=maintype,
                    subtype=subtype,
                    filename=os.path.basename(attachment_path),
                )

        tls_ctx = ssl.create_default_context()
        try:
            port = int(smtp_port_raw or 587)
            if port == 465:
                with smtplib.SMTP_SSL(smtp_host, port, context=tls_ctx, timeout=12) as server:
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(smtp_host, port, timeout=12) as server:
                    server.ehlo()
                    server.starttls(context=tls_ctx)
                    server.ehlo()
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            status = "sent"
        except Exception as exc:
            status = "failed"
            error_msg = str(exc)[:300]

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
        "sender": sender_email,
        "recipient": recipient,
        "subject": subject,
    }


def notify_admin_new_order(
    conn: sqlite3.Connection,
    order: dict,
    items: list[dict],
    buyer: dict,
    receipt_full_path: str | None = None,
) -> dict:
    """Notify admin via pradeeprdhoni@gmail.com whenever a customer submits payment."""
    settings = get_settings(conn)
    admin_email = (
        settings.get("admin_notify_email", "").strip()
        or os.environ.get("ADMIN_NOTIFY_EMAIL", DEFAULT_ADMIN_GMAIL).strip()
        or DEFAULT_ADMIN_GMAIL
    )
    order_kind = "PRE-BOOKING ADVANCE" if order.get("order_type") == "prebook" else "STANDARD ORDER"
    lines = [
        f"New {order_kind} payment submitted on HotWheels Vault!",
        "",
        f"Order Code: {order['order_code']}",
        f"Order Type: {order_kind}",
        f"Placed At: {order['created_at']}",
        "",
        "--- Customer Details ---",
        f"Name: {buyer.get('name', order['shipping_name'])}",
        f"Gmail: {buyer.get('email', '')}",
        f"Phone: {order['shipping_phone']}",
        f"Shipping Address: {order['shipping_address']}",
        "",
        "--- Payment Details ---",
        f"Amount Paid Now: INR {order['total_amount']:.2f}",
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
    lines.extend(["", "Open Admin Panel -> Transactions to review screenshot and Approve or Reject."])

    subject = f"[HotWheels Vault] New Payment Received - {order['order_code']} (UTR: {order['transaction_ref']})"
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
    """Send order confirmation email from pradeeprdhoni@gmail.com with Delhivery app tracking."""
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
    """Send order rejection email from pradeeprdhoni@gmail.com, with optional reason."""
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
    """Remind selected pre-booking buyer from pradeeprdhoni@gmail.com to pay remaining balance."""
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
        "Please pay the remaining balance to the Admin UPI ID above and reply with your balance UTR so we can ship via Delhivery app.",
        "",
        "Thank you,",
        "HotWheels Vault",
    ]
    subject = f"In Stock Now: Pay Remaining Balance for {product['car_name']} ({order['order_code']})"
    return send_and_log_email(conn, recipient=buyer_email, subject=subject, body="\n".join(lines))
