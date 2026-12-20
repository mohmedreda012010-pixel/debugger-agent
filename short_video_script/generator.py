"""Turn one idea into a short-video script in Egyptian Arabic.

Follows the approved templates (project file script-templates/templates.md):
one template per content type (educational, religious, marketing, stories,
comedy), each with its own timed sections. The output has three hook choices,
timed scenes (spoken line, on-screen text, shot), a CTA, a caption and 5 to 8
hashtags. Everything is local and deterministic: no API, no credits.

    python -m short_video_script "النوم" --type educational --seconds 60
    python -m short_video_script "شنطة لابتوب ضد المية" --type marketing --point "قماش ضد المية"
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field

PLATFORMS = ("tiktok", "reels", "shorts")
PLATFORM_NAMES = {"tiktok": "TikTok", "reels": "Instagram Reels", "shorts": "YouTube Shorts"}
PLATFORM_TAGS = {"tiktok": "#تيك_توك", "reels": "#ريلز", "shorts": "#شورتس"}

MIN_SECONDS = 10
MAX_SECONDS = 180  # Reels and Shorts both allow up to 3 minutes

WORDS_PER_SECOND = 2.8  # templates.md: 75-90 words per 30 s, 150-170 per 60 s
ON_SCREEN_MAX_WORDS = 6
HASHTAGS_MIN, HASHTAGS_MAX = 5, 8

RELIGIOUS_NOTE = "راجع النص من مصدر موثوق قبل النشر."
PLACEHOLDER_NOTE = "املأ الأجزاء اللي بين [ ] قبل التصوير."


@dataclass(frozen=True)
class Section:
    label: str
    start: int  # seconds, on the template's base duration
    end: int
    voiceover: str  # may use {topic}
    on_screen: str
    shot: str
    points: tuple[tuple[str, str], ...] = ()  # default (voiceover, on_screen) beats
    point_prefixes: tuple[str, ...] = ()  # put before each user point, in order


@dataclass(frozen=True)
class Template:
    name: str  # Arabic name shown in the script
    base_seconds: int
    hooks: tuple[str, str, str]  # may use {topic}, {n}, {seconds}
    sections: tuple[Section, ...]  # hook first, CTA last; exactly one has points
    caption: str
    hashtags: tuple[str, ...]
    notes: tuple[str, ...] = ()


ORDINALS = ("أول حاجة: ", "تاني حاجة: ", "تالت حاجة: ", "رابع حاجة: ", "خامس حاجة: ", "وكمان: ")

TEMPLATES: dict[str, Template] = {
    "educational": Template(
        name="تعليمي",
        base_seconds=60,
        hooks=(
            "لو بتتعامل مع {topic} غلط، يبقى أنت بتخسر ومش واخد بالك.",
            "{n} حاجات محدش هيقولهالك عن {topic}.",
            "في {seconds} ثانية هتفهم {topic} اللي محيرك من زمان.",
        ),
        sections=(
            Section("الهوك", 0, 3, "", "{topic}؟ ركّز معايا", "وش قريب للكاميرا"),
            Section(
                "المشكلة", 3, 10,
                "المشكلة إن {topic} مش زي ما أغلب الناس فاكرة، وده بيفرق معاك أكتر ما تتخيل.",
                "ليه {topic} مهم؟", "لقطة توضح المشكلة",
            ),
            Section(
                "الشرح", 10, 45, "", "", "لقطة توضيحية أو B-roll للنقطة",
                points=(
                    ("أول حاجة: ابدأ بخطوة صغيرة وسهلة النهارده، متستناش الوقت المثالي.", "ابدأ صغير"),
                    ("تاني حاجة: كرّرها كل يوم في نفس الميعاد لحد ما تبقى عادة.", "كرّر كل يوم"),
                    ("تالت حاجة: قيس تقدّمك، ولو بورقة وقلم، عشان تشوف الفرق بعينك.", "قيس تقدّمك"),
                ),
                point_prefixes=ORDINALS,
            ),
            Section(
                "الخلاصة", 45, 52,
                "يعني باختصار: {topic} محتاج خطوة صغيرة كل يوم، مش مجهود كبير مرة واحدة.",
                "خطوة صغيرة كل يوم", "وش للكاميرا",
            ),
            Section(
                "CTA", 52, 60,
                "احفظ الفيديو عشان ترجعله، وتابع عشان الجزء التاني.",
                "احفظ وتابع 🔖", "إشارة لزرار الحفظ",
            ),
        ),
        caption="{n} حاجات لازم تعرفها عن {topic} 👇",
        hashtags=("#نصايح", "#معلومة", "#تعلم"),
    ),
    "religious": Template(
        name="ديني",
        base_seconds=60,
        hooks=(
            "عمرك حسيت إنك محتاج تسمع كلمة عن {topic}؟",
            "الكلمة دي عن {topic} هتريّح قلبك.",
            "لو حاسس إنك بعيد، اسمع الكلام ده عن {topic}.",
        ),
        sections=(
            Section("الهوك", 0, 3, "", "محتاج تسمع ده؟", "سما أو نور هادي"),
            Section(
                "المدخل", 3, 12,
                "ساعات بنكون تعبانين ومشغولين، وننسى إن {topic} ممكن يغيّر يومنا كله.",
                "إحنا ناسيين حاجة", "موقف من الحياة اليومية",
            ),
            Section(
                "النص", 12, 35, "", "", "النص مكتوب على الشاشة",
                points=(
                    (
                        "[اكتب هنا الآية أو الحديث أو الدعاء بنصه الصحيح بالفصحى، ومعاه المصدر]",
                        "[النص + المصدر]",
                    ),
                ),
            ),
            Section(
                "المعنى", 35, 50,
                "يعني إيه الكلام ده في حياتك؟ يعني {topic} مش حاجة بعيدة، ده قريب منك دلوقتي.",
                "قريب منك دلوقتي", "شمعة أو نور هادي",
            ),
            Section(
                "CTA", 50, 60,
                "ابعت الفيديو ده لحد محتاج يسمعه، وقول آمين في الكومنتات.",
                "ابعته لحد محتاجه 🤍", "النص مرة تانية",
            ),
        ),
        caption="افتكر الكلمة دي عن {topic} 🤍",
        hashtags=("#تذكير", "#دين", "#طمأنينة", "#ريلز_دينية"),
        notes=(RELIGIOUS_NOTE, "يفضل من غير موسيقى، أو مؤثرات صوت هادية."),
    ),
    "marketing": Template(
        name="تسويقي",
        base_seconds=30,
        hooks=(
            "لو بتدوّر على {topic}، متعديش الفيديو ده.",
            "{topic} ده وفّرلي وقت ومجهود كل يوم.",
            "جربت حاجات كتير، و{topic} ده الوحيد اللي نفع.",
        ),
        sections=(
            Section("الهوك", 0, 3, "", "استنى قبل ما تعدّي", "المشكلة قدام الكاميرا"),
            Section(
                "المشكلة", 3, 8,
                "كلنا عارفين الوجع ده: بتدفع وتتعب، والنتيجة مش زي ما كنت مستني.",
                "تعبت من غير نتيجة؟", "لقطة للمشكلة",
            ),
            Section(
                "الحل", 8, 18, "", "", "المنتج وهو بيتستخدم",
                points=(
                    (
                        "عشان كده عملنا {topic}: [إيه هو، وبيحل المشكلة إزاي في جملتين].",
                        "{topic} هو الحل",
                    ),
                ),
                point_prefixes=("عشان كده {topic}: ", "وكمان: "),
            ),
            Section(
                "الإثبات", 18, 24,
                "[رأي عميل حقيقي، أو رقم، أو قبل وبعد]",
                "[الإثبات]", "قبل وبعد أو رأي عميل",
            ),
            Section(
                "العرض + CTA", 24, 30,
                "اطلبه دلوقتي من اللينك اللي في البايو. [العرض ومدته]",
                "اطلب دلوقتي 🔗", "المنتج + اللينك",
            ),
        ),
        caption="{topic}: الحل اللي كنت بتدوّر عليه 🔗 اللينك في البايو",
        hashtags=("#عروض", "#تسوق_اونلاين", "#مصر"),
    ),
    "stories": Template(
        name="قصص",
        base_seconds=60,
        hooks=(
            "{topic}… واللي حصل بعدها غيّر كل حاجة.",
            "القصة دي عن {topic}، وآخرها محدش يتوقعه.",
            "محدش كان مصدق اللي حصل في حكاية {topic}.",
        ),
        sections=(
            Section("الهوك", 0, 3, "", "آخرها محدش يتوقعه", "وش للكاميرا"),
            Section(
                "البداية", 3, 15,
                "[مين، فين، وإمتى في جملتين]. كانت حياته ماشية عادي جداً، نفس اليوم كل يوم.",
                "حياة عادية جداً", "لقطة للمكان",
            ),
            Section(
                "العقدة", 15, 35, "", "", "لقطة للموقف",
                points=(
                    ("وفي يوم حصل {topic}، وكل حاجة اتقلبت.", "كل حاجة اتقلبت"),
                    ("بس اللي محدش كان يعرفه…", "بس…"),
                ),
            ),
            Section(
                "النهاية", 35, 50,
                "[المفاجأة أو الحل]. وده كان بداية أحسن حاجة حصلتله.",
                "البداية الحقيقية", "لقطة للنتيجة",
            ),
            Section(
                "الدرس + CTA", 50, 60,
                "ساعات الباب اللي بيتقفل بيوديك للباب الصح. لو عايز الجزء التاني اكتب 2.",
                "اكتب 2 للجزء التاني", "وش للكاميرا",
            ),
        ),
        caption="{topic}… والدرس في الآخر 🚪",
        hashtags=("#قصص", "#حكايات", "#قصة_ملهمة"),
    ),
    "comedy": Template(
        name="كوميدي",
        base_seconds=30,
        hooks=(
            "لما {topic}…",
            "المصريين لما {topic}.",
            "أنا vs أنا بعد {topic}.",
        ),
        sections=(
            Section("الهوك", 0, 2, "", "لما {topic}…", "الموقف على طول"),
            Section(
                "البناء", 2, 15, "", "", "نفس الموقف بيتصاعد",
                points=(
                    ("أول مرة: بتقول عادي، بتحصل.", "أول مرة 🙂"),
                    ("تاني مرة: بتبدأ تقلق شوية.", "تاني مرة 😬"),
                    ("تالت مرة: خلاص، بتعمل خطة طوارئ كاملة.", "تالت مرة 😱"),
                ),
            ),
            Section(
                "الإفيه", 15, 25,
                "[القلبة: حاجة غير متوقعة تقلب الموقف كله]",
                "[الإفيه]", "وش للكاميرا",
            ),
            Section("CTA", 25, 30, "منشن صاحبك اللي بيعمل كده.", "منشن صاحبك 👇", "—"),
        ),
        caption="كلنا عشنا اللحظة دي 😂",
        hashtags=("#كوميدي", "#مصري", "#ضحك", "#ريلز_مصرية"),
    ),
}

CONTENT_TYPES = tuple(TEMPLATES)


@dataclass
class Scene:
    label: str
    start: int
    end: int
    voiceover: str
    on_screen: str
    shot: str

    @property
    def seconds(self) -> int:
        return self.end - self.start


@dataclass
class Script:
    topic: str
    content_type: str
    platform: str
    seconds: int
    hooks: list[str]
    scenes: list[Scene]
    caption: str
    hashtags: list[str]
    notes: list[str] = field(default_factory=list)

    @property
    def hook(self) -> Scene:
        return self.scenes[0]

    @property
    def cta(self) -> Scene:
        return self.scenes[-1]

    @property
    def word_count(self) -> int:
        return sum(len(s.voiceover.split()) for s in self.scenes)

    def to_dict(self) -> dict:
        return {
            "title": self.topic,
            "content_type": self.content_type,
            "platform": self.platform,
            "seconds": self.seconds,
            "hooks": self.hooks,
            "scenes": [asdict(s) for s in self.scenes],
            "word_count": self.word_count,
            "word_target": list(word_target(self.seconds)),
            "caption": self.caption,
            "hashtags": self.hashtags,
            "notes": self.notes,
        }

    def to_text(self) -> str:
        """The output format from templates.md, plus the hook choices and notes."""
        t = TEMPLATES[self.content_type]
        lines = [
            f"العنوان: {self.topic}",
            f"النوع: {t.name}   المدة: {self.seconds} ثانية   المنصة: {PLATFORM_NAMES[self.platform]}",
            "",
            "اختيارات الهوك:",
            *[f"{i}. {h}" for i, h in enumerate(self.hooks, 1)],
            "",
        ]
        last = len(self.scenes) - 1
        for i, s in enumerate(self.scenes):
            if i in (0, last):
                tag = f"{s.label} {s.start}-{s.end} ث"
            else:
                tag = f"مشهد {i}: {s.label} {s.start}-{s.end} ث"
            line = f"[{tag}]   الكلام: {s.voiceover}   | نص الشاشة: {s.on_screen}"
            if 0 < i < last:
                line += f"   | اللقطة: {s.shot}"
            lines.append(line)
        low, high = word_target(self.seconds)
        lines += [
            "",
            f"عدد الكلمات: {self.word_count} (المستهدف {low}-{high})",
            f"الكابشن: {self.caption}",
            f"الهاشتاجات: {' '.join(self.hashtags)}",
        ]
        if self.notes:
            lines += ["", "تنبيهات:", *[f"- {n}" for n in self.notes]]
        return "\n".join(lines) + "\n"


def word_target(seconds: int) -> tuple[int, int]:
    """templates.md: about 75-90 words for 30 s and 150-170 for 60 s."""
    return round(seconds * 2.5), round(seconds * 2.85)


def _short(text: str, max_words: int = ON_SCREEN_MAX_WORDS) -> str:
    words = text.strip().rstrip(".،").split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]) + "…"


def _split(start: int, end: int, count: int) -> list[tuple[int, int]]:
    """Split [start, end) into count whole-second parts that differ by at most one."""
    base, extra = divmod(end - start, count)
    out, clock = [], start
    for i in range(count):
        length = base + (1 if i < extra else 0)
        out.append((clock, clock + length))
        clock += length
    return out


def _topic_tag(topic: str) -> str:
    return "#" + re.sub(r"\W+", "_", topic).strip("_")


def generate(
    topic: str,
    content_type: str = "educational",
    seconds: int | None = None,
    platform: str = "reels",
    points: list[str] | None = None,
    hook: int = 1,
) -> Script:
    topic = " ".join(topic.split())
    if not topic:
        raise ValueError("topic is empty")
    if content_type not in TEMPLATES:
        raise ValueError(f"content type must be one of {', '.join(CONTENT_TYPES)}")
    if platform not in PLATFORMS:
        raise ValueError(f"platform must be one of {', '.join(PLATFORMS)}")
    t = TEMPLATES[content_type]
    seconds = t.base_seconds if seconds is None else seconds
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be between {MIN_SECONDS} and {MAX_SECONDS}")
    if hook not in (1, 2, 3):
        raise ValueError("hook must be 1, 2 or 3")
    points = [p.strip() for p in (points or []) if p.strip()]

    slot = next(s for s in t.sections if s.points)
    if points:
        prefixes = slot.point_prefixes
        beats = [
            ((prefixes[min(i, len(prefixes) - 1)] if prefixes else "") + p, _short(p))
            for i, p in enumerate(points)
        ]
    else:
        beats = list(slot.points)
    n = len(beats)

    def fill(text: str) -> str:
        return text.format(topic=topic, n=n, seconds=seconds)

    # The hook keeps its fixed length (the first 2-3 seconds); the other sections
    # scale to fill the rest of the requested length, in whole seconds.
    hook_end = t.sections[0].end
    scale = (seconds - hook_end) / (t.base_seconds - hook_end)
    bounds = [0] + [hook_end + round((s.start - hook_end) * scale) for s in t.sections[1:]] + [seconds]
    hooks = [fill(h) for h in t.hooks]
    scenes: list[Scene] = []
    for section, start, end in zip(t.sections, bounds, bounds[1:]):
        if section is slot:
            if end - start < n:
                raise ValueError(f"{seconds} seconds is too short for {n} points")
            for (voiceover, screen), (a, b) in zip(beats, _split(start, end, n)):
                scenes.append(Scene(section.label, a, b, fill(voiceover), fill(screen), section.shot))
            continue
        if end <= start:
            raise ValueError(f"{seconds} seconds is too short for this template")
        voiceover = hooks[hook - 1] if not scenes else fill(section.voiceover)
        scenes.append(
            Scene(section.label, start, end, voiceover, _short(fill(section.on_screen)), section.shot)
        )

    hashtags = list(dict.fromkeys([*t.hashtags, _topic_tag(topic), PLATFORM_TAGS[platform]]))
    hashtags = hashtags[:HASHTAGS_MAX]

    notes = list(t.notes)
    if any("[" in s.voiceover or "[" in s.on_screen for s in scenes):
        notes.append(PLACEHOLDER_NOTE)
    notes += _pace_notes(scenes)
    return Script(topic, content_type, platform, seconds, hooks, scenes, fill(t.caption), hashtags, notes)


def _pace_notes(scenes: list[Scene]) -> list[str]:
    notes = []
    for s in scenes:
        if s.voiceover.startswith("["):
            continue  # a placeholder: its length says nothing about the real line
        needed = len(s.voiceover.split()) / WORDS_PER_SECOND
        if needed > s.seconds + 1:
            notes.append(f"الكلام في ({s.start}-{s.end} ث) محتاج حوالي {needed:.0f} ث: قصّره أو زوّد المدة.")
    return notes


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="اسكربت فيديو قصير بالعامية المصرية من فكرة واحدة")
    p.add_argument("topic", help="الفكرة أو الموضوع (أو اسم المنتج في التسويقي)")
    p.add_argument("--type", dest="content_type", choices=CONTENT_TYPES, default="educational",
                   help="نوع المحتوى")
    p.add_argument("--seconds", type=int, default=None,
                   help=f"المدة ({MIN_SECONDS}-{MAX_SECONDS})، والافتراضي مدة القالب (30 أو 60)")
    p.add_argument("--platform", choices=PLATFORMS, default="reels")
    p.add_argument("--point", action="append", default=[],
                   help="نقطة لمشهد في الجزء الأساسي (كرّرها لكل نقطة)")
    p.add_argument("--hook", type=int, choices=(1, 2, 3), default=1,
                   help="رقم الهوك المستخدم في المشهد الأول")
    p.add_argument("--json", action="store_true", help="اطبع JSON")
    args = p.parse_args(argv)

    try:
        script = generate(args.topic, args.content_type, args.seconds, args.platform, args.point, args.hook)
    except ValueError as e:
        p.error(str(e))
    if args.json:
        print(json.dumps(script.to_dict(), ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(script.to_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
