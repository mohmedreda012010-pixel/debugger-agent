"""Turn one idea into a short-video script: hook, scenes with on-screen text, CTA.

Everything is local and deterministic (no API, no credits): the same inputs
always give the same script, so it is easy to review, edit and test.

    python -m short_video_script.generator "الإنتاجية في رمضان" --platform tiktok --seconds 30
    python -m short_video_script.generator "شرب المية" --point "اشرب كوباية أول ما تصحى" --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field

PLATFORMS = ("tiktok", "reels", "shorts")
DIALECTS = ("egyptian", "msa")

PLATFORM_NAMES = {"tiktok": "TikTok", "reels": "Instagram Reels", "shorts": "YouTube Shorts"}

MIN_SECONDS = 10
MAX_SECONDS = 180  # Reels and Shorts both allow up to 3 minutes

HOOK_SECONDS = 4
CTA_SECONDS = 5
SCENE_TARGET_SECONDS = 6
WORDS_PER_SECOND = 2.5  # a comfortable Arabic speaking pace
ON_SCREEN_MAX_WORDS = 6

# Every template takes {topic}. Hooks also take {n}, the number of body scenes.
TEXT: dict[str, dict] = {
    "egyptian": {
        "hooks": [
            "استنى! لو بتفكر في {topic}، لازم تشوف ده الأول.",
            "محدش هيقولك الكلام ده عن {topic}.",
            "{n} حاجات عن {topic} هتغيّر طريقتك خالص.",
            "أكبر غلطة الناس بتعملها في {topic}؟ خليك معايا.",
        ],
        "hook_screen": "{topic}: خليك للآخر",
        "beats": [
            ("المشكلة إن ناس كتير بتبدأ {topic} غلط من أول خطوة.", "الغلطة الشائعة"),
            ("أول حاجة: ابدأ بخطوة صغيرة وسهلة النهارده.", "ابدأ صغير"),
            ("تاني حاجة: كرّرها كل يوم لحد ما تبقى عادة.", "كرّر كل يوم"),
            ("تالت حاجة: قيس تقدّمك، ولو بورقة وقلم.", "قيس تقدّمك"),
            ("ولو وقفت يوم، مش مشكلة. المهم ترجع تاني.", "ارجع تاني"),
            ("ومع الوقت هتلاحظ الفرق بنفسك.", "الفرق هيبان"),
        ],
        "point_prefix": ["أول حاجة: ", "تاني حاجة: ", "تالت حاجة: ", "رابع حاجة: ", "خامس حاجة: "],
        "point_prefix_more": "وكمان: ",
        "cta": {
            "tiktok": "تابعني عشان الجزء التاني عن {topic}، وقولّي رأيك.",
            "reels": "احفظ الريل ده وابعته لحد محتاجه في {topic}.",
            "shorts": "اشترك عشان يوصلك كل جديد عن {topic}.",
        },
        "cta_screen": {"tiktok": "تابع للجزء التاني", "reels": "احفظ وشارك", "shorts": "اشترك دلوقتي"},
        "visual_hook": "لقطة قريبة للوش، كلام مباشر للكاميرا",
        "visual_body": "لقطة توضيحية أو B-roll عن الفكرة",
        "visual_cta": "إشارة لزرار المتابعة/الحفظ",
    },
    "msa": {
        "hooks": [
            "توقّف! إن كنت تفكر في {topic}، فشاهد هذا أولاً.",
            "لن يخبرك أحد بهذا عن {topic}.",
            "{n} أمور عن {topic} ستغيّر طريقتك تماماً.",
            "ما أكبر خطأ يقع فيه الناس في {topic}؟ تابع معي.",
        ],
        "hook_screen": "{topic}: تابع حتى النهاية",
        "beats": [
            ("المشكلة أن كثيرين يبدؤون {topic} بشكل خاطئ من الخطوة الأولى.", "الخطأ الشائع"),
            ("أولاً: ابدأ بخطوة صغيرة وسهلة اليوم.", "ابدأ صغيراً"),
            ("ثانياً: كرّرها يومياً حتى تصبح عادة.", "كرّر يومياً"),
            ("ثالثاً: قِس تقدّمك، ولو بورقة وقلم.", "قِس تقدّمك"),
            ("وإن توقفت يوماً فلا بأس، المهم أن تعود.", "عُد من جديد"),
            ("ومع الوقت ستلاحظ الفرق بنفسك.", "سيظهر الفرق"),
        ],
        "point_prefix": ["أولاً: ", "ثانياً: ", "ثالثاً: ", "رابعاً: ", "خامساً: "],
        "point_prefix_more": "وأيضاً: ",
        "cta": {
            "tiktok": "تابعني للجزء الثاني عن {topic}، وأخبرني برأيك.",
            "reels": "احفظ هذا المقطع وأرسله لمن يحتاجه في {topic}.",
            "shorts": "اشترك ليصلك كل جديد عن {topic}.",
        },
        "cta_screen": {"tiktok": "تابع للجزء الثاني", "reels": "احفظ وشارك", "shorts": "اشترك الآن"},
        "visual_hook": "لقطة قريبة للوجه، حديث مباشر للكاميرا",
        "visual_body": "لقطة توضيحية أو B-roll عن الفكرة",
        "visual_cta": "إشارة إلى زر المتابعة/الحفظ",
    },
}


@dataclass
class Scene:
    start: int
    end: int
    role: str  # "hook", "body" or "cta"
    voiceover: str
    on_screen: str
    visual: str

    @property
    def seconds(self) -> int:
        return self.end - self.start


@dataclass
class Script:
    topic: str
    platform: str
    dialect: str
    seconds: int
    scenes: list[Scene]
    warnings: list[str] = field(default_factory=list)

    @property
    def hook(self) -> Scene:
        return self.scenes[0]

    @property
    def cta(self) -> Scene:
        return self.scenes[-1]

    def to_dict(self) -> dict:
        return {
            "topic": self.topic,
            "platform": self.platform,
            "dialect": self.dialect,
            "seconds": self.seconds,
            "hook": self.hook.voiceover,
            "cta": self.cta.voiceover,
            "scenes": [asdict(s) for s in self.scenes],
            "warnings": self.warnings,
        }

    def to_markdown(self) -> str:
        lines = [
            f"# اسكربت: {self.topic}",
            "",
            f"**المنصة:** {PLATFORM_NAMES[self.platform]} · **المدة:** {self.seconds} ثانية"
            f" · **اللهجة:** {'مصري' if self.dialect == 'egyptian' else 'فصحى'}",
            "",
        ]
        labels = {"hook": "الخطّاف (Hook)", "body": "مشهد", "cta": "دعوة للتفاعل (CTA)"}
        body_no = 0
        for s in self.scenes:
            if s.role == "body":
                body_no += 1
                title = f"{labels['body']} {body_no}"
            else:
                title = labels[s.role]
            lines += [
                f"## {title} ({s.start}–{s.end} ث)",
                f"- **الكلام:** {s.voiceover}",
                f"- **النص على الشاشة:** {s.on_screen}",
                f"- **اللقطة:** {s.visual}",
                "",
            ]
        if self.warnings:
            lines.append("## ملاحظات")
            lines += [f"- {w}" for w in self.warnings]
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def _pick(options: list[str], topic: str) -> str:
    """Pick deterministically from options, so one topic always gets the same hook."""
    digest = hashlib.sha256(topic.encode("utf-8")).digest()
    return options[digest[0] % len(options)]


def _short(text: str, max_words: int = ON_SCREEN_MAX_WORDS) -> str:
    words = text.strip().rstrip(".،!؟").split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]) + "…"


def _durations(total: int, count: int) -> list[int]:
    """Split total seconds into count whole-second parts that differ by at most one."""
    base, extra = divmod(total, count)
    return [base + (1 if i < extra else 0) for i in range(count)]


def generate(
    topic: str,
    platform: str = "tiktok",
    seconds: int = 30,
    dialect: str = "egyptian",
    points: list[str] | None = None,
) -> Script:
    topic = " ".join(topic.split())
    if not topic:
        raise ValueError("topic is empty")
    if platform not in PLATFORMS:
        raise ValueError(f"platform must be one of {', '.join(PLATFORMS)}")
    if dialect not in DIALECTS:
        raise ValueError(f"dialect must be one of {', '.join(DIALECTS)}")
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be between {MIN_SECONDS} and {MAX_SECONDS}")
    points = [p.strip() for p in (points or []) if p.strip()]

    t = TEXT[dialect]
    body_total = seconds - HOOK_SECONDS - CTA_SECONDS
    if points:
        body_count = len(points)
    else:
        body_count = max(1, min(len(t["beats"]), round(body_total / SCENE_TARGET_SECONDS)))
    if body_total < body_count:
        raise ValueError(f"{seconds} seconds is too short for {body_count} scenes")

    if points:
        body_lines = []
        for i, point in enumerate(points):
            prefix = t["point_prefix"][i] if i < len(t["point_prefix"]) else t["point_prefix_more"]
            body_lines.append((prefix + point, _short(point)))
    else:
        # Always keep the opening "problem" beat and the closing "payoff" beat.
        beats = t["beats"]
        middle = beats[1:-1][: max(0, body_count - 2)]
        chosen = [beats[0], *middle, beats[-1]] if body_count >= 2 else [beats[0]]
        body_lines = [(v.format(topic=topic), s) for v, s in chosen]

    # "{n} things" reads oddly for one or two scenes.
    hooks = [h for h in t["hooks"] if body_count >= 3 or "{n}" not in h]
    scenes = [
        Scene(
            0,
            HOOK_SECONDS,
            "hook",
            _pick(hooks, topic).format(topic=topic, n=body_count),
            _short(t["hook_screen"].format(topic=topic)),
            t["visual_hook"],
        )
    ]
    clock = HOOK_SECONDS
    for (voiceover, screen), length in zip(body_lines, _durations(body_total, body_count)):
        scenes.append(Scene(clock, clock + length, "body", voiceover, screen, t["visual_body"]))
        clock += length
    scenes.append(
        Scene(
            clock,
            seconds,
            "cta",
            t["cta"][platform].format(topic=topic),
            t["cta_screen"][platform],
            t["visual_cta"],
        )
    )

    script = Script(topic, platform, dialect, seconds, scenes)
    script.warnings = _pace_warnings(scenes)
    return script


def _pace_warnings(scenes: list[Scene]) -> list[str]:
    warnings = []
    for s in scenes:
        needed = len(s.voiceover.split()) / WORDS_PER_SECOND
        if needed > s.seconds + 0.5:
            warnings.append(
                f"الكلام في ({s.start}–{s.end} ث) محتاج حوالي {needed:.0f} ث: قصّره أو زوّد المدة."
            )
    return warnings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="اسكربت فيديو قصير من فكرة واحدة")
    p.add_argument("topic", help="موضوع الفيديو")
    p.add_argument("--platform", choices=PLATFORMS, default="tiktok")
    p.add_argument("--seconds", type=int, default=30, help=f"المدة ({MIN_SECONDS}–{MAX_SECONDS})")
    p.add_argument("--dialect", choices=DIALECTS, default="egyptian")
    p.add_argument(
        "--point", action="append", default=[], help="نقطة لمشهد (كرّرها لكل مشهد)"
    )
    p.add_argument("--json", action="store_true", help="اطبع JSON بدل Markdown")
    args = p.parse_args(argv)

    try:
        script = generate(args.topic, args.platform, args.seconds, args.dialect, args.point)
    except ValueError as e:
        p.error(str(e))
    if args.json:
        print(json.dumps(script.to_dict(), ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(script.to_markdown())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
