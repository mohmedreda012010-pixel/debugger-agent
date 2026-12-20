import json

import pytest

from short_video_script.generator import (
    CTA_SECONDS,
    HOOK_SECONDS,
    MAX_SECONDS,
    MIN_SECONDS,
    ON_SCREEN_MAX_WORDS,
    PLATFORMS,
    generate,
    main,
)

TOPIC = "الإنتاجية في رمضان"


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("dialect", ["egyptian", "msa"])
@pytest.mark.parametrize("seconds", [MIN_SECONDS, 15, 30, 45, 60, 90, MAX_SECONDS])
def test_timeline_covers_whole_video_without_gaps(platform, dialect, seconds):
    script = generate(TOPIC, platform, seconds, dialect)
    scenes = script.scenes
    assert scenes[0].start == 0
    assert scenes[-1].end == seconds
    for prev, nxt in zip(scenes, scenes[1:]):
        assert prev.end == nxt.start
    assert all(s.seconds > 0 for s in scenes)


def test_structure_is_hook_then_body_then_cta():
    script = generate(TOPIC, seconds=30)
    roles = [s.role for s in script.scenes]
    assert roles[0] == "hook" and roles[-1] == "cta"
    assert set(roles[1:-1]) == {"body"} and len(roles) >= 3
    assert script.hook.seconds == HOOK_SECONDS
    assert script.cta.seconds == CTA_SECONDS


def test_every_scene_has_voiceover_screen_text_and_visual():
    for s in generate(TOPIC, seconds=60).scenes:
        assert s.voiceover and s.on_screen and s.visual


def test_on_screen_text_stays_short():
    long_point = "نقطة طويلة جداً فيها كلام كتير مش هيلحق يتقرا على الشاشة أبداً"
    script = generate(TOPIC, seconds=30, points=[long_point])
    for s in script.scenes:
        words = s.on_screen.rstrip("…").split()
        assert len(words) <= ON_SCREEN_MAX_WORDS
    assert script.scenes[1].on_screen.endswith("…")


def test_topic_appears_in_hook_and_cta():
    script = generate(TOPIC, platform="shorts", seconds=30)
    assert TOPIC in script.hook.voiceover
    assert TOPIC in script.cta.voiceover


def test_egyptian_is_default_dialect():
    script = generate(TOPIC)
    assert script.dialect == "egyptian"
    assert "تابعني عشان" in script.cta.voiceover


def test_msa_uses_its_own_wording():
    script = generate(TOPIC, dialect="msa")
    text = " ".join(s.voiceover for s in script.scenes)
    assert "عشان" not in text and "حاجة" not in text


def test_cta_matches_platform():
    assert "تابعني" in generate(TOPIC, "tiktok").cta.voiceover
    assert "احفظ" in generate(TOPIC, "reels").cta.voiceover
    assert "اشترك" in generate(TOPIC, "shorts").cta.voiceover


def test_points_become_one_scene_each_in_order():
    points = ["اشرب كوباية أول ما تصحى", "خلي معاك إزازة", "حط منبّه كل ساعتين"]
    script = generate("شرب المية", seconds=30, points=points)
    body = script.scenes[1:-1]
    assert len(body) == len(points)
    for scene, point in zip(body, points):
        assert point in scene.voiceover
    assert body[0].voiceover.startswith("أول حاجة")


def test_longer_videos_get_more_scenes():
    counts = [len(generate(TOPIC, seconds=s).scenes) for s in (15, 30, 60)]
    assert counts == sorted(counts) and counts[0] < counts[-1]


def test_same_input_gives_same_script():
    assert generate(TOPIC).to_dict() == generate(TOPIC).to_dict()


def test_count_hook_matches_scene_count():
    # Find whichever topic picks the "{n} حاجات" hook and check the number in it.
    for i in range(200):
        script = generate(f"موضوع {i}", seconds=30)
        if "حاجات" in script.hook.voiceover:
            assert script.hook.voiceover.startswith(f"{len(script.scenes) - 2} ")
            break
    else:
        pytest.fail("no topic picked the count hook")


def test_short_video_never_uses_count_hook():
    for i in range(50):
        assert "حاجات" not in generate(f"موضوع {i}", seconds=MIN_SECONDS).hook.voiceover


def test_long_voiceover_gets_a_pace_warning():
    long_point = " ".join(["كلمة"] * 40)
    script = generate(TOPIC, seconds=15, points=[long_point])
    assert any("قصّره" in w for w in script.warnings)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"topic": "   "},
        {"topic": TOPIC, "platform": "snapchat"},
        {"topic": TOPIC, "dialect": "gulf"},
        {"topic": TOPIC, "seconds": MIN_SECONDS - 1},
        {"topic": TOPIC, "seconds": MAX_SECONDS + 1},
        {"topic": TOPIC, "seconds": 10, "points": ["أ", "ب", "ت", "ث", "ج", "ح"]},
    ],
)
def test_bad_input_raises(kwargs):
    with pytest.raises(ValueError):
        generate(**kwargs)


def test_markdown_lists_every_scene():
    script = generate(TOPIC, seconds=30)
    md = script.to_markdown()
    assert md.startswith(f"# اسكربت: {TOPIC}")
    assert md.count("## ") == len(script.scenes)
    assert "الخطّاف (Hook)" in md and "دعوة للتفاعل (CTA)" in md


def test_cli_json(capsys):
    assert main([TOPIC, "--platform", "reels", "--seconds", "20", "--point", "نقطة", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["platform"] == "reels" and data["seconds"] == 20
    assert len(data["scenes"]) == 3


def test_cli_rejects_bad_seconds(capsys):
    with pytest.raises(SystemExit) as e:
        main([TOPIC, "--seconds", "5"])
    assert e.value.code == 2
