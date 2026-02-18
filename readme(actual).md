1. Install dependencies

If you have requirements.txt:

pip install -r requirements.txt


Otherwise:

pip install fastapi uvicorn httpx

2. Set environment variables
You MUST have:

UPSTREAM_BASE → where requests go (e.g. Chutes)

UPSTREAM_API_KEY → your real Chutes key

PROXY_API_KEY → a password you invent

Example (macOS / Linux)
export UPSTREAM_BASE="https://llm.chutes.ai/v1"
export UPSTREAM_API_KEY="chutes_sk_live_XXXXXXXXXXXXXXXX"
export PROXY_API_KEY="sk-local-proxy-strong-password-123"

Example (Windows PowerShell)
setx UPSTREAM_BASE "https://llm.chutes.ai/v1"
setx UPSTREAM_API_KEY "chutes_sk_live_XXXXXXXXXXXXXXXX"
setx PROXY_API_KEY "sk-local-proxy-strong-password-123"


Then open a new terminal so Windows picks them up.

3. Run app.py

4. Install cloudflared
Windows

Download:
https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/

Extract cloudflared.exe.

macOS
brew install cloudflare/cloudflare/cloudflared

Linux (Debian/Ubuntu)
sudo apt update
sudo apt install -y cloudflared


Check:

cloudflared --version

5. Login to Cloudflare (one time)
cloudflared tunnel login


Browser opens

Log in or create free Cloudflare account

Approve

Part 4 — Expose your proxy publicly (quick method)
6. Start the tunnel

In a new terminal (leave your proxy running):

cloudflared tunnel --url http://127.0.0.1:4000


You will see:

https://random-words-1234.trycloudflare.com


That is your public HTTPS endpoint.

7. Use it in your client

Set:

Base URL:

https://random-words-1234.trycloudflare.com/v1


API Key:

sk-local-proxy-strong-password-123


Model: use one returned by /v1/models

8. Daily boot procedure (what you do each time)

Open terminal #1:

cd ai-proxy
source .venv/bin/activate   # or .venv\Scripts\activate on Windows
uvicorn app:app --host 127.0.0.1 --port 4000


Open terminal #2:

cloudflared tunnel --url http://127.0.0.1:4000


Copy the https://xxxx.trycloudflare.com URL

Use:

https://xxxx.trycloudflare.com/v1


in your client