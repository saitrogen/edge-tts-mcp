"""
Edge TTS MCP Server
Wraps rany2/edge-tts for Microsoft Edge's TTS service.
Designed for Remotion video production — outputs MP3 + word-timing JSON.
"""

import json
import os
from pathlib import Path
from typing import List, Optional

import edge_tts
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

mcp = FastMCP("edge_tts_mcp")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

OFFSET_TO_MS = 10_000  # edge-tts offset unit = 100 ns  →  / 10_000 = ms


def _ensure_dir(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)


async def _synthesize(
    text: str,
    voice: str,
    output_path: str,
    rate: str,
    volume: str,
    pitch: str,
) -> List[dict]:
    """
    Stream TTS audio to a file and collect word-boundary events.
    Returns list of word timing dicts (Remotion-ready).
    """
    communicate = edge_tts.Communicate(
        text,
        voice,
        rate=rate,
        volume=volume,
        pitch=pitch,
    )

    word_timings: List[dict] = []

    _ensure_dir(output_path)
    with open(output_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_ms = chunk["offset"] // OFFSET_TO_MS
                duration_ms = chunk["duration"] // OFFSET_TO_MS
                word_timings.append(
                    {
                        "word": chunk["text"],
                        "startMs": start_ms,
                        "durationMs": duration_ms,
                        "endMs": start_ms + duration_ms,
                    }
                )

    return word_timings


# ---------------------------------------------------------------------------
# Input models
# ---------------------------------------------------------------------------


class SynthesizeInput(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )

    text: str = Field(
        ...,
        description="Text to convert to speech. Supports SSML if wrapped in <speak> tags.",
        min_length=1,
        max_length=10_000,
    )
    output_path: str = Field(
        ...,
        description=(
            "Absolute or relative path for the output MP3 file. "
            "Example: '/my-remotion-project/public/voiceover.mp3'. "
            "Parent directories are created automatically."
        ),
        min_length=1,
    )
    voice: str = Field(
        default="en-US-AriaNeural",
        description=(
            "Edge TTS voice name. Use edgetts_list_voices to browse options. "
            "Examples: 'en-US-AriaNeural', 'en-GB-SoniaNeural', 'hi-IN-SwaraNeural'."
        ),
    )
    rate: str = Field(
        default="+0%",
        description="Speaking rate adjustment. Examples: '+20%' (faster), '-10%' (slower), '+0%' (normal).",
    )
    volume: str = Field(
        default="+0%",
        description="Volume adjustment. Examples: '+20%', '-10%', '+0%' (normal).",
    )
    pitch: str = Field(
        default="+0Hz",
        description="Pitch adjustment. Examples: '+50Hz' (higher), '-20Hz' (lower), '+0Hz' (normal).",
    )
    save_timings: bool = Field(
        default=True,
        description=(
            "If true, saves word-timing JSON alongside the MP3 at <output_path>.json. "
            "The JSON format is Remotion-compatible: [{word, startMs, durationMs, endMs}]."
        ),
    )

    @field_validator("output_path")
    @classmethod
    def must_be_mp3(cls, v: str) -> str:
        if not v.lower().endswith(".mp3"):
            raise ValueError("output_path must end with .mp3")
        return v

    @field_validator("rate", "volume")
    @classmethod
    def validate_percentage(cls, v: str) -> str:
        if not (v.endswith("%") and (v[0] in ("+", "-")) and v[1:-1].lstrip("-").isdigit()):
            raise ValueError("Must be a percentage like '+20%' or '-10%'")
        return v


class ListVoicesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: Optional[str] = Field(
        default=None,
        description=(
            "Filter voices by locale prefix. "
            "Examples: 'en-US', 'en', 'hi-IN', 'ta'. "
            "Leave empty to return all voices."
        ),
    )
    gender: Optional[str] = Field(
        default=None,
        description="Filter by gender: 'Male' or 'Female'. Leave empty for all.",
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    name="edgetts_synthesize",
    annotations={
        "title": "Synthesize Text to MP3 (with Remotion word timings)",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def edgetts_synthesize(params: SynthesizeInput) -> str:
    """Synthesize text to an MP3 file using Microsoft Edge TTS.

    Optionally saves a companion JSON file with word-level timing data,
    formatted for direct use in Remotion captions/subtitles.

    Remotion timing JSON schema:
        [
          {
            "word": "Hello",
            "startMs": 0,
            "durationMs": 312,
            "endMs": 312
          },
          ...
        ]

    Use this with Remotion's <Sequence from={Math.floor(word.startMs / (1000/fps))}> 
    to animate captions word-by-word in sync with the audio.

    Args:
        params (SynthesizeInput): Validated input containing:
            - text (str): Text to synthesize (max 10,000 chars)
            - output_path (str): Destination .mp3 file path
            - voice (str): Edge TTS voice name (default: en-US-AriaNeural)
            - rate (str): Speed adjustment e.g. '+20%' (default: '+0%')
            - volume (str): Volume adjustment (default: '+0%')
            - pitch (str): Pitch adjustment e.g. '+50Hz' (default: '+0Hz')
            - save_timings (bool): Whether to save .json timing file (default: true)

    Returns:
        str: JSON result with output_path, timings_path, word_count, duration_ms, voice used.
    """
    try:
        word_timings = await _synthesize(
            text=params.text,
            voice=params.voice,
            output_path=params.output_path,
            rate=params.rate,
            volume=params.volume,
            pitch=params.pitch,
        )

        timings_path: Optional[str] = None
        if params.save_timings and word_timings:
            timings_path = params.output_path + ".json"
            with open(timings_path, "w", encoding="utf-8") as f:
                json.dump(word_timings, f, ensure_ascii=False, indent=2)

        duration_ms = word_timings[-1]["endMs"] if word_timings else 0
        audio_size = os.path.getsize(params.output_path)

        result = {
            "success": True,
            "audio_path": params.output_path,
            "audio_size_bytes": audio_size,
            "timings_path": timings_path,
            "voice": params.voice,
            "word_count": len(word_timings),
            "duration_ms": duration_ms,
            "remotion_tip": (
                f"Import timings JSON and use: "
                f"<Audio src={{staticFile('{Path(params.output_path).name}')}} /> "
                f"with word-timed <Sequence> for captions."
            ),
        }
        return json.dumps(result, indent=2)

    except Exception as e:
        return json.dumps(
            {
                "success": False,
                "error": str(e),
                "hint": (
                    "Check that the voice name is valid (use edgetts_list_voices), "
                    "that the output directory is writable, and that you have internet access."
                ),
            }
        )


@mcp.tool(
    name="edgetts_list_voices",
    annotations={
        "title": "List Available Edge TTS Voices",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def edgetts_list_voices(params: ListVoicesInput) -> str:
    """List all voices available from Microsoft Edge TTS, with optional filtering.

    Returns voice names, locales, genders, and content categories.
    Use the ShortName field as the 'voice' parameter in edgetts_synthesize.

    Args:
        params (ListVoicesInput): Validated input containing:
            - locale (Optional[str]): Filter prefix e.g. 'en-US', 'hi', 'ta-IN'
            - gender (Optional[str]): 'Male' or 'Female'

    Returns:
        str: JSON list of matching voices, each with:
            {ShortName, FriendlyName, Locale, Gender, VoiceTag.ContentCategories}
    """
    try:
        all_voices = await edge_tts.list_voices()

        filtered = all_voices

        if params.locale:
            lc = params.locale.lower()
            filtered = [
                v for v in filtered if v["Locale"].lower().startswith(lc)
            ]

        if params.gender:
            g = params.gender.capitalize()
            filtered = [v for v in filtered if v.get("Gender") == g]

        voices_out = [
            {
                "ShortName": v["ShortName"],
                "FriendlyName": v.get("FriendlyName", v["ShortName"]),
                "Locale": v["Locale"],
                "Gender": v.get("Gender", "Unknown"),
                "ContentCategories": v.get("VoiceTag", {}).get("ContentCategories", []),
            }
            for v in filtered
        ]

        return json.dumps(
            {
                "total": len(voices_out),
                "voices": voices_out,
            },
            indent=2,
            ensure_ascii=False,
        )

    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()  # stdio transport — standard for local MCP servers
