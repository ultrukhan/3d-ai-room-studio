import hashlib
import html
import json
import mimetypes
import os
import re
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse
import requests

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
CACHE_DIR.mkdir(exist_ok=True)

mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("model/gltf+json", ".gltf")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,uk;q=0.8",
}


def parse_length_to_meters(value_str):
    if value_str is None:
        return None
    text = html.unescape(str(value_str)).strip().lower().replace(",", ".")
    frac_in = re.search(r'(\d+)\s+(\d+)\s*/\s*(\d+)\s*(?:"|″|in|inch|inches)\b', text)
    if not frac_in:
        frac_in = re.search(r'(\d+)\s+(\d+)\s*/\s*(\d+)\s*(?:"|″)', text)
    if frac_in:
        whole = float(frac_in.group(1))
        num = float(frac_in.group(2))
        den = float(frac_in.group(3))
        if den > 0:
            meters = (whole + num / den) * 0.0254
            if 0.05 <= meters <= 4.5:
                return round(meters, 4)

    m_unit = re.search(r'(\d+(?:\.\d+)?)\s*(mm|мм|cm|см|m|м|in|inch|inches|"|″)', text)
    if not m_unit:
        return None
    val = float(m_unit.group(1))
    unit = m_unit.group(2)
    if unit in ("mm", "мм"):
        meters = val / 1000.0
    elif unit in ("cm", "см"):
        meters = val / 100.0
    elif unit in ("m", "м"):
        meters = val
    else:
        meters = val * 0.0254

    if 0.05 <= meters <= 4.5:
        return round(meters, 4)
    return None


def extract_ikea_info(url):
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "ikea.com" not in host:
        return None
    m_cc = re.match(r"^/([a-z]{2})/([a-z]{2})(?:/|$)", parsed.path.lower())
    country, lang = (m_cc.group(1), m_cc.group(2)) if m_cc else ("us", "en")

    qs = parse_qs(parsed.query)
    pid = None
    if "productId" in qs and qs["productId"]:
        cand = re.sub(r"\D", "", qs["productId"][0])
        if len(cand) == 8:
            pid = cand

    if not pid:
        m_pid = re.search(r"(?:^|[-/])s?(\d{8})(?:[/?#]|$)", parsed.path)
        if m_pid:
            pid = m_pid.group(1)

    if not pid:
        return None
    return {"country": country, "lang": lang, "product_id": pid}


def flatten_json_ld(data, out):
    if isinstance(data, list):
        for item in data:
            flatten_json_ld(item, out)
    elif isinstance(data, dict):
        out.append(data)
        if "@graph" in data:
            flatten_json_ld(data["@graph"], out)


def extract_json_ld_blocks(raw_html):
    blocks = re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    objects = []
    for block in blocks:
        cleaned = block.strip()
        if not cleaned:
            continue
        try:
            parsed = json.loads(cleaned)
            flatten_json_ld(parsed, objects)
        except Exception:
            continue
    return objects


def parse_quantitative_height(height_obj):
    if isinstance(height_obj, (int, float)):
        val = float(height_obj)
        if 5 <= val <= 450:
            return round(val / 100.0, 4)
        if 0.05 <= val <= 4.5:
            return round(val, 4)
        return None
    if isinstance(height_obj, str):
        return parse_length_to_meters(height_obj)
    if isinstance(height_obj, dict):
        val = height_obj.get("value")
        unit = str(height_obj.get("unitCode") or height_obj.get("unitText") or "").upper()
        if val is None:
            return None
        try:
            num = float(str(val).replace(",", "."))
        except ValueError:
            return parse_length_to_meters(str(val))
        if unit in ("CMT", "CM", "СМ"):
            meters = num / 100.0
        elif unit in ("MMT", "MM", "ММ"):
            meters = num / 1000.0
        elif unit in ("INH", "IN", "INCH", "INCHES"):
            meters = num * 0.0254
        elif unit in ("MTR", "M", "М"):
            meters = num
        else:
            meters = num / 100.0 if num > 5 else num
        if 0.05 <= meters <= 4.5:
            return round(meters, 4)
    return None


def extract_meta_content(raw_html, prop_name):
    pattern_a = (
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop_name)}["\']'
        rf'[^>]+content=["\']([^"\']+)["\']'
    )
    pattern_b = (
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+'
        rf'(?:property|name)=["\']{re.escape(prop_name)}["\']'
    )
    m = re.search(pattern_a, raw_html, flags=re.IGNORECASE) or re.search(
        pattern_b, raw_html, flags=re.IGNORECASE
    )
    return html.unescape(m.group(1)).strip() if m else None


def extract_metadata_from_html(raw_html, base_url):
    title = None
    image_url = None
    glb_url = None
    height_meters = None

    for obj in extract_json_ld_blocks(raw_html):
        obj_type = obj.get("@type")
        types = obj_type if isinstance(obj_type, list) else [obj_type]
        types_lower = [str(t).lower() for t in types if t]

        if "3dmodel" in types_lower and not glb_url:
            enc = obj.get("encoding")
            enc_list = enc if isinstance(enc, list) else ([enc] if isinstance(enc, dict) else [])
            for entry in enc_list:
                if isinstance(entry, dict):
                    cu = entry.get("contentUrl") or entry.get("url")
                    if cu and ".glb" in str(cu).lower():
                        glb_url = urljoin(base_url, str(cu))
                        break
            if not glb_url and obj.get("contentUrl") and ".glb" in str(obj["contentUrl"]).lower():
                glb_url = urljoin(base_url, str(obj["contentUrl"]))

        if "product" in types_lower:
            if not title and obj.get("name"):
                title = html.unescape(str(obj["name"])).strip()
            if not image_url and obj.get("image"):
                img_val = obj["image"]
                if isinstance(img_val, list) and img_val:
                    img_val = img_val[0]
                if isinstance(img_val, dict):
                    img_val = img_val.get("url") or img_val.get("contentUrl")
                if isinstance(img_val, str) and img_val:
                    image_url = urljoin(base_url, img_val)
            if height_meters is None and obj.get("height") is not None:
                height_meters = parse_quantitative_height(obj["height"])

    if not title:
        title = extract_meta_content(raw_html, "og:title")
    if not title:
        m_title = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
        if m_title:
            title = html.unescape(re.sub(r"\s+", " ", m_title.group(1))).strip()

    if not image_url:
        og_img = extract_meta_content(raw_html, "og:image") or extract_meta_content(raw_html, "twitter:image")
        if og_img:
            image_url = urljoin(base_url, og_img)

    if not glb_url:
        m_mv = re.search(
            r'<model-viewer[^>]+src=["\']([^"\']+\.glb(?:\?[^"\']*)?)["\']',
            raw_html,
            flags=re.IGNORECASE,
        )
        if m_mv:
            glb_url = urljoin(base_url, m_mv.group(1))
        else:
            m_glb = re.search(r'["\'](https?://[^"\'\s<>]+\.glb(?:\?[^"\'\s<>]*)?)["\']', raw_html, flags=re.IGNORECASE)
            if m_glb:
                glb_url = m_glb.group(1)

    if height_meters is None:
        stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
        stripped = re.sub(r"<[^>]+>", " ", stripped)
        stripped = html.unescape(re.sub(r"\s+", " ", stripped))
        m_h = re.search(
            r'(?:total\s+height|overall\s+height|height|висота|высота)(?:\s*\([^)]*\))?\s*[:\-]?\s*'
            r'([0-9]+(?:[.,][0-9]+)?(?:\s+[0-9]+/[0-9]+)?\s*(?:cm|см|mm|мм|m|м|in|inch|inches|"|″))',
            stripped,
            flags=re.IGNORECASE,
        )
        if m_h:
            height_meters = parse_length_to_meters(m_h.group(1))

    return {
        "title": title,
        "image_url": image_url,
        "glb_url": glb_url,
        "height_meters": height_meters,
    }


def download_to_cache(file_url, cache_name, headers=None):
    target = CACHE_DIR / cache_name
    if target.is_file() and target.stat().st_size > 1000:
        return f"/cache/{cache_name}"
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    resp = requests.get(file_url, headers=req_headers, timeout=30)
    if resp.status_code != 200 or len(resp.content) <= 1000:
        return None
    target.write_bytes(resp.content)
    return f"/cache/{cache_name}"


def generate_3d_via_fal(image_url, fal_key, cache_name):
    target = CACHE_DIR / cache_name
    if target.is_file() and target.stat().st_size > 1000:
        return f"/cache/{cache_name}"
    resp = requests.post(
        "https://fal.run/fal-ai/trellis",
        headers={"Authorization": f"Key {fal_key}", "Content-Type": "application/json"},
        json={"image_url": image_url},
        timeout=180,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"fal.ai HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    mesh_url = (data.get("model_mesh") or {}).get("url")
    if not mesh_url:
        raise RuntimeError("fal.ai не повернув model_mesh.url")
    cached = download_to_cache(mesh_url, cache_name)
    if not cached:
        raise RuntimeError("Failed to download generated .glb from fal.ai")
    return cached


def generate_3d_via_tripo(image_url, tripo_key, cache_name):
    target = CACHE_DIR / cache_name
    if target.is_file() and target.stat().st_size > 1000:
        return f"/cache/{cache_name}"
    headers = {"Authorization": f"Bearer {tripo_key}", "Content-Type": "application/json"}
    create_resp = requests.post(
        "https://api.tripo3d.ai/v2/openapi/task",
        headers=headers,
        json={"type": "image_to_model", "file": {"type": "jpg", "url": image_url}},
        timeout=30,
    )
    if create_resp.status_code != 200:
        raise RuntimeError(f"Tripo3D HTTP {create_resp.status_code}: {create_resp.text[:200]}")
    task_id = (create_resp.json().get("data") or {}).get("task_id")
    if not task_id:
        raise RuntimeError("Tripo3D did not return a task_id")

    deadline = time.time() + 180
    while time.time() < deadline:
        time.sleep(3)
        poll = requests.get(
            f"https://api.tripo3d.ai/v2/openapi/task/{task_id}",
            headers={"Authorization": f"Bearer {tripo_key}"},
            timeout=20,
        )
        if poll.status_code != 200:
            continue
        tdata = poll.json().get("data") or {}
        status = tdata.get("status")
        if status == "success":
            out = tdata.get("output") or {}
            model_url = out.get("pbr_model") or out.get("model")
            if not model_url:
                raise RuntimeError("Tripo3D did not return a model URL")
            cached = download_to_cache(model_url, cache_name)
            if not cached:
                raise RuntimeError("Failed to download .glb from Tripo3D")
            return cached
        if status in ("failed", "cancelled", "unknown"):
            raise RuntimeError(f"Tripo3D task ended with status: {status}")

    raise RuntimeError("Tripo3D generation timed out")


def fetch_html(url):
    resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=20)
    if resp.status_code != 200:
        return None
    return resp.text


def resolve_product_url(url):
    cleaned = (url or "").strip()
    if not cleaned.startswith(("http://", "https://")):
        return {"ok": False, "message": "Enter a valid http:// or https:// URL"}

    parsed = urlparse(cleaned)
    url_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]

    if parsed.path.lower().endswith((".glb", ".gltf")):
        ext = ".gltf" if parsed.path.lower().endswith(".gltf") else ".glb"
        cached = download_to_cache(cleaned, f"direct_{url_hash}{ext}")
        if not cached:
            return {"ok": False, "message": "Failed to download 3D file from this URL"}
        name = Path(parsed.path).name or "3D Model"
        return {
            "ok": True,
            "glbUrl": cached,
            "title": name,
            "heightMeters": None,
            "useNativeGlbScale": True,
            "source": "direct_glb",
        }

    ikea = extract_ikea_info(cleaned)
    if ikea:
        cc = ikea["country"]
        ll = ikea["lang"]
        pid = ikea["product_id"]
        product_page_url = cleaned if "/p/" in parsed.path else f"https://www.ikea.com/{cc}/{ll}/p/-{pid}/"
        meta = {"title": f"IKEA {pid}", "image_url": None, "glb_url": None, "height_meters": None}
        raw_html = fetch_html(product_page_url)
        if raw_html:
            parsed_meta = extract_metadata_from_html(raw_html, product_page_url)
            if parsed_meta["title"]:
                meta["title"] = parsed_meta["title"]
            meta["image_url"] = parsed_meta["image_url"]
            meta["glb_url"] = parsed_meta["glb_url"]
            meta["height_meters"] = parsed_meta["height_meters"]

        candidates = []
        if meta["glb_url"]:
            candidates.append(meta["glb_url"])
        candidates.append(f"https://web-api.ikea.com/{cc}/{ll}/rotera/static/models/{pid}-mini.glb")
        if (cc, ll) != ("us", "en"):
            candidates.append(f"https://web-api.ikea.com/us/en/rotera/static/models/{pid}-mini.glb")

        for cand_url in candidates:
            cached = download_to_cache(cand_url, f"ikea_{pid}.glb")
            if cached:
                return {
                    "ok": True,
                    "glbUrl": cached,
                    "title": meta["title"],
                    "heightMeters": meta["height_meters"],
                    "useNativeGlbScale": True,
                    "source": "ikea_3d",
                    "imageUrl": meta["image_url"],
                }

        if meta["image_url"]:
            fal_key = os.environ.get("FAL_KEY", "").strip()
            tripo_key = os.environ.get("TRIPO_API_KEY", "").strip()
            if fal_key:
                cached = generate_3d_via_fal(meta["image_url"], fal_key, f"fal_{url_hash}.glb")
                return {
                    "ok": True,
                    "glbUrl": cached,
                    "title": meta["title"],
                    "heightMeters": meta["height_meters"],
                    "useNativeGlbScale": False,
                    "source": "fal_trellis",
                    "imageUrl": meta["image_url"],
                }
            if tripo_key:
                cached = generate_3d_via_tripo(meta["image_url"], tripo_key, f"tripo_{url_hash}.glb")
                return {
                    "ok": True,
                    "glbUrl": cached,
                    "title": meta["title"],
                    "heightMeters": meta["height_meters"],
                    "useNativeGlbScale": False,
                    "source": "tripo_3d",
                    "imageUrl": meta["image_url"],
                }

        return {
            "ok": False,
            "needsImageTo3D": True,
            "title": meta["title"],
            "imageUrl": meta["image_url"],
            "heightMeters": meta["height_meters"],
            "message": (
                f"No public .glb found for IKEA {pid}. "
                "Set FAL_KEY or TRIPO_API_KEY to auto-generate 3D from the product photo."
            ),
        }

    raw_html = fetch_html(cleaned)
    if not raw_html:
        return {
            "ok": False,
            "message": "The store blocked the request or the page is unavailable. Upload a .glb file manually or try another URL.",
        }

    meta = extract_metadata_from_html(raw_html, cleaned)
    if meta["glb_url"]:
        cached = download_to_cache(meta["glb_url"], f"store_{url_hash}.glb")
        if cached:
            return {
                "ok": True,
                "glbUrl": cached,
                "title": meta["title"] or "Store Product",
                "heightMeters": meta["height_meters"],
                "useNativeGlbScale": meta["height_meters"] is None,
                "source": "store_3d",
                "imageUrl": meta["image_url"],
            }

    if meta["image_url"]:
        fal_key = os.environ.get("FAL_KEY", "").strip()
        tripo_key = os.environ.get("TRIPO_API_KEY", "").strip()
        if fal_key:
            cached = generate_3d_via_fal(meta["image_url"], fal_key, f"fal_{url_hash}.glb")
            return {
                "ok": True,
                "glbUrl": cached,
                "title": meta["title"] or "Product (AI 3D)",
                "heightMeters": meta["height_meters"],
                "useNativeGlbScale": False,
                "source": "fal_trellis",
                "imageUrl": meta["image_url"],
            }
        if tripo_key:
            cached = generate_3d_via_tripo(meta["image_url"], tripo_key, f"tripo_{url_hash}.glb")
            return {
                "ok": True,
                "glbUrl": cached,
                "title": meta["title"] or "Product (AI 3D)",
                "heightMeters": meta["height_meters"],
                "useNativeGlbScale": False,
                "source": "tripo_3d",
                "imageUrl": meta["image_url"],
            }
        h_text = f" and height {meta['height_meters']:.2f} m" if meta["height_meters"] else ""
        return {
            "ok": False,
            "needsImageTo3D": True,
            "title": meta["title"],
            "imageUrl": meta["image_url"],
            "heightMeters": meta["height_meters"],
            "message": (
                f"No ready .glb model on this page. Found product photo{h_text}. "
                "Set FAL_KEY or TRIPO_API_KEY before starting server.py for image-to-3D, or upload a .glb file manually."
            ),
        }

    return {
        "ok": False,
        "message": "Could not find a 3D model or product photo on this page.",
    }


class RequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            self.send_json(
                {
                    "ok": True,
                    "hasFalKey": bool(os.environ.get("FAL_KEY", "").strip()),
                    "hasTripoKey": bool(os.environ.get("TRIPO_API_KEY", "").strip()),
                }
            )
            return
        super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/resolve-product":
            self.send_json({"ok": False, "message": "Unknown route"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self.send_json({"ok": False, "message": "Invalid JSON"}, status=400)
            return
        try:
            result = resolve_product_url(data.get("url", ""))
            self.send_json(result, status=200)
        except Exception as exc:
            self.send_json({"ok": False, "message": f"Server error: {exc}"}, status=500)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), RequestHandler)
    print(f"3D AI Room Studio server running at http://localhost:{port}")
    server.serve_forever()
