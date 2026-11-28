#!/data/data/com.termux/files/usr/bin/bash
# تثبيت دفتر واحة العرب على موبايل Android داخل Termux (مرة واحدة فقط).
# التشغيل: من داخل مجلد waha اكتب:  bash termux/install.sh
set -e
cd "$(dirname "$0")/.."
APP_DIR="$(pwd)"

echo "== 1/5 تحديث Termux وتثبيت الأدوات =="
pkg update -y
# cryptography جاهزة من Termux، و rust لبناء pydantic-core و jiter
pkg install -y python python-cryptography rust binutils

echo "== 2/5 السماح بالوصول لذاكرة الموبايل (للنسخ الاحتياطية) =="
if [ ! -d "$HOME/storage/shared" ]; then
  echo "وافق على طلب الإذن الذي سيظهر الآن"
  termux-setup-storage || true
  sleep 3
fi

echo "== 3/5 تثبيت مكتبات التطبيق (قد يأخذ 10 إلى 20 دقيقة أول مرة) =="
export ANDROID_API_LEVEL="$(getprop ro.build.version.sdk)"
pip install --upgrade pip
pip install -r termux/requirements-termux.txt

echo "== 4/5 الإعدادات =="
if [ ! -f .env ]; then
  KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  echo ""
  read -r -p "الصق مفتاح Claude API (يبدأ بـ sk-ant-) ثم اضغط Enter: " API
  BACKUP_DIR="$HOME/storage/shared/WahaBackups"
  mkdir -p "$BACKUP_DIR" 2>/dev/null || BACKUP_DIR="$APP_DIR/data/backups"
  cat > .env <<EOF
ANTHROPIC_API_KEY=$API
WAHA_ENCRYPTION_KEY=$KEY
WAHA_DATA_DIR=$APP_DIR/data
WAHA_BACKUP_DIR=$BACKUP_DIR
EOF
  chmod 600 .env
  echo ""
  echo "=================================================================="
  echo " مهم جداً: احفظ مفتاح التشفير التالي في مكان آمن (Google Keep مثلاً)"
  echo " بدونه لا يمكن فتح النسخ الاحتياطية لو ضاع الموبايل:"
  echo ""
  echo "   $KEY"
  echo ""
  echo " النسخ الاحتياطية اليومية تُحفظ في: $BACKUP_DIR"
  echo " (ارفع هذا المجلد على Google Drive من وقت لآخر)"
  echo "=================================================================="
fi

echo "== 5/5 أمر تشغيل سريع =="
cat > "$PREFIX/bin/waha" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
exec bash "$APP_DIR/termux/start.sh"
EOF
chmod +x "$PREFIX/bin/waha"

# التشغيل التلقائي عند فتح الموبايل (يحتاج تطبيق Termux:Boot)
mkdir -p "$HOME/.termux/boot"
cat > "$HOME/.termux/boot/waha.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
bash "$APP_DIR/termux/start.sh" --background
EOF
chmod +x "$HOME/.termux/boot/waha.sh"

echo ""
echo "تم التثبيت ✔  لتشغيل التطبيق اكتب:  waha"
