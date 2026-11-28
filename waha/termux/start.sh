#!/data/data/com.termux/files/usr/bin/bash
# تشغيل دفتر واحة العرب على الموبايل. بعد التشغيل افتح Chrome على: http://localhost:8000
cd "$(dirname "$0")/.."
termux-wake-lock 2>/dev/null || true   # يمنع Android من إيقاف التطبيق والشاشة مقفولة

mkdir -p data
if python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/status',timeout=2)" 2>/dev/null; then
  echo "التطبيق شغال بالفعل ✔  افتح Chrome على: http://localhost:8000"
  termux-open-url "http://localhost:8000" 2>/dev/null || true
  exit 0
fi

# 127.0.0.1 فقط: لا يمكن لأي جهاز آخر على الشبكة الوصول للبيانات
if [ "$1" = "--background" ]; then
  nohup python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > data/server.log 2>&1 &
  exit 0
fi

echo "جارِ تشغيل دفتر واحة العرب…"
( sleep 4; termux-open-url "http://localhost:8000" 2>/dev/null ) &
echo "افتح Chrome على: http://localhost:8000   (لإيقاف التطبيق اضغط Ctrl+C)"
exec python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
