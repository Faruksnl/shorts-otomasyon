# Shorts Otomasyonu (tamamen ücretsiz)

Her sabah 09:00'da (İstanbul) Telegram'a 2 video fikri gönderir, seçtiğin fikirle
senaryo + seslendirme + müzik + görsellerle **1080x1920 dikey Shorts** hazırlar,
videoyu onayına sunar ve "Yayınla" dersen YouTube'a yükler.

```
09:00  GitHub Actions başlar
  └─ Gemini: 2 fikir  ──►  📱 Telegram: [A] [B] [Başka fikirler] [Bugün atla]
        └─ Gemini: senaryo, başlık, açıklama, etiket, müzik ruh hali
        └─ Edge TTS: Türkçe seslendirme
        └─ Pixabay / Cloudflare AI: sahne görselleri
        └─ music/ klasöründen telifsiz müzik
        └─ FFmpeg: dikey montaj + altyazı + Ken Burns efekti
     ──►  📱 Telegram: video + [Yayınla] [Görselleri yenile] [Yeni senaryo] [İptal]
        └─ YouTube Data API: yükleme
```

| Parça | Araç | Ücret |
|---|---|---|
| Çalıştırma | GitHub Actions (public repo) | Ücretsiz |
| Telefon onayı | Telegram botu | Ücretsiz |
| Fikir + senaryo | Google Gemini veya Groq ücretsiz katman | Ücretsiz |
| Seslendirme | Microsoft Edge TTS (`edge-tts`) | Ücretsiz |
| Görsel | Cloudflare Workers AI (FLUX) + yedek olarak Pixabay stok video | Ücretsiz |
| Müzik | YouTube Ses Kitaplığı (atıf gerektirmeyenler) | Ücretsiz |
| Montaj | FFmpeg | Ücretsiz |
| Yayın | YouTube Data API v3 | Ücretsiz |

---

## Kurulum (bir kerelik, ~45 dakika)

Aşağıda bir **anahtar/şifre** elde ettiğin her adımda, onu en sonda GitHub'a
"secret" olarak ekleyeceksin. Bu anahtarları **kimseyle paylaşma**, sohbete de yapıştırma.
Bir not defterinde geçici olarak tut.

### 1) Telegram botu → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
1. Telegram'da **@BotFather**'ı aç, `/newbot` yaz.
2. Bota bir isim ve sonu `bot` ile biten bir kullanıcı adı ver (ör. `farukshorts_bot`).
3. Verdiği uzun kodu kaydet → **TELEGRAM_BOT_TOKEN**
4. Kendi botunu aç ve **Başlat** (`/start`) butonuna bas, sonra "merhaba" yaz.
5. Tarayıcıda şu adresi aç (TOKEN yerine kendi token'ını yaz):
   `https://api.telegram.org/botTOKEN/getUpdates`
6. Sayfada `"chat":{"id":123456789` kısmındaki sayıyı kaydet → **TELEGRAM_CHAT_ID**

### 2) Gemini API anahtarı → `GEMINI_API_KEY`
1. https://aistudio.google.com/apikey adresine Google hesabınla gir.
2. **Create API key** → anahtarı kopyala → **GEMINI_API_KEY**
   (Ücretsiz katmanda kart bilgisi istenmez.)
   > `AQ.` ile başlayan yeni tip anahtarlar bazı hesaplarda API'de 401 hatası veriyor.
   > Bu durumda Groq'u kullan: https://console.groq.com/keys → **Create API Key** →
   > `gsk_` ile başlayan anahtarı **GROQ_API_KEY** secret'ı olarak ekle. Sistem Gemini
   > çalışmazsa otomatik olarak Groq'a geçer.

### 3) Pixabay API anahtarı → `PIXABAY_API_KEY`
1. https://pixabay.com adresinde ücretsiz hesap aç ve giriş yap.
2. https://pixabay.com/api/docs/ sayfasını aç. **Parameters** bölümündeki `key` satırında
   yeşil renkli kodu gör (giriş yapmış olman gerekir).
3. Kodu kopyala → **PIXABAY_API_KEY**

### 3b) Cloudflare (yapay zekâ görselleri) → `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`
Varsayılan görsel kaynağı Cloudflare Workers AI (FLUX modeli, günlük ücretsiz kota).
Çalışmazsa sistem otomatik olarak Pixabay stok videolarına geçer.
1. https://dash.cloudflare.com/sign-up adresinden ücretsiz hesap aç, e-postanı doğrula.
2. Sol menüden **Compute (Workers) → Workers AI** (veya **AI → Workers AI**) sayfasına gir.
3. **Use REST API** kutusunda:
   - **Account ID**'yi kopyala → **CLOUDFLARE_ACCOUNT_ID**
   - **Create a Workers AI API Token** → **Create API Token** → çıkan anahtarı kopyala →
     **CLOUDFLARE_API_TOKEN** (bir kez gösterilir)

### 4) YouTube kanalı
1. https://www.youtube.com adresinde Google hesabınla giriş yap.
2. Sağ üstteki profil → **Kanal oluştur**.
3. https://www.youtube.com/verify adresinden telefonunu doğrula (özel küçük resim vb. için).

### 5) Google Cloud: YouTube API izni → `YT_CLIENT_ID`, `YT_CLIENT_SECRET`
1. https://console.cloud.google.com → üstten **Yeni proje** → ad: `shorts-otomasyon` → Oluştur.
2. Sol menü **API'ler ve Hizmetler → Kitaplık** → "YouTube Data API v3" ara → **Etkinleştir**.
3. Sol menü **Google Auth Platform** (veya *OAuth izin ekranı*) → **Başlayın**:
   - Uygulama adı: `Shorts Otomasyon`, destek e-postası: kendi e-postan
   - Kitle: **Harici (External)**
   - İletişim e-postası: kendi e-postan → Oluştur
4. **Kitle (Audience)** sekmesi → **Uygulamayı yayınla (Publish app)** → Onayla.
   > ⚠️ Bu adım önemli: uygulama "Test" modunda kalırsa izin 7 günde bir sona erer.
5. **İstemciler (Clients)** → **İstemci oluştur**:
   - Uygulama türü: **Web uygulaması**
   - Yetkilendirilmiş yönlendirme URI'leri → **URI ekle**:
     `https://developers.google.com/oauthplayground`
   - Oluştur → **İstemci kimliği** → **YT_CLIENT_ID**, **İstemci gizli anahtarı** → **YT_CLIENT_SECRET**

### 6) YouTube yenileme anahtarı → `YT_REFRESH_TOKEN`
1. https://developers.google.com/oauthplayground adresini aç.
2. Sağ üstteki ⚙️ dişliye tıkla → **Use your own OAuth credentials** kutusunu işaretle →
   Client ID ve Client secret'ı yapıştır.
3. Soldaki kutuya şunu yaz ve **Authorize APIs**'e bas:
   `https://www.googleapis.com/auth/youtube.upload`
4. Google hesabını ve **YouTube kanalını** seç.
   "Google bu uygulamayı doğrulamadı" uyarısı çıkarsa: **Gelişmiş → Shorts Otomasyon'a git** → **İzin ver**.
   (Uygulama senin, bu uyarı normal.)
5. **Exchange authorization code for tokens** butonuna bas.
6. Çıkan **Refresh token** değerini kopyala → **YT_REFRESH_TOKEN**

### 7) Müzikleri ekle (telifsiz)
> "Telifli müziğin 10 saniyesi serbest" bilgisi **yanlıştır**; birkaç saniye bile
> Content ID'ye takılabilir. Sadece telifsiz kaynak kullanıyoruz.

1. https://studio.youtube.com → sol menü **Ses Kitaplığı**.
2. Filtre: **Lisans türü → Atıf gerekmez**. Beğendiğin 20-30 parçayı indir.
3. GitHub'da repoda `music` klasörüne gir. Her parçayı havasına uygun alt klasöre yükle
   (**Add file → Upload files**):
   `gizemli`, `epik`, `neseli`, `duygusal`, `sakin`, `gerilimli`, `enerjik`, `ilham`
4. Atıf isteyen bir parça kullanırsan, aynı isimle bir `.txt` dosyası ekle
   (ör. `sarki.mp3` + `sarki.txt`); içindeki yazı video açıklamasına otomatik eklenir.

### 8) Anahtarları GitHub'a ekle
Repo sayfasında **Settings → Secrets and variables → Actions → New repository secret**.
Her biri için ayrı secret oluştur (isimler birebir aynı olmalı):

| Secret adı | Nereden |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Adım 1 |
| `TELEGRAM_CHAT_ID` | Adım 1 |
| `GEMINI_API_KEY` ve/veya `GROQ_API_KEY` | Adım 2 |
| `PIXABAY_API_KEY` | Adım 3 |
| `YT_CLIENT_ID` | Adım 5 |
| `YT_CLIENT_SECRET` | Adım 5 |
| `YT_REFRESH_TOKEN` | Adım 6 |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Adım 3b |

Secret'lar public repoda bile **gizlidir**; kimse göremez, loglarda `***` olarak görünür.

### 9) İlk test
1. Repoda **Actions** sekmesi → solda **Günlük Shorts** → **Run workflow**.
2. **Test modu** kutusunu işaretle → **Run workflow**.
3. Birkaç saniye içinde Telegram'a fikirler gelir. Seç, videoyu izle, "Yayınla"ya bas.
   Test modunda YouTube'a yüklenmez. Her şey yolundaysa bir kez de test modu kapalı dene.

Bundan sonra her sabah 09:00'da kendiliğinden çalışır.

---

## Önemli notlar

- **Videolar ilk başta "gizli" yüklenebilir.** Google, denetlenmemiş API projelerinden yüklenen
  videoları gizli tutar. Video yine de yüklenir; YouTube Studio uygulamasından görünürlüğü
  **Herkese açık** yapman yeterli. Bu kısıtı kaldırmak için ücretsiz denetim başvurusu:
  https://support.google.com/youtube/contact/yt_api_form
- GitHub'ın zamanlayıcısı bazen **5-20 dakika gecikebilir**.
- Fikir mesajına **3 saat**, video onayına **2,5 saat** içinde cevap vermezsen o gün atlanır
  (`config.yaml` → `approval` bölümünden değiştirilebilir).
- Yapay zekâ ile üretilmiş gerçekçi içerik için YouTube'a "sentetik içerik" bildirimi otomatik yapılır.

## Ayarları değiştirme
Her şey `config.yaml` dosyasında: kanal konusu (`niche`), tarz, ses (`tr-TR-AhmetNeural` /
`tr-TR-EmelNeural`), video süresi, görsel kaynağı, müzik seviyesi, gizlilik ayarı.
GitHub'da dosyayı açıp ✏️ ile düzenleyip kaydetmen yeterli.

## Bilgisayarında çalıştırma (isteğe bağlı)
```bash
pip install -r requirements.txt   # ffmpeg de kurulu olmalı
set TELEGRAM_BOT_TOKEN=...        # diğer anahtarlar da
python -m src.main --no-upload
```
