#!/usr/bin/env python3
"""
core.py — imgeditor.co engine
All bugs fixed:
  - mail.tm never goes through proxy (was breaking OTP)
  - safe_json() prevents empty-response crashes
  - file uploads go to catbox.moe (reliable free temp host)
  - type hints compatible with Python 3.8+
"""

import re
import time
import random
import string
import requests

SITE = "https://imgeditor.co"
MAIL = "https://api.mail.tm"
UA   = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:147.0) Gecko/20100101 Firefox/147.0"


# ══════════════════════════════════════════════════════
#  Proxy builder
# ══════════════════════════════════════════════════════

def build_proxy(raw: str) -> dict:
    """
    Accepts:
      user:pass@host:port          → http://user:pass@host:port
      host:port:user:pass          → http://user:pass@host:port
      http://user:pass@host:port   → unchanged
    """
    raw = raw.strip()

    # Already a full URL
    if raw.startswith("http://") or raw.startswith("https://"):
        return {"http": raw, "https": raw}

    # Has @ → user:pass@host:port
    if "@" in raw:
        url = "http://" + raw
        return {"http": url, "https": url}

    # No @ → try host:port:user:pass (4 colon-separated parts)
    parts = raw.split(":")
    if len(parts) == 4:
        host, port, user, pw = parts
        url = f"http://{user}:{pw}@{host}:{port}"
        return {"http": url, "https": url}

    raise ValueError(
        f"Cannot parse proxy '{raw}'. "
        "Expected: user:pass@host:port  OR  host:port:user:pass"
    )


# ══════════════════════════════════════════════════════
#  Helpers
# ══════════════════════════════════════════════════════

def _rnd(n: int) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def _safe_json(resp: requests.Response, label: str = "") -> dict:
    """Parse JSON safely — raises a clear error instead of crashing on empty body."""
    ct = resp.headers.get("Content-Type", "")
    if resp.status_code == 204 or not resp.content:
        raise RuntimeError(
            f"{label} returned empty body (status {resp.status_code})"
        )
    if "json" not in ct and "javascript" not in ct:
        # Site might be returning HTML (maintenance / bot block)
        snippet = resp.text[:200].replace("\n", " ")
        raise RuntimeError(
            f"{label} returned non-JSON ({ct}): {snippet}"
        )
    try:
        return resp.json()
    except Exception as e:
        snippet = resp.text[:200].replace("\n", " ")
        raise RuntimeError(
            f"{label} JSON decode failed: {e} | body: {snippet}"
        ) from e


def _headers(**extra) -> dict:
    h = {
        "User-Agent":      UA,
        "Accept":          "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type":    "application/json",
        "Origin":          SITE,
        "Referer":         f"{SITE}/generator",
        "sec-fetch-dest":  "empty",
        "sec-fetch-mode":  "cors",
        "sec-fetch-site":  "same-origin",
    }
    h.update(extra)
    return h


# ══════════════════════════════════════════════════════
#  Disposable email (mail.tm)
#  ⚠️  mail.tm calls do NOT use the proxy — proxy is only
#      for imgeditor.co.  Running mail.tm through a
#      datacenter proxy often gets blocked / returns empty.
# ══════════════════════════════════════════════════════

def _new_email() -> tuple:
    """Returns (email_address, bearer_token)  — no proxy."""
    j = {"Content-Type": "application/json"}

    # Get available domain
    r = requests.get(f"{MAIL}/domains", headers=j, timeout=20)
    data = _safe_json(r, "mail.tm /domains")
    members = data.get("hydra:member", [])
    if not members:
        raise RuntimeError("mail.tm returned no available domains")
    domain = members[0]["domain"]

    email, pwd = f"{_rnd(12)}@{domain}", _rnd(14)

    # Register account
    r = requests.post(
        f"{MAIL}/accounts",
        json={"address": email, "password": pwd},
        headers=j, timeout=20,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(
            f"mail.tm account creation failed: {r.status_code} — {r.text[:200]}"
        )

    # Get auth token
    r = requests.post(
        f"{MAIL}/token",
        json={"address": email, "password": pwd},
        headers=j, timeout=20,
    )
    token_data = _safe_json(r, "mail.tm /token")
    token = token_data.get("token")
    if not token:
        raise RuntimeError(f"mail.tm /token returned no token: {token_data}")

    return email, token


def _get_otp(mail_token: str, wait: int = 120) -> str:
    """Poll inbox for OTP — no proxy."""
    ah = {"Authorization": f"Bearer {mail_token}"}
    deadline = time.monotonic() + wait

    while time.monotonic() < deadline:
        r = requests.get(f"{MAIL}/messages", headers=ah, timeout=20)
        if r.status_code == 200:
            msgs = r.json().get("hydra:member", [])
            if msgs:
                r2 = requests.get(
                    f"{MAIL}/messages/{msgs[0]['id']}",
                    headers=ah, timeout=20,
                )
                if r2.status_code == 200:
                    body = r2.json()
                    html = body.get("html", [])
                    txt  = (html[0] if isinstance(html, list) and html
                            else body.get("text", ""))
                    m = re.search(r"\b(\d{5,6})\b", txt)
                    if m:
                        return m.group(1)
        time.sleep(4)

    raise TimeoutError(f"OTP did not arrive within {wait} seconds")


# ══════════════════════════════════════════════════════
#  Login to imgeditor.co
# ══════════════════════════════════════════════════════

def create_session(proxy: dict) -> tuple:
    """
    Creates a fresh throwaway email account, logs in to imgeditor.co,
    and returns (authenticated_session, email_used).
    """
    email, mail_token = _new_email()

    s = requests.Session()
    s.proxies.update(proxy)

    # Warm-up: load sign-in page to get cookies
    try:
        s.get(
            f"{SITE}/auth/signin",
            headers=_headers(**{
                "Accept":          "text/html,*/*",
                "sec-fetch-dest":  "document",
                "sec-fetch-mode":  "navigate",
                "Referer":         SITE,
            }),
            timeout=25,
        )
    except Exception:
        pass  # Non-fatal; session might still work

    # Fetch CSRF token
    r = s.get(
        f"{SITE}/api/auth/csrf",
        headers=_headers(**{"Content-Type": "application/json"}),
        timeout=25,
    )
    csrf_data = _safe_json(r, "CSRF endpoint")
    csrf_full = csrf_data.get("csrfToken", "")
    if not csrf_full:
        raise RuntimeError(f"CSRF token missing from response: {csrf_data}")
    csrf = csrf_full.split("|")[0]
    s.cookies.set("__Host-next-auth.csrf-token", csrf_full, domain="imgeditor.co")

    # Request OTP email
    r = s.post(
        f"{SITE}/api/auth/send-code",
        headers=_headers(),
        json={"email": email, "locale": "en"},
        timeout=25,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(
            f"send-code failed {r.status_code}: {r.text[:300]}"
        )

    # Wait for OTP (no proxy — see _get_otp)
    otp = _get_otp(mail_token)

    # Submit OTP callback
    r = s.post(
        f"{SITE}/api/auth/callback/email-code",
        headers=_headers(**{
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer":      f"{SITE}/auth/signin",
        }),
        data={
            "email":       email,
            "code":        otp,
            "redirect":    "false",
            "callbackUrl": "/en",
            "csrfToken":   csrf,
            "json":        "true",
        },
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(
            f"OTP callback failed {r.status_code}: {r.text[:300]}"
        )

    # Refresh session cookie
    s.get(
        f"{SITE}/api/auth/session",
        headers=_headers(**{"Content-Type": "application/json"}),
        timeout=20,
    )

    return s, email


# ══════════════════════════════════════════════════════
#  Image generation + status polling
# ══════════════════════════════════════════════════════

def generate_image(
    s: requests.Session,
    prompt: str,
    model: str = "nano-banana",
    ref_urls=None,          # list[str] | None
    poll_timeout: int = 180,
) -> str:
    """Generates one image and returns its public URL."""

    if ref_urls:
        payload = {
            "prompt":    prompt,
            "styleId":   "realistic",
            "mode":      "image",
            "imageUrl":  ref_urls[0],
            "imageUrls": ref_urls,
        }
    else:
        payload = {
            "prompt":   prompt,
            "styleId":  "realistic",
            "mode":     "text",
            "imageUrl": None,
        }

    payload.update({
        "imageSize":    "auto",
        "quality":      "standard",
        "numImages":    1,
        "outputFormat": "png",
        "model":        model,
        "notificationSettings": {
            "emailNotifyEnabled":   False,
            "browserNotifyEnabled": False,
        },
    })

    r = s.post(
        f"{SITE}/api/generate-image",
        headers=_headers(),
        json=payload,
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(
            f"generate-image HTTP {r.status_code}: {r.text[:300]}"
        )

    gen_data = _safe_json(r, "generate-image")
    task_id  = gen_data.get("taskId") or gen_data.get("id")
    if not task_id:
        raise RuntimeError(f"No taskId in generate response: {gen_data}")

    # Poll for completion
    start = time.monotonic()
    while time.monotonic() - start < poll_timeout:
        sr = s.get(
            f"{SITE}/api/generate-image/status",
            params={"taskId": task_id},
            headers=_headers(),
            timeout=20,
        )
        # Status endpoint might return 204 while processing — just retry
        if sr.status_code == 204 or not sr.content:
            time.sleep(5)
            continue

        try:
            sd = _safe_json(sr, "status poll")
        except RuntimeError:
            time.sleep(5)
            continue

        st = sd.get("status", "").lower()

        if st in ("completed", "done", "success", "finished"):
            imgs = sd.get("images") or sd.get("results") or []
            if imgs:
                url = imgs[0].get("url") or imgs[0].get("imageUrl")
            else:
                url = (sd.get("url") or sd.get("imageUrl")
                       or sd.get("outputUrl"))
            if url:
                return url
            raise RuntimeError(f"Status completed but no URL in: {sd}")

        if st in ("failed", "error", "cancelled"):
            raise RuntimeError(f"Generation failed: {sd}")

        time.sleep(5)

    raise TimeoutError(f"Generation timed out after {poll_timeout}s")


# ══════════════════════════════════════════════════════
#  File upload → temporary public URL
#  Uses catbox.moe (free, no auth, direct URL returned)
#  Fallback: uguu.se
# ══════════════════════════════════════════════════════

_EXT_MAP = {
    "image/png":  "png",
    "image/jpeg": "jpg",
    "image/jpg":  "jpg",
    "image/webp": "webp",
    "image/gif":  "gif",
}


def upload_to_temp_host(image_bytes: bytes, mime: str = "image/png") -> str:
    """
    Uploads image bytes to a reliable free temp host and returns the public URL.
    Primary:  litterbox.catbox.moe  (1-hour expiry)
    Fallback: uguu.se               (24-hour expiry)
    """
    ext      = _EXT_MAP.get(mime, "jpg")
    filename = f"upload.{ext}"

    # ── Primary: litterbox.catbox.moe ──────────────────
    try:
        r = requests.post(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            data={"reqtype": "fileupload", "time": "1h"},
            files={"fileToUpload": (filename, image_bytes, mime)},
            timeout=60,
        )
        if r.status_code == 200:
            url = r.text.strip()
            if url.startswith("http"):
                return url
    except Exception:
        pass

    # ── Fallback: uguu.se ──────────────────────────────
    try:
        r = requests.post(
            "https://uguu.se/upload",
            files={"files[]": (filename, image_bytes, mime)},
            timeout=60,
        )
        if r.status_code == 200:
            data = r.json()
            files = data.get("files", [])
            if files and files[0].get("url"):
                return files[0]["url"]
    except Exception:
        pass

    raise RuntimeError(
        "Could not upload image to any temp host "
        "(tried catbox.moe and uguu.se)"
    )


# ══════════════════════════════════════════════════════
#  Public runners  (called by app.py)
# ══════════════════════════════════════════════════════

def run_text_to_image(
    proxy_str: str,
    prompt: str,
    model: str = "nano-banana",
) -> dict:
    proxy    = build_proxy(proxy_str)
    s, email = create_session(proxy)
    url      = generate_image(s, prompt, model=model)
    return {
        "success":   True,
        "mode":      "text-to-image",
        "model":     model,
        "prompt":    prompt,
        "image_url": url,
        "account":   email,
    }


def run_image_to_image(
    proxy_str: str,
    prompt: str,
    ref_urls: list,
    model: str = "nano-banana",
) -> dict:
    if not ref_urls:
        raise ValueError("At least one reference image URL is required")
    if len(ref_urls) > 9:
        raise ValueError("Maximum 9 reference image URLs allowed")

    proxy    = build_proxy(proxy_str)
    s, email = create_session(proxy)
    url      = generate_image(s, prompt, model=model, ref_urls=ref_urls)
    return {
        "success":   True,
        "mode":      "image-to-image",
        "model":     model,
        "prompt":    prompt,
        "ref_count": len(ref_urls),
        "image_url": url,
        "account":   email,
    }


def run_upload_and_generate(
    proxy_str: str,
    prompt: str,
    images: list,           # list of (bytes, mime_str) tuples
    model: str = "nano-banana",
) -> dict:
    """
    Uploads image files to a temp host, then uses those URLs as
    references for imgeditor.co generation.
    """
    if not images:
        raise ValueError("At least one image file is required")
    if len(images) > 8:
        raise ValueError("Maximum 8 image files allowed")

    # Upload all images first (no proxy needed — going to catbox.moe)
    ref_urls = []
    upload_errors = []
    for idx, (img_bytes, mime) in enumerate(images, 1):
        try:
            hosted = upload_to_temp_host(img_bytes, mime)
            ref_urls.append(hosted)
        except Exception as e:
            upload_errors.append(f"image_{idx}: {e}")

    if not ref_urls:
        raise RuntimeError(
            f"All image uploads failed: {'; '.join(upload_errors)}"
        )

    proxy    = build_proxy(proxy_str)
    s, email = create_session(proxy)
    url      = generate_image(s, prompt, model=model, ref_urls=ref_urls)

    result = {
        "success":        True,
        "mode":           "upload-to-image",
        "model":          model,
        "prompt":         prompt,
        "uploaded_count": len(ref_urls),
        "image_url":      url,
        "account":        email,
    }
    if upload_errors:
        result["upload_warnings"] = upload_errors
    return result
