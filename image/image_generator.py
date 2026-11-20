
import os
import json
import time
import base64
import requests
from pathlib import Path
from dotenv import load_dotenv

BASE_URL = "https://prunaai-p-h3-image.hf.space"
ENV_FILE = Path.home() / "SocialAI-Zero" / ".env"
load_dotenv(dotenv_path=ENV_FILE)


OUTPUT_DIR = Path.home() / "SocialAI-Zero" / "output" / "images"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

session = requests.Session()

token = os.getenv("HF_TOKEN")
if token:
    session.headers.update({
        "Authorization": f"Bearer {token}"
    })


def save_bytes(content, extension):
    extension = extension.lower().lstrip(".")

    if extension not in ("png", "jpg", "jpeg", "webp"):
        extension = "png"

    filename = OUTPUT_DIR / (
        f"socialai_{int(time.time())}.{extension}"
    )

    filename.write_bytes(content)

    print("\nSUCCESS! Image saved:")
    print(filename)

    return filename


def find_and_save_image(obj):

    if isinstance(obj, dict):

        for key, value in obj.items():

            if isinstance(value, str):

                if value.startswith("data:image/"):
                    header, encoded = value.split(",", 1)
                    extension = header.split("/")[1].split(";")[0]

                    return save_bytes(
                        base64.b64decode(encoded),
                        extension
                    )

                if value.startswith(("http://", "https://")):
                    if key in ("url", "image"):
                        response = session.get(value, timeout=180)
                        response.raise_for_status()

                        extension = response.headers.get(
                            "Content-Type", "image/png"
                        ).split("/")[-1].split(";")[0]

                        return save_bytes(response.content, extension)

                if key in ("image", "data"):
                    try:
                        decoded = base64.b64decode(
                            value,
                            validate=True
                        )

                        if decoded.startswith(b"\xff\xd8\xff"):
                            return save_bytes(decoded, "jpg")

                        if decoded.startswith(b"\x89PNG"):
                            return save_bytes(decoded, "png")

                        if decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP":
                            return save_bytes(decoded, "webp")

                    except Exception:
                        pass

            result = find_and_save_image(value)

            if result:
                return result

    elif isinstance(obj, list):

        for value in obj:
            result = find_and_save_image(value)

            if result:
                return result

    return None


def generate_image(prompt):

    print("\nSubmitting image prompt...")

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

            saved_file = find_and_save_image(result)

            if saved_file:
                return saved_file

    raise RuntimeError(
        "No supported image data found in the response."
    )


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
