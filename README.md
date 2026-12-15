# HotWheels Vault — Python Full-Stack E-Commerce Store

A full-stack Python (Flask + SQLite + Jinja2) Hot Wheels collector e-commerce web application supporting free browsing & cart building, Gmail-gated checkout with Admin UPI payment & transaction upload, idempotent inventory deduction, and a Seller/Admin Dashboard.

## Features

### Buyers
- **Free Browsing & Cart**: Browse 1:64 Hot Wheels castings, search by name/series/color, filter by category (`BMW`, `Porsche`, `JDM`, `Muscle`, `Exotics`, `Track`, `Trucks & SUVs`), condition (`Sealed` or `Open Piece`), and stock availability (`High`, `Limited`, `Low`). Add/update cart items without logging in.
- **Gmail Checkout Gate**: Checkout requires signing in or registering with any valid `@gmail.com` email address.
- **Direct UPI Payment & Proof Upload**: Displays the Admin's configured UPI ID, payee name, `upi://pay` link, and an offline-generated scannable UPI QR code. Buyers submit their UPI Transaction ID / UTR and upload a payment screenshot/receipt.
- **Idempotent Checkout**: Each checkout uses a unique `idempotency_key` backed by a SQLite `UNIQUE` constraint and `BEGIN IMMEDIATE` transaction lock, preventing duplicate orders or double stock deduction on double-clicks or retries.

### Sellers / Admin
- **Admin Login**: Sign in with Admin ID & Password on `/login` (default: `admin` / `admin123`, configurable via `HOTWHEELS_ADMIN_ID` and `HOTWHEELS_ADMIN_PASS`).
- **Admin UPI Settings**: Configure the store UPI ID and payee name shown to buyers at checkout.
- **Add & Manage Hot Wheels Cars**: Add castings with Car Name, Category (e.g., `BMW`, or custom), Condition (`Sealed` / `Open Piece`), Price, Total Quantity, Series, Year, Color, and optional image upload. Update stock/price inline or archive products.
- **Registered Users & Transactions**: View all registered `@gmail.com` buyers, order history, UTR numbers, uploaded payment receipts, and update order status (`Pending Verification`, `Verified`, `Shipped`, `Cancelled` — cancelling automatically restores stock).

## Running Locally

```powershell
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
