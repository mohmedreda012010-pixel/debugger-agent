"""Generate the song «الأصول» (Al-Osool) with Runway's text-to-music API.

The lyrics are sent as a composition plan, so the model sings these exact
words, section by section, in one consistent style.

Run (needs RUNWAYML_API_SECRET in the environment; this uses project credits):

    uv run --with runwayml python runway_song/al_osool.py
    uv run --with runwayml python runway_song/al_osool.py --dry-run   # print the plan only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

MODEL = "eleven_music_v2_5"
TITLE = "الأصول"

# One shared style keeps every section sounding like the same song.
STYLE = [
    "arabic pop",
    "egyptian",
    "male vocals",
    "arabic lyrics",
    "oud",
    "qanun",
    "darbuka",
    "strings",
    "warm",
    "proud",
    "nostalgic",
    "maqam hijaz",
    "90 bpm",
]
AVOID = ["english lyrics", "rap", "edm", "distorted guitar"]

CHORUS = """[Chorus]
دي الأصول.. دي الأصول
الكلمة وعد، والوعد دين، والدين ما بيزول
دي الأصول.. دي الأصول
اللي اتربّى على الخير، عمره ما يميل ولا يحول"""

# (lyrics, duration in seconds, extra style tags)
SECTIONS: list[tuple[str, int, list[str]]] = [
    ("[Intro]\n(oud solo)", 10, ["instrumental intro", "solo oud"]),
    (
        """[Verse 1]
اتربّينا على كلمة، وكلمتنا ما بتتقالش مرتين
نصون العِشرة ونحفظ ودّ اللي فاتوا من سنين
لو ضاقت بينا الدنيا، إيدينا في إيدين
ده مش كلام وخلاص، ده اللي اتعلمناه من الأوّلين""",
        26,
        ["soft verse"],
    ),
    (CHORUS, 22, ["big chorus", "choir backing vocals"]),
    (
        """[Verse 2]
نقف للكبير احترام، ونمسح دمعة الصغير
نفتح بابنا للضيف، وناكل لقمتنا بقلب كبير
ما نبيعش الصاحب في الشدّة مهما كان التمن كتير
ولا نرفع صوتنا على أم، ولا نكسر خاطر فقير""",
        26,
        ["soft verse"],
    ),
    (CHORUS, 22, ["big chorus", "choir backing vocals"]),
    (
        """[Bridge]
ممكن الزمن يتغيّر، والناس تتلوّن ألوان
بس الجدر لو كان ثابت، يفضل الفرع في أمان
وإن سألوك إنت مين.. قول ابن أصل وابن مكان""",
        20,
        ["emotional bridge", "stripped down", "qanun"],
    ),
    (CHORUS, 24, ["final chorus", "key change", "full band", "choir backing vocals"]),
    ("[Outro]\nدي الأصول..", 10, ["fade out", "solo oud"]),
]


def composition_plan() -> dict:
    return {
        "chunks": [
            {
                "text": text,
                "durationMs": seconds * 1000,
                "positiveStyles": STYLE + extra,
                "negativeStyles": AVOID,
            }
            for text, seconds, extra in SECTIONS
        ]
    }


def generate(out_path: Path) -> None:
    from runwayml import RunwayML, TaskFailedError, TaskTimeoutError, omit

    if not os.environ.get("RUNWAYML_API_SECRET"):
        sys.exit("Set RUNWAYML_API_SECRET (from https://dev.runway.com) in your environment first.")

    client = RunwayML()
    try:
        # The SDK's typed signature only covers promptText, so the composition
        # plan goes in extra_body and promptText is omitted (they are exclusive).
        task = client.text_to_music.create(
            model=MODEL,
            prompt_text=omit,
            extra_body={"compositionPlan": composition_plan()},
        ).wait_for_task_output()
    except TaskFailedError as e:
        sys.exit(f"Generation failed: {e.task_details}")
    except TaskTimeoutError:
        sys.exit("Timed out waiting for the song; check the task in the Developer Portal.")

    url = task.output[0]  # temporary signed URL: download it now
    with urllib.request.urlopen(url) as resp:
        out_path.write_bytes(resp.read())
    print(f"Saved {out_path}")


def main() -> None:
    p = argparse.ArgumentParser(description=f"Generate «{TITLE}» with Runway")
    p.add_argument("--out", type=Path, default=Path("al_osool.mp3"))
    p.add_argument("--dry-run", action="store_true", help="print the request body and exit")
    args = p.parse_args()

    if args.dry_run:
        body = {"model": MODEL, "compositionPlan": composition_plan()}
        print(json.dumps(body, ensure_ascii=False, indent=2))
        total = sum(s for _, s, _ in SECTIONS)
        print(f"\nTotal length: {total}s", file=sys.stderr)
        return
    generate(args.out)


if __name__ == "__main__":
    main()
