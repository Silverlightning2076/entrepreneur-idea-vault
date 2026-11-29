# Entrepreneur Idea Vault

A paid, members-only club website for entrepreneurs, inventors and investors.
The club name can be changed with the `CLUB_NAME` setting.

## What members can do

| Feature | Insider ($19) | Founder ($49) | Investor ($149) |
|---|---|---|---|
| Read the Idea Board, 28 category rooms, Crowdfund Corner, Pitch Night | ✓ | ✓ | ✓ |
| Vote and give feedback | ✓ | ✓ | ✓ |
| Member directory and profiles | ✓ | ✓ | ✓ |
| Post ideas (public or NDA Vault), add a crowdfunding link | | ✓ | |
| Start private conversations | reply only | ✓ | ✓ |
| "I am interested" on ideas, Verified Investor badge | | | ✓ |

How someone joins:

1. They apply on the website.
2. You approve them on the Admin page.
3. They pay.
4. Their membership turns on automatically.

If their payment stops, their access stops too. The first 100 members get a Founding Member badge.

**Admin page:** approve or reject applications, give someone a free membership (good for your first investors), change tiers, suspend members, set the next Pitch Night date and video link, set the support email shown on the Help page, give a member a temporary password if they forget theirs, and see monthly revenue.

**FAQ, Help and Tutorials** (`/help`): open to everyone. It has 23 common questions, fixes for common problems, and step-by-step guides for entrepreneurs, inventors and investors, plus an admin guide that only admins can see.

## Run it on your computer

You need Python 3.12 or newer. Macs can install it from python.org. Nothing else is needed.

```bash
python3 app.py seed     # optional: adds example members and ideas
python3 app.py          # starts the site
```

Open http://localhost:8000. The first start creates an admin account and saves its login in `admin-login.txt`. Keep that file private.

Until Stripe is connected the site runs in **demo mode**. Approved members click "Activate membership (demo, no charge)" and nobody is charged.

To remove the example members later, suspend them on the Admin page, or start fresh by deleting `vault.db`.

## Put it online (about one hour)

### 1. Stripe (payments)
1. Create a Stripe account at stripe.com and verify your business.
2. Under **Product catalog**, create three products with monthly recurring prices: Insider $19, Founder $49, Investor $149. Copy each price id (it starts with `price_`).
3. Under **Developers → API keys**, copy the secret key (it starts with `sk_live_`, or `sk_test_` while testing).
4. Under **Settings → Billing → Customer portal**, turn the portal on so members can cancel or update their card themselves.

### 2. Hosting on Render (or any host that runs Python)
1. Put this folder in a GitHub repository.
2. On render.com create a **Web Service** from that repository. It reads `render.yaml`, or you can set it up by hand:
   - Start command: `python3 app.py`
   - Add a **persistent disk** mounted at `/var/data`, so member data survives restarts.
3. Add these environment variables:

| Name | Value |
|---|---|
| `DATABASE_PATH` | `/var/data/vault.db` |
| `BASE_URL` | your site address, for example `https://entrepreneurideavault.com` |
| `SECURE_COOKIES` | `1` |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | your admin login (set these before the first start) |
| `STRIPE_SECRET_KEY` | from step 1 |
| `STRIPE_PRICE_INSIDER`, `STRIPE_PRICE_FOUNDER`, `STRIPE_PRICE_INVESTOR` | the three price ids |
| `STRIPE_WEBHOOK_SECRET` | from step 3 below |
| `CLUB_NAME` | your club's final name |

### 3. Stripe webhook
In Stripe go to **Developers → Webhooks → Add endpoint**:
- URL: `https://YOUR-SITE/stripe/webhook`
- Events: `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted`

Copy the signing secret (it starts with `whsec_`) into `STRIPE_WEBHOOK_SECRET` and restart the service.

### 4. Your domain
Buy the domain from any registrar, then add it under the Render service's **Custom Domains** setting.

### 5. Test before launch
Use Stripe **test mode** keys first. Apply with a second email, approve yourself, and pay with Stripe's test card `4242 4242 4242 4242`. Check that the membership turns on. Then swap in live keys.

## Before you open to the public
- Have a lawyer review the club rules (`/rules`), your terms and your privacy policy. A securities lawyer should confirm how you handle investors and crowdfunding.
- The club only links to crowdfunding campaigns. It never collects or holds investment money.
- Back up `vault.db` regularly. Render disks support snapshots.

## Files
- `app.py`: the whole website (pages, logins, payments, admin)
- `style.css` (or `static/style.css`): the look
- `render.yaml`: one-click Render setup
- `vault.db`: the database, created on first start (not committed)
