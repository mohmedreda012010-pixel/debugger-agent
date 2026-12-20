# مولّد اسكربت الفيديوهات القصيرة

أداة صغيرة بتحوّل **فكرة واحدة** لاسكربت فيديو قصير جاهز للتصوير على TikTok أو Reels أو Shorts:

- **خطّاف (Hook)** في أول 4 ثواني يشدّ المشاهد.
- **مشاهد بالتوقيت**، كل مشهد فيه الكلام اللي هيتقال، والنص اللي يظهر على الشاشة (6 كلمات بحد أقصى)، ونوع اللقطة.
- **دعوة للتفاعل (CTA)** في آخر 5 ثواني، مناسبة للمنصة (متابعة على TikTok، حفظ ومشاركة على Reels، اشتراك على Shorts).

اللهجة المصرية هي الافتراضية، وفيه فصحى كمان. الأداة شغّالة محلياً بالكامل: من غير API ومن غير تكلفة، ونفس المدخلات بتدّي دايماً نفس الاسكربت.

## الاستخدام

من جذر المستودع:

```bash
# اسكربت 30 ثانية لتيك توك باللهجة المصرية
python -m short_video_script "الإنتاجية في رمضان"

# Reels مدته 45 ثانية بالفصحى
python -m short_video_script "الإنتاجية في رمضان" --platform reels --seconds 45 --dialect msa

# حط نقاطك إنت: كل --point بيبقى مشهد لوحده بالترتيب
python -m short_video_script "شرب المية" --seconds 25 \
  --point "اشرب كوباية أول ما تصحى" \
  --point "خلي معاك إزازة طول اليوم" \
  --point "حط منبّه كل ساعتين"

# JSON بدل Markdown (مفيد لو هتبعته لبرنامج مونتاج أو أداة تانية)
python -m short_video_script "شرب المية" --json > script.json
```

| الخيار | القيم | الافتراضي |
|---|---|---|
| `--platform` | `tiktok`، `reels`، `shorts` | `tiktok` |
| `--seconds` | من 10 لـ 180 | 30 |
| `--dialect` | `egyptian` (مصري)، `msa` (فصحى) | `egyptian` |
| `--point` | نقطة لكل مشهد، تتكرر | من غير نقاط بيستخدم مشاهد جاهزة |
| `--json` | — | Markdown |

من غير `--point`، عدد المشاهد بيزيد مع المدة (مشهد كل 6 ثواني تقريباً، لحد 6 مشاهد).

## من جوّه بايثون

```python
from short_video_script import generate

script = generate("الإنتاجية في رمضان", platform="shorts", seconds=45)
print(script.hook.voiceover)
for scene in script.scenes:
    print(scene.start, scene.end, scene.on_screen)
print(script.to_markdown())
```

## ملاحظات

لو كلام مشهد أطول من وقته (على أساس حوالي 2.5 كلمة في الثانية)، الأداة بتكتب ملاحظة في آخر الاسكربت عشان تقصّر الكلام أو تزوّد المدة.

## الاختبارات

```bash
uv run pytest short_video_script
```
