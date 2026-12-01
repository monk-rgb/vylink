# Vycard

A link-in-bio builder with a digital business card ("I-card") you can swap with other members, plus a small help bot that answers questions about the site. Installs from the browser as an app (PWA).

## Features
- Register and log in with email or username
- Public profile at `/yourusername` — photo, name, bio, links and page theme
- Add, rename, hide/show, delete and **drag-and-drop reorder** links (pointer drag, plus arrow keys on a focused handle), with a click counter
- Profile photo upload, auto-cropped to a circle (480 × 480)
- I-card: 4 templates, 5 preset colours or any custom colour, live preview
- Send your I-card to anyone with a note; inbox with unread badge; save cards to contacts as `.vcf`
- Corner card-swap button on every public page — no form taking over the page
- "Ask Vycard" help bot (bottom-left) answering questions about pages, links, photos, I-cards and more
- CSRF protection, rate limiting, security headers, sitemap/robots, friendly error pages
- SQLite database created automatically, with automatic column upgrades

## Requirements
- Python 3.10 or newer
- Windows, macOS or Linux

## Windows setup (PowerShell)

1. Extract the ZIP file.
2. Open the extracted `vycard` folder in VS Code.
3. Open Terminal > New Terminal.
4. Run:

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

If PowerShell blocks activation, run this once in the terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Then activate the environment again.

5. Open `http://127.0.0.1:5000` in your browser.
6. Create an account and start building your page.

## Publishing checklist (read before you go live)

1. Generate a secret and put it in `.env` (or your host's environment variables):

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   `SECRET_KEY=...` — the app prints a warning at start-up while the default is still in use.
2. Set `FLASK_DEBUG=false`.
3. Set `PUBLIC_BASE_URL=https://your-domain.com` so canonical links, `sitemap.xml` and the "copy link" button use the right host.
4. On Render, `.python-version` pins the runtime to Python 3.12.6; `runtime.txt` is retained for hosts that use it. Serve with gunicorn (included in `requirements.txt`):

   ```bash
   gunicorn --workers 2 --threads 4 --bind 0.0.0.0:8000 app:app
   ```

   On Render/Heroku the `Procfile` and `runtime.txt` already do this.
5. Use HTTPS — the app sends HSTS and secure cookies automatically when it detects a production host (`RENDER`, `FLY_APP_NAME`, `DYNO`, or `FLASK_ENV=production`).
6. SQLite is fine for a small instance. For more traffic use PostgreSQL: set `DATABASE_URL=postgresql://...` (also add `psql` / your driver package) — uploads then live in `uploads/` next to the app, so mount a persistent disk there.
7. Back up the database file (`instance/vycard.db`) and the `instance/uploads/` folder.

## Verified before publishing
`healthz` endpoint for uptime checks, `/robots.txt`, `/sitemap.xml`, favicon, canonical URLs, a 400/413/429/500 error page for every failure path, in-memory rate limits on login, registration, profile/card saves and the chat API, CSRF tokens on every form, and an `X-Frame-Options` / CSP / nosniff header set on every response.

## Suggested next upgrades
Custom domains, QR codes for cards, analytics charts, email verification and password reset, and an admin panel.

## I-card

Every account can create one digital business card (headline, job title, company, phone, email, website, location, tagline).

- `/card` — create or edit your card with a live preview. Choose one of seven templates and a colour
  - **Classic**, **Bold**, **Minimal**, **Split** — side-by-side layouts with five preset colours or any colour from the wheel
  - **Noir** (gold on black), **Ivory** (cream, serif editorial) and **Emerald** (deep green) — printed-card layouts with a monogram, ruled divider, contact list and a live QR code. These three carry their own palette, so the colour swatches are disabled while they are selected.
- Uploaded profile pictures are cropped to a square (`480 × 480`) and shown as a circle — on the dashboard, your public page and the I-card
- `/card/<username>` — view someone else's card and send them yours with a note
- `/inbox` — cards you've received (unread badge in the nav) plus a send-by-username form
- Opening a received card lets you save it to your phone contacts as a `.vcf` file
- **Search** (`/search`, also in the header) finds people by @username, name, company or role
- **Contacts** (`/contacts`) stores saved cards encrypted at rest; each one downloads as a `.vcf`
- Every card has a shareable link (`/c/<token>`) and QR code — copy, WhatsApp, email or scan

## Install it as an app (PWA)

Vycard is downloadable straight from the browser — no app store:

- `/get-app` explains installation for Android/Chrome (Install button), iPhone/iPad (Share → Add to Home Screen) and desktop
- `static/manifest.webmanifest` + `static/sw.js` make it installable and let pages you've already opened work offline
- `/sw.js` is served from the site root so the service worker can control the whole origin; the offline page is at `/offline`
- Signed-in members can download everything as one JSON file from `/download/my-data` (linked in the footer and on `/get-app`)
- Regenerate the icons any time with `python tools/make_icons.py`

## Sending cards from the public page

On every public page a circular button sits in the bottom-right corner:

- Logged in with an I-card — tapping it opens a small sheet to add a note and send your card. An orange dot shows when you have unread cards.
- Logged in but no I-card yet — the button links straight to the card editor.
- Logged out — it offers to log in or create a free account (and returns to the same page afterwards).

## Help bot

"Ask Vycard" (bottom-left) answers questions about pages, links, photos, I-cards, templates, colours, the inbox and privacy. Answers come from `helpbot.py`, a dependency-free matcher over a curated topic list — no external API keys needed. Add a topic to `TOPICS` to teach it something new. It is rate limited and never changes any data.

Existing databases are upgraded automatically on start-up (`ensure_schema()` adds the new `style` and `custom_color` columns). Pillow is required for cropping — install it with `pip install -r requirements.txt`.
