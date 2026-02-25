#!/usr/bin/env python3
"""
app.py — imgeditor.co REST API  (Railway-ready)
"""

import os
from flask import Flask, request, jsonify
from flask_cors import CORS

from core import (
    run_text_to_image,
    run_image_to_image,
    run_upload_and_generate,
)

app = Flask(__name__)
CORS(app)

BASE        = "https://web-production-692ae.up.railway.app"
MAX_BYTES   = 20 * 1024 * 1024   # 20 MB per file
GOOD_MIMES  = {"image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"}
DEF_MODEL   = "nano-banana"


# ─────────────────────────────────────────
#  Response helpers
# ─────────────────────────────────────────

def ok(data: dict, code: int = 200):
    return jsonify(data), code


def err(msg: str, hint: str = "", code: int = 400):
    body = {"success": False, "error": msg}
    if hint:
        body["hint"] = hint
    return jsonify(body), code


# ─────────────────────────────────────────
#  Input collectors
# ─────────────────────────────────────────

def _collect_urls() -> list:
    """
    Gathers image URLs from query string, supporting three styles:
      ?image_url=URL
      ?image_url_1=URL&image_url_2=URL  (numbered 1-9)
      ?image_url[]=URL&image_url[]=URL  (list)
    """
    urls = []
    seen = set()

    def _add(u):
        u = u.strip()
        if u.startswith("http") and u not in seen:
            seen.add(u)
            urls.append(u)

    for u in request.args.getlist("image_url[]"):
        _add(u)
    for i in range(1, 10):
        u = request.args.get(f"image_url_{i}", "")
        if u:
            _add(u)
    single = request.args.get("image_url", "")
    if single:
        _add(single)

    return urls[:9]


def _collect_files() -> list:
    """
    Returns list of (bytes, mime) from uploaded files.
    Supports field names: 'images' (multi) or 'image_1'..'image_8' (numbered).
    """
    result = []

    for f in request.files.getlist("images"):
        if f and f.mimetype in GOOD_MIMES:
            raw = f.read()
            if 0 < len(raw) <= MAX_BYTES:
                result.append((raw, f.mimetype))

    for i in range(1, 9):
        f = request.files.get(f"image_{i}")
        if f and f.mimetype in GOOD_MIMES:
            raw = f.read()
            if 0 < len(raw) <= MAX_BYTES:
                result.append((raw, f.mimetype))

    return result[:8]


# ─────────────────────────────────────────
#  GET /api/text-to-image
# ─────────────────────────────────────────

@app.route("/api/text-to-image", methods=["GET"])
def text_to_image():
    proxy  = request.args.get("proxy",  "").strip()
    prompt = request.args.get("prompt", "").strip()
    model  = request.args.get("model",  DEF_MODEL).strip()

    if not proxy:
        return err("proxy is required", "Format: user:pass@host:port")
    if not prompt:
        return err("prompt is required", "Describe the image to generate")

    try:
        return ok(run_text_to_image(proxy, prompt, model))
    except TimeoutError as e:
        return err(str(e), "Generation took too long — try again", 504)
    except Exception as e:
        return err(str(e), "Check proxy credentials and prompt", 500)


# ─────────────────────────────────────────
#  GET /api/image-to-image  (URL input)
# ─────────────────────────────────────────

@app.route("/api/image-to-image", methods=["GET"])
def image_to_image_get():
    proxy  = request.args.get("proxy",  "").strip()
    prompt = request.args.get("prompt", "").strip()
    model  = request.args.get("model",  DEF_MODEL).strip()
    urls   = _collect_urls()

    if not proxy:
        return err("proxy is required", "Format: user:pass@host:port")
    if not prompt:
        return err("prompt is required")
    if not urls:
        return err(
            "No image URLs found",
            "Use: image_url=... OR image_url_1=...&image_url_2=... OR image_url[]=..."
        )

    try:
        return ok(run_image_to_image(proxy, prompt, urls, model))
    except TimeoutError as e:
        return err(str(e), "Generation took too long — try again", 504)
    except Exception as e:
        return err(str(e), "Check proxy, prompt, and image URLs", 500)


# ─────────────────────────────────────────
#  POST /api/image-to-image  (file upload)
# ─────────────────────────────────────────

@app.route("/api/image-to-image", methods=["POST"])
def image_to_image_post():
    proxy  = request.form.get("proxy",  "").strip()
    prompt = request.form.get("prompt", "").strip()
    model  = request.form.get("model",  DEF_MODEL).strip()
    files  = _collect_files()

    if not proxy:
        return err("proxy is required", "Format: user:pass@host:port")
    if not prompt:
        return err("prompt is required")
    if not files:
        return err(
            "No valid image files found",
            "Send files as multipart/form-data. "
            "Field names: 'images' (multiple) or 'image_1'..'image_8'. "
            f"Allowed types: {', '.join(sorted(GOOD_MIMES))}. Max 20MB each."
        )

    try:
        return ok(run_upload_and_generate(proxy, prompt, files, model))
    except TimeoutError as e:
        return err(str(e), "Generation took too long — try again", 504)
    except Exception as e:
        return err(str(e), "Check proxy, prompt, and uploaded images", 500)


# ─────────────────────────────────────────
#  GET /  — API documentation
# ─────────────────────────────────────────

@app.route("/", methods=["GET"])
def docs():
    return ok({
        "name":        "🍌 NanaBanana Image Generator API",
        "version":     "2.1.0",
        "description": "Generate and edit images with AI. Supports up to 8 images per request.",
        "base_url":    BASE,

        "endpoints": {

            "GET /api/text-to-image": {
                "description": "Generate a new image from a text prompt",
                "required_params": {
                    "proxy":  "Proxy in format user:pass@host:port",
                    "prompt": "Text description of the image to generate",
                },
                "optional_params": {
                    "model": f"Model name (default: {DEF_MODEL})",
                },
                "example":
                    f"{BASE}/api/text-to-image"
                    "?proxy=user:pass@1.2.3.4:8080"
                    "&prompt=a golden retriever sitting on the moon",
            },

            "GET /api/image-to-image": {
                "description": "Edit or combine images using public URLs (up to 9)",
                "required_params": {
                    "proxy":  "Proxy in format user:pass@host:port",
                    "prompt": "Edit instruction, e.g. 'add snow', 'make it night'",
                },
                "image_url_options": {
                    "image_url":        "Single image URL",
                    "image_url_1..9":   "Numbered URLs — up to 9 images",
                    "image_url[]":      "Repeat param — ?image_url[]=URL&image_url[]=URL",
                },
                "optional_params": {
                    "model": f"Model name (default: {DEF_MODEL})",
                },
                "examples": [
                    f"{BASE}/api/image-to-image"
                    "?proxy=user:pass@1.2.3.4:8080"
                    "&prompt=make+it+look+like+winter"
                    "&image_url=https://example.com/photo.jpg",

                    f"{BASE}/api/image-to-image"
                    "?proxy=user:pass@1.2.3.4:8080"
                    "&prompt=combine+these+two"
                    "&image_url_1=https://a.com/1.jpg"
                    "&image_url_2=https://b.com/2.jpg",
                ],
            },

            "POST /api/image-to-image": {
                "description":  "Edit images by uploading files directly (up to 8 files)",
                "content_type": "multipart/form-data",
                "required_fields": {
                    "proxy":  "Proxy in format user:pass@host:port",
                    "prompt": "Edit instruction",
                },
                "file_fields": {
                    "images":         "Repeat this field for multiple files",
                    "image_1..8":     "Or use individually numbered fields",
                },
                "optional_fields": {
                    "model": f"Model name (default: {DEF_MODEL})",
                },
                "allowed_mime_types": sorted(GOOD_MIMES),
                "max_file_size":      "20 MB per file",
                "curl_example": (
                    f"curl -X POST {BASE}/api/image-to-image"
                    " \\\n  -F \"proxy=user:pass@1.2.3.4:8080\""
                    " \\\n  -F \"prompt=add a sunset background\""
                    " \\\n  -F \"images=@photo1.jpg\""
                    " \\\n  -F \"images=@photo2.jpg\""
                ),
            },
        },

        "response_format": {
            "success": {
                "success":   True,
                "mode":      "text-to-image | image-to-image | upload-to-image",
                "model":     DEF_MODEL,
                "prompt":    "your prompt here",
                "image_url": "https://cdn.imgeditor.co/outputs/result.png",
                "account":   "auto-generated throwaway email",
            },
            "error": {
                "success": False,
                "error":   "description of what went wrong",
                "hint":    "how to fix it",
            },
        },

        "notes": [
            "Each request automatically creates a fresh throwaway email account.",
            "Generation takes 30-120 seconds — set your HTTP client timeout to at least 180s.",
            "A valid proxy is required for all endpoints.",
            "File uploads are staged to a temporary host before generation.",
        ],
    })


# ─────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port, debug=False)
