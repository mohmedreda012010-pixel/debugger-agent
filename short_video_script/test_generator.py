import json

import pytest

from short_video_script.generator import (
    CONTENT_TYPES,
    HASHTAGS_MAX,
    HASHTAGS_MIN,
    MAX_SECONDS,
    MIN_SECONDS,
    ON_SCREEN_MAX_WORDS,
    PLACEHOLDER_NOTE,
    PLATFORMS,
    RELIGIOUS_NOTE,
    TEMPLATES,
    generate,
    main,
    word_target,
)

TOPIC = "النوم"


def test_all_five_approved_types_exist():
    assert set(CONTENT_TYPES) == {"educational", "religious", "marketing", "stories", "comedy"}


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
@pytest.mark.parametrize("seconds", [MIN_SECONDS, 15, 30, 45, 60, 90, MAX_SECONDS])
def test_timeline_covers_whole_video_without_gaps(content_type, seconds):
    scenes = generate(TOPIC, content_type, seconds).scenes
    assert scenes[0].start == 0
    assert scenes[-1].end == seconds
    for prev, nxt in zip(scenes, scenes[1:]):
        assert prev.end == nxt.start
    assert all(s.seconds > 0 for s in scenes)


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
@pytest.mark.parametrize("seconds", [15, 30, 60, 90])
def test_hook_keeps_its_fixed_length(content_type, seconds):
    script = generate(TOPIC, content_type, seconds)
    assert script.hook.seconds == TEMPLATES[content_type].sections[0].end
    assert script.hook.seconds <= 3


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
def test_default_length_is_the_templates(content_type):
    assert generate(TOPIC, content_type).seconds == TEMPLATES[content_type].base_seconds


def test_default_lengths_match_approved_templates():
    base = {k: t.base_seconds for k, t in TEMPLATES.items()}
    assert base == {"educational": 60, "religious": 60, "marketing": 30, "stories": 60, "comedy": 30}


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
def test_sections_follow_template_order(content_type):
    t = TEMPLATES[content_type]
    labels = list(dict.fromkeys(s.label for s in generate(TOPIC, content_type).scenes))
    assert labels == [s.label for s in t.sections]
    assert "CTA" in labels[-1]


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
def test_three_hook_choices_and_pick(content_type):
    script = generate(TOPIC, content_type)
    assert len(script.hooks) == 3 and len(set(script.hooks)) == 3
    for i in (1, 2, 3):
        assert generate(TOPIC, content_type, hook=i).hook.voiceover == script.hooks[i - 1]


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
@pytest.mark.parametrize("platform", PLATFORMS)
def test_caption_and_5_to_8_hashtags(content_type, platform):
    script = generate(TOPIC, content_type, platform=platform)
    assert script.caption
    assert HASHTAGS_MIN <= len(script.hashtags) <= HASHTAGS_MAX
    assert all(h.startswith("#") and " " not in h for h in script.hashtags)
    assert len(set(script.hashtags)) == len(script.hashtags)


def test_topic_hashtag_joins_words():
    assert "#شرب_المية" in generate("شرب المية").hashtags


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
def test_every_scene_is_complete_and_screen_text_short(content_type):
    for s in generate(TOPIC, content_type, points=["نقطة طويلة جداً فيها كلام كتير مش هيلحق يتقرا"]).scenes:
        assert s.voiceover and s.on_screen and s.shot
        assert len(s.on_screen.rstrip("…").split()) <= ON_SCREEN_MAX_WORDS


def test_religious_has_verify_note_and_never_invents_scripture():
    script = generate("الدعاء", "religious")
    assert RELIGIOUS_NOTE in script.notes
    text_scene = next(s for s in script.scenes if s.label == "النص")
    assert text_scene.voiceover.startswith("[")  # a placeholder, not a made-up verse
    assert "﴿" not in script.to_text().replace(RELIGIOUS_NOTE, "")


def test_religious_point_is_kept_word_for_word():
    verse = "﴿فَإِنِّي قَرِيبٌ﴾ — سورة البقرة - آية ١٨٦"
    script = generate("الدعاء", "religious", points=[verse])
    text_scene = next(s for s in script.scenes if s.label == "النص")
    assert text_scene.voiceover == verse
    assert RELIGIOUS_NOTE in script.notes


@pytest.mark.parametrize("content_type", [c for c in CONTENT_TYPES if c != "religious"])
def test_only_religious_gets_the_verify_note(content_type):
    assert RELIGIOUS_NOTE not in generate(TOPIC, content_type).notes


def test_placeholders_get_a_fill_in_note():
    assert PLACEHOLDER_NOTE in generate(TOPIC, "marketing").notes
    assert PLACEHOLDER_NOTE not in generate(TOPIC, "educational").notes


def test_educational_points_become_numbered_scenes():
    points = ["الموبايل قبل النوم", "الكافيين بعد العصر", "ميعاد نوم ثابت"]
    script = generate(TOPIC, "educational", points=points)
    body = [s for s in script.scenes if s.label == "الشرح"]
    assert [s.voiceover for s in body] == [
        "أول حاجة: الموبايل قبل النوم",
        "تاني حاجة: الكافيين بعد العصر",
        "تالت حاجة: ميعاد نوم ثابت",
    ]
    assert "3 حاجات" in script.caption


def test_marketing_points_describe_the_product():
    script = generate("شنطة لابتوب", "marketing", points=["ضد المية", "مبطّنة"])
    body = [s.voiceover for s in script.scenes if s.label == "الحل"]
    assert body == ["عشان كده شنطة لابتوب: ضد المية", "وكمان: مبطّنة"]


def test_count_in_hook_and_caption_follows_points():
    script = generate(TOPIC, "educational", points=["أ", "ب", "ت", "ث"], hook=2)
    assert script.hook.voiceover.startswith("4 حاجات")
    assert script.caption.startswith("4 حاجات")


def test_word_target_matches_templates():
    assert word_target(30) == (75, 86)
    assert word_target(60) == (150, 171)


def test_long_line_gets_a_pace_note():
    script = generate(TOPIC, "educational", seconds=15, points=[" ".join(["كلمة"] * 40)])
    assert any("قصّره" in n for n in script.notes)


def test_same_input_gives_same_script():
    assert generate(TOPIC).to_dict() == generate(TOPIC).to_dict()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"topic": "   "},
        {"topic": TOPIC, "content_type": "news"},
        {"topic": TOPIC, "platform": "snapchat"},
        {"topic": TOPIC, "seconds": MIN_SECONDS - 1},
        {"topic": TOPIC, "seconds": MAX_SECONDS + 1},
        {"topic": TOPIC, "hook": 4},
        {"topic": TOPIC, "seconds": 10, "points": [str(i) for i in range(10)]},
    ],
)
def test_bad_input_raises(kwargs):
    with pytest.raises(ValueError):
        generate(**kwargs)


def test_text_output_follows_approved_format():
    script = generate(TOPIC, "religious")
    text = script.to_text()
    lines = text.splitlines()
    assert lines[0] == f"العنوان: {TOPIC}"
    assert lines[1].startswith("النوع: ديني   المدة: 60 ثانية")
    assert "اختيارات الهوك:" in text
    assert any(line.startswith("[الهوك 0-3 ث]") for line in lines)
    assert any(line.startswith("[CTA ") for line in lines)
    assert sum("الكلام:" in line for line in lines) == len(script.scenes)
    assert "الكابشن:" in text and "الهاشتاجات:" in text
    assert RELIGIOUS_NOTE in text


def test_cli_json(capsys):
    args = [TOPIC, "--type", "marketing", "--seconds", "30", "--point", "ميزة", "--hook", "2", "--json"]
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["content_type"] == "marketing" and data["seconds"] == 30
    assert len(data["hooks"]) == 3 and data["scenes"][0]["voiceover"] == data["hooks"][1]
    assert HASHTAGS_MIN <= len(data["hashtags"]) <= HASHTAGS_MAX


def test_cli_rejects_bad_seconds():
    with pytest.raises(SystemExit) as e:
        main([TOPIC, "--seconds", "5"])
    assert e.value.code == 2
