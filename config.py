"""إعدادات البوت. لا تشارك توكن Discord أو هذا الملف علناً."""

# توكن بوت Discord الخاص بك
DISCORD_TOKEN = "MTU4MzU0MDk5NjMyOTgzMjQ3MA.GPIxK2.nQxYIPBVB8yv4D01BD7oVMT6BnnP02xtB-pDeM"

# بيانات عقدة Lavalink التي زوّدتني بها؛ الاتصال مشفّر عبر HTTPS/WSS على المنفذ 443.
LAVALINK_URI = "https://lavalink.cloudewave.in:443"
LAVALINK_PASSWORD = "cloudewave.in"

# اختياري: معرّف قناة صوتية أو أكثر للدخول التلقائي عند تشغيل البوت.
# مثال: AUTO_VOICE_CHANNEL_IDS = [123456789012345678]
AUTO_VOICE_CHANNEL_IDS: list[int] = []

# نسبة الصوت من 0 إلى 100
VOLUME = 80
LOG_LEVEL = "INFO"
