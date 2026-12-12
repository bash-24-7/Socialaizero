
import os
import json
import time
import base64
import uuid
import requests
from pathlib import Path

from ai.content_writer import safe_candidate_directory_name
from research import safe_fetch
from secrets_loader import get_secret

BASE_URL = "https://prunaai-p-h3-image.hf.space"


BASE_DIR = Path.home() / "SocialAI-Zero"
# Retained for compatibility with isolated-test path redirection. Credential
# resolution itself is owned by :mod:`secrets_loader`.
ENV_FILE = BASE_DIR / ".env"
OUTPUT_DIR = BASE_DIR / "output" / "images"
CONTENT_OUTPUT_DIR = BASE_DIR / "output" / "content"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
CONTENT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Provider API calls use this session.  It is deliberately isolated from the
# ambient environment: `trust_env=False` prevents netrc credentials, proxy
# variables and REQUESTS_CA_BUNDLE from influencing a provider request, and
# the explicit credential is attached only to the exact provider endpoint
# that requires it.  Provider-returned download URLs never use this session.
session = requests.Session()
session.trust_env = False
session.auth = None
session.cookies.clear()
session.proxies = {}


def _assert_isolated_provider_session(provider_session):
    """Fail closed if a provider session could carry ambient credentials."""
    if provider_session is None:
        raise RuntimeError("Provider session is not configured.")
    if getattr(provider_session, "trust_env", True) is not False:
        raise RuntimeError(
            "Provider session must disable ambient environment credentials."
        )
    if getattr(provider_session, "auth", None) is not None:
        raise RuntimeError("Provider session must not carry ambient auth state.")
    try:
        if provider_session.cookies:
            raise RuntimeError("Provider session must not carry cookies.")
    except RuntimeError:
        raise
    except Exception as error:
        raise RuntimeError(
            "Provider session cookie state could not be verified."
        ) from error
    proxies = getattr(provider_session, "proxies", None)
    if proxies:
        raise RuntimeError("Provider session must not use ambient proxies.")
    return True

IMAGE_CONTENT_TYPES = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
})
MAX_IMAGE_DOWNLOAD_BYTES = 12 * 1024 * 1024
MAX_IMAGE_DOWNLOAD_DURATION_SECONDS = 180.0
_IMAGE_CONTENT_TYPE_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_IMAGE_EXTENSION_CONTENT_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def _hf_auth_headers():
    """Return the HF credential only for an exact HF provider request."""
    token = get_secret("HF_TOKEN")
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _detect_image_magic(content):
    """Return the canonical extension for known image magic bytes, else raise.

    Integrity gate for generated/downloaded payloads: an image saved under a
    label that does not match its actual bytes is worse than no image, so
    anything unrecognized is rejected instead of renamed.
    """
    if not isinstance(content, (bytes, bytearray)) or len(content) == 0:
        raise ValueError("Image payload is empty; download failed.")
    if content[:3] == b"\xff\xd8\xff":
        return "jpg"
    if content[:4] == b"\x89PNG":
        return "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    if content[:4] == b"GIF8":
        return "gif"
    raise ValueError(
        "Image payload failed integrity check (unrecognized image bytes)."
    )


def save_bytes(content, extension, directory=None):
    extension = extension.lower().lstrip(".")
    actual_extension = _detect_image_magic(content)
    if extension in _IMAGE_EXTENSION_CONTENT_TYPES:
        canonical_extension = "jpg" if extension == "jpeg" else extension
        if actual_extension != canonical_extension:
            raise ValueError(
                "Image payload bytes do not match the declared extension."
            )
    else:
        extension = actual_extension

    directory = Path(directory) if directory is not None else OUTPUT_DIR
    directory.mkdir(parents=True, exist_ok=True)

    filename = directory / (
        f"image_{time.time_ns()}_{uuid.uuid4().hex[:8]}.{extension}"
    )

    filename.write_bytes(content)

    print("\nSUCCESS! Image saved:")
    print(filename)

    return filename


def _download_public_image(url):
    """Fetch one provider-returned image through the public-only boundary.

    The shared helper creates an unauthenticated session, disables ambient
    proxy/netrc credentials, validates DNS and redirects, requires TLS
    verification, bounds time/size, and accepts image media types only.
    """
    response = safe_fetch.safe_get(
        url,
        headers={"User-Agent": "SocialAI-Zero/1.0 (public image download)"},
        timeout=(5, 120),
        max_body_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
        max_duration=MAX_IMAGE_DOWNLOAD_DURATION_SECONDS,
        allowed_content_types=IMAGE_CONTENT_TYPES,
        max_attempts=1,
    )
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "")
    content_type = content_type.split(";", 1)[0].strip().lower()
    extension = _IMAGE_CONTENT_TYPE_EXTENSIONS.get(content_type)
    if extension is None:
        raise ValueError(
            f"Downloaded content is not a supported image: {content_type!r}."
        )
    actual_extension = _detect_image_magic(response.content)
    if actual_extension != extension:
        raise ValueError(
            "Downloaded image bytes do not match the Content-Type."
        )
    return response.content, extension


def find_and_save_image(obj, directory=None):

    if isinstance(obj, dict):

        for key, value in obj.items():

            if isinstance(value, str):

                if value.startswith("data:image/"):
                    header, encoded = value.split(",", 1)
                    subtype = (
                        header.split("/")[1].split(";")[0].strip().lower()
                    )
                    extension = {
                        "png": "png",
                        "jpeg": "jpg",
                        "jpg": "jpg",
                        "webp": "webp",
                        "gif": "gif",
                    }.get(subtype)
                    if extension is None:
                        raise ValueError(
                            f"Unsupported data-URL image type: {subtype!r}."
                        )

                    decoded = base64.b64decode(encoded, validate=True)

                    return save_bytes(
                        decoded,
                        extension,
                        directory=directory,
                    )

                if value.startswith(("http://", "https://")):
                    if key in ("url", "image"):
                        content, extension = _download_public_image(value)

                        return save_bytes(
                            content,
                            extension,
                            directory=directory,
                        )

                if key in ("image", "data"):
                    try:
                        decoded = base64.b64decode(
                            value,
                            validate=True
                        )

                        if decoded.startswith(b"\xff\xd8\xff"):
                            return save_bytes(decoded, "jpg", directory=directory)

                        if decoded.startswith(b"\x89PNG"):
                            return save_bytes(decoded, "png", directory=directory)

                        if decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP":
                            return save_bytes(decoded, "webp", directory=directory)

                    except Exception:
                        pass

            result = find_and_save_image(value, directory=directory)

            if result:
                return result

    elif isinstance(obj, list):

        for value in obj:
            result = find_and_save_image(value, directory=directory)

            if result:
                return result

    return None


SD3_BASE_URL = "https://stabilityai-stable-diffusion-3-medium.hf.space"

# Stable Horde (AI Horde, stablehorde.net) — the active free image provider.
HORDE_API_BASE = "https://stablehorde.net/api"
HORDE_BASE_URL = f"{HORDE_API_BASE}/v2"
HORDE_ANONYMOUS_KEY = "0000000000"
# Registered users get better priority; never print this key anywhere.
os.environ.setdefault("SOCIALAI_HORDE_POLL_INTERVAL_SECONDS", "5")

# Provider timing bounds.  Values are validated once at import time so a
# malformed environment variable fails with a clear configuration error
# instead of an unhandled ValueError that would abort the whole
# production orchestrator on import.
HORDE_MIN_POLL_INTERVAL_SECONDS = 0.5
HORDE_MAX_POLL_INTERVAL_SECONDS = 300.0
HORDE_MIN_MAX_POLL_SECONDS = 1.0
HORDE_MAX_MAX_POLL_SECONDS = 3600.0


def _bounded_float_env(name, default, minimum, maximum):
    """Return one bounded float setting from the environment.

    Invalid, non-numeric, non-finite or out-of-range values raise a clear
    ``ValueError`` instead of silently degrading the provider behaviour.
    """
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        raw = default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"{name} must be a number, got {raw!r}."
        ) from error
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be a finite number, got {raw!r}.")
    if value < minimum or value > maximum:
        raise ValueError(
            f"{name} must be between {minimum} and {maximum}, got {value}."
        )
    return value


HORDE_POLL_INTERVAL = _bounded_float_env(
    "SOCIALAI_HORDE_POLL_INTERVAL_SECONDS",
    "5",
    HORDE_MIN_POLL_INTERVAL_SECONDS,
    HORDE_MAX_POLL_INTERVAL_SECONDS,
)
HORDE_MAX_POLL_SECONDS = _bounded_float_env(
    "SOCIALAI_HORDE_MAX_POLL_SECONDS",
    "600",
    HORDE_MIN_MAX_POLL_SECONDS,
    HORDE_MAX_MAX_POLL_SECONDS,
)


def _horde_key():
    """Return the legacy provider key when configured, else the anonymous key.

    The provider is inactive in production; this compatibility path never
    logs or persists the value.
    """
    return get_secret("STABLE_HORDE_API_KEY") or HORDE_ANONYMOUS_KEY


def horde_api_key_status():
    """Report whether a registered key is detected — without exposing it."""
    registered = bool(get_secret("STABLE_HORDE_API_KEY"))
    return {"registered_key_present": registered, "fallback_in_use": not registered}


def generate_image_horde(prompt, directory=None, model="SDXL 1.5",
                         width=768, height=512, steps=28, **extra):
    """Submit ``prompt`` to Stable Horde (AI Horde) v2 async API.

    Returns the saved file path, or raises on any API error/timeout/cancel.
    Anonymous submission uses the fixed anonymous key (zero-budget).
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Stable Horde: prompt must be a non-empty string.")

    payload = {
        "prompt": prompt.strip(),
        "models": [model],
        "width": int(width),
        "height": int(height),
        "steps": int(steps),
        "n": 1,
    }
    payload.update({k: v for k, v in extra.items() if v is not None})

    headers = {
        "Content-Type": "application/json",
        "apikey": _horde_key(),
        "Client-Agent": "SocialAI-Zero/1.0 (Stable Horde image provider)",
    }
    response = session.post(
        f"{HORDE_BASE_URL}/generate/async", json=payload,
        headers=headers, timeout=60,
    )
    response.raise_for_status()
    event = response.json()
    gen_id = event.get("id")
    if not gen_id or not isinstance(gen_id, str):
        raise RuntimeError(f"Stable Horde returned no generation id: {event!r}")

    print(f"Stable Horde job submitted: {gen_id} (model={model})")

    started = time.time()
    retries = 0
    while time.time() - started < HORDE_MAX_POLL_SECONDS:
        time.sleep(HORDE_POLL_INTERVAL)
        try:
            check = session.get(
                f"{HORDE_BASE_URL}/generate/check/{gen_id}",
                headers=headers, timeout=(10, 60),
            )
            check.raise_for_status()
            status = session.get(
                f"{HORDE_BASE_URL}/generate/status/{gen_id}",
                headers=headers, timeout=(10, 60),
            )
            status.raise_for_status()
        except requests.exceptions.HTTPError as http_error:
            code = getattr(
                getattr(http_error, "response", None), "status_code", 0
            )
            if code in {429, 502, 503, 504} and time.time() - started < HORDE_MAX_POLL_SECONDS:
                retries += 1
                continue  # bounded by the poll deadline
            raise
        info = check.json()
        status_doc = status.json()
        if info.get("faulted"):
            raise RuntimeError(f"Stable Horde generation faulted: {info}")
        if info.get("done") or status_doc.get("done"):
            generations = status_doc.get("generations") or []
            if not generations or not generations[0].get("img"):
                raise RuntimeError(
                    f"Stable Horde returned no image: {status_doc!r}"
                )
            img_url = generations[0]["img"]
            print(f"Stable Horde job {gen_id} finished.")
            return _download_and_save(img_url, directory)

    raise RuntimeError(
        f"Stable Horde generation timed out after {HORDE_MAX_POLL_SECONDS}s "
        f"(job id: {gen_id})"
    )


def _download_and_save(url, directory=None):
    """Download a provider image URL through the public-only boundary."""
    content, extension = _download_public_image(url)
    return save_bytes(content, extension, directory=directory)


def _generate_with_base(prompt, directory=None):
    print("\nSubmitting image prompt (pruna Space v2 API)...")

    payload = {
        "prompt": prompt,
        "aspect": "4:3",
        "resolution": "8 MP",
        "upsample": False,
        "seed": 42,
        "randomize": True
    }

    response = session.post(
        f"{BASE_URL}/gradio_api/call/v2/generate",
        json=payload,
        headers=_hf_auth_headers(),
        timeout=120
    )

    response.raise_for_status()

    event_id = response.json().get("event_id")

    if not event_id:
        raise RuntimeError(
            "No event ID returned: " + response.text
        )

    print("Job submitted. Waiting for image...")

    event_url = (
        f"{BASE_URL}/gradio_api/call/generate/{event_id}"
    )

    with session.get(
        event_url,
        headers=_hf_auth_headers(),
        stream=True,
        timeout=(30, 900)
    ) as stream:

        stream.raise_for_status()

        for line in stream.iter_lines(decode_unicode=True):

            if not line or not line.startswith("data:"):
                continue

            data = line[5:].strip()

            if data == "[DONE]":
                break

            try:
                result = json.loads(data)
            except json.JSONDecodeError:
                continue

            saved_file = find_and_save_image(result, directory=directory)

            if saved_file:
                return saved_file

    raise RuntimeError(
        "No supported image data found in the response."
    )


def _prepare_directory(candidate_id):
    safe_id = safe_candidate_directory_name(candidate_id)
    if candidate_id is not None and safe_id is None:
        raise ValueError("Invalid candidate_id for image directory.")
    return CONTENT_OUTPUT_DIR / safe_id if safe_id else OUTPUT_DIR


def generate_image_sd3(prompt, directory=None):
    """Generate an image via the official Stability AI SD3 Medium Space.

    Uses the Space's v1 Gradio API (``/gradio_api/call/infer``), which is
    public and free of charge. Returns the saved file path or None.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        return None

    print("\nSubmitting image prompt (SD3 Medium Space, v1 API)...")

    payload = {"data": [prompt.strip(), "", 0, True, 896, 672, 5.0, 5]}
    response = session.post(
        f"{SD3_BASE_URL}/gradio_api/call/infer",
        json=payload,
        headers=_hf_auth_headers(),
        timeout=180,
    )
    response.raise_for_status()

    event_id = response.json().get("event_id")
    if not event_id:
        raise RuntimeError("SD3 Space returned no event_id")

    print("Job submitted. Waiting for image...")

    event_url = f"{SD3_BASE_URL}/gradio_api/call/infer/{event_id}"
    with session.get(
        event_url,
        headers=_hf_auth_headers(),
        stream=True,
        timeout=(30, 900),
    ) as stream:
        stream.raise_for_status()
        for line in stream.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                result = json.loads(data)
            except json.JSONDecodeError:
                continue
            saved_file = find_and_save_image(result, directory=directory)
            if saved_file:
                return saved_file

    raise RuntimeError("SD3 Space returned no image data.")


# Cloudflare Workers AI — the sole active image provider.
CF_API_BASE = "https://api.cloudflare.com/client/v4"
CF_MODEL = "@cf/black-forest-labs/flux-1-schnell"
CF_MAX_STEPS = 8
CF_DEFAULT_STEPS = 4


def _cf_credentials():
    """Return (account_id, api_token) or None if either is missing."""
    account_id = get_secret("CLOUDFLARE_ACCOUNT_ID")
    api_token = get_secret("CLOUDFLARE_API_TOKEN")
    if not account_id or not api_token:
        return None
    return str(account_id).strip(), str(api_token).strip()


def cloudflare_credentials_status():
    """Report presence of credentials without exposing them."""
    return {"account_id_present": bool(_cf_credentials()),
            "api_token_present": bool(_cf_credentials())}


def generate_image_cloudflare(prompt, directory=None, model=CF_MODEL, steps=4):
    """Generate via Cloudflare Workers AI (Flux 1 schnell).

    Raises ``RuntimeError("CREDENTIALS_MISSING")`` when the account id or
    API token is absent. Never falls back to other providers.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Cloudflare Workers AI: prompt must be a non-empty string.")

    creds = _cf_credentials()
    if creds is None:
        raise RuntimeError("CREDENTIALS_MISSING")

    account_id, api_token = creds
    steps = max(1, min(int(steps), CF_MAX_STEPS))

    url = (
        f"{CF_API_BASE}/accounts/{account_id}/ai/run/{model}"
    )
    headers = {"Content-Type": "application/json"}
    headers["Authorization"] = f"Bearer {api_token}"
    payload = {"prompt": prompt.strip(), "steps": steps}

    response = session.post(url, json=payload, headers=headers, timeout=120)
    response.raise_for_status()

    doc = response.json()
    if not doc.get("success"):
        raise RuntimeError(f"Cloudflare Workers AI returned success=false: {doc.get('errors')}")

    image_b64 = (doc.get("result") or {}).get("image")
    if not image_b64 or not isinstance(image_b64, str):
        raise RuntimeError("Cloudflare Workers AI returned no result.image payload")

    try:
        image_bytes = base64.b64decode(image_b64, validate=True)
    except Exception as error:
        raise ValueError("Cloudflare Workers AI: invalid base64 image payload") from error

    extension = _detect_image_magic(image_bytes)
    return save_bytes(image_bytes, extension, directory=directory)


def generate_image(prompt, candidate_id=None):
    """Generate an image through the sole active provider (Cloudflare).

    Returns the saved file path or raises. No other provider is used.
    """
    directory = _prepare_directory(candidate_id)
    # Stable Horde and the older HF Space endpoints are legacy/inactive.
    return generate_image_cloudflare(prompt, directory=directory)


if __name__ == "__main__":

    prompt = input("Enter your image prompt: ").strip()

    if not prompt:
        print("Please enter a prompt.")

    else:
        try:
            generate_image(prompt)

        except Exception as error:
            print("\nGeneration failed:")
            print(error)
