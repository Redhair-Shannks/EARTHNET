# Free demo: run PrithviNet on your laptop with a public link

Everything runs on your own Windows computer: the React app and Express API on port 5000, and the
document/chatbot service on port 8000, which only Express can reach. Neither is open to your Wi-Fi.
For a link other people can open, `-Public` asks a free tunnel service for an `https://` address:

1. a **Cloudflare quick tunnel** (`https://….trycloudflare.com`), or, if your network blocks it,
2. **localhost.run** (`https://….lhr.life`), over the `ssh` client that comes with Windows.

Neither needs an account or a credit card.

**Cost: $0.** The catches:

- The link works only while your laptop is on and the start window is open. It **changes every time**
  you start.
- Both tunnel services are free tiers meant for testing and demos, with no uptime guarantee. localhost.run
  may also renew a free address while it runs; the start window then prints the new link.
- The free Gemini tier has rate limits, and **Google may use what you send it to improve its products**.
  Demo with sample documents, not confidential ones.
- **Anyone with the link can see the login page, and the demo accounts' passwords are public** in this
  repository (see step 5). Share the link only with your audience, and stop the demo when you are done.

## 1. Get a free Gemini API key

Sign in at <https://aistudio.google.com/apikey>, create a key, and put it in `backend\.env`:

```
GEMINI_API_KEY=your-key
```

`demo\start.ps1` hands it to the document service too, so you set it once.

## 2. Pick a free database

Either one works; put its address in `backend\.env` as `MONGODB_URI`.

- **MongoDB Atlas free cluster (M0)**, in the cloud, no card needed: create an account at
  <https://www.mongodb.com/cloud/atlas/register>, create a free M0 cluster and a database user, and under
  *Network Access* allow your current IP. Copy the connection string and add a database name:
  `MONGODB_URI=mongodb+srv://USER:PASSWORD@cluster0.xxxxx.mongodb.net/prithvinet`
- **MongoDB on this laptop**: `winget install MongoDB.Server` (runs as a Windows service), then
  `MONGODB_URI=mongodb://127.0.0.1:27017/prithvinet`

## 3. One-time setup

From the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File demo\setup.ps1 -Seed
```

This creates the Python environment (installs packages and downloads the reranker model, which takes a few
minutes the first time), installs the Node packages, builds the React app, and with `-Seed` loads demo
users, industries and reports.

**`-Seed` deletes everything already in that database.** Leave it off when you run setup again later.

You also need, once:
- **Tesseract with Hindi** for scans and photos (see `pollution chatbot\README.md`).
- **cloudflared** for the Cloudflare link: `winget install --id Cloudflare.cloudflared`. Optional: without
  it, `-Public` goes straight to localhost.run.

If the project folder's path is very long, setup puts the Python environment in
`%USERPROFILE%\.prithvinet-venv` instead, to stay under Windows' 260-character path limit.

## 4. Start it

```powershell
powershell -ExecutionPolicy Bypass -File demo\start.ps1 -Public
```

It prints `http://localhost:5000` and, with `-Public`, the public `https://` link. Press **Enter** or
**Ctrl+C** in that window to stop everything. Leave off `-Public` to use it only on this computer.

To pick the tunnel yourself: `demo\start.ps1 -Tunnel cloudflare` or `-Tunnel localhostrun`.

`MONGODB_URI` and `GEMINI_API_KEY` come from `backend\.env`; if they are set as environment variables,
those win.

## 5. Demo accounts (from `-Seed`)

| Role | Email | Password |
|------|-------|----------|
| Super admin | admin@prithvinet.gov.in | Admin@1234 |
| Regional officer (Chhattisgarh) | officer.chhattisgarh@prithvinet.gov.in | Officer@1234 |
| Industry (Raipur Steel Corp) | manager@steelcorp.com | Industry@1234 |
| Industry (Bilaspur Chemical Works) | admin@chemworks.com | Industry@1234 |
| Citizen | amit.kumar@gmail.com | Citizen@1234 |

## 6. A five-minute demo

1. Log in as **manager@steelcorp.com**, open **Documents** and upload a PDF, for example the fictional
   permit in `demo\sample-documents\`. It shows *Processing*, then *Ready*.
2. Open **Ask Documents** and ask something the PDF answers ("What is the SO2 limit for the sinter plant stack?"). Click a `[S1]` citation to see the source,
   or the file name to open the PDF at that page.
3. Ask something the PDF does not cover: the answer is "Not found in your documents."
4. Log in as **admin@chemworks.com** and ask the same question: it is not found, because one industry
   never sees another's documents.
5. Log in as the **Chhattisgarh officer**, open **Chatbot** and ask a number question ("average PM2.5
   last month"): it is answered from the database and tagged *Database*.

## If something goes wrong

- **Logs** are in `demo\logs\`: `rag.log` (document service), `api.log` and `api.err.log` (Express),
  `tunnel-cloudflare.err.log` and `tunnel-localhostrun.log` / `.err.log` (the tunnels).
- **"The cloudflare tunnel did not open: failed to request quick Tunnel … forcibly closed"**: your network
  blocks Cloudflare's quick-tunnel service (some ISPs and campus networks do). Nothing to fix: the script
  moves on to localhost.run.
- **No public link at all**: both services were unreachable. The app still works on this computer; try
  again later or from another network (a phone hotspot works).
- **"Port … is already in use by another program"**: something other than the demo uses port 5000 or
  8000. A demo whose window was closed is cleaned up automatically on the next start.
- **An upload ends as *Failed***: the Documents page shows why. A Gemini key problem shows there too.
- **"429" or "quota" errors**: the free Gemini tier's rate limit. Wait a minute and retry.
- **The first question after starting is slow**: the reranker model is still loading (about 20 seconds).
- **Industry login says "pending approval"**: the database was seeded before this fix. Run setup with
  `-Seed` again, or approve the industry as a regional officer.

## Later: always on, still free

For a link that works when your laptop is off, the free option is Oracle Cloud's *Always Free* ARM server
(it needs a credit card to verify your identity, but is not charged). Run the same three parts there, keep
the document service private, and keep `backend/uploads` and `pollution chatbot/backend/data` on its disk.
