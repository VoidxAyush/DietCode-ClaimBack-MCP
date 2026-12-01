import argparse
import json
import os
from pathlib import Path
from typing import Dict
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from mcp_server.auditor import run_irdai_audit
from privacy_mask import create_analyzer, mask_sensitive_text


BASE_DIR = Path(__file__).resolve().parent
SUBSCRIPTION_URL = "https://api.elevenlabs.io/v1/user/subscription"
TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
MODEL_ID = "eleven_multilingual_v2"
OUTPUT_FORMAT = "mp3_44100_128"


def _request_json(request: Request) -> dict:
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        if error.code == 401:
            raise RuntimeError("ElevenLabs rejected the API key (HTTP 401).") from None
        raise RuntimeError(f"ElevenLabs API request failed (HTTP {error.code}).") from None
    except URLError:
        raise RuntimeError("Could not connect to ElevenLabs; check the network and try again.") from None
    except json.JSONDecodeError:
        raise RuntimeError("ElevenLabs returned an invalid JSON response.") from None


def check_creator_key(api_key: str) -> str:
    request = Request(
        SUBSCRIPTION_URL,
        headers={"xi-api-key": api_key, "Accept": "application/json"},
    )
    subscription = _request_json(request)
    tier = subscription.get("tier")
    if not isinstance(tier, str):
        raise RuntimeError("ElevenLabs response did not include a subscription tier.")
    if tier.lower() != "creator":
        raise RuntimeError(
            f"The API key is valid, but its tier is '{tier}', not the requested Creator tier."
        )
    return tier


def generate_mp3(api_key: str, voice_id: str, text: str, output_path: Path) -> None:
    request = Request(
        f"{TTS_URL.format(voice_id=quote(voice_id, safe=''))}?output_format={OUTPUT_FORMAT}",
        data=json.dumps(
            {
                "text": text,
                "model_id": MODEL_ID,
            }
        ).encode("utf-8"),
        headers={
            "xi-api-key": api_key,
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=90) as response:
            audio = response.read()
    except HTTPError as error:
        raise RuntimeError(f"ElevenLabs speech generation failed (HTTP {error.code}).") from None
    except URLError:
        raise RuntimeError("Could not connect to ElevenLabs; check the network and try again.") from None

    if not audio:
        raise RuntimeError("ElevenLabs returned an empty audio response.")
    output_path.write_bytes(audio)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate ClaimBack voice briefs with ElevenLabs.")
    parser.add_argument(
        "--check-key",
        action="store_true",
        help="Verify the API key and Creator tier without generating audio.",
    )
    args = parser.parse_args()

    load_dotenv(BASE_DIR / ".env")
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key or api_key == "replace_with_your_api_key":
        raise RuntimeError("Set ELEVENLABS_API_KEY in the local .env file first.")

    tier = check_creator_key(api_key)
    print(f"ElevenLabs API key verified; subscription tier: {tier}.")
    if args.check_key:
        return

    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    if not voice_id or voice_id == "replace_with_a_multilingual_voice_id":
        raise RuntimeError("Set ELEVENLABS_VOICE_ID in the local .env file first.")

    case_path = BASE_DIR / "sample_data" / "case_cb_204.json"
    with case_path.open(encoding="utf-8") as sample_file:
        policyholder = json.load(sample_file)["policyholder"]
    analyzer = create_analyzer(
        {
            "PERSON": [policyholder["name"]],
            "POLICY_ID": [policyholder["policy_number"]],
        }
    )
    briefs: Dict[str, str] = run_irdai_audit("CB-204").voice_briefs
    output_dir = BASE_DIR / "voice_clips"
    output_dir.mkdir(parents=True, exist_ok=True)

    for language in ("EN", "HI", "KN"):
        safe_text = mask_sensitive_text(briefs[language], analyzer)
        output_path = output_dir / f"claim_brief_{language.lower()}.mp3"
        generate_mp3(api_key, voice_id, safe_text, output_path)
        print(f"Generated {language}: {output_path.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    main()
