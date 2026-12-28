# SARAAM Ecom: Online Fashion Shop

SARAAM is an online fashion shop built with Django and PostgreSQL. Customers can browse, order, pay, track and return products. Shop owners manage everything from a separate admin area.

**In short**

- **Shop:** women, men, baby, accessories and watches, with smart search, filters, wish list and cart
- **Payments:** cash on delivery, card payments in a small Stripe pop-up (₹ and US$) and a shop wallet
- **After buying:** order tracking, cancellations, returns, refunds and PDF invoices
- **Admin:** dashboard, products, brands, categories, offers, coupons, customers and sales reports
- **Built with:** Python, Django, PostgreSQL, Bootstrap, jQuery and Stripe

> The project currently runs on a local computer with Stripe in **test mode**. See [Before going live](#before-going-live).

## Demo video

[![Watch the SARAAM demo video](docs/saram-demo.gif)](https://cdn.jsdelivr.net/gh/Jasln1414/Saraam@b6688cbe3cd4036a9f9be987c977a19396451589/docs/saram-demo.mp4)

**[▶ Watch the demo video](https://cdn.jsdelivr.net/gh/Jasln1414/Saraam@b6688cbe3cd4036a9f9be987c977a19396451589/docs/saram-demo.mp4)** (3 minutes 9 seconds, Full HD, plays in the browser). It shows the home page search, product cards, wish list, quick view, cart, a coupon, a test card payment, order tracking, and the shop owner's dashboard, new product, returns, order status and sales report. The names, orders and sales in it are made up.

Project address: https://github.com/Jasln1414/Saraam

## Contents

- [Demo video](#demo-video)
- [Features](#features)
- [Technology](#technology)
- [Set up on your computer](#set-up-on-your-computer)
- [Environment settings](#environment-settings)
- [Google sign-in](#google-sign-in)
- [Stripe payments](#stripe-payments)
- [Offers and coupons](#offers-and-coupons)
- [Orders, returns and refunds](#orders-returns-and-refunds)
- [Project structure](#project-structure)
- [Main pages](#main-pages)
- [Tests](#tests)
- [Known limits](#known-limits)
- [Before going live](#before-going-live)

## Features

### Customers

- Register with an email code (OTP), or sign in with Google
- Reset a forgotten password with an email code
- Shop by section: Women, Men, Baby and Accessories (with watches), each with its own colour
- Quick view: see a product, choose a size and add it to the cart without leaving the page
- Sizes for clothes, babies, watches (mm) and chains (inch)
- Search bar on the home and shop pages, with ideas while typing
- Smart search in names, brands, categories, colours and descriptions. It understands spelling mistakes ("neklace" finds necklaces) and shows the best match first
- Filter by category, brand, size and colour, and sort by price, name or newest
- Save products to the wish list from any product card
- Product page with several photos, zoom, sizes and stock
- Cart with live totals and a free delivery bar, wish list and coupons
- Saved delivery addresses
- Pay by cash on delivery, card (in ₹ or US$) or SARAAM wallet
- Track each item: Order placed, Shipped, Out for delivery, Delivered
- Cancel an item before it is shipped
- Return a delivered item and follow the refund
- Download a PDF invoice
- Wallet history and a referral code to share

### Shop owners

- Full-width dashboard for all time or one month: sales, returns, order stages, low stock, and best products, categories and brands
- Quick add menu on the dashboard for products, photos, sizes, categories, offers, coupons and brands
- Guided steps for a new product: details, then photos and colour, then sizes and stock
- Products, colours, photos, sizes and stock
- Categories, brands, coupons and category offers with an end date
- Customers: search, block and unblock
- Orders: change the delivery status and accept cancellations
- Returns: approve, refuse with a reason, receive the item and pay the refund
- Sales report with PDF and Excel downloads
- Recycle bin to restore deleted products and categories

### Design

- Works on phones, tablets and computers
- Modern product cards with the real discount, a wish list button, the colour, the price and a cart button
- Gradient design, with its own colours for Women, Men, Baby and Accessories
- "Shop by category" picture cards on the home page
- Admin dashboard and lists in the same style
- A pop-up with the cart total after adding a product
- SweetAlert pop-ups for messages, and a question before deleting, removing, ordering or logging out

## Technology

| Part | Used |
|---|---|
| Language | Python 3.14 |
| Framework | Django 5.2 (long-term support) |
| Database | PostgreSQL (developed on version 19) |
| Sign-in | Django accounts, django-allauth (Google) |
| Payments | Stripe (a small card pop-up on the checkout page) |
| Pages | Django templates, Bootstrap 4 (shop), Bootstrap 5 (admin), jQuery |
| Search | PostgreSQL with `pg_trgm`, no extra search server |
| Pop-ups | SweetAlert 2.1.2 |
| Files | ReportLab (PDF), XlsxWriter (Excel), Pillow (images) |

## Set up on your computer

You need Python, PostgreSQL and Git. The commands below are for Windows PowerShell.

**1. Get the code**

```powershell
git clone https://github.com/Jasln1414/Saraam.git
cd Saraam
```

**2. Create a virtual environment and install the packages**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**3. Create an empty PostgreSQL database** (for example `saram`, in pgAdmin)

**4. Create your settings file**

```powershell
Copy-Item .env.example .env
```

Open `.env` and fill in your own values. See [Environment settings](#environment-settings).

**5. Create the tables, the site record and an admin account**

```powershell
python manage.py migrate
python manage.py shell -c "from django.contrib.sites.models import Site; Site.objects.get_or_create(id=3, defaults={'domain': '127.0.0.1:8000', 'name': 'SARAAM'})"
python manage.py createsuperuser
```

The site record needs ID 3 because the settings use `SITE_ID = 3`.

**6. Start the shop**

```powershell
python manage.py runserver
```

- Shop: http://127.0.0.1:8000/
- Admin: http://127.0.0.1:8000/admin/admin_login/

A new database has no products. Newly uploaded product photos stay on your computer and are not added to Git. In admin, add a category, then open **Products** and follow steps 1 to 3: the product, its photos and colour, and its sizes. A brand is optional. The shop sections use the category names, such as `Women` or `Men`. Products in a `Watches` category show under Accessories.

## Environment settings

All private values live in `.env`, which is never uploaded. `.env.example` lists the names.

| Name | Needed | What it is |
|---|---|---|
| `SECRET_KEY` | Yes | A long random text for Django |
| `DEBUG` | Local only | `True` on your computer, `False` on a live server |
| `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD` | Yes | Your PostgreSQL database |
| `DATABASE_HOST`, `DATABASE_PORT` | No | `localhost` and `5432` if left out |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Yes | The mailbox that sends the codes |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Yes | Google sign-in |
| `STRIPE_PUBLISHABLE_KEY`, `STRIPE_SECRET_KEY` | For cards | Card choices are hidden without them |
| `STRIPE_WEBHOOK_SECRET` | Live site | Lets Stripe confirm payments to the shop |
| `USD_INR_RATE` | No | Rupees for one US dollar, `90` if left out |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Live site | Your domain |

To create a `SECRET_KEY`:

```powershell
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

## Google sign-in

1. Create an OAuth client (type: Web application) in the Google Cloud console.
2. Add this authorised redirect address: `http://127.0.0.1:8000/accounts/google/login/callback/`
3. Put the client ID and secret in `.env`.

Good to know:

- Google always asks which account to use.
- Google must have verified the email address.
- An existing customer account opens with Google only if its email was verified here.
- Admin accounts cannot be opened with Google.
- During development, `localhost` moves to `127.0.0.1`, so the address matches the one registered with Google.

## Stripe payments

Use test keys from the Stripe dashboard while developing. For a test payment use card `4242 4242 4242 4242`, any future date and any three-digit code.

Customers can pay the same order in rupees or in US dollars. The dollar amount is worked out with `USD_INR_RATE`, so keep that rate up to date.

The webhook address for a live site is `/payment/stripe/webhook/`.

## Offers and coupons

- A category offer lowers the price of every product in the category until its end date. If a product has its own offer, the bigger discount is used.
- A coupon needs a code, a discount, a lowest and highest order total, an end date and a limit for each customer.

## Orders, returns and refunds

**Shipping:** ₹99, or free for 5 or more items. Cash on delivery is available up to ₹3000.

**Returns:** a customer can ask once per item, within 7 days of delivery.

| Step | Who | What happens |
|---|---|---|
| Requested | Customer | Chooses a reason |
| Approved | Shop | The customer sends the item back. No money is paid yet |
| Item received | Shop | Checks it and marks it good or damaged |
| Refunded | Shop | The money goes to the customer's SARAAM wallet |

- The shop can refuse a return with a reason, which the customer sees.
- The refund is the price paid, less the item's share of any coupon. Shipping is not refunded.
- Good items go back in stock. Damaged items do not.
- When a prepaid item is cancelled, its price also goes to the wallet.

## Project structure

```text
Saraam/
├── accounts/       Customers, sign-in, home, shop and product pages, shared design
├── cart_app/       Cart, checkout, payments, orders, returns, wallet, wish list
├── admin_app/      Shop owner area: products, offers, orders, returns, reports
├── ecommerse/      Project settings and main addresses
├── docs/           Demo video and its picture
├── .env.example    Names of the private settings
├── manage.py
└── requirements.txt
```

## Main pages

| Page | Address |
|---|---|
| Home | `/` |
| Shop | `/shop_page/` |
| Log in, register | `/login/`, `/register/` |
| Cart, checkout | `/shop_cart/`, `/checkout/` |
| My orders, my returns | `/view_all_order/`, `/my_returns/` |
| Admin dashboard | `/admin/dashboard/` |
| Admin returns | `/admin/returns/` |
| Django's own admin | `/dj_admin/` |

## Tests

```powershell
python manage.py test
```

The tests use a temporary database, so your shop data is not touched. Your PostgreSQL user must be allowed to create databases.

## Known limits

- Refunds go to the SARAAM wallet, not back to the card.
- Dashboard and sales report totals do not include delivery charges.
- Items delivered before delivery dates were saved count their 7 return days from the order date.
- There are no customer product reviews yet.

## Before going live

- [ ] Set `DEBUG=False`, a new `SECRET_KEY`, and your real domain in `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`
- [ ] Use HTTPS, and set `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` to `True`
- [ ] Switch to live Stripe keys and set up the webhook
- [ ] Set the real `USD_INR_RATE`
- [ ] Add the live redirect address in Google Cloud
- [ ] Back up the database, then run `python manage.py migrate` and `python manage.py collectstatic`
- [ ] Replace the sample products, photos and descriptions. Use only photos you have the right to use

## Security

- **Passwords:** easy passwords are refused. After 10 wrong tries, a username is blocked for 15 minutes on that connection.
- **No duplicates:** one account per email address and phone number. The same address, colour, size, SKU, brand, category or coupon code is not added twice.
- **Photos:** only JPG, PNG or WEBP, up to 5 MB and at least 300 x 300 pixels. Damaged and fake picture files are refused.
- **Private pages:** customers cannot open each other's orders, invoices or addresses, and only admins can open the admin area.
- **Speed:** the database has indexes for product lists, sizes, payments, coupons and sales reports.
- Never upload `.env`, database backups or customer data.
- If a key is ever shared by mistake, replace it straight away.

## Author

GitHub: [Jasln1414](https://github.com/Jasln1414)
