/*
 * Quran Player V7 — buffered multi-task player + voice "Deen AI" (ESP32-C3)
 *
 * ARDUINO IDE SETTINGS (Tools menu)
 *   Board             : ESP32C3 Dev Module (or your ESP32-C3 board)
 *   Board package     : esp32 by Espressif Systems
 *   Partition Scheme  : Huge APP (3MB No OTA / 1MB SPIFFS)   << REQUIRED
 *                       (default ~1.2MB app is TOO SMALL — you will see
 *                        "Sketch too big" / "text section exceeds available space")
 *                       Alternative that also fits: Minimal SPIFFS (1.9MB APP with OTA)
 *   USB CDC On Boot   : Enabled   (REQUIRED to see Serial logs; GPIO20/21 are
 *                                  used by I2S, so UART Serial cannot be used)
 * LIBRARIES
 *   U8g2
 *   arduino-libhelix (pschatzmann)
 *   (arduino-audio-tools is no longer needed)
 *
 * BUTTONS (GPIO 4,3,2,1,0 = KEY1..KEY5)
 *   KEY1 = Up / Previous / "-"
 *   KEY2 = Down / Next / "+"
 *   KEY3 = OK / Select / Play-Pause
 *   KEY4 = Back   (stops audio)
 *   KEY5 = AI     (opens the AI page; on that page HOLD to speak, release to send)
 *
 * MICROPHONE (INMP441, I2S) — shares the two clock wires with the amplifier
 *   VDD -> 3V3      GND -> GND      L/R -> GND
 *   SCK -> GPIO7    WS  -> GPIO20   SD  -> GPIO10
 *
 * DEEN AI
 *   Voice -> your Flask backend -> OpenAI -> answer on screen and spoken.
 *   AI rules, models and voice are set in the admin dashboard.
 *   AI answers can be wrong: check rulings with a qualified scholar.
 *   No AI key is stored here, only this device's Product ID and token.
 *
 * WI-FI SETUP (from any phone)
 *   First start, or saved Wi-Fi not found: join the Wi-Fi "Quran Player" on your
 *   phone; the setup page opens (or visit 192.168.4.1). To change Wi-Fi later,
 *   hold KEY4 (Back) while switching the device on.
 *
 * RULES
 *   Boot     -> play Bismillah (1:1) once, then Home (Back/Stop skips)
 *   Quran    -> continuous surah playback (ayah-by-ayah), Stop keeps place
 *   Ustaz    -> play only the selected ayah; when it ends, STOP
 *   Adhan    -> prayer times; OK on list plays/stops anytime
 *   Home     -> total silence; KEY5 opens AI from every screen
 *   AI page  -> player stops (your place is kept), speaker silent, mic on
 *
 * HOW IT STAYS SMOOTH (3 jobs that never block each other)
 *   audio task (highest) : MP3 buffer -> decoder -> I2S, with soft fades
 *   loop()     (middle)  : buttons, screen, LED
 *   net task   (lowest)  : keeps one HTTPS connection open and fills a 32 KB buffer
 *   Buttons are sampled by a 5 ms timer, so a press is never lost.
 */

 #include <WiFi.h>
 #include <WebServer.h>
 #include <DNSServer.h>
 #include <Preferences.h>
 #include <WiFiClientSecure.h>
 #include <esp_system.h>
 #include <esp_timer.h>
 #include <driver/i2s_std.h>
 #include <driver/gpio.h>
 #include <freertos/FreeRTOS.h>
 #include <freertos/task.h>
 #include <freertos/queue.h>
 #include <freertos/semphr.h>
 #include <U8g2lib.h>
 #include <MP3DecoderHelix.h>          // pulls in arduino-libhelix
 #include "libhelix-mp3/mp3dec.h"
  #include <math.h>
  #include <time.h>
  #include <sys/time.h>   // [FIX-B4] settimeofday phone-epoch fallback
  #include <LittleFS.h>
 #include <memory>
 #include <new>
 #include "huruf_bitmaps.h"
  #include "qrcode.h"                 // ricmoo QRCode (LOCK_VERSION 3 in qrcode.h)
 
 // Wi-Fi is NOT written in the code: the owner enters it from a phone.
 #define SETUP_AP_NAME  "Quran Player"
 
  // ---- your backend (copy ID and token from the dashboard; do not commit real secrets) ----
  #define BACKEND_HOST "ruju-zxb0.onrender.com"   // no https://, no slash
  // Set from Admin for THIS board — never commit real values to GitHub.
  #define PRODUCT_ID   "QP-4DECB7E7"
  #define DEVICE_TOKEN "tkauNdTk5xpW3d-iXXYSrBjMv1gu1FQpvsP5Yv34gfc"
 #define FW_VERSION   "9.5" // Teach lessons from Pages; Ramadan/qibla; daily lesson
  #define SALAWAT_FS_PATH "/salawat.mp3"
  #define SALAWAT_MAX_BYTES (150U * 1024U)
  // Default content site (dashboard can override per device). No trailing slash.
  #define CONTENT_BASE_URL "https://buxinelectronics-art.github.io/Ruju"
  #define CONTENT_SURAH 255          // Clip.surah for GitHub Pages / content MP3s
  #define ADHAN_WINDOW_MIN 5         // fire only within this many minutes of the time
  #define ADHAN_AI_WAIT_MS 120000UL  // max wait while AI is busy
 
 #define I2S_BCLK 7
 #define I2S_LRC  20
 #define I2S_DOUT 21
 #define MIC_DIN  10            // INMP441 SD
 #define MIC_SHIFT 13           // mic loudness: 12 = louder, 14 = quieter
 #define LED_PIN  9             // status LED (active-HIGH): solid ON idle, breathe while playing
 #define LED_PWM_FREQ 5000
 #define LED_PWM_RES  8         // 0..255; GPIO9 is a boot strap — configure after delay
 #define WIFI_SAVED_MAX 5
 #define WIFI_SSID_MAX  32
 #define WIFI_PASS_MAX  64
 
 #if ARDUINO_USB_CDC_ON_BOOT
   #define LOGF(...) Serial.printf(__VA_ARGS__)
 #else
   #define LOGF(...) do {} while (0)
 #endif
 
 const int BTN[5] = {4, 3, 2, 1, 0};
 // Do not use B1..B5 — conflict with Arduino binary.h
 enum { KEY1 = 0, KEY2 = 1, KEY3 = 2, KEY4 = 3, KEY5 = 4 };
 
 U8G2_SH1106_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE, 6, 5);
 
 // ---------------- tuning ----------------
 static const size_t   RING_SIZE      = 20480;  // audio / recording buffer (saves RAM for TLS)
 static const size_t   PREBUFFER      = 12288;  // fill this much before (re)starting sound
 static const size_t   LOW_WATER      = 1600;   // fade out before the buffer runs dry
 static const size_t   IN_SIZE        = 4096;   // decoder input window
 static const int      CLIP_SLOTS     = 6;      // ayahs that can be queued in the buffer
 static const uint32_t FADE_MS        = 12;     // click-free start / stop / pause
 static const uint32_t GAP_AYAH_MS    = 300;
 static const uint32_t GAP_SURAH_MS   = 500;
 static const uint32_t STEP_DELAY_MS  = 400;    // wait for more Next/Prev presses before loading
 static const uint32_t STALL_MS       = 8000;   // no data this long -> reconnect and resume
 static const int      MAX_RETRIES    = 6;      // failures in a row before "Network error"
 static const uint32_t WIFI_WAIT_MS   = 15000;
 static const uint32_t BOOT_WIFI_MS   = 25000;
 
 static const uint32_t MIC_RATE       = 16000;
 static const uint32_t MIC_WARMUP     = MIC_RATE * 3 / 10;   // INMP441 needs ~0.26 s to wake
 static const uint32_t REC_MAX        = MIC_RATE * 10;       // longest question: 10 s
 static const uint32_t REC_MIN        = MIC_RATE * 4 / 10;
 static const uint32_t REC_TAIL       = MIC_RATE / 5;        // keep 0.2 s after release
 static const int      REC_SILENT     = 300;                 // peak below this = no voice
 static const size_t   REC_SEG        = 4096;
 static const int      REC_SEGS       = 16;                  // extra RAM blocks beyond ringBuf
 static const uint32_t REC_HEAP_KEEP  = 60000;               // leave this much for HTTPS
 static const size_t   FLAC_BLOCK     = 1024;
 static const uint32_t AI_REPLY_MS    = 60000;              // a sleeping server is slow
 static const uint32_t HELLO_MS       = 300000;             // linked fallback (busy/playback)
 static const uint32_t HELLO_IDLE_MS  = 30000;              // idle settings / screen-list poll ~30s
  // Was 55000 (blocked valid downloads). Gate on free + largest block; Serial logs
  // host/free/maxblk before each connect — retune from device measurements.
  static const uint32_t TLS_HEAP_MIN       = 16000;
  static const uint32_t TLS_HEAP_BLOCK_MIN = 8192;
  static const uint32_t PRO_MAX_AGE_S  = 30UL * 86400UL;     // [FIX-9.2.1] cached Pro max age (30 days)
  static const uint32_t PRO_POLL_MS    = 15000;              // Pro lock screen re-check
  static const uint32_t CLAIM_POLL_MS  = 5000;               // claim / link check-in
 
 // =====================================================================
 //                              QURAN DATA
 // =====================================================================
 struct Reciter {
   const char* name;       // short OLED label
   const char* ayahFolder; // everyayah.com folder
 };
 
 const Reciter RECITERS[] = {
   {"Alafasy",  "Alafasy_64kbps"},
   {"Sudais",   "Abdurrahmaan_As-Sudais_64kbps"},
   {"Husary",   "Husary_64kbps"},
   {"Hudhaify", "Hudhaify_64kbps"},
 };
 const int RECITER_COUNT = sizeof(RECITERS) / sizeof(RECITERS[0]);
 
 // Short names only (flash space)
 const char* const NAMES[114] = {
   "Fatihah","Baqarah","Imran","Nisa","Maidah","Anam","Araf","Anfal","Tawbah","Yunus",
   "Hud","Yusuf","Rad","Ibrahim","Hijr","Nahl","Isra","Kahf","Maryam","Taha",
   "Anbiya","Hajj","Muminun","Nur","Furqan","Shuara","Naml","Qasas","Ankabut","Rum",
   "Luqman","Sajdah","Ahzab","Saba","Fatir","Yasin","Saffat","Sad","Zumar","Ghafir",
   "Fussilat","Shura","Zukhruf","Dukhan","Jathiyah","Ahqaf","Muhammad","Fath","Hujurat","Qaf",
   "Dhariyat","Tur","Najm","Qamar","Rahman","Waqiah","Hadid","Mujadila","Hashr","Mumtahanah",
   "Saff","Jumuah","Munafiqun","Taghabun","Talaq","Tahrim","Mulk","Qalam","Haqqah","Maarij",
   "Nuh","Jinn","Muzzammil","Muddathir","Qiyamah","Insan","Mursalat","Naba","Naziat","Abasa",
   "Takwir","Infitar","Mutaffifin","Inshiqaq","Buruj","Tariq","Ala","Ghashiyah","Fajr","Balad",
   "Shams","Layl","Duha","Sharh","Tin","Alaq","Qadr","Bayyinah","Zalzalah","Adiyat",
   "Qariah","Takathur","Asr","Humazah","Fil","Quraysh","Maun","Kawthar","Kafirun","Nasr",
   "Masad","Ikhlas","Falaq","Nas"
 };
 
 const uint16_t AYAHS[114] = {
   7,286,200,176,120,165,206,75,129,109,
   123,111,43,52,99,128,111,110,98,135,
   112,78,118,64,77,227,93,88,69,60,
   34,30,73,54,45,83,182,88,75,85,
   54,53,89,59,37,35,38,29,18,45,
   60,49,62,55,78,96,29,22,24,13,
   14,11,11,18,12,12,30,52,52,44,
   28,28,20,56,40,31,50,40,46,42,
   29,19,36,25,22,17,19,26,30,20,
   15,21,11,8,8,19,5,8,8,11,
   11,8,3,9,5,4,7,3,6,3,
   5,4,5,6
 };
 
 // =====================================================================
 //                     PLAYER ENGINE — shared state
 //   Everything in "sh" is touched only while holding "mtx".
 //   Every play/stop bumps sh.gen; both tasks drop old work when it changes.
 // =====================================================================
 struct Clip { uint8_t surah; uint16_t ayah; uint8_t reciter; };
 
 enum PState : uint8_t { PS_IDLE, PS_BUFFERING, PS_PLAYING, PS_PAUSED, PS_FINISHED, PS_ERROR };
 enum PError : uint8_t { PE_NONE, PE_NETWORK, PE_WIFI, PE_NOTFOUND, PE_LOWMEM, PE_SERVER };
 
 struct ClipEntry {
   Clip     clip;
   uint32_t start;   // ring position of first byte
   uint32_t end;     // valid when done
   uint32_t len;     // expected MP3 bytes (0 = unknown)
   bool     done;    // fully downloaded
 };
 
 struct Status {
   uint32_t gen;
   PState   state;
   PError   error;
   Clip     clip;
   float    progress;
   uint32_t elapsedMs;
   uint32_t totalMs;
 };
 
 // ---- AI ----
 enum AiPhase : uint8_t { AI_IDLE, AI_RECORDING, AI_LISTENED, AI_THINKING, AI_ANSWER, AI_ERROR };
 
 struct AiShared {
   bool     open;            // AI page is open (microphone on)
   uint32_t gen;             // bumps on open / close / new question
   AiPhase  phase;
   bool     micReady;
   bool     recReady;        // audio task -> net task: a recording is waiting
   uint32_t recGen;
   bool     busy;            // net task is working on a question
   uint8_t  level;           // mic meter 0..100
   uint32_t recMs;
   uint32_t answerId;
   char     error[24];
   char     question[240];   // plain ASCII, for the screen
   char     answer[1200];
 };
 
 // Compressed recording: block 0 is the (idle) playback buffer, the rest is heap.
 struct Recording {
   uint8_t* seg[REC_SEGS];
   int      segs;
   size_t   len;
   uint32_t samples;
 };
 
 typedef bool (*CancelFn)(uint32_t gen);
 struct BitWriter { uint8_t* p; size_t n; uint32_t acc; int bits; };
 
 struct Shared {
   uint32_t gen;
   bool     active;
   bool     paused;
   bool     continuous;
   Clip     first;
   float    volume;
   uint32_t wr, rd;              // ever-increasing ring positions
   ClipEntry q[CLIP_SLOTS];
   int      qHead, qCount;
   bool     netFinished;         // no more clips will arrive
   PError   netError;
   Clip     errorClip;
   Status   st;
   AiShared ai;
    char     voiceId[24];        // spoken answer to play (Clip with surah 0)
    char     contentPath[256];   // relative path OR full https:// URL for CONTENT_SURAH clips
   bool     cfgNew;             // settings received from the dashboard
   int      cfgVolume, cfgReciter;
    uint8_t  beepLeft;           // soft offline beeps requested from the UI
    // Text fetch from content host (index/item JSON). Net task only; never with AI mic.
    bool     docWant;
    bool     docDone;
    bool     docOk;
    bool     docAuth;            // true = GET backend /api/device/content/... (Bearer)
    uint8_t  docErr;             // 0 ok, 1 wifi, 2 notfound, 3 other, 4 pro_required
    uint32_t docGen;
    char     docReq[80];
    char     docBuf[4096];
 };
 
 // ---- other types (kept up here: the Arduino IDE needs them before any function) ----
 enum FetchResult : uint8_t { FR_OK, FR_ABORT, FR_RETRY, FR_NOTFOUND, FR_LOWMEM, FR_SERVER };
 
 struct Download {
   uint32_t received = 0;     // raw file bytes already taken from the server
   uint32_t fileSize = 0;     // 0 = unknown
   bool     opened = false;   // clip slot created in the ring
   uint8_t  head[10];         // first bytes, to detect an ID3 tag
   uint8_t  headLen = 0;
   bool     headDone = false;
   uint32_t skip = 0;         // ID3 bytes still to throw away
 };
 
  enum MenuKey : uint8_t {
    MK_QURAN = 0, MK_USTAZ, MK_ADHAN, MK_HURUF, MK_HADITH, MK_QA, MK_SONGS, MK_AZKAR,
    MK_SETTINGS, MK_TASBIH, MK_AYAH, MK_DUA, MK_NAMES,
    MK_FAITH, MK_PILLARS, MK_PRAYER_G, MK_RAMADAN_G, MK_HAJJ, MK_CALENDAR, MK_PROPHETS,
    MK_MANNERS, MK_FAMILY, MK_JANAZAH, MK_QURAN_B, MK_QUIZ, MK_NEWMUSLIM, MK_LECTURES,
    MK_DAILY, MK_RAMADAN_CD, MK_QIBLA, MK_COUNT
  };
 
  enum Screen : uint8_t {
    SCR_HOME = 0, SCR_PLAYER = 1, SCR_AYAHS = 2, SCR_SETTINGS = 3, SCR_AI = 4,
    SCR_ADHAN = 5, SCR_HURUF = 6, SCR_HADITH = 7, SCR_QA = 8, SCR_SONGS = 9,
    SCR_PRO = 10, SCR_CLAIM = 11, SCR_CLAIM_WAIT = 12, SCR_LINKED = 13,
    SCR_DEVINFO = 14, SCR_DEVQR = 15, SCR_AZKAR = 16, SCR_TASBIH = 17,
    SCR_AYAH = 18, SCR_DUA = 19, SCR_NAMES = 20, SCR_WIFI = 21, SCR_WIFI_SAVED = 22,
    SCR_TIME = 23, SCR_SALAWAT_SET = 24, SCR_TEACH = 25, SCR_QIBLA = 26, SCR_RAMADAN_CD = 27
};
 enum PlayMode : uint8_t { MODE_SURAH = 0, MODE_AYAH = 1 };
 enum BootPhase : uint8_t { BOOT_WIFI, BOOT_BISMILLAH, BOOT_DONE };
  enum PrayerId : uint8_t {
    PT_FAJR = 0, PT_SUNRISE = 1, PT_DHUHR = 2, PT_ASR = 3, PT_MAGHRIB = 4, PT_ISHA = 5, PT_COUNT = 6
  };
  enum MethodId : uint8_t { METH_MWL = 0, METH_ISNA = 1, METH_EGYPT = 2, METH_UMM = 3, METH_KARACHI = 4 };
  enum AsrId : uint8_t { ASR_SHAFI = 0, ASR_HANAFI = 1 };
  enum HighLatId : uint8_t { HL_NONE = 0, HL_MIDNIGHT = 1, HL_ONESEVENTH = 2, HL_ANGLE = 3 };
  enum DocErr : uint8_t {
    DOC_OK = 0, DOC_WIFI = 1, DOC_NOTFOUND = 2, DOC_BAD = 3, DOC_PRO = 4,
    DOC_LOWMEM = 5, DOC_SERVER = 6, DOC_NOCONTENT = 7
  };
  enum LibPhase : uint8_t { LP_LOAD = 0, LP_READY = 1, LP_EMPTY = 2, LP_ERR = 3 };
 struct KeyEvent { uint8_t key; uint8_t repeat; };   // repeat 0 = fresh press
  enum ProFeat : uint8_t { PF_NONE = 0, PF_AI = 1, PF_HADITH = 2, PF_QA = 3 };
  
  // Cloud / Preferences settings used by Adhan and (later) content screens.
  // Types must appear before ANY function — Arduino inserts prototypes before the
  // first function body, so DeviceSettings/KeyEvent/ProFeat must already exist.
  struct DeviceSettings {
    char     contentUrl[96];
    char     timezone[40];
    float    lat, lon;
    uint8_t  method, asr, highLat;
    int8_t   adj[6];          // Fajr..Isha minute adjustments
    bool     prayerOn[5];     // Fajr, Dhuhr, Asr, Maghrib, Isha (no Sunrise)
    int      volume, reciter; // -1 = leave local value
    uint32_t configVersion;
  };
  static const char* docErrLabel(uint8_t err) {
    switch (err) {
      case DOC_WIFI: return "No internet";
      case DOC_NOTFOUND: return "Not found";
      case DOC_LOWMEM: return "Low memory";
      case DOC_SERVER: return "No internet";
      case DOC_NOCONTENT: return "None uploaded";  // [FIX-A] honest empty vs hard error
      case DOC_PRO: return "Go Pro";
      default: return "Error";
    }
  }
 
 static Shared sh;
  static DeviceSettings ds;
  static DeviceSettings cfgPending;   // written by net task when hello changes
 static SemaphoreHandle_t mtx;
 static uint8_t ringBuf[RING_SIZE];
  static bool timeSynced = false;
  static bool timeManualMode = false;   // Settings > Time Manual
  static int32_t timeSkewSec = 0;       // wall = system_epoch + skew (manual)
  static int timeEditHour = 12, timeEditMin = 0;
  static bool timeEditPm = false;
  static uint8_t timeMenuSel = 0;
  static uint8_t salawatMenuSel = 0;
  static int prayerMin[PT_COUNT];     // minutes from local midnight
  static int prayerYday = -1;         // recomputed when the local day changes
  static int adhanScroll = 0;         // Adhan list scroll (0..1 for 6 rows / 4 visible)
  static int adhanSel = 0;            // 0..5 prayer list selection
  static uint32_t heapMinEver = UINT32_MAX;
  static uint32_t companionVer = 0;   // Preferences "comp" / "ver" (applied file)
  static uint32_t companionWantVer = 0; // from hello; fetch when differs
  static volatile bool companionNeedFetch = false;
  extern float volLevel;
  // Salawat reminder (companion Part 2)
  static bool salawatOn = true;
  static uint16_t salawatEveryMin = 5;   // [FIX-C1] default every 5 minutes
  static uint8_t salawatQuietStart = 0, salawatQuietEnd = 0; // quiet off when equal
  static uint8_t salawatVol = 70;
  static char salawatUrl[128];
  static uint32_t lastSalawatMs = 0;
  static uint8_t salawatDays = 0x7F;
  static bool salawatPlaying = false;
  static bool salawatCacheWant = false;
  static float salawatPrevVol = -1.0f;
  static bool salawatUserLock = false;   // device Settings; sync must not overwrite
  static bool salawatFsFallback = false; // retry LittleFS after URL fail
  // [FIX-C1] fallback if companion URL missing; prefer backend-injected URL + LittleFS cache
  #ifndef SALAWAT_DEFAULT_URL
  #define SALAWAT_DEFAULT_URL CONTENT_BASE_URL "/salawat/salawat.mp3"
  #endif
  static bool salawatNeedUrl = true;
  static uint8_t salawatUrlTries = 0;
  // [FIX-B5] manual prayer times (minutes from midnight; -1 = unset)
  static bool prayerManualMode = false;
  static int16_t prayerManualMin[5] = { -1, -1, -1, -1, -1 };
  // [FIX-D] compact companion NVS pack (no big strings)
  struct __attribute__((packed)) CompanionPack {
    uint32_t magic;          // 0xC0860001
    uint32_t ver;
    uint16_t salawatEvery;
    uint8_t  salawatOn, salawatVol, quietS, quietE, days;
    uint16_t azkarMin[4];    // morning, afternoon, night, waking
    uint8_t  azkarOn[4];
    uint8_t  azkarVol[4];
    uint8_t  azkarAfter, azkarSpeak, azkarLimit;
    uint8_t  hadithDailyCount, hadithDailyTimeCount;
    char     hadithDailyTimes[5][6];
    uint8_t  prayerManual;
    int16_t  prayerManMin[5];
    uint8_t  prayerOn[5];
    int8_t   adj[6];
    uint8_t  featBits;       // hijri, friKahf, friSalawat, ramadan, fastMT, fastW, ayah, dua
    uint8_t  featBits2;      // names99, light
    uint16_t tasbihTarget;
    uint16_t quranSleep, quranGoal, quranMemo;
    int16_t  suhoorOff;
  };
  static const uint32_t COMPANION_PACK_MAGIC = 0xC0860001u;
 #ifndef DOC_HEAP_LOG
 #define DOC_HEAP_LOG 1   // [FIX-MEM] Serial heap/stack around doc fetch (no flash cost when LOGF off)
 #endif
  static char contentHost[64] = "buxinelectronics-art.github.io";
  static char contentBase[64] = "/Ruju";   // path prefix, no trailing slash
  static uint32_t contentVerHadith = 1;
  static uint32_t contentVerQa = 1;
  static uint32_t contentVerSongs = 1;
  static uint32_t contentVerMedia = 1;
  // [FIX-MEM] dropped mediaCache[4096]; adhan URLs in adhanSavedUrl[]; huruf uses CONTENT path
 static const char* const MEDIA_FS_PATH = "/media.json";
 static bool hurufSavedUrl(const char* key, char* out, size_t outSz);
  static bool mediaCacheOk = false;
  static char adhanSavedUrl[2][252];   // 0=adhan 1=fajr — survive restarts
  static char songUrls[10][252];
  static char itemAudioUrl[252];       // Hadith / Q&A optional absolute URL
  
  // Pro (AI / Hadith / Q&A) — online is source of truth; cache max 3 days
  static volatile bool proCached = false;
  static uint32_t proCachedEpoch = 0;          // unix time, or uptime-sec if no NTP
  static char claimUrl[72] = "";               // CONTENT_BASE_URL/?c=CODE (or claim_url)
  static char claimCode[8] = "";               // 6-char claim code
  static char planName[8] = "free";            // free / pro
  static char subscribeUrl[72] = "";           // Pro subscribe QR target
  static volatile bool deviceLinked = false;   // persisted; free features OK if server down
  static ProFeat proPending = PF_NONE;
  static volatile bool proPollWant = false;
  static volatile int8_t proPollResult = 0;    // 0 idle, 1 pro, -1 free, -2 error
  static bool proChecking = false;
  static bool proNeedNow = false;
  static uint32_t proLastPollMs = 0;
  static volatile bool proRequiredFlag = false; // AI/content 402 -> UI lock screen
  static volatile bool claimNeedNow = false;
  static volatile int8_t claimHelloResult = 0; // 0 idle, 1 linked, -1 unlinked, -2 error
  static uint8_t claimFailReason = 0; // 0 connecting, 1 low mem, 2 no internet, 3 server wake, 4 bad auth
  static uint8_t netFailReason = 0;   // last TLS/connect fail (same codes 1–3)
 // last playback download problem, shown on screen
 static volatile uint8_t  lastNetFail = 0;      // PError
 static volatile int      lastNetCode = 0;      // HTTP status or TLS error
 static volatile uint32_t lastNetFree = 0;      // free heap before connecting
 static char     playErr[22], playErrInfo[26];
 static uint32_t playErrUntil = 0;
  static uint32_t claimLinkedAt = 0;
  static uint32_t claimLastPollMs = 0;
  static void openProGate(ProFeat f);
  static void tryOpenPro(ProFeat f);
  static void proPollUi();
  static void claimPollUi();
  static void linkSavePrefs();
  static void buildClaimUrlFromCode();
  static void fillSubscribeQrUrl(char* out, size_t n);
  static void fillDeviceQrUrl(char* out, size_t n);
  void finishBoot();
  
  // Adhan auto-play runtime (Phase 2)
  enum AdhanRun : uint8_t { AR_IDLE = 0, AR_WAIT_AI = 1, AR_PLAYING = 2, AR_BEEP = 3, AR_HOLD = 4 };
  static AdhanRun adhanRun = AR_IDLE;
  static int adhanWhich = -1;          // PrayerId being announced
  static uint32_t adhanWaitStart = 0;
  static uint8_t adhanFiredMask = 0;   // bits 0..4 = Fajr,Dhuhr,Asr,Maghrib,Isha
  static int adhanFiredYday = -1;
  static uint8_t azkarFiredMask = 0;   // bits 0..2 morning, afternoon, night
  // Daily Hadith (companion Part 4, Pro)
  static uint8_t hadithDailyCount = 0;
  static char hadithDailyTimes[5][6];
  static uint8_t hadithDailyTimeCount = 0;
  static int hadithDailyFiredYday = -1;
  static uint8_t hadithDailyFiredMask = 0;
  static uint64_t hadithDailySeen = 0;
  static bool hadithDailyIndexWant = false;
  static bool hadithDailyItemWant = false;
  static bool hadithDailyGoProOnce = false;
  static void hadithDailyLoadPrefs();
  static void hadithDailyMarkFired(uint8_t slot);
  static void hadithDailyTick();
  // Part 6/7 companion device features
  static bool featTasbih = true, featHijri = false, featFridayKahf = false;
  static bool featFridaySalawat = false, featRamadan = false;
  static bool featFastMonThu = false, featFastWhite = false;
  static bool featDailyAyah = false, featDailyDua = false, featNames99 = false;
  static int8_t hijriAdj = 0;
  static uint32_t silentUntil = 0;
  static uint16_t tasbihTarget = 33;
  static bool tasbihHitToday = false;
  static uint32_t tasbihFlashMs = 0;
  static int tasbihDayYday = -1;
  static char homeToast[28];
  static uint32_t homeToastUntil = 0;
  static int fridayKahfYday = -1;
  static int fastingToastYday = -1;
  static int suhoorBeepYday = -1;
  static int iftarBeepYday = -1;
  static int ramadanEveYday = -1;
  static int16_t suhoorOffsetMin = 0;
  // Teach screens (content from GitHub Pages teach/<folder>/…)
  static char teachFolder[16] = "";
  static uint8_t teachPhase = LP_LOAD;
  static uint8_t teachMode = 0;   // 0 = lesson list, 1 = one lesson
  static int teachCount = 0, teachSel = 0, teachScroll = 0;
  static char teachIds[16][8];
  static char teachTitles[16][22];
  static char* teachHeap = nullptr;
  static char* teachPagePtr[8];
  static int teachPageCount = 0, teachPageIdx = 0;
  static char teachLessonTitle[40] = "";
  static char teachAudioUrl[252] = "";
  static int teachLines = 0, teachLineScroll = 0;
  static void teachClose();
  static void teachOpen(const char* folder);
  static void teachOpenDaily();
  static void teachLoadLesson(int idx);
  static void drawTeach();
  static void drawQibla();
  static void drawRamadanCd();
  static float qiblaBearingDeg(float lat, float lon);
  static uint16_t salawatEverySave = 0;
  static uint16_t quranSleepMin = 0;
  static uint16_t quranGoalAyahs = 0;   // [FIX-D] persisted from companion
  static uint8_t quranMemoRepeat = 1;
  static uint8_t quranMemoLeft = 0;
  static uint32_t quranPlayStartMs = 0;
  static uint8_t qrnBmN = 0;
  static uint8_t qrnBmSurah[5];
  static uint16_t qrnBmAyah[5];
  static int qrnBmSel = 0;
  static LibPhase dcPhase = LP_LOAD;
  static int dcDayItem = 0;
  static int dcScroll = 0, dcLines = 0;
  static char dcKind[8] = "";              // ayah / dua / names
  static bool dcItemWant = false;
  static uint32_t dcIds[64];
  static int dcCount = 0, dcIdx = 0;
  static bool dcAutoPlay = false;
  static void tsbLoadPrefs();
  static void tsbSavePrefs();
  static void qrnLoadPrefs();
  static void qrnSavePlace();
  static void qrnAddBookmark(uint8_t s, uint16_t a);
  static void featApplyMenu();
  static void gregToHijri(int gy, int gm, int gd, int& hy, int& hm, int& hd);
  static void hijriFmt(char* out, size_t n);
  static bool silentPeriod();
  static bool reminderMayStart();
  static bool quranUserPlaying();
  static void stopReminderPlayback();
  static void deviceApiDocRequest(const char* apiSuffix);
  static void dailyContentOpen(const char* kind);
  static void stopContentAudio();
  static void azkarRestoreVol();
  static void dcLoadItem();
  static void fridayTick();
  static void ramadanTick();
  static void fastingTick();
  static void homeToastShow(const char* msg, uint32_t ms);
  static void salawatBeginPlay();
  static void companionSavePack();
  static void companionParseFeatures(const char* body);
  static void companionParseQuran(const char* body);
  static void weatherFetchOnce();
  static int parseHmToMin(const char* s);
  // Wi-Fi control + status LED (GPIO9 active-HIGH)
  static bool lightOn = true;
  static uint32_t lightTs = 0;
  static bool ledReady = false;
  static bool wifiHold = false;          // disconnected: do not auto-rejoin
  static uint8_t wifiNetStatus = 0;      // 0 not connected, 1 no internet, 2 online
  static char wifiFailMsg[28] = "";
  static uint8_t wifiMenuSel = 0;
  static uint8_t wifiSavedSel = 0;
  static uint8_t setTop = 0;             // settings scroll
  static uint8_t wifiCmdOp = 0;          // 0 none, 1 switch, 2 add, 3 disconnect
  static char wifiCmdSsid[WIFI_SSID_MAX + 1] = "";
  static char wifiPrevSsid[WIFI_SSID_MAX + 1] = "";
  // passwords kept in NVS only (not BSS) — loaded into stack when connecting
  static uint8_t wifiCmdPhase = 0;       // 0 idle, 1 connecting, 2 testing, 3 fallback
  static uint32_t wifiCmdDeadline = 0;
  static uint32_t wifiLastHelloOk = 0;
  static void lightLoadPrefs();
  static void lightSavePrefs();
  static void lightApply();
  static void wifiLoadHold();
  static void wifiSetHold(bool hold);
  static void wifiUpsertSaved(const char* ssid, const char* pass);
  static uint8_t wifiSavedCount();
  static bool wifiSavedGet(uint8_t i, char* ssid, size_t sn, char* pass, size_t pn);
  static void wifiSavedForget(uint8_t i);
  static bool wifiConnectCreds(const char* ssid, const char* pass, uint32_t waitMs);
  static bool wifiProbeInternet();
  static void wifiDisconnectKeepLink();
  static void wifiTrySavedFallback();
 static void wifiCmdTick();
 static void wifiKeepAlive();
  static void wifiStartCmd(uint8_t op, const char* ssid, const char* pass);
  static void wifiApplyHelloCmd(const char* body);
  static void lightApplyHello(const char* body);
  // Early file-scope state used by Part 6/7 helpers (defined before UI section).
  bool dirty = true;
  bool session = false;
  bool contentPlaying = false;
  int surah = 1, ayah = 1;
  int tasbihCount = 0;
  const char* status = "Ready";
  bool azkarAutoPlay = false;
  bool azkarAdvance = true;           // next-on-end when browsing multiple clips
  bool azkarTimedActive = false;      // scheduled session: any key stops
  Screen screen = SCR_HOME;
  char hadithTitle[64] = "", hadithSource[160] = "", hadithText[1504] = "";
  char textLines[48][26];
  char (*const hadithLine)[26] = textLines;
  int hadithLines = 0, hadithScroll = 0;
  static int azkarFiredYday = -1;
  static bool azkarMorningOn = true, azkarAfternoonOn = true, azkarNightOn = true;
  static bool azkarAfterPrayerOn = false, azkarWakingOn = true, azkarSpeak = true;  // [FIX-9.0] waking ON
  static uint8_t azkarItemLimit = 5;
  static int azkarMorningMin = 6 * 60 + 30, azkarAfternoonMin = 16 * 60 + 30;
  static int azkarNightMin = 21 * 60 + 30, azkarWakingMin = 5 * 60 + 30;
  static uint32_t azkarMorningItem = 0, azkarAfternoonItem = 0, azkarNightItem = 0, azkarWakingItem = 0;
  static uint8_t azkarMorningVol = 70, azkarAfternoonVol = 70, azkarNightVol = 70, azkarWakingVol = 70;
  static int azkarPrevVol = -1;
  static char azkarActiveSession[16] = "morning";
  static bool adhanAlert = false;      // full-screen "Time for ..." UI
  static bool adhanCanResume = false;
  static int adhanResumeSurah = 1, adhanResumeAyah = 1, adhanResumeReciter = 0;
  static PlayMode adhanResumeMode = MODE_SURAH;
  static Screen adhanResumeScreen = SCR_HOME;
  static bool adhanResumeWantPlay = false;
  static bool adhanManualSess = false; // list-screen play (no alert / no fired mask)
 
 static i2s_chan_handle_t i2sTx = nullptr;
 static i2s_chan_handle_t i2sRx = nullptr;
 static Recording rec;
 static volatile bool talkHeld = false;    // KEY5 is physically held
 static HMP3Decoder mp3 = nullptr;
 static bool audioOk = false;
 
 static inline void lockSh()   { xSemaphoreTake(mtx, portMAX_DELAY); }
 static inline void unlockSh() { xSemaphoreGive(mtx); }
 
 static Clip nextClip(Clip c) {
   if (c.ayah < AYAHS[c.surah - 1]) {
     c.ayah++;
   } else {
     c.surah = (c.surah >= 114) ? 1 : c.surah + 1;
     c.ayah = 1;
   }
   return c;
 }
 
 // ---------------- control API (called from loop) ----------------
 static uint32_t resetSessionLocked() {
   sh.gen++;
   sh.paused = false;
   sh.wr = sh.rd = 0;
   sh.qHead = sh.qCount = 0;
   sh.netFinished = false;
   sh.netError = PE_NONE;
   return sh.gen;
 }
 
 static uint32_t playerStart(Clip c, bool continuous) {
   playErrUntil = 0;
   lockSh();
   uint32_t g = resetSessionLocked();
   sh.first = c;
   sh.continuous = continuous;
   sh.active = true;
   sh.st = Status{g, PS_BUFFERING, PE_NONE, c, 0.0f, 0, 0};
   unlockSh();
   return g;
 }
 
 static void playerStop() {
   lockSh();
   uint32_t g = resetSessionLocked();
   sh.active = false;
   sh.st = Status{g, PS_IDLE, PE_NONE, sh.first, 0.0f, 0, 0};
   unlockSh();
 }
 
 static void playerPause(bool p) { lockSh(); sh.paused = p; unlockSh(); }
 static void playerVolume(float v) { lockSh(); sh.volume = v; unlockSh(); }
 static Status playerStatus() { lockSh(); Status s = sh.st; unlockSh(); return s; }
 
 static bool stale(uint32_t gen) { lockSh(); bool s = (gen != sh.gen); unlockSh(); return s; }
 static bool helloRunning = false;   // a check-in gives way to the player
 static bool docNetBusy = false;     // authenticated content GET (Azkar etc.) — do not treat as AI hello
 static bool aiStale(uint32_t gen) {
   lockSh();
   // A background check-in gives way to play / list requests. A list request never aborts itself.
   bool s = (gen != sh.ai.gen) || (helloRunning && !docNetBusy && (sh.active || sh.docWant));
   unlockSh();
   return s;
 }
 
 static void aiSetOpen(bool open) {
   lockSh();
   sh.ai.open = open;
   sh.ai.gen++;
   sh.ai.phase = AI_IDLE;
   sh.ai.micReady = false;
   unlockSh();
 }
 
 // KEY5 pressed on the AI page. Cancels in-flight ask so a new question can start.
 static bool aiTalk() {
   lockSh();
   AiShared& a = sh.ai;
   if (!a.open || a.recReady) { unlockSh(); return false; }
   // Invalidate network/audio waiters (thinking / speaking) without holding lock long.
   a.gen++;
   a.busy = false;
   a.recReady = false;
   a.phase = AI_RECORDING;
   a.level = 0;
   a.recMs = 0;
   unlockSh();
   return true;
 }
 
 static void aiFail(uint32_t gen, const char* msg) {
   lockSh();
   if (gen == sh.ai.gen) {
     sh.ai.phase = AI_ERROR;
     snprintf(sh.ai.error, sizeof(sh.ai.error), "%s", msg);
   }
   unlockSh();
 }
 
 // =====================================================================
 //                 RECORDING STORE + SMALL FLAC ENCODER
 //   Lossless FLAC (14-bit, 16 kHz mono) roughly halves the memory needed.
 // =====================================================================
 static void recFree() {
   for (int i = 0; i < rec.segs; i++) free(rec.seg[i]);
   rec.segs = 0;
   rec.len = 0;
   rec.samples = 0;
 }
 
 static bool recAppend(const uint8_t* d, size_t n) {
   while (n > 0) {
     uint8_t* dst;
     size_t room;
     if (rec.len < RING_SIZE) {
       dst = ringBuf + rec.len;
       room = RING_SIZE - rec.len;
     } else {
       size_t off = rec.len - RING_SIZE;
       int i = (int)(off / REC_SEG);
       if (i >= rec.segs) {
         if (i >= REC_SEGS || ESP.getFreeHeap() < REC_HEAP_KEEP + REC_SEG) return false;
         uint8_t* p = (uint8_t*)malloc(REC_SEG);
         if (!p) return false;
         rec.seg[rec.segs++] = p;
       }
       dst = rec.seg[i] + off % REC_SEG;
       room = REC_SEG - off % REC_SEG;
     }
     size_t k = n < room ? n : room;
     memcpy(dst, d, k);
     rec.len += k;
     d += k;
     n -= k;
   }
   return true;
 }
  
 // One work area for two jobs that never run together (both in the audio task):
 // the FLAC encoder (mic mode) and the MP3 decoder output (playback).
 static int32_t workBuf[1152];
 
 static void putBits(BitWriter& w, uint32_t v, int count) {   // count <= 24
   w.acc = (w.acc << count) | (v & ((1UL << count) - 1));
   w.bits += count;
   while (w.bits >= 8) { w.bits -= 8; w.p[w.n++] = (uint8_t)(w.acc >> w.bits); }
 }
 
 static uint16_t flacCrc(const uint8_t* d, size_t n, uint16_t poly, int width) {
   uint16_t c = 0, top = (uint16_t)(1U << (width - 1)), mask = (uint16_t)((1UL << width) - 1);
   while (n--) {
     c ^= (uint16_t)(*d++) << (width - 8);
     for (int i = 0; i < 8; i++) c = (uint16_t)(((c & top) ? (c << 1) ^ poly : (c << 1)) & mask);
   }
   return c;
 }
 
 // 42-byte stream header
 static void flacHeader(uint8_t* h, uint32_t totalSamples) {
   memset(h, 0, 42);
   memcpy(h, "fLaC", 4);
   h[4] = 0x80; h[7] = 34;                            // last block: STREAMINFO
   h[8] = FLAC_BLOCK >> 8; h[10] = FLAC_BLOCK >> 8;   // min / max block size
   BitWriter w = {h + 18, 0, 0, 0};
   putBits(w, MIC_RATE, 20);
   putBits(w, 0, 3);                                  // 1 channel
   putBits(w, 15, 5);                                 // 16 bits
   putBits(w, 0, 4);
   putBits(w, totalSamples >> 16, 16);
   putBits(w, totalSamples & 0xFFFF, 16);
 }
 
 // Encode one block of FLAC_BLOCK samples. Returns bytes written (< 2 KB).
 static size_t flacFrame(const int16_t* in, uint32_t frameNo, uint8_t* out) {
    int32_t* r = workBuf;
   BitWriter w = {out, 0, 0, 0};
   putBits(w, 0xFFF8, 16);
   putBits(w, 0xA, 4);                 // 1024 samples
   putBits(w, 0x5, 4);                 // 16 kHz
   putBits(w, 0x08, 8);                // mono, 16 bit
   if (frameNo < 128) putBits(w, frameNo, 8);
   else { putBits(w, 0xC0 | (frameNo >> 6), 8); putBits(w, 0x80 | (frameNo & 63), 8); }
   putBits(w, flacCrc(out, w.n, 0x07, 8), 8);
 
   // fixed predictor, order 2: residual of the 14-bit signal
   uint32_t k[8];
   uint64_t cost = 0;
   const int part = FLAC_BLOCK / 8;
   for (size_t i = 2; i < FLAC_BLOCK; i++)
     r[i] = (in[i] >> 2) - 2 * (in[i - 1] >> 2) + (in[i - 2] >> 2);
   for (int p = 0; p < 8; p++) {
     int first = p ? p * part : 2, last = (p + 1) * part;
     uint32_t sum = 0;
     for (int i = first; i < last; i++) sum += r[i] < 0 ? (uint32_t)(-r[i]) * 2 - 1 : (uint32_t)r[i] * 2;
     uint32_t mean = sum / (last - first);
     k[p] = 0;
     while (k[p] < 14 && (2UL << k[p]) <= mean) k[p]++;
     cost += 4 + (uint64_t)(last - first) * (k[p] + 1) + (sum >> k[p]);
   }
 
   if (cost < (uint64_t)FLAC_BLOCK * 14 - 64) {
     putBits(w, 0x15, 8);              // FIXED order 2, has wasted bits
     putBits(w, 1, 2);                 // 2 wasted bits
     putBits(w, in[0] >> 2, 14);
     putBits(w, in[1] >> 2, 14);
     putBits(w, 0, 2);                 // Rice coding
     putBits(w, 3, 4);                 // 8 partitions
     for (int p = 0; p < 8; p++) {
       int first = p ? p * part : 2, last = (p + 1) * part;
       putBits(w, k[p], 4);
       for (int i = first; i < last; i++) {
         uint32_t u = r[i] < 0 ? (uint32_t)(-r[i]) * 2 - 1 : (uint32_t)r[i] * 2;
         uint32_t q = u >> k[p];
         while (q >= 16) { putBits(w, 0, 16); q -= 16; }
         putBits(w, 1, q + 1);
         if (k[p]) putBits(w, u, k[p]);
       }
     }
   } else {                            // very loud noise: store as-is
     putBits(w, 0x03, 8);              // VERBATIM, has wasted bits
     putBits(w, 1, 2);
     for (size_t i = 0; i < FLAC_BLOCK; i++) putBits(w, in[i] >> 2, 14);
   }
   if (w.bits) putBits(w, 0, 8 - w.bits);
   uint16_t crc = flacCrc(out, w.n, 0x8005, 16);
   putBits(w, crc, 16);
   return w.n;
 }
 
 // =====================================================================
 //                    NETWORK TASK (HTTPS -> ring buffer)
 // =====================================================================
 static const char* const HOST = "everyayah.com";
 static WiFiClientSecure client;
 static WiFiClientSecure aiClient;        // our backend (certificate verified)
  static bool tlsHeapOk();                 // >= TLS_HEAP_MIN free (stops idle TLS)
  static void logTlsFail(const char* host, WiFiClientSecure& cl);
 
 // Reserve a slot for a new clip. Waits while all slots are full.
 static bool openClip(uint32_t gen, const Clip& c, uint32_t len) {
   for (;;) {
     lockSh();
     if (gen != sh.gen) { unlockSh(); return false; }
     if (sh.qCount < CLIP_SLOTS) {
       ClipEntry& e = sh.q[(sh.qHead + sh.qCount) % CLIP_SLOTS];
       e = ClipEntry{c, sh.wr, sh.wr, len, false};
       sh.qCount++;
       unlockSh();
       return true;
     }
     unlockSh();
     vTaskDelay(pdMS_TO_TICKS(20));
   }
 }
 
 static void closeClip(uint32_t gen) {
   lockSh();
   if (gen == sh.gen && sh.qCount > 0) {
     ClipEntry& e = sh.q[(sh.qHead + sh.qCount - 1) % CLIP_SLOTS];
     if (!e.done) {
       e.done = true;
       e.end = sh.wr;
       e.len = e.end - e.start;
     }
   }
   unlockSh();
 }
 
 // Copy into the ring, waiting for space. false = this session was cancelled.
 static bool ringPush(uint32_t gen, const uint8_t* d, size_t n) {
   while (n > 0) {
     lockSh();
     if (gen != sh.gen) { unlockSh(); return false; }
     size_t space = RING_SIZE - (size_t)(sh.wr - sh.rd);
     size_t k = n < space ? n : space;
     if (k > 0) {
       size_t at = sh.wr % RING_SIZE;
       size_t first = (k < RING_SIZE - at) ? k : RING_SIZE - at;
       memcpy(ringBuf + at, d, first);
       memcpy(ringBuf, d + first, k - first);
       sh.wr += k;
       d += k;
       n -= k;
     }
     unlockSh();
     if (n > 0) vTaskDelay(pdMS_TO_TICKS(15));
   }
   return true;
 }
 
 // Remove a leading ID3v2 tag (it can contain bytes that sound like noise).
 static bool feedAudio(uint32_t gen, Download& dl, const uint8_t* d, size_t n) {
   if (!dl.headDone) {
     while (n > 0 && dl.headLen < 10) { dl.head[dl.headLen++] = *d++; n--; }
     if (dl.headLen < 10) return true;
     dl.headDone = true;
     if (!memcmp(dl.head, "ID3", 3)) {
       uint32_t size = ((uint32_t)(dl.head[6] & 0x7F) << 21) | ((uint32_t)(dl.head[7] & 0x7F) << 14) |
                       ((uint32_t)(dl.head[8] & 0x7F) << 7)  |  (uint32_t)(dl.head[9] & 0x7F);
       if (dl.head[5] & 0x10) size += 10;      // footer
       dl.skip = size;
       lockSh();
       if (gen == sh.gen && sh.qCount > 0) {
         ClipEntry& e = sh.q[(sh.qHead + sh.qCount - 1) % CLIP_SLOTS];
         if (e.len > size + 10) e.len -= size + 10;
       }
       unlockSh();
     } else {
       if (!ringPush(gen, dl.head, 10)) return false;
     }
   }
   if (dl.skip > 0) {
     size_t k = n < dl.skip ? n : dl.skip;
     d += k;
     n -= k;
     dl.skip -= k;
   }
   return n == 0 ? true : ringPush(gen, d, n);
 }
 
 // Read one header line (without CR/LF). false = timeout, closed or cancelled.
 static bool readLine(WiFiClientSecure& c_, CancelFn cancelled, uint32_t gen,
                      char* out, size_t outSz, uint32_t timeoutMs) {
   size_t n = 0;
   uint32_t t0 = millis();
   for (;;) {
     if (c_.available() > 0) {
       int c = c_.read();
       if (c < 0) continue;
       if (c == '\n') { out[n] = 0; return true; }
       if (c != '\r' && n + 1 < outSz) out[n++] = (char)c;
     } else {
       if (!c_.connected() || millis() - t0 > timeoutMs || cancelled(gen)) return false;
       vTaskDelay(pdMS_TO_TICKS(5));
     }
   }
 }
 
 static bool headerIs(const char* line, const char* name, const char** value) {
   size_t n = strlen(name);
   if (strncasecmp(line, name, n) != 0 || line[n] != ':') return false;
   const char* v = line + n + 1;
   while (*v == ' ') v++;
   *value = v;
   return true;
 }
  
  static void contentParseUrl(const char* url) {
    // Expect https://host[/base...]
    snprintf(contentHost, sizeof(contentHost), "buxinelectronics-art.github.io");
    snprintf(contentBase, sizeof(contentBase), "/Ruju");
    if (!url || strncmp(url, "https://", 8) != 0) return;
    const char* host = url + 8;
    const char* slash = strchr(host, '/');
    size_t hostLen = slash ? (size_t)(slash - host) : strlen(host);
    if (hostLen == 0 || hostLen >= sizeof(contentHost)) return;
    memcpy(contentHost, host, hostLen);
    contentHost[hostLen] = 0;
    if (slash && slash[1]) {
      snprintf(contentBase, sizeof(contentBase), "%s", slash);
      size_t n = strlen(contentBase);
      while (n > 1 && contentBase[n - 1] == '/') contentBase[--n] = 0;
    } else {
      contentBase[0] = 0;
    }
  }
  
  static bool docStale(uint32_t gen) {
    lockSh(); bool s = (gen != sh.docGen) || sh.ai.open || sh.active; unlockSh();
    return s;
  }
  
  static void docRequest(const char* relPath) {
    lockSh();
    sh.docGen++;
    snprintf(sh.docReq, sizeof(sh.docReq), "%s", relPath);
    sh.docWant = true;
    sh.docDone = false;
    sh.docOk = false;
    sh.docAuth = false;
    sh.docErr = DOC_BAD;
    sh.docBuf[0] = 0;
    unlockSh();
  }
  
  // [FIX-9.2.1] Azkar/Hadith/QA/Dua/Names lists come from GitHub Pages (docAuth=false).
  // Render is only for hello/settings/Pro refresh/AI — never for free or Pro audio lists.
  static void azkarDocRequest(const char* suffix) {
    lockSh();
    sh.docGen++;
    snprintf(sh.docReq, sizeof(sh.docReq), "azkar/%s", suffix);
    sh.docWant = true;
    sh.docDone = false;
    sh.docOk = false;
    sh.docAuth = false;
    sh.docErr = DOC_BAD;
    sh.docBuf[0] = 0;
    unlockSh();
  }
 
  static void proDocRequest(const char* kindAndItem) {
    // Kept name for callers; always public Pages path (Pro gated in UI before call).
    docRequest(kindAndItem);
  }
 
  static void deviceApiDocRequest(const char* apiSuffix) {
    // Legacy name: map device API paths onto Pages JSON files.
    lockSh();
    sh.docGen++;
    if (!strncmp(apiSuffix, "dua/", 4))
      snprintf(sh.docReq, sizeof(sh.docReq), "dua/%s.json", apiSuffix + 4);
    else if (!strcmp(apiSuffix, "dua/index"))
      snprintf(sh.docReq, sizeof(sh.docReq), "dua/index.json");
    else if (!strncmp(apiSuffix, "names99/", 8))
      snprintf(sh.docReq, sizeof(sh.docReq), "names99/%s.json", apiSuffix + 8);
    else if (!strcmp(apiSuffix, "names99/index"))
      snprintf(sh.docReq, sizeof(sh.docReq), "names99/index.json");
    else if (!strncmp(apiSuffix, "content/ayah/", 13))
      snprintf(sh.docReq, sizeof(sh.docReq), "ayah/%s.json", apiSuffix + 13);
    else
      snprintf(sh.docReq, sizeof(sh.docReq), "%s", apiSuffix);
    sh.docWant = true;
    sh.docDone = false;
    sh.docOk = false;
    sh.docAuth = false;
    sh.docErr = DOC_BAD;
    sh.docBuf[0] = 0;
    unlockSh();
  }
  
  static void docCancel() {
    lockSh();
    sh.docGen++;
    sh.docWant = false;
    sh.docDone = false;
    unlockSh();
  }
  
  // Forward decls used by authenticated doc fetch
  static bool aiGetRequest(uint32_t gen, const char* path);
  static int  aiReadReply(uint32_t gen);
  static bool tlsHeapOk();
  static char aiBody[4096];                 // reply from the server (also used by Pro content GET)
  
  // Fetch a small JSON/text file from the content host (or Pro backend) into sh.docBuf.
  static void docFetchOnce(uint32_t gen) {
    if (WiFi.status() != WL_CONNECTED) {
      lockSh();
      if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_WIFI; sh.docWant = false; }
      unlockSh();
      return;
    }
    char reqPath[96], rel[72];
    bool auth = false;
    lockSh();
    snprintf(rel, sizeof(rel), "%s", sh.docReq);
    auth = sh.docAuth;
    unlockSh();
  
   aiClient.stop();                            // one secure link at a time
   // ---- Pro content via backend (Bearer + X-Product-ID) ----
   if (auth) {
      client.stop();
      if (!tlsHeapOk()) {
        lockSh();
        if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_LOWMEM; sh.docWant = false; }
        unlockSh();
        return;
      }
      char api[120];
      if (strncmp(rel, "@api/", 5) == 0)
        snprintf(api, sizeof(api), "/api/device/%s", rel + 5);
      else if (strncmp(rel, "azkar/", 6) == 0)
        snprintf(api, sizeof(api), "/api/device/%s", rel);
      else
        snprintf(api, sizeof(api), "/api/device/content/%s", rel);
      lockSh(); uint32_t agen = sh.ai.gen; unlockSh();
      helloRunning = true;
      docNetBusy = true;
      int code = aiGetRequest(agen, api) ? aiReadReply(agen) : 0;
      docNetBusy = false;
      helloRunning = false;
      size_t got = 0;
      if (code == 200) {
        got = strlen(aiBody);
        if (got >= sizeof(sh.docBuf)) got = sizeof(sh.docBuf) - 1;
        lockSh();
        if (gen == sh.docGen) {
          memcpy(sh.docBuf, aiBody, got);
          sh.docBuf[got] = 0;
        }
        unlockSh();
      }
      aiClient.stop();
 #if DOC_HEAP_LOG
      {
        char preview[84];
        size_t pn = got < 80 ? got : 80;
        if (code == 200 && got > 0) {
          memcpy(preview, aiBody, pn);
          preview[pn] = 0;
        } else preview[0] = 0;
        LOGF("doc GET %s code=%d len=%u heap=%u maxblk=%u min=%u body=%.80s\n",
             api, code, (unsigned)got, (unsigned)ESP.getFreeHeap(),
             (unsigned)ESP.getMaxAllocHeap(), (unsigned)heapMinEver, preview);
      }
 #endif
      lockSh();
      if (gen == sh.docGen) {
        sh.docDone = true;
        sh.docWant = false;
        if (code == 402) { sh.docOk = false; sh.docErr = DOC_PRO; }
        else if (code == 404) { sh.docOk = false; sh.docErr = DOC_NOCONTENT; }
        else if (code == 0 && netFailReason == 1) { sh.docOk = false; sh.docErr = DOC_LOWMEM; }
        else if (code == 0 && WiFi.status() != WL_CONNECTED) { sh.docOk = false; sh.docErr = DOC_WIFI; }
        else if (code != 200 || got == 0) { sh.docOk = false; sh.docErr = DOC_SERVER; }
        else { sh.docOk = true; sh.docErr = DOC_OK; }
      }
      unlockSh();
      return;
    }
  
    if (contentBase[0]) snprintf(reqPath, sizeof(reqPath), "%s/%s", contentBase, rel);
    else snprintf(reqPath, sizeof(reqPath), "/%s", rel);
  
    client.stop();
    if (!tlsHeapOk()) {
      lockSh();
      if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_LOWMEM; sh.docWant = false; }
      unlockSh();
      return;
    }
    client.useBuiltinCACertBundle();
    client.setHandshakeTimeout(12);
    LOGF("TLS connect host=%s free=%u maxblk=%u path=%.40s\n", contentHost,
         (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap(), reqPath);
    if (!client.connect(contentHost, 443, 8000)) {
      logTlsFail(contentHost, client);
      uint8_t derr = (WiFi.status() != WL_CONNECTED) ? DOC_WIFI
                   : (netFailReason == 1 ? DOC_LOWMEM : DOC_SERVER);
      lockSh();
      if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = derr; sh.docWant = false; }
      unlockSh();
      return;
    }
    char req[280];
    int n = snprintf(req, sizeof(req),
                     "GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: QuranPlayer/" FW_VERSION "\r\n"
                     "Accept: */*\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n",
                     reqPath, contentHost);
    // [FIX-A5] every exit path must set docDone/docOk/docErr (else UI retries forever)
    if (client.write((const uint8_t*)req, n) != (size_t)n) {
      client.stop();
      lockSh();
      if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_SERVER; sh.docWant = false; }
      unlockSh();
      return;
    }
  
    char line[200];
    if (!readLine(client, docStale, gen, line, sizeof(line), STALL_MS)) {
      client.stop();
      if (docStale(gen)) return;
      lockSh();
      if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_SERVER; sh.docWant = false; }
      unlockSh();
      return;
    }
    const char* sp = strchr(line, ' ');
    int code = sp ? atoi(sp + 1) : 0;
    long contentLen = -1;
    for (;;) {
      if (!readLine(client, docStale, gen, line, sizeof(line), STALL_MS)) {
        client.stop();
        if (docStale(gen)) return;
        lockSh();
        if (gen == sh.docGen) { sh.docDone = true; sh.docOk = false; sh.docErr = DOC_SERVER; sh.docWant = false; }
        unlockSh();
        return;
      }
      if (!line[0]) break;
      const char* v;
      if (headerIs(line, "Content-Length", &v)) contentLen = atol(v);
    }
    size_t got = 0;
    uint32_t last = millis();
    while (contentLen < 0 || (long)got < contentLen) {
      if (docStale(gen)) { client.stop(); return; }
      int avail = client.available();
      if (avail <= 0) {
        if (!client.connected()) break;
        if (millis() - last > STALL_MS) break;
        vTaskDelay(pdMS_TO_TICKS(5));
        continue;
      }
      uint8_t tmp[256];
      size_t want = (size_t)avail < sizeof(tmp) ? (size_t)avail : sizeof(tmp);
      if (contentLen >= 0 && (long)(got + want) > contentLen) want = (size_t)(contentLen - (long)got);
      int r = client.read(tmp, want);
      if (r <= 0) { vTaskDelay(pdMS_TO_TICKS(2)); continue; }
      lockSh();
      if (gen == sh.docGen) {
        size_t room = sizeof(sh.docBuf) - 1 - got;
        size_t k = (size_t)r < room ? (size_t)r : room;
        memcpy(sh.docBuf + got, tmp, k);
        got += k;
        sh.docBuf[got] = 0;
      }
      unlockSh();
      last = millis();
      if (got >= sizeof(sh.docBuf) - 1) break;
    }
    client.stop();
    lockSh();
    if (gen == sh.docGen) {
      sh.docDone = true;
      sh.docWant = false;
      if (code == 404) { sh.docOk = false; sh.docErr = DOC_NOCONTENT; }
      else if (code != 200 || got == 0) { sh.docOk = false; sh.docErr = DOC_SERVER; }
      else { sh.docOk = true; sh.docErr = DOC_OK; }
    }
    unlockSh();
  }
  
  // Parse https://host/path into host + path (path includes query).
  static bool parseHttpsUrl(const char* url, char* host, size_t hostSz, char* path, size_t pathSz) {
    if (!url || strncmp(url, "https://", 8) != 0) return false;
    const char* h = url + 8;
    const char* slash = strchr(h, '/');
    size_t hl = slash ? (size_t)(slash - h) : strlen(h);
    if (hl == 0 || hl >= hostSz) return false;
    memcpy(host, h, hl);
    host[hl] = 0;
    // strip optional :443
    char* colon = strchr(host, ':');
    if (colon) {
      if (strcmp(colon, ":443") != 0) return false;
      *colon = 0;
    }
    if (slash) snprintf(path, pathSz, "%s", slash);
    else snprintf(path, pathSz, "/");
    return host[0] != 0 && path[0] == '/';
  }
 
 // One HTTP request for the rest of the file. Keeps the TLS connection alive.
  // Content clips may be a relative Pages path or a full https:// URL (any host).
  // Never sends the device token to a content host. Follows up to 3 redirects.
 static FetchResult fetchOnce(uint32_t gen, const Clip& c, Download& dl) {
   const bool voice = (c.surah == 0);          // AI answer from our backend
    const bool content = (c.surah == CONTENT_SURAH);
    char target[256] = "";
    if (content) {
      lockSh();
      snprintf(target, sizeof(target), "%s", sh.contentPath);
      unlockSh();
      if (target[0] == '/' && strncmp(target, "//", 2) != 0 && LittleFS.exists(target)) {
        File lf = LittleFS.open(target, "r");
        if (!lf) return FR_NOTFOUND;
        uint32_t fsz = (uint32_t)lf.size();
        if (fsz == 0 || fsz > SALAWAT_MAX_BYTES) { lf.close(); return FR_NOTFOUND; }
        if (!dl.opened) {
          if (!openClip(gen, c, fsz)) { lf.close(); return FR_ABORT; }
          dl.opened = true;
          dl.fileSize = fsz;
        }
        static uint8_t lfbuf[512];
        while (lf.available()) {
          if (stale(gen)) { lf.close(); return FR_ABORT; }
          size_t n = lf.read(lfbuf, sizeof(lfbuf));
          if (n == 0) break;
          dl.received += n;
          if (!feedAudio(gen, dl, lfbuf, n)) { lf.close(); return FR_ABORT; }
          vTaskDelay(1);
        }
        lf.close();
        return FR_OK;
      }
    }
    const bool backendContent = content && (strncmp(target, "/api/", 5) == 0);
    // One TLS session: backend traffic shares aiClient; Pages/Quran use client.
    WiFiClientSecure& cl = (voice || backendContent) ? aiClient : client;
  
    char hostBuf[96];
   char path[320];
   char auth[200] = "";
    bool absContent = false;
  
   if (voice) {
      snprintf(hostBuf, sizeof(hostBuf), "%s", BACKEND_HOST);
     lockSh();
     snprintf(path, sizeof(path), "/api/device/audio/%s", sh.voiceId);
     unlockSh();
     snprintf(auth, sizeof(auth), "Authorization: Bearer %s\r\nX-Product-ID: %s\r\n", DEVICE_TOKEN, PRODUCT_ID);
    } else if (content) {
      if (backendContent) {
        // Pro Hadith/Q&A MP3 on our backend (same auth as voice)
        client.stop();
        snprintf(hostBuf, sizeof(hostBuf), "%s", BACKEND_HOST);
        snprintf(path, sizeof(path), "%s", target);
        snprintf(auth, sizeof(auth), "Authorization: Bearer %s\r\nX-Product-ID: %s\r\n",
                 DEVICE_TOKEN, PRODUCT_ID);
      } else if (strncmp(target, "https://", 8) == 0) {
        absContent = true;
        if (!parseHttpsUrl(target, hostBuf, sizeof(hostBuf), path, sizeof(path)))
          return FR_NOTFOUND;
        if (strcmp(hostBuf, BACKEND_HOST) == 0)
          snprintf(auth, sizeof(auth), "Authorization: Bearer %s\r\nX-Product-ID: %s\r\n",
                   DEVICE_TOKEN, PRODUCT_ID);
   } else {
        snprintf(hostBuf, sizeof(hostBuf), "%s", contentHost);
        if (contentBase[0])
          snprintf(path, sizeof(path), "%s/%s", contentBase, target);
        else
          snprintf(path, sizeof(path), "/%s", target);
      }
    } else {
      snprintf(hostBuf, sizeof(hostBuf), "%s", HOST);
     snprintf(path, sizeof(path), "/data/%s/%03u%03u.mp3",
              RECITERS[c.reciter].ayahFolder, (unsigned)c.surah, (unsigned)c.ayah);
   }
  
    int redirects = 0;
    int code = 0;
    bool keep = true;
    bool chunked = false;
    long contentLen = -1;
    long rangeTotal = -1;
   char line[360];                            // redirect links can be long
  
    for (;;) {
      if (stale(gen)) return FR_ABORT;
      bool needNew = !cl.connected();
      // Absolute content URLs may change host after redirects — always reconnect then.
      if (absContent) needNew = true;
      if (needNew) {
        cl.stop();
        if (&cl == &client) aiClient.stop(); else client.stop();   // one secure link at a time
        lastNetFree = ESP.getFreeHeap();
        if (!tlsHeapOk()) { lastNetFail = PE_LOWMEM; return FR_RETRY; }
        lastNetFree = ESP.getFreeHeap();
       if (voice || content || backendContent) {
         if (auth[0]) cl.setCACert(nullptr);      // token requests are always verified
         cl.useBuiltinCACertBundle();
       } else cl.setInsecure();
        cl.setHandshakeTimeout(12);
        LOGF("TLS connect host=%s free=%u maxblk=%u\n", hostBuf,
             (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap());
        if (!cl.connect(hostBuf, 443, 8000)) {
          logTlsFail(hostBuf, cl);
          char e[8] = "";
          lastNetCode = cl.lastError(e, sizeof(e));
          lastNetFail = (lastNetFree < 45000) ? PE_LOWMEM : PE_SERVER;
          cl.stop();
          return FR_RETRY;                       // try again before giving up
        }
        lastNetFail = PE_NONE;
      }
      if (stale(gen)) return FR_ABORT;
  
     char req[660];
      // Content hosts never receive the device token (auth is empty unless voice).
   int n = snprintf(req, sizeof(req),
                    "GET %s HTTP/1.1\r\nHost: %s\r\n%s"
                       "User-Agent: QuranPlayer/7\r\nAccept: */*\r\nAccept-Encoding: identity\r\n"
                    "Connection: keep-alive\r\n",
                       path, hostBuf, auth);
   if (n < 0 || n >= (int)sizeof(req) - 48) { cl.stop(); return FR_NOTFOUND; }   // link too long
   if (dl.received > 0)
     n += snprintf(req + n, sizeof(req) - n, "Range: bytes=%lu-\r\n", (unsigned long)dl.received);
   n += snprintf(req + n, sizeof(req) - n, "\r\n");
   if (cl.write((const uint8_t*)req, n) != (size_t)n) { cl.stop(); return FR_RETRY; }
 
   if (!readLine(cl, stale, gen, line, sizeof(line), STALL_MS)) { cl.stop(); return stale(gen) ? FR_ABORT : FR_RETRY; }
   const char* sp = strchr(line, ' ');
      code = sp ? atoi(sp + 1) : 0;
      keep = (strncmp(line, "HTTP/1.1", 8) == 0);
      chunked = false;
      contentLen = -1;
      rangeTotal = -1;
     char location[320] = "";
   for (;;) {
     if (!readLine(cl, stale, gen, line, sizeof(line), STALL_MS)) { cl.stop(); return stale(gen) ? FR_ABORT : FR_RETRY; }
     if (!line[0]) break;
     const char* v;
     if (headerIs(line, "Content-Length", &v)) contentLen = atol(v);
     else if (headerIs(line, "Content-Range", &v)) { const char* s = strchr(v, '/'); if (s) rangeTotal = atol(s + 1); }
     else if (headerIs(line, "Transfer-Encoding", &v)) chunked = (strncasecmp(v, "chunked", 7) == 0);
     else if (headerIs(line, "Connection", &v)) keep = (strncasecmp(v, "close", 5) != 0);
        else if (headerIs(line, "Location", &v)) {
          while (*v == ' ') v++;
         snprintf(location, sizeof(location), "%.318s", v);
        }
      }
  
      if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
        cl.stop();
        if (++redirects > 5) { LOGF("too many redirects\n"); return FR_RETRY; }
        if (!location[0]) return FR_RETRY;
        if (location[0] == '/') {
          // same host, new path
          snprintf(path, sizeof(path), "%s", location);
          absContent = content;
          continue;
        }
        if (strncmp(location, "https://", 8) != 0) return FR_RETRY;
       if (!parseHttpsUrl(location, hostBuf, sizeof(hostBuf), path, sizeof(path))) return FR_RETRY;
       absContent = content;
       if (strcmp(hostBuf, BACKEND_HOST) != 0) auth[0] = 0;   // never send the token elsewhere
        // Do not follow redirects for voice (token must not leak to another host).
        if (voice) return FR_RETRY;
        continue;
      }
      break;
    }
  
   if (code == 404) { cl.stop(); return FR_NOTFOUND; }
   if (code != 200 && code != 206) {
     LOGF("HTTP %d\n", code);
     lastNetCode = code;
     lastNetFail = PE_SERVER;
     cl.stop();
     return FR_RETRY;
   }
 
   uint32_t skipOld = 0;                       // server ignored Range: discard what we have
   if (code == 200) {
     skipOld = dl.received;
     if (contentLen > 0) dl.fileSize = (uint32_t)contentLen;
   } else if (rangeTotal > 0) {
     dl.fileSize = (uint32_t)rangeTotal;
   }
 
   if (!dl.opened) {
     if (!openClip(gen, c, dl.fileSize)) { cl.stop(); return FR_ABORT; }
     dl.opened = true;
   }
 
   // ---- body ----
   static uint8_t buf[1024];
   long bodyLeft = chunked ? -1 : contentLen;  // -1 = until close
   long chunkLeft = 0;
   uint32_t lastData = millis();
   bool complete = false;
 
   while (!complete) {
     if (stale(gen)) { cl.stop(); return FR_ABORT; }
 
     if (chunked && chunkLeft == 0) {
       if (!readLine(cl, stale, gen, line, sizeof(line), STALL_MS)) break;
       if (!line[0]) continue;                 // CRLF after the previous chunk
       chunkLeft = strtol(line, nullptr, 16);
       if (chunkLeft <= 0) {                   // last chunk
         while (readLine(cl, stale, gen, line, sizeof(line), STALL_MS) && line[0]) {}
         complete = true;
       }
       continue;
     }
     if (!chunked && bodyLeft == 0) { complete = true; continue; }
 
     int avail = cl.available();
     if (avail <= 0) {
       if (!cl.connected()) {
         if (!chunked && contentLen < 0) complete = true;   // close marks the end
         break;
       }
       if (millis() - lastData > STALL_MS) break;
       vTaskDelay(pdMS_TO_TICKS(5));
       continue;
     }
     size_t want = (size_t)avail < sizeof(buf) ? (size_t)avail : sizeof(buf);
     if (chunked && (long)want > chunkLeft) want = (size_t)chunkLeft;
     if (!chunked && bodyLeft > 0 && (long)want > bodyLeft) want = (size_t)bodyLeft;
     int got = cl.read(buf, want);
     if (got <= 0) { vTaskDelay(pdMS_TO_TICKS(2)); if (millis() - lastData > STALL_MS) break; continue; }
     if (chunked) chunkLeft -= got;
     else if (bodyLeft > 0) bodyLeft -= got;
 
     const uint8_t* p = buf;
     size_t m = (size_t)got;
     if (skipOld > 0) {
       size_t k = m < skipOld ? m : skipOld;
       p += k; m -= k; skipOld -= k;
     }
     if (m > 0) {
       dl.received += m;
       if (!feedAudio(gen, dl, p, m)) { cl.stop(); return FR_ABORT; }
     }
     lastData = millis();                      // after push: a full buffer is not a stall
     vTaskDelay(1);
   }
 
   if (!complete || !keep) cl.stop();
   return complete ? FR_OK : FR_RETRY;
 }
 
 // Download one ayah completely, resuming after drops. Returns PE_NONE on success.
 static PError fetchClip(uint32_t gen, const Clip& c, bool& aborted) {
   Download dl;
   int fails = 0;
   lastNetFail = PE_NONE;
   lastNetCode = 0;
   lastNetFree = ESP.getFreeHeap();
   aborted = false;
   for (;;) {
     uint32_t t0 = millis();
     while (WiFi.status() != WL_CONNECTED) {
       if (stale(gen)) { aborted = true; return PE_NONE; }
       if (millis() - t0 > WIFI_WAIT_MS) { client.stop(); aiClient.stop(); closeClip(gen); return PE_WIFI; }
       if (millis() - t0 > WIFI_WAIT_MS / 2) {
         static uint32_t lastKick = 0;
         if (millis() - lastKick > WIFI_WAIT_MS) { lastKick = millis(); WiFi.reconnect(); }
       }
       vTaskDelay(pdMS_TO_TICKS(100));
     }
 
      WiFiClientSecure& cl = (c.surah == 0) ? aiClient : client;
     bool reused = cl.connected();
     uint32_t before = dl.received;
     FetchResult r = fetchOnce(gen, c, dl);
 
     if (r == FR_ABORT) { aborted = true; return PE_NONE; }
     if (r == FR_NOTFOUND) { closeClip(gen); return PE_NOTFOUND; }
     if (r == FR_LOWMEM) { closeClip(gen); return PE_LOWMEM; }
     if (r == FR_SERVER) { closeClip(gen); return PE_SERVER; }
     if (r == FR_OK) {
       if (!dl.headDone && dl.headLen > 0 && !ringPush(gen, dl.head, dl.headLen)) { aborted = true; return PE_NONE; }
       closeClip(gen);
       return PE_NONE;
     }
     // FR_RETRY
     if (dl.fileSize > 0 && dl.received >= dl.fileSize) { closeClip(gen); return PE_NONE; }
     if (dl.received > before) fails = 0;            // progress: keep going
     else if (!(reused && fails == 0)) fails++;      // old keep-alive socket: free retry
     else { cl.stop(); fails = 1; continue; }
     if (fails >= MAX_RETRIES) {
       closeClip(gen);
       return lastNetFail ? (PError)lastNetFail : PE_NETWORK;
     }
     for (int i = 0; i < fails * 3; i++) {           // back off, but stay cancellable
       if (stale(gen)) { aborted = true; return PE_NONE; }
       vTaskDelay(pdMS_TO_TICKS(100));
     }
   }
 }
 
 // =====================================================================
 //                  DEEN AI  (runs inside the network task)
 // =====================================================================
  // aiBody declared earlier (Pro content fetch + AI replies)
 
 // ---- UTF-8 -> screen-safe ASCII ----
 static void asciiClean(const char* in, char* out, size_t outSz) {
   static const char* const LATIN1 =       // U+00C0 .. U+00FF
     "AAAAAAACEEEEIIIIDNOOOOOxOUUUUYTsaaaaaaaceeeeiiiidnooooo/ouuuuyty";
   size_t n = 0;
   const uint8_t* p = (const uint8_t*)in;
   while (*p && n + 8 < outSz) {
     uint32_t c = *p++;
     int more = (c >= 0xF0) ? 3 : (c >= 0xE0) ? 2 : (c >= 0xC0) ? 1 : 0;
     if (more) c &= 0x3F >> more;
     while (more-- > 0 && (*p & 0xC0) == 0x80) c = (c << 6) | (*p++ & 0x3F);
 
     char one[2] = {0, 0};
     const char* add = one;
     if (c == '\n' || c == '\t' || c == ' ' || c == 0xA0 || (c >= 0x2000 && c <= 0x200A) || c == 0x202F) {
       one[0] = (c == '\n') ? '\n' : ' ';
       if (n == 0 || out[n - 1] == '\n' || (out[n - 1] == ' ')) continue;
     }
     else if (c == '*' || c == '#' || c == '`') continue;
     else if (c >= 32 && c < 127) one[0] = (char)c;
     else if (c >= 0xC0 && c <= 0xFF) one[0] = LATIN1[c - 0xC0];
     else if (c == 0x2018 || c == 0x2019 || c == 0x02BC || c == 0x02BE || c == 0x02BF) one[0] = '\'';
     else if (c == 0x201C || c == 0x201D) one[0] = '"';
     else if ((c >= 0x2010 && c <= 0x2015) || c == 0x2212 || c == 0x2022) one[0] = '-';
     else if (c == 0x2026) add = "...";
     else if (c == 0xFDFA) add = "(pbuh)";
     else if (c == 0x100 || c == 0x101) one[0] = (c & 1) ? 'a' : 'A';
     else if (c == 0x12A || c == 0x12B) one[0] = (c & 1) ? 'i' : 'I';
     else if (c == 0x16A || c == 0x16B) one[0] = (c & 1) ? 'u' : 'U';
     else if (c == 0x1E0C || c == 0x1E0D) one[0] = (c & 1) ? 'd' : 'D';
     else if (c == 0x1E24 || c == 0x1E25) one[0] = (c & 1) ? 'h' : 'H';
     else if (c == 0x1E62 || c == 0x1E63) one[0] = (c & 1) ? 's' : 'S';
     else if (c == 0x1E6C || c == 0x1E6D) one[0] = (c & 1) ? 't' : 'T';
     else if (c == 0x1E92 || c == 0x1E93) one[0] = (c & 1) ? 'z' : 'Z';
     else continue;                        // Arabic and other scripts are skipped
     while (*add) out[n++] = *add++;
   }
   while (n > 0 && (out[n - 1] == ' ' || out[n - 1] == '\n')) n--;
   out[n] = 0;
 }
 
 // ---- minimal JSON helpers ----
 static int hexVal(char c) {
   if (c >= '0' && c <= '9') return c - '0';
   c |= 32;
   return (c >= 'a' && c <= 'f') ? c - 'a' + 10 : -1;
 }
 static bool hex4(const char* p, uint32_t& v) {
   v = 0;
   for (int i = 0; i < 4; i++) { int h = hexVal(p[i]); if (h < 0) return false; v = v * 16 + h; }
   return true;
 }
 
 // Read the JSON string starting after its opening quote; returns the position after it.
 static const char* jsonString(const char* p, char* out, size_t outSz) {
   size_t n = 0;
   while (*p && *p != '"') {
     uint32_t c = (uint8_t)*p++;
     bool raw = true;
     if (c == '\\' && *p) {
       char e = *p++;
       raw = false;
       if (e == 'n') c = '\n';
       else if (e == 't' || e == 'r' || e == 'b' || e == 'f') c = ' ';
       else if (e == 'u' && hex4(p, c)) {
         p += 4;
         uint32_t lo;
         if (c >= 0xD800 && c <= 0xDBFF && p[0] == '\\' && p[1] == 'u' && hex4(p + 2, lo)) {
           c = 0x10000 + ((c - 0xD800) << 10) + (lo - 0xDC00);
           p += 6;
         }
       } else c = (uint8_t)e;
     }
     if (out && n + 5 < outSz) {
       if (raw || c < 0x80) out[n++] = (char)c;
       else if (c < 0x800) { out[n++] = 0xC0 | (c >> 6); out[n++] = 0x80 | (c & 63); }
       else if (c < 0x10000) { out[n++] = 0xE0 | (c >> 12); out[n++] = 0x80 | ((c >> 6) & 63); out[n++] = 0x80 | (c & 63); }
       else { out[n++] = 0xF0 | (c >> 18); out[n++] = 0x80 | ((c >> 12) & 63); out[n++] = 0x80 | ((c >> 6) & 63); out[n++] = 0x80 | (c & 63); }
     }
   }
   if (out) out[n] = 0;
   return *p == '"' ? p + 1 : p;
 }
 
 // First string value stored under "key" anywhere in the document.
 static bool jsonFind(const char* json, const char* key, char* out, size_t outSz) {
   const char* p = json;
   char name[16];
   while ((p = strchr(p, '"')) != nullptr) {
     p = jsonString(p + 1, name, sizeof(name));
     const char* q = p;
     while (*q == ' ' || *q == '\n' || *q == '\r' || *q == '\t') q++;
     if (*q != ':' || strcmp(name, key) != 0) continue;
     q++;
     while (*q == ' ' || *q == '\n' || *q == '\r' || *q == '\t') q++;
     if (*q != '"') continue;
     jsonString(q + 1, out, outSz);
     return true;
   }
   return false;
 }
 
 // ---- HTTPS to our backend (certificate is verified, the token stays private) ----
 static bool aiSend(uint32_t gen, const void* data, size_t len) {
   const uint8_t* p = (const uint8_t*)data;
   while (len > 0) {
     if (aiStale(gen)) return false;
     size_t k = len < 1024 ? len : 1024;
     if (aiClient.write(p, k) != k) return false;
     p += k;
     len -= k;
   }
   return true;
 }
 
  static bool tlsHeapOk() {
    uint32_t h = ESP.getFreeHeap();
    uint32_t blk = ESP.getMaxAllocHeap();
    if (h < heapMinEver) heapMinEver = h;
    LOGF("TLS check: free=%u maxblk=%u minEver=%u need=%u/%u\n",
         (unsigned)h, (unsigned)blk, (unsigned)heapMinEver,
         (unsigned)TLS_HEAP_MIN, (unsigned)TLS_HEAP_BLOCK_MIN);
    if (h >= TLS_HEAP_MIN && blk >= TLS_HEAP_BLOCK_MIN) return true;
    client.stop();
    aiClient.stop();
    vTaskDelay(pdMS_TO_TICKS(30));
    h = ESP.getFreeHeap();
    blk = ESP.getMaxAllocHeap();
    if (h < heapMinEver) heapMinEver = h;
    LOGF("TLS check retry: free=%u maxblk=%u\n", (unsigned)h, (unsigned)blk);
    if (h >= TLS_HEAP_MIN && blk >= TLS_HEAP_BLOCK_MIN) return true;
    netFailReason = 1;  // Low memory
    LOGF("TLS heap blocked: free=%u maxblk=%u\n", (unsigned)h, (unsigned)blk);
    return false;
  }
 
  static void logTlsFail(const char* host, WiFiClientSecure& cl) {
    char errBuf[96] = "";
    int err = cl.lastError(errBuf, sizeof(errBuf));
    LOGF("TLS fail host=%s free=%u maxblk=%u wifi=%d err=%d %s\n",
         host ? host : "?", (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap(),
         (int)WiFi.status(), err, errBuf);
  }
  
  static bool aiConnect(uint32_t gen) {
    if (!tlsHeapOk()) return false;
    if (aiClient.connected()) return true;
     aiClient.stop();
     aiClient.useBuiltinCACertBundle();
    aiClient.setHandshakeTimeout(20);          // Render free tier can be slow to wake
    LOGF("TLS connect host=%s free=%u maxblk=%u\n", BACKEND_HOST,
         (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap());
    if (!aiClient.connect(BACKEND_HOST, 443, 20000)) {
       logTlsFail(BACKEND_HOST, aiClient);
       if (WiFi.status() != WL_CONNECTED) netFailReason = 2;
       else netFailReason = 3;  // likely cold start / wake
       return false;
     }
    if (aiStale(gen)) { aiClient.stop(); return false; }
    netFailReason = 0;
    return true;
   }
  
  static bool aiOpenRequest(uint32_t gen, const char* path, const char* type, size_t length) {
    if (!aiConnect(gen)) return false;
   char h[480];
   int n = snprintf(h, sizeof(h),
                    "POST %s HTTP/1.1\r\nHost: %s\r\nAuthorization: Bearer %s\r\nX-Product-ID: %s\r\n"
                    "X-Firmware: " FW_VERSION "\r\nAccept-Encoding: identity\r\n"
                    "Content-Type: %s\r\nContent-Length: %u\r\nConnection: keep-alive\r\n\r\n",
                    path, BACKEND_HOST, DEVICE_TOKEN, PRODUCT_ID, type, (unsigned)length);
   return n < (int)sizeof(h) && aiSend(gen, h, n);
 }
  
  // Authenticated GET (Pro status / Pro content). One TLS client at a time.
  static bool aiGetRequest(uint32_t gen, const char* path) {
    if (!aiConnect(gen)) return false;
    char h[400];
    int n = snprintf(h, sizeof(h),
                     "GET %s HTTP/1.1\r\nHost: %s\r\nAuthorization: Bearer %s\r\nX-Product-ID: %s\r\n"
                     "X-Firmware: " FW_VERSION "\r\nAccept: */*\r\nAccept-Encoding: identity\r\n"
                     "Connection: keep-alive\r\n\r\n",
                     path, BACKEND_HOST, DEVICE_TOKEN, PRODUCT_ID);
    return n < (int)sizeof(h) && aiSend(gen, h, n);
  }
 
 // Returns the HTTP status (0 = connection problem). Body goes into aiBody.
 static int aiReadReply(uint32_t gen) {
   char line[200];
   if (!readLine(aiClient, aiStale, gen, line, sizeof(line), AI_REPLY_MS)) return 0;
   const char* sp = strchr(line, ' ');
   int code = sp ? atoi(sp + 1) : 0;
   long length = -1;
   bool chunked = false, keep = true;
   for (;;) {
     if (!readLine(aiClient, aiStale, gen, line, sizeof(line), STALL_MS)) return 0;
     if (!line[0]) break;
     const char* v;
     if (headerIs(line, "Content-Length", &v)) length = atol(v);
     else if (headerIs(line, "Transfer-Encoding", &v)) chunked = (strncasecmp(v, "chunked", 7) == 0);
     else if (headerIs(line, "Connection", &v)) keep = (strncasecmp(v, "close", 5) != 0);
   }
   size_t n = 0;
   long left = chunked ? 0 : length;
   uint32_t last = millis();
   bool complete = false;
   while (!complete) {
     if (aiStale(gen)) return 0;
     if (chunked && left == 0) {
       if (!readLine(aiClient, aiStale, gen, line, sizeof(line), STALL_MS)) break;
       if (!line[0]) continue;
       left = strtol(line, nullptr, 16);
       if (left <= 0) {
         while (readLine(aiClient, aiStale, gen, line, sizeof(line), STALL_MS) && line[0]) {}
         complete = true;
       }
       continue;
     }
     if (!chunked && left == 0) { complete = true; break; }
     int avail = aiClient.available();
     if (avail <= 0) {
       if (!aiClient.connected()) { complete = (!chunked && length < 0); break; }
       if (millis() - last > STALL_MS) break;
       vTaskDelay(pdMS_TO_TICKS(5));
       continue;
     }
     uint8_t tmp[256];
     size_t want = (size_t)avail < sizeof(tmp) ? (size_t)avail : sizeof(tmp);
     if (left > 0 && (long)want > left) want = (size_t)left;
     int got = aiClient.read(tmp, want);
     if (got <= 0) { vTaskDelay(pdMS_TO_TICKS(2)); continue; }
     if (left > 0) left -= got;
     size_t k = (size_t)got < sizeof(aiBody) - 1 - n ? (size_t)got : sizeof(aiBody) - 1 - n;
     memcpy(aiBody + n, tmp, k);
     n += k;
     last = millis();
   }
   aiBody[n] = 0;
   if (!complete || !keep) aiClient.stop();
   return complete ? code : 0;
 }
 
 static void aiHttpError(uint32_t gen, int code) {
   char msg[24];
   LOGF("backend HTTP %d: %.200s\n", code, code ? aiBody : "");
    if (code == 402) {
      // Pro required — UI shows the lock / QR screen
      lockSh();
      if (gen == sh.ai.gen) { sh.ai.phase = AI_IDLE; sh.ai.open = false; }
      unlockSh();
      proPending = PF_AI;
      proRequiredFlag = true;
      return;
    }
   if (code == 0) snprintf(msg, sizeof(msg), "No connection");
    else if (code == 401) snprintf(msg, sizeof(msg), "Bad login");
    else if (code == 503) snprintf(msg, sizeof(msg), "Server busy");
   else if (!jsonFind(aiBody, "error", msg, sizeof(msg))) snprintf(msg, sizeof(msg), "Server error %d", code);
    // Keep on-screen text short for 128px display
    msg[sizeof(msg) - 1] = 0;
    aiFail(gen, msg);
 }
 
 // Upload the recording. Returns the HTTP status, 0 = no reply, -1 = not sent.
 static int aiAskOnce(uint32_t gen) {
   uint8_t fh[42];
   flacHeader(fh, rec.samples);
   if (!aiOpenRequest(gen, "/api/device/ask", "audio/flac", sizeof(fh) + rec.len)) return -1;
   if (!aiSend(gen, fh, sizeof(fh))) return -1;
   size_t sent = rec.len < RING_SIZE ? rec.len : RING_SIZE;
   if (!aiSend(gen, ringBuf, sent)) return -1;
   for (int i = 0; sent < rec.len && i < rec.segs; i++) {
     size_t k = rec.len - sent < REC_SEG ? rec.len - sent : REC_SEG;
     if (!aiSend(gen, rec.seg[i], k)) return -1;
     sent += k;
   }
   return aiReadReply(gen);
 }
 
 static void aiAnswerQuestion(uint32_t gen) {
   uint32_t t0 = millis();
   while (WiFi.status() != WL_CONNECTED) {
     if (aiStale(gen)) return;
     if (millis() - t0 > 8000) { aiFail(gen, "No WiFi"); return; }
     vTaskDelay(pdMS_TO_TICKS(100));
   }
   client.stop();                               // free the player's connection memory
   aiClient.stop();
   lockSh();
   if (gen == sh.ai.gen) { sh.ai.question[0] = 0; sh.ai.phase = AI_THINKING; sh.ai.busy = true; }
   unlockSh();
   vTaskDelay(pdMS_TO_TICKS(10));               // let UI/button task run
 
   int code = aiAskOnce(gen);
   if (aiStale(gen)) { lockSh(); if (gen == sh.ai.gen) sh.ai.busy = false; unlockSh(); return; }
   if (code < 0 && !aiStale(gen)) {             // never reached the server: try once more
     aiClient.stop();
     vTaskDelay(pdMS_TO_TICKS(600));
     code = aiAskOnce(gen);
   }
   if (aiStale(gen)) { lockSh(); if (gen == sh.ai.gen) sh.ai.busy = false; unlockSh(); return; }
   recFree();                                   // the player needs this memory next
   lockSh(); if (gen == sh.ai.gen) sh.ai.busy = false; unlockSh();
   if (code != 200) { aiHttpError(gen, code < 0 ? 0 : code); return; }
 
   struct AiTmp { char raw[1600], question[240], answer[1200]; };
   std::unique_ptr<AiTmp> tmp(new (std::nothrow) AiTmp);
   if (!tmp) { aiFail(gen, "Low memory"); return; }
   char (&raw)[1600] = tmp->raw;
   char (&question)[240] = tmp->question;
   char (&answer)[1200] = tmp->answer;
    char voiceId[24] = "";
   if (!jsonFind(aiBody, "question", raw, sizeof(raw))) raw[0] = 0;
   asciiClean(raw, question, sizeof(question));
   if (!jsonFind(aiBody, "answer", raw, sizeof(raw))) { aiFail(gen, "No answer"); return; }
   asciiClean(raw, answer, sizeof(answer));
   if (!answer[0]) snprintf(answer, sizeof(answer), "(Listen to the answer)");
   jsonFind(aiBody, "audio_id", voiceId, sizeof(voiceId));
 
   lockSh();
   if (gen == sh.ai.gen) {
     // screen: question first, then the answer
     snprintf(sh.ai.answer, sizeof(sh.ai.answer), "Q: %s\n%s", question, answer);
     sh.ai.answerId++;
     sh.ai.phase = AI_ANSWER;
     if (voiceId[0]) {                          // speak it with the normal player
       uint32_t g = resetSessionLocked();
       memcpy(sh.voiceId, voiceId, sizeof(sh.voiceId));
       sh.first = Clip{0, 1, 0};
       sh.continuous = false;
       sh.active = true;
       sh.st = Status{g, PS_BUFFERING, PE_NONE, sh.first, 0.0f, 0, 0};
     }
   }
   unlockSh();
 }
 
 static int jsonInt(const char* json, const char* key, int fallback) {
   const char* p = strstr(json, key);
   if (!p || !(p = strchr(p, ':'))) return fallback;
   return atoi(p + 1);
 }
 
 // [FIX-9.0] After finding "\"id\"", skip to the numeric value ("id":3 → 3, not atoi(":3")==0).
 static int jsonParseIdAt(const char* p) {
   if (!p) return 0;
   const char* k = strstr(p, "\"id\"");
   if (!k) return 0;
   const char* colon = strchr(k + 4, ':');
   if (!colon) return 0;
   return atoi(colon + 1);
 }
 
  // Build POSIX TZ from minutes east of UTC (India +330 → "UTC-5:30"). Never store IANA names.
 static void posixFromUtcOffsetMin(int offMin, char* out, size_t n) {
   if (!out || n < 4) return;
   if (offMin < -14 * 60 || offMin > 14 * 60) offMin = 0;
   if (offMin == 0) { snprintf(out, n, "UTC0"); return; }
   char sign = (offMin >= 0) ? '-' : '+';
   int absm = offMin >= 0 ? offMin : -offMin;
   int h = absm / 60, m = absm % 60;
   if (m) snprintf(out, n, "UTC%c%d:%02d", sign, h, m);
   else snprintf(out, n, "UTC%c%d", sign, h);
 }
 
 static void timeApplyZone();  // defined below
 
 static void timeApplyPhoneClock(long epoch, int utcOffsetMin) {
   // Phone clock at Wi-Fi setup only: save TZ + set clock now. Never restore old pepoch later.
   if (utcOffsetMin >= -14 * 60 && utcOffsetMin <= 14 * 60) {
     posixFromUtcOffsetMin(utcOffsetMin, ds.timezone, sizeof(ds.timezone));
     Preferences p;
     if (p.begin("deen", false)) {
       p.putString("tz", ds.timezone);
       p.putInt("tzoff", utcOffsetMin);
       p.end();
     }
     timeApplyZone();
   }
   if (epoch > 1700000000L) {
     struct timeval tv;
     tv.tv_sec = (time_t)epoch;
     tv.tv_usec = 0;
     settimeofday(&tv, nullptr);
     // Do not persist pepoch as "current time" — NTP keeps accuracy after this.
     Preferences p;
     if (p.begin("deen", false)) {
       p.remove("pepoch");
       p.end();
     }
     timeSynced = timeIsSynced();
     prayerYday = -1;
   }
 }

 static void timeSaveClockPrefs() {
   Preferences p;
   if (!p.begin("deen", false)) return;
   p.putBool("tman", timeManualMode);
   p.putInt("tskew", (int)timeSkewSec);
   p.end();
 }

 static void timeLoadClockPrefs() {
   Preferences p;
   if (!p.begin("deen", true)) return;
   timeManualMode = p.getBool("tman", false);
   timeSkewSec = (int32_t)p.getInt("tskew", 0);
   p.end();
 }

 // Wall clock for display / prayer / Salawat (manual = system + skew).
 static time_t timeWallNow() {
   time_t t = time(nullptr);
   if (t > 1700000000L && timeManualMode) return t + (time_t)timeSkewSec;
   return t;
 }
  
  static float jsonFloat(const char* json, const char* key, float fallback) {
    const char* p = strstr(json, key);
    if (!p || !(p = strchr(p, ':'))) return fallback;
    return (float)atof(p + 1);
  }
  
  static uint8_t methodFromName(const char* s) {
    if (!strcmp(s, "ISNA")) return METH_ISNA;
    if (!strcmp(s, "Egypt")) return METH_EGYPT;
    if (!strcmp(s, "UmmAlQura")) return METH_UMM;
    if (!strcmp(s, "Karachi")) return METH_KARACHI;
    return METH_MWL;
  }
  static uint8_t asrFromName(const char* s) {
    return (!strcmp(s, "Hanafi")) ? (uint8_t)ASR_HANAFI : (uint8_t)ASR_SHAFI;
  }
  static uint8_t highLatFromName(const char* s) {
    if (!strcmp(s, "MidNight")) return HL_MIDNIGHT;
    if (!strcmp(s, "OneSeventh")) return HL_ONESEVENTH;
    if (!strcmp(s, "AngleBased")) return HL_ANGLE;
    return HL_NONE;
  }
  
  static void dsDefaults(DeviceSettings& d) {
    memset(&d, 0, sizeof(d));
    snprintf(d.contentUrl, sizeof(d.contentUrl), "%s", CONTENT_BASE_URL);
    snprintf(d.timezone, sizeof(d.timezone), "GMT0");
    d.lat = 21.4225f;
    d.lon = 39.8262f;
    d.method = METH_MWL;
    d.asr = ASR_SHAFI;
    d.highLat = HL_NONE;
    for (int i = 0; i < 5; i++) d.prayerOn[i] = true;
    d.volume = -1;
    d.reciter = -1;
    d.configVersion = 1;
  }
  
  static void dsLoadPrefs() {
    dsDefaults(ds);
    Preferences p;
    if (!p.begin("deen", true)) return;
    p.getString("url", ds.contentUrl, sizeof(ds.contentUrl));
    p.getString("tz", ds.timezone, sizeof(ds.timezone));
    ds.lat = p.getFloat("lat", ds.lat);
    ds.lon = p.getFloat("lon", ds.lon);
    ds.method = (uint8_t)p.getUChar("method", ds.method);
    ds.asr = (uint8_t)p.getUChar("asr", ds.asr);
    ds.highLat = (uint8_t)p.getUChar("hl", ds.highLat);
    for (int i = 0; i < 6; i++) {
      char k[6]; snprintf(k, sizeof(k), "a%d", i);
      ds.adj[i] = (int8_t)p.getChar(k, 0);
    }
    for (int i = 0; i < 5; i++) {
      char k[6]; snprintf(k, sizeof(k), "p%d", i);
      ds.prayerOn[i] = p.getBool(k, true);
    }
    ds.configVersion = p.getUInt("cfgv", 1);
    p.end();
    if (!ds.contentUrl[0]) snprintf(ds.contentUrl, sizeof(ds.contentUrl), "%s", CONTENT_BASE_URL);
    if (!ds.timezone[0]) snprintf(ds.timezone, sizeof(ds.timezone), "GMT0");
  }
  
  static void dsSavePrefs() {
    Preferences p;
    if (!p.begin("deen", false)) return;
    p.putString("url", ds.contentUrl);
    p.putString("tz", ds.timezone);
    p.putFloat("lat", ds.lat);
    p.putFloat("lon", ds.lon);
    p.putUChar("method", ds.method);
    p.putUChar("asr", ds.asr);
    p.putUChar("hl", ds.highLat);
    for (int i = 0; i < 6; i++) {
      char k[6]; snprintf(k, sizeof(k), "a%d", i);
      p.putChar(k, (int8_t)ds.adj[i]);
    }
    for (int i = 0; i < 5; i++) {
      char k[6]; snprintf(k, sizeof(k), "p%d", i);
      p.putBool(k, ds.prayerOn[i]);
    }
    p.putUInt("cfgv", ds.configVersion);
    p.end();
  }
  
  static void timeApplyZone() {
    setenv("TZ", ds.timezone, 1);
    tzset();
    configTzTime(ds.timezone, "pool.ntp.org", "time.google.com");
  }
  
  static bool timeIsSynced() {
    // Known time = NTP/phone has set a real epoch. Manual skew alone is not enough.
    time_t now = time(nullptr);
    timeSynced = (now > 1700000000L);
    return timeSynced;
  }
  
  // ---- Prayer times (PrayTimes-style, Phase 1: calculate + display only) ----
  static double ptDeg2rad(double d) { return d * M_PI / 180.0; }
  static double ptRad2deg(double r) { return r * 180.0 / M_PI; }
  static double ptFixAngle(double a) {
    a = fmod(a, 360.0);
    if (a < 0) a += 360.0;
    return a;
  }
  static double ptFixHour(double a) {
    a = fmod(a, 24.0);
    if (a < 0) a += 24.0;
    return a;
  }
  static double ptDsin(double d) { return sin(ptDeg2rad(d)); }
  static double ptDcos(double d) { return cos(ptDeg2rad(d)); }
  static double ptDarcsin(double x) { return ptRad2deg(asin(x)); }
  static double ptDarccos(double x) {
    if (x < -1.0) x = -1.0;
    if (x > 1.0) x = 1.0;
    return ptRad2deg(acos(x));
  }
  
  static void ptSun(double jd, double& decl, double& eqt) {
    double d = jd - 2451545.0;
    double g = ptFixAngle(357.529 + 0.98560028 * d);
    double q = ptFixAngle(280.459 + 0.98564736 * d);
    double L = ptFixAngle(q + 1.915 * ptDsin(g) + 0.020 * ptDsin(2 * g));
    double e = 23.439 - 0.00000036 * d;
    decl = ptDarcsin(ptDsin(e) * ptDsin(L));
    double ra = ptRad2deg(atan2(ptDcos(e) * ptDsin(L), ptDcos(L))) / 15.0;
    ra = ptFixHour(ra);
    eqt = q / 15.0 - ra;
  }
  
  static double ptMidDay(double jd, double t) {
    double decl, eqt;
    ptSun(jd + t, decl, eqt);
    return ptFixHour(12.0 - eqt);
  }
  
  static double ptTimeAngle(double jd, double angle, double t, double lat) {
    double decl, eqt;
    ptSun(jd + t, decl, eqt);
    double z = ptFixHour(12.0 - eqt);
    double num = -ptDsin(angle) - ptDsin(decl) * ptDsin(lat);
    double den = ptDcos(decl) * ptDcos(lat);
    if (fabs(den) < 1e-9) return z;
    double c = num / den;
    if (c < -1.0 || c > 1.0) return NAN;
    double v = ptDarccos(c) / 15.0;
    return z + (angle > 90.0 ? -v : v);
  }
  
  static double ptAsr(double jd, double t, double lat, int step) {
    double decl, eqt;
    ptSun(jd + t, decl, eqt);
    double z = ptFixHour(12.0 - eqt);
    double tanArg = 1.0 / ((double)step + tan(ptDeg2rad(fabs(lat - decl))));
    double a = -ptRad2deg(atan(tanArg));
    double num = -ptDsin(a) - ptDsin(decl) * ptDsin(lat);
    double den = ptDcos(decl) * ptDcos(lat);
    if (fabs(den) < 1e-9) return z;
    double c = num / den;
    if (c < -1.0 || c > 1.0) return NAN;
    return z + ptDarccos(c) / 15.0;
  }
  
  static void ptNightPortions(double night, double fajrAngle, double ishaAngle,
                              double& fajrPortion, double& ishaPortion) {
    fajrPortion = night / 2.0;
    ishaPortion = night / 2.0;
    if (ds.highLat == HL_ONESEVENTH) {
      fajrPortion = night / 7.0;
      ishaPortion = night / 7.0;
    } else if (ds.highLat == HL_ANGLE) {
      fajrPortion = night * fajrAngle / 60.0;
      ishaPortion = night * ishaAngle / 60.0;
    }
  }
  
  static int ptHoursToMin(double h) {
    if (isnan(h)) return -1;
    h = ptFixHour(h);
    int m = (int)lround(h * 60.0);
    if (m < 0) m = 0;
    if (m >= 24 * 60) m = 24 * 60 - 1;
    return m;
  }
  
  // ESP32 Arduino struct tm has no tm_gmtoff — derive offset from local vs UTC.
  static double localUtcOffsetHours() {
    time_t now = time(nullptr);
    if (now < 1700000000L) return 0.0;
    struct tm localTm, utcTm;
    localtime_r(&now, &localTm);
    gmtime_r(&now, &utcTm);
    int localSec = localTm.tm_hour * 3600 + localTm.tm_min * 60 + localTm.tm_sec;
    int utcSec = utcTm.tm_hour * 3600 + utcTm.tm_min * 60 + utcTm.tm_sec;
    int diff = localSec - utcSec;
    if (localTm.tm_yday != utcTm.tm_yday || localTm.tm_year != utcTm.tm_year) {
      // Crossed midnight between the two representations.
      if (diff < -12 * 3600) diff += 24 * 3600;
      else if (diff > 12 * 3600) diff -= 24 * 3600;
      else if (localTm.tm_year > utcTm.tm_year ||
               (localTm.tm_year == utcTm.tm_year && localTm.tm_yday > utcTm.tm_yday))
        diff += 24 * 3600;
      else
        diff -= 24 * 3600;
    }
    return diff / 3600.0;
  }
 
  // Fills prayerMin[6] in local wall-clock minutes. Requires a synced clock.
  static void prayerComputeForLocalDay(const struct tm& lt) {
    // [FIX-B5] manual HH:MM from app — identical on Adhan screen and fire times
    if (prayerManualMode) {
      static const int map5[5] = { PT_FAJR, PT_DHUHR, PT_ASR, PT_MAGHRIB, PT_ISHA };
      for (int i = 0; i < PT_COUNT; i++) prayerMin[i] = -1;
      for (int i = 0; i < 5; i++) {
        int m = prayerManualMin[i];
        if (m < 0) m = 0;
        if (m >= 24 * 60) m = 24 * 60 - 1;
        prayerMin[map5[i]] = m;
      }
      // Sunrise: midpoint-ish between Fajr and Dhuhr for display only
      if (prayerMin[PT_FAJR] >= 0 && prayerMin[PT_DHUHR] >= 0)
        prayerMin[PT_SUNRISE] = (prayerMin[PT_FAJR] + prayerMin[PT_DHUHR]) / 2;
      prayerYday = lt.tm_yday;
      return;
    }
    int y = lt.tm_year + 1900, m = lt.tm_mon + 1, day = lt.tm_mday;
    if (m <= 2) { y -= 1; m += 12; }
    double A = floor(y / 100.0);
    double B = 2 - A + floor(A / 4.0);
    double jd = floor(365.25 * (y + 4716)) + floor(30.6001 * (m + 1)) + day + B - 1524.5;
    jd = jd - ds.lon / (15.0 * 24.0);
 
    double tzHours = localUtcOffsetHours();
  
    double fajrA = 18, ishaA = 17;
    bool ishaInterval = false;
    int ishaMinAfter = 0;
    switch (ds.method) {
      case METH_ISNA: fajrA = 15; ishaA = 15; break;
      case METH_EGYPT: fajrA = 19.5; ishaA = 17.5; break;
      case METH_UMM: fajrA = 18.5; ishaInterval = true; ishaMinAfter = 90; break;
      case METH_KARACHI: fajrA = 18; ishaA = 18; break;
      default: fajrA = 18; ishaA = 17; break;
    }
    int asrStep = (ds.asr == ASR_HANAFI) ? 2 : 1;
  
    double t[PT_COUNT] = {5, 6, 12, 13, 18, 18};
    for (int iter = 0; iter < 3; iter++) {
      double p[PT_COUNT];
      for (int i = 0; i < PT_COUNT; i++) p[i] = t[i] / 24.0;
      t[PT_FAJR]    = ptTimeAngle(jd, 180.0 - fajrA, p[PT_FAJR], ds.lat);
      t[PT_SUNRISE] = ptTimeAngle(jd, 180.0 - 0.833, p[PT_SUNRISE], ds.lat);
      t[PT_DHUHR]   = ptMidDay(jd, p[PT_DHUHR]);
      t[PT_ASR]     = ptAsr(jd, p[PT_ASR], ds.lat, asrStep);
      t[PT_MAGHRIB] = ptTimeAngle(jd, 0.833, p[PT_MAGHRIB], ds.lat);
      if (ishaInterval) t[PT_ISHA] = t[PT_MAGHRIB] + ishaMinAfter / 60.0;
      else t[PT_ISHA] = ptTimeAngle(jd, ishaA, p[PT_ISHA], ds.lat);
    }
  
    for (int i = 0; i < PT_COUNT; i++) {
      if (!isnan(t[i])) t[i] = ptFixHour(t[i] + tzHours - ds.lon / 15.0);
    }
  
    double night = ptFixHour(t[PT_SUNRISE] - t[PT_MAGHRIB]);
    double fajrP, ishaP;
    ptNightPortions(night, fajrA, ishaA, fajrP, ishaP);
    if (ds.highLat != HL_NONE) {
      if (isnan(t[PT_FAJR]) || ptFixHour(t[PT_SUNRISE] - t[PT_FAJR]) > fajrP)
        t[PT_FAJR] = ptFixHour(t[PT_SUNRISE] - fajrP);
      if (!ishaInterval && (isnan(t[PT_ISHA]) || ptFixHour(t[PT_ISHA] - t[PT_MAGHRIB]) > ishaP))
        t[PT_ISHA] = ptFixHour(t[PT_MAGHRIB] + ishaP);
    }
  
    for (int i = 0; i < PT_COUNT; i++) {
      int mins = ptHoursToMin(t[i]);
      if (mins >= 0) mins += ds.adj[i];
      while (mins < 0) mins += 24 * 60;
      while (mins >= 24 * 60) mins -= 24 * 60;
      prayerMin[i] = mins;
    }
    prayerYday = lt.tm_yday;
  }
  
  static bool prayerEnsureToday() {
    if (!timeIsSynced()) return false;
    time_t now = timeWallNow();
    struct tm lt;
    localtime_r(&now, &lt);
    if (lt.tm_yday != prayerYday) prayerComputeForLocalDay(lt);
    return true;
  }
  
  static int prayerNowMinutes() {
    time_t now = timeWallNow();
    struct tm lt;
    localtime_r(&now, &lt);
    return lt.tm_hour * 60 + lt.tm_min;
  }
  
  // Next prayer among Fajr/Dhuhr/Asr/Maghrib/Isha (Sunrise excluded). -1 if none.
  static int prayerNextIndex() {
    if (!prayerEnsureToday()) return -1;
    static const int order[5] = {PT_FAJR, PT_DHUHR, PT_ASR, PT_MAGHRIB, PT_ISHA};
    int now = prayerNowMinutes();
    for (int i = 0; i < 5; i++) {
      int id = order[i];
      if (prayerMin[id] >= now) return id;
    }
    return PT_FAJR;   // next day's Fajr
  }
  
  static uint8_t uiMenuKeys[MK_COUNT];
  static uint8_t uiMenuKeyCount = 9;
  static uint32_t uiHiddenMask = 0;
  static uint8_t uiVisibleKeys[MK_COUNT];
  static uint8_t uiVisibleCount = 9;
  static char uiStart[16] = "home";
  static uint8_t uiBrightness = 100;
  static int16_t uiCfgVolume = -1;
  static uint8_t uiTime24 = 1;
  static char uiLang[8] = "en";
  static bool uiStartPending = true;
  static bool uiStartApplied = false;
 
  static const uint8_t UI_MENU_DEFAULT[] = {
    MK_QURAN, MK_USTAZ, MK_SETTINGS
  };
  // Nav carousel: index 0 is Home (dashboard); then visible menu keys.
  static const uint8_t NAV_HOME = 0xFF;
  static uint8_t navKeys[MK_COUNT + 1];
  static uint8_t navCount = 1;
  static int8_t homeSlide = 0;   // short slide animation offset (px)
 
  static const char* const MENU_LABELS[MK_COUNT] = {
    "Quran", "Ustaz", "Adhan", "Huruf", "Hadith", "Q&A", "Songs", "Azkar", "Settings", "Tasbih",
    "Ayah", "Dua", "99 Names",
    "Faith", "Pillars", "Prayer", "Ramadan", "Hajj", "Calendar", "Prophets",
    "Manners", "Family", "Janazah", "Quran 101", "Quiz", "New Muslim", "Lectures",
    "Daily", "Ramadan CD", "Qibla"
  };
 
  static int uiKeyFromName(const char* s, size_t len) {
    auto eq = [&](const char* k) { return len == strlen(k) && strncmp(s, k, len) == 0; };
    if (eq("quran")) return MK_QURAN;
    if (eq("ustaz")) return MK_USTAZ;
    if (eq("adhan")) return MK_ADHAN;
    if (eq("huruf")) return MK_HURUF;
    if (eq("hadith")) return MK_HADITH;
    if (eq("qa")) return MK_QA;
    if (eq("songs")) return MK_SONGS;
    if (eq("azkar")) return MK_AZKAR;
    if (eq("settings")) return MK_SETTINGS;
    if (eq("tasbih")) return MK_TASBIH;
    if (eq("ayah")) return MK_AYAH;
    if (eq("dua")) return MK_DUA;
    if (eq("names") || eq("names99")) return MK_NAMES;
    if (eq("faith")) return MK_FAITH;
    if (eq("pillars")) return MK_PILLARS;
    if (eq("prayer_g")) return MK_PRAYER_G;
    if (eq("ramadan_g")) return MK_RAMADAN_G;
    if (eq("hajj")) return MK_HAJJ;
    if (eq("calendar")) return MK_CALENDAR;
    if (eq("prophets")) return MK_PROPHETS;
    if (eq("manners")) return MK_MANNERS;
    if (eq("family")) return MK_FAMILY;
    if (eq("janazah")) return MK_JANAZAH;
    if (eq("quran_b")) return MK_QURAN_B;
    if (eq("quiz")) return MK_QUIZ;
    if (eq("newmuslim")) return MK_NEWMUSLIM;
    if (eq("lectures")) return MK_LECTURES;
    if (eq("daily")) return MK_DAILY;
    if (eq("ramadan_cd")) return MK_RAMADAN_CD;
    if (eq("qibla")) return MK_QIBLA;
    return -1;
  }

  static const char* teachFolderForMk(uint8_t mk) {
    switch (mk) {
      case MK_FAITH: return "faith";
      case MK_PILLARS: return "pillars";
      case MK_PRAYER_G: return "prayer_g";
      case MK_RAMADAN_G: return "ramadan_g";
      case MK_HAJJ: return "hajj";
      case MK_CALENDAR: return "calendar";
      case MK_PROPHETS: return "prophets";
      case MK_MANNERS: return "manners";
      case MK_FAMILY: return "family";
      case MK_JANAZAH: return "janazah";
      case MK_QURAN_B: return "quran_b";
      case MK_QUIZ: return "quiz";
      case MK_NEWMUSLIM: return "newmuslim";
      case MK_LECTURES: return "lectures";
      case MK_DAILY: return "daily";
      default: return nullptr;
    }
  }
 
  static void uiInitDefaultMenu() {
    uiMenuKeyCount = (uint8_t)(sizeof(UI_MENU_DEFAULT) / sizeof(UI_MENU_DEFAULT[0]));
    memcpy(uiMenuKeys, UI_MENU_DEFAULT, uiMenuKeyCount);
  }

  static void uiRebuildNav();  // defined with featApplyMenu

  // Quran / Ustaz / Settings can never be hidden (Home is SCR_HOME, not a menu key).
  static void uiEnsurePermanentVisible() {
    uiHiddenMask &= ~((1u << MK_QURAN) | (1u << MK_USTAZ) | (1u << MK_SETTINGS));
    const uint8_t perm[] = { MK_QURAN, MK_USTAZ, MK_SETTINGS };
    for (uint8_t p = 0; p < 3; p++) {
      bool found = false;
      for (uint8_t i = 0; i < uiMenuKeyCount; i++) {
        if (uiMenuKeys[i] == perm[p]) { found = true; break; }
      }
      if (!found && uiMenuKeyCount < sizeof(uiMenuKeys))
        uiMenuKeys[uiMenuKeyCount++] = perm[p];
    }
    if (!uiMenuKeyCount) uiInitDefaultMenu();
  }
 
  static void uiRebuildVisible() {
    uiEnsurePermanentVisible();
    uiVisibleCount = 0;
    for (uint8_t i = 0; i < uiMenuKeyCount && uiVisibleCount < sizeof(uiVisibleKeys); i++) {
      uint8_t k = uiMenuKeys[i];
      if (k >= MK_COUNT) continue;
      if (uiHiddenMask & (1u << k)) continue;
      uiVisibleKeys[uiVisibleCount++] = k;
    }
    if (uiVisibleCount == 0) {
      uiVisibleKeys[0] = MK_QURAN;
      uiVisibleKeys[1] = MK_USTAZ;
      uiVisibleKeys[2] = MK_SETTINGS;
      uiVisibleCount = 3;
    }
    // Keep Settings last in the visible list.
    for (uint8_t i = 0; i + 1 < uiVisibleCount; i++) {
      if (uiVisibleKeys[i] == MK_SETTINGS) {
        uint8_t t = uiVisibleKeys[i];
        uiVisibleKeys[i] = uiVisibleKeys[i + 1];
        uiVisibleKeys[i + 1] = t;
      }
    }
    uiRebuildNav();
  }
 
  static void uiApplyBrightness() {
    uint8_t c = (uint8_t)((uiBrightness * 255) / 100);
    if (c < 16) c = 16;
    u8g2.setContrast(c);
  }
 
  static void uiApplyCfgVolume() {
    if (uiCfgVolume >= 5 && uiCfgVolume <= 100) {
      volLevel = uiCfgVolume / 100.0f;
      if (audioOk) playerVolume(volLevel);
    }
  }
 
  static const char* uiKeyName(uint8_t k) {
    switch (k) {
      case MK_QURAN: return "quran";
      case MK_USTAZ: return "ustaz";
      case MK_ADHAN: return "adhan";
      case MK_HURUF: return "huruf";
      case MK_HADITH: return "hadith";
      case MK_QA: return "qa";
      case MK_SONGS: return "songs";
      case MK_AZKAR: return "azkar";
      case MK_SETTINGS: return "settings";
      case MK_TASBIH: return "tasbih";
      case MK_AYAH: return "ayah";
      case MK_DUA: return "dua";
      case MK_NAMES: return "names";
      case MK_FAITH: return "faith";
      case MK_PILLARS: return "pillars";
      case MK_PRAYER_G: return "prayer_g";
      case MK_RAMADAN_G: return "ramadan_g";
      case MK_HAJJ: return "hajj";
      case MK_CALENDAR: return "calendar";
      case MK_PROPHETS: return "prophets";
      case MK_MANNERS: return "manners";
      case MK_FAMILY: return "family";
      case MK_JANAZAH: return "janazah";
      case MK_QURAN_B: return "quran_b";
      case MK_QUIZ: return "quiz";
      case MK_NEWMUSLIM: return "newmuslim";
      case MK_LECTURES: return "lectures";
      case MK_DAILY: return "daily";
      case MK_RAMADAN_CD: return "ramadan_cd";
      case MK_QIBLA: return "qibla";
      default: return nullptr;
    }
  }

  static void uiSavePrefs() {
    Preferences p;
    if (!p.begin("ui", false)) return;
    p.putString("start", uiStart);
    String menu;
    for (uint8_t i = 0; i < uiMenuKeyCount; i++) {
      const char* nm = uiKeyName(uiMenuKeys[i]);
      if (!nm) continue;
      if (menu.length()) menu += ",";
      menu += nm;
    }
    p.putString("menu", menu);
    String hid;
    for (uint8_t k = 0; k < MK_COUNT; k++) {
      if (uiHiddenMask & (1u << k)) {
        const char* nm = uiKeyName(k);
        if (!nm) continue;
        if (hid.length()) hid += ",";
        hid += nm;
      }
    }
    p.putString("hidden", hid);
    p.putUChar("bright", uiBrightness);
    p.putShort("vol", uiCfgVolume);
    p.putUChar("time24", uiTime24);
    p.putString("lang", uiLang);
    p.end();
  }
 
  static void uiLoadPrefs() {
    uiInitDefaultMenu();
    uiHiddenMask = 0;
    snprintf(uiStart, sizeof(uiStart), "home");
    uiBrightness = 100;
    uiCfgVolume = -1;
    uiTime24 = 1;
    snprintf(uiLang, sizeof(uiLang), "en");
    Preferences p;
    if (!p.begin("ui", true)) {
      uiRebuildVisible();
      uiApplyBrightness();
      return;
    }
    String st = p.getString("start", "home");
    if (st.length() && st.length() < sizeof(uiStart))
      snprintf(uiStart, sizeof(uiStart), "%s", st.c_str());
    String menu = p.getString("menu", "");
    if (menu.length()) {
      uiMenuKeyCount = 0;
      int startAt = 0;
      while (startAt < (int)menu.length() && uiMenuKeyCount < sizeof(uiMenuKeys)) {
        int comma = menu.indexOf(',', startAt);
        String tok = comma >= 0 ? menu.substring(startAt, comma) : menu.substring(startAt);
        tok.trim();
        int id = uiKeyFromName(tok.c_str(), tok.length());
        if (id >= 0) uiMenuKeys[uiMenuKeyCount++] = (uint8_t)id;
        if (comma < 0) break;
        startAt = comma + 1;
      }
    }
    if (!uiMenuKeyCount) uiInitDefaultMenu();
    String hid = p.getString("hidden", "");
    if (hid.length()) {
      int startAt = 0;
      while (startAt < (int)hid.length()) {
        int comma = hid.indexOf(',', startAt);
        String tok = comma >= 0 ? hid.substring(startAt, comma) : hid.substring(startAt);
        tok.trim();
        int id = uiKeyFromName(tok.c_str(), tok.length());
        if (id >= 0) uiHiddenMask |= (1u << id);
        if (comma < 0) break;
        startAt = comma + 1;
      }
    }
    uiBrightness = p.getUChar("bright", 100);
    if (uiBrightness < 10) uiBrightness = 10;
    if (uiBrightness > 100) uiBrightness = 100;
    uiCfgVolume = p.getShort("vol", -1);
    uiTime24 = p.getUChar("time24", 1) ? 1 : 0;
    String lang = p.getString("lang", "en");
    if (lang.length() && lang.length() < sizeof(uiLang))
      snprintf(uiLang, sizeof(uiLang), "%s", lang.c_str());
    p.end();
    uiRebuildVisible();
    uiApplyBrightness();
  }
 
  static void uiParseStringArray(const char* block, const char* arrKey, uint8_t* out, uint8_t* outN, uint8_t maxN) {
    char search[16];
    snprintf(search, sizeof(search), "\"%s\"", arrKey);
    const char* arr = strstr(block, search);
    if (!arr) return;
    const char* lb = strchr(arr, '[');
    if (!lb) return;
    const char* p = lb;
    uint8_t n = 0;
    while (n < maxN) {
      const char* q1 = strchr(p, '"');
      if (!q1) break;
      const char* q2 = strchr(q1 + 1, '"');
      if (!q2) break;
      const char* rb = strchr(lb, ']');
      if (rb && q1 > rb) break;
      int id = uiKeyFromName(q1 + 1, (size_t)(q2 - q1 - 1));
      if (id >= 0) out[n++] = (uint8_t)id;
      p = q2 + 1;
      if (*p == ']') break;
    }
    *outN = n;
  }
 
  static void uiApplyCompanionBlock(const char* body) {
    const char* ui = strstr(body, "\"ui\"");
    if (!ui && strstr(body, "\"start_screen\"")) {
      char leg[16];
      if (jsonFind(body, "start_screen", leg, sizeof(leg)) && leg[0])
        snprintf(uiStart, sizeof(uiStart), "%s", leg);
    }
    if (!ui && !strstr(body, "\"start_screen\"")) return;
    bool changed = false;
    if (ui) {
      char st[16];
      if (jsonFind(ui, "start", st, sizeof(st)) && st[0]) {
        snprintf(uiStart, sizeof(uiStart), "%s", st);
        changed = true;
      }
      uint8_t mk[MK_COUNT], mkN = 0;
      uiParseStringArray(ui, "menu", mk, &mkN, sizeof(mk));
      if (mkN) {
        uiMenuKeyCount = mkN;
        memcpy(uiMenuKeys, mk, mkN);
        changed = true;
      }
      uiHiddenMask = 0;
      const char* hid = strstr(ui, "\"hidden\"");
      if (hid) {
        const char* lb = strchr(hid, '[');
        if (lb) {
          const char* p = lb;
          while (true) {
            const char* q1 = strchr(p, '"');
            const char* rb = strchr(lb, ']');
            if (!q1 || (rb && q1 > rb)) break;
            const char* q2 = strchr(q1 + 1, '"');
            if (!q2) break;
            int id = uiKeyFromName(q1 + 1, (size_t)(q2 - q1 - 1));
            if (id >= 0) uiHiddenMask |= (1u << id);
            p = q2 + 1;
            if (*p == ']') break;
          }
          changed = true;
        }
      }
      int br = jsonInt(ui, "\"brightness\"", (int)uiBrightness);
      if (br >= 10 && br <= 100) { uiBrightness = (uint8_t)br; changed = true; }
      int cv = jsonInt(ui, "\"volume\"", (int)uiCfgVolume);
      if (cv == -1 || (cv >= 0 && cv <= 100)) { uiCfgVolume = (int16_t)cv; changed = true; }
      uiTime24 = jsonInt(ui, "\"time24\"", uiTime24 ? 1 : 0) ? 1 : 0;
      char lg[12];
      if (jsonFind(ui, "lang", lg, sizeof(lg)) && lg[0]) snprintf(uiLang, sizeof(uiLang), "%s", lg);
      int ha = jsonInt(ui, "\"hijri_adj\"", (int)hijriAdj);
      if (ha >= -2 && ha <= 2) hijriAdj = (int8_t)ha;
    }
    uiRebuildVisible();
    uiApplyBrightness();
    uiApplyCfgVolume();
    if (changed) {
      uiSavePrefs();
      uiStartPending = true;
    }
  }
 
  static void homeOpenMenuKey(uint8_t key);
  static void uiGoStartScreen();
  static bool adhanAiBusy();
  void goScreen(Screen s);
 
  static void homeToastShow(const char* msg, uint32_t ms) {
    if (!msg || !msg[0]) { homeToast[0] = 0; homeToastUntil = 0; return; }
    snprintf(homeToast, sizeof(homeToast), "%s", msg);
    homeToastUntil = millis() + ms;
    dirty = true;
  }
 
  static bool silentPeriod() {
    if (!timeSynced || silentUntil == 0) return false;
    time_t now = timeWallNow();
    return (uint32_t)now < silentUntil;
  }
 
  static bool quranUserPlaying() {
    if (!session || salawatPlaying || contentPlaying) return false;
    lockSh();
    bool q = sh.active && sh.first.surah >= 1 && sh.first.surah <= 114;
    unlockSh();
    return q;
  }
 
  static bool reminderMayStart() {
    if (!timeSynced) return false;
    if (adhanAiBusy()) return false;
    if (adhanRun == AR_PLAYING || adhanRun == AR_BEEP || adhanRun == AR_WAIT_AI) return false;
    if (quranUserPlaying()) return false;
    if (session && !contentPlaying && !salawatPlaying) return false;
    if (session && contentPlaying) return false;
    if (silentPeriod()) return false;
    return true;
  }
 
  static void stopReminderPlayback() {
    if (salawatPlaying) {
      stopContentAudio();
      salawatPlaying = false;
      lastSalawatMs = millis();
      dirty = true;
    }
    if (contentPlaying && (screen == SCR_AZKAR || screen == SCR_HADITH)) {
      stopContentAudio();
      azkarAutoPlay = false;
      dirty = true;
    }
  }
 
  static void gregToHijri(int gy, int gm, int gd, int& hy, int& hm, int& hd) {
    if (gm < 3) { gy--; gm += 12; }
    int a = gy / 100;
    int b = a / 4;
    int c = 2 - a + b;
    int jd = (int)(365.25 * (gy + 4716)) + (int)(30.6001 * (gm + 1)) + gd + c - 1524;
    jd += (int)hijriAdj;
    int l = jd - 1948440 + 10632;
    int n = l / 10631;
    int r = l - n * 10631;
    int j = ((10985 - r) / 5316) * ((50 * r) / 17719) + ((r / 5670) * ((43 * r) / 15238));
    r = r - ((30 - j) / 15) * ((17719 * j) / 50) - ((j / 16) * ((15238 * j) / 43)) + 29;
    hm = (24 * r) / 709;
    hd = r - (709 * hm) / 24;
    hy = 30 * n + j - 30;
    if (hd < 1) hd = 1;
    if (hm < 1) hm = 1;
    if (hm > 12) hm = 12;
  }
 
  static void hijriFmt(char* out, size_t n) {
    if (!timeSynced || !out || n == 0) { if (out && n) snprintf(out, n, ""); return; }
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    int hy, hm, hd;
    gregToHijri(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, hy, hm, hd);
    snprintf(out, n, "%d/%02d", hy, hm);
  }
 
  static void tsbLoadPrefs() {
    Preferences p;
    p.begin("tsb", true);
    tasbihCount = p.getInt("cnt", 0);
    tasbihDayYday = p.getInt("yday", -1);
    tasbihHitToday = p.getBool("hit", false);
    tasbihTarget = p.getUShort("tgt", 33);
    if (tasbihTarget != 33 && tasbihTarget != 99 && tasbihTarget != 100) tasbihTarget = 33;
    p.end();
    if (timeSynced) {
      time_t now = timeWallNow();
      struct tm lt; localtime_r(&now, &lt);
      if (tasbihDayYday != lt.tm_yday) {
        tasbihCount = 0;
        tasbihHitToday = false;
        tasbihDayYday = lt.tm_yday;
      }
    }
  }
 
  static void tsbSavePrefs() {
    Preferences p;
    p.begin("tsb", false);
    p.putInt("cnt", tasbihCount);
    p.putInt("yday", tasbihDayYday);
    p.putBool("hit", tasbihHitToday);
    p.putUShort("tgt", tasbihTarget);
    p.end();
  }
 
  static void qrnLoadPrefs() {
    Preferences p;
    p.begin("qrn", true);
    int ls = p.getUChar("s", 1), la = p.getUShort("a", 1);
    if (ls >= 1 && ls <= 114) surah = ls;
    if (la >= 1) ayah = la;
    qrnBmN = p.getUChar("bn", 0);
    if (qrnBmN > 5) qrnBmN = 5;
    for (int i = 0; i < 5; i++) {
      char ks[4], ka[4];
      snprintf(ks, sizeof(ks), "b%ds", i);
      snprintf(ka, sizeof(ka), "b%da", i);
      qrnBmSurah[i] = p.getUChar(ks, 0);
      qrnBmAyah[i] = p.getUShort(ka, 0);
    }
    p.end();
  }
 
  static void qrnSavePlace() {
    Preferences p;
    p.begin("qrn", false);
    p.putUChar("s", (uint8_t)surah);
    p.putUShort("a", (uint16_t)ayah);
    p.putUChar("bn", qrnBmN);
    for (int i = 0; i < 5; i++) {
      char ks[4], ka[4];
      snprintf(ks, sizeof(ks), "b%ds", i);
      snprintf(ka, sizeof(ka), "b%da", i);
      p.putUChar(ks, qrnBmSurah[i]);
      p.putUShort(ka, qrnBmAyah[i]);
    }
    p.end();
  }
 
  static void qrnAddBookmark(uint8_t s, uint16_t a) {
    if (s < 1 || s > 114 || a < 1) return;
    if (qrnBmN >= 5) {
      for (int i = 0; i < 4; i++) {
        qrnBmSurah[i] = qrnBmSurah[i + 1];
        qrnBmAyah[i] = qrnBmAyah[i + 1];
      }
      qrnBmN = 5;
    } else {
      qrnBmN++;
    }
    qrnBmSurah[qrnBmN - 1] = s;
    qrnBmAyah[qrnBmN - 1] = a;
    qrnSavePlace();
    homeToastShow("Bookmark saved", 2500);
  }
 
  // Menu visibility comes only from companion ui.menu / ui.hidden (app Device screens).
  // Do NOT override hidden from feature flags — that was wiping app selections after sync.
  static bool uiKeyEnabled(uint8_t mk) {
    if (mk >= MK_COUNT) return false;
    if (mk == MK_QURAN || mk == MK_USTAZ || mk == MK_SETTINGS) return true;
    for (uint8_t i = 0; i < uiVisibleCount; i++)
      if (uiVisibleKeys[i] == mk) return true;
    return false;
  }

  static void uiRebuildNav() {
    navKeys[0] = NAV_HOME;
    navCount = 1;
    // Settings last: walk visible keys excluding settings, then append settings if present.
    for (uint8_t i = 0; i < uiVisibleCount && navCount < sizeof(navKeys); i++) {
      uint8_t k = uiVisibleKeys[i];
      if (k == MK_SETTINGS) continue;
      navKeys[navCount++] = k;
    }
    bool hasSet = false;
    for (uint8_t i = 0; i < uiVisibleCount; i++)
      if (uiVisibleKeys[i] == MK_SETTINGS) { hasSet = true; break; }
    if (hasSet && navCount < sizeof(navKeys))
      navKeys[navCount++] = MK_SETTINGS;
    // homeSel is clamped in drawHome / KEY handlers (declared later in the file).
  }

  static void featApplyMenu() {
    uiRebuildVisible();
    uiRebuildNav();
  }
 
  static void companionParseFeatures(const char* body) {
    const char* ft = strstr(body, "\"features\"");
    if (!ft) return;
    featTasbih = jsonInt(ft, "\"tasbih\"", featTasbih ? 1 : 0) != 0;
    featHijri = jsonInt(ft, "\"hijri\"", 0) != 0;
    featFridayKahf = jsonInt(ft, "\"friday_kahf\"", 0) != 0;
    featFridaySalawat = jsonInt(ft, "\"friday_salawat\"", 0) != 0;
    featRamadan = jsonInt(ft, "\"ramadan\"", 0) != 0;
    int fmt = jsonInt(ft, "\"fast_mon_thu\"", -1);
    if (fmt < 0) {
      int fm = jsonInt(ft, "\"fast_mon\"", 0);
      int fth = jsonInt(ft, "\"fast_thu\"", 0);
      featFastMonThu = (fm != 0 || fth != 0);
    } else {
      featFastMonThu = fmt != 0;
    }
    featFastWhite = jsonInt(ft, "\"fast_white\"", 0) != 0;
    featDailyAyah = jsonInt(ft, "\"daily_ayah\"", 0) != 0;
    featDailyDua = jsonInt(ft, "\"daily_dua\"", 0) != 0;
    featNames99 = jsonInt(ft, "\"names99\"", 0) != 0;
    int tt = jsonInt(ft, "\"tasbih_target\"", (int)tasbihTarget);
    if (tt == 33 || tt == 99 || tt == 100) tasbihTarget = (uint16_t)tt;
    int so = jsonInt(ft, "\"suhoor_offset\"", (int)suhoorOffsetMin);
    if (so < 0) so = -so;  // app may send negative = minutes before Fajr
    if (so >= 0 && so <= 120) suhoorOffsetMin = (int16_t)so;
    featApplyMenu();
  }
 
  static void companionParseQuran(const char* body) {
    const char* qr = strstr(body, "\"quran\"");
    if (!qr) return;
    int sm = jsonInt(qr, "\"sleep_min\"", (int)quranSleepMin);
    if (sm >= 0 && sm <= 600) quranSleepMin = (uint16_t)sm;
    int ga = jsonInt(qr, "\"goal_ayahs\"", (int)quranGoalAyahs);
    if (ga >= 0 && ga <= 6236) quranGoalAyahs = (uint16_t)ga;
    int mr = jsonInt(qr, "\"memo_repeat\"", (int)quranMemoRepeat);
    if (mr >= 1 && mr <= 99) quranMemoRepeat = (uint8_t)mr;
  }
 
  static void dcLoadItem() {
    if (dcCount <= 0) { dcPhase = LP_EMPTY; return; }
    if (dcIdx < 0) dcIdx = 0;
    if (dcIdx >= dcCount) dcIdx = dcCount - 1;
    dcPhase = LP_LOAD;
    dcScroll = 0;
    itemAudioUrl[0] = 0;
    hadithTitle[0] = hadithText[0] = 0;
    char path[40];
    if (!strcmp(dcKind, "dua"))
      snprintf(path, sizeof(path), "dua/%lu.json", (unsigned long)dcIds[dcIdx]);
    else if (!strcmp(dcKind, "names"))
      snprintf(path, sizeof(path), "names99/%lu.json", (unsigned long)dcIds[dcIdx]);
    else
      snprintf(path, sizeof(path), "ayah/%03d.json", (int)dcIds[dcIdx]);
    dcItemWant = true;
    docRequest(path);
  }
 
  static void dailyContentOpen(const char* kind) {
    snprintf(dcKind, sizeof(dcKind), "%s", kind);
    dcPhase = LP_LOAD;
    dcItemWant = false;
    dcAutoPlay = true;
    dcCount = dcIdx = dcScroll = dcLines = 0;
    hadithTitle[0] = hadithText[0] = hadithSource[0] = 0;
    itemAudioUrl[0] = 0;
    stopContentAudio();
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    dcDayItem = lt.tm_yday;
    if (!strcmp(kind, "dua")) {
      docRequest("dua/index.json");
      goScreen(SCR_DUA);
    } else if (!strcmp(kind, "names")) {
      docRequest("names99/index.json");
      goScreen(SCR_NAMES);
    } else {
      docRequest("ayah/index.json");
      goScreen(SCR_AYAH);
    }
    dirty = true;
  }
 
  static void fridayTick() {
    if (!featFridayKahf || !timeSynced || !reminderMayStart()) return;
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    if (lt.tm_wday != 5) return;
    if (fridayKahfYday == lt.tm_yday) return;
    if (!prayerEnsureToday()) return;
    int nowMin = lt.tm_hour * 60 + lt.tm_min;
    int dh = prayerMin[PT_DHUHR];
    if (nowMin < dh || nowMin >= dh + 90) return;
    fridayKahfYday = lt.tm_yday;
    homeToastShow("Read Kahf", 60000);
  }
 
  static void ramadanTick() {
    if (!featRamadan || !timeSynced) return;
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    int hy, hm, hd;
    gregToHijri(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, hy, hm, hd);
    // Evening before Ramadan (late Sha'ban)
    if (hm == 8 && hd >= 28 && ramadanEveYday != lt.tm_yday) {
      int nowMin = lt.tm_hour * 60 + lt.tm_min;
      if (nowMin >= 20 * 60 && nowMin < 21 * 60 && reminderMayStart()) {
        ramadanEveYday = lt.tm_yday;
        homeToastShow("Ramadan soon", 60000);
        lockSh(); sh.beepLeft = 2; unlockSh();
        dirty = true;
      }
    }
    if (hm != 9) return;
    if (!prayerEnsureToday()) return;
    int nowMin = lt.tm_hour * 60 + lt.tm_min;
    int fajr = prayerMin[PT_FAJR], magh = prayerMin[PT_MAGHRIB];
    // Suhoor ending near Fajr
    {
      int alarmAt = fajr - (suhoorOffsetMin > 0 ? suhoorOffsetMin : 10);
      if (suhoorBeepYday != lt.tm_yday && nowMin >= alarmAt && nowMin < fajr && reminderMayStart()) {
        suhoorBeepYday = lt.tm_yday;
        homeToastShow("Suhoor ending", 45000);
        lockSh(); sh.beepLeft = 2; unlockSh();
        dirty = true;
      }
    }
    // Iftar at Maghrib
    if (iftarBeepYday != lt.tm_yday && nowMin >= magh && nowMin < magh + 3 && reminderMayStart()) {
      iftarBeepYday = lt.tm_yday;
      homeToastShow("It is time for iftar", 60000);
      lockSh(); sh.beepLeft = 3; unlockSh();
      dirty = true;
    }
    // Evening before next day's fast (after Isha)
    int isha = prayerMin[PT_ISHA];
    if (ramadanEveYday != lt.tm_yday && hd < 30 && nowMin >= isha && nowMin < isha + 5 && reminderMayStart()) {
      ramadanEveYday = lt.tm_yday;
      homeToastShow("Prepare to fast", 45000);
      lockSh(); sh.beepLeft = 1; unlockSh();
      dirty = true;
    }
  }
 
  static void fastingTick() {
    if (!timeSynced || (!featFastMonThu && !featFastWhite)) return;
    if (!reminderMayStart()) return;
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    if (fastingToastYday == lt.tm_yday) return;
    if (lt.tm_hour > 10) return;
    bool fastingDay = false;
    if (featFastMonThu && (lt.tm_wday == 1 || lt.tm_wday == 4)) fastingDay = true;
    if (featFastWhite) {
      int hy, hm, hd;
      gregToHijri(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, hy, hm, hd);
      if (hd >= 13 && hd <= 15) fastingDay = true;
    }
    if (!fastingDay) return;
    fastingToastYday = lt.tm_yday;
    homeToastShow("Fasting day", 45000);
  }
 
  static void drawDailyContent(const char* title) {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    if (dcPhase == LP_LOAD) { txtC(28, "Loading..."); drawFooter("<Back", "1/2", "3"); return; }
    if (dcPhase == LP_EMPTY) { txtC(28, "Add in Admin"); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (dcPhase == LP_ERR) { txtC(28, status); drawFooter("<Back", nullptr, "5 AI"); return; }
    char head[28];
    snprintf(head, sizeof(head), "%s %d/%d", title, dcIdx + 1, dcCount > 0 ? dcCount : 1);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(0, 12, head);
    u8g2.setFont(u8g2_font_6x10_tr);
    if (hadithTitle[0]) u8g2.drawStr(0, 28, hadithTitle);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(0, 44, contentPlaying ? "Playing" : "Stopped");
    drawFooter("<Back", "1/2 Prev/Next", contentPlaying ? "3 Stop" : "3 Play");
  }
 
  static void fmtPrayerClock(int mins, char* out, size_t n) {
    if (mins < 0) { snprintf(out, n, "--:--"); return; }
    int h = (mins / 60) % 24, m = mins % 60;
    if (uiTime24) snprintf(out, n, "%02d:%02d", h, m);
    else {
      int hp = h % 12;
      if (hp == 0) hp = 12;
      snprintf(out, n, "%d:%02d%c", hp, m, h >= 12 ? 'p' : 'a');
    }
  }
  
  static const char* prayerName(int id) {
    static const char* const names[PT_COUNT] = {
      "Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"
    };
    return (id >= 0 && id < PT_COUNT) ? names[id] : "?";
  }
  
  static int prayerBit(int id) {
    switch (id) {
      case PT_FAJR: return 0;
      case PT_DHUHR: return 1;
      case PT_ASR: return 2;
      case PT_MAGHRIB: return 3;
      case PT_ISHA: return 4;
      default: return -1;
    }
  }
  
  static bool prayerEnabled(int id) {
    int b = prayerBit(id);
    return b >= 0 && ds.prayerOn[b];
  }
  
  static void adhanLoadFired() {
    Preferences p;
    if (!p.begin("deen", true)) return;
    adhanFiredYday = p.getInt("afday", -1);
    adhanFiredMask = p.getUChar("afmask", 0);
    p.end();
  }
  
  static void adhanSaveFired() {
    Preferences p;
    if (!p.begin("deen", false)) return;
    p.putInt("afday", adhanFiredYday);
    p.putUChar("afmask", adhanFiredMask);
    p.end();
  }
  
  static void adhanMarkFired(int id) {
    int b = prayerBit(id);
    if (b < 0) return;
    if (!prayerEnsureToday()) return;
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    if (adhanFiredYday != lt.tm_yday) {
      adhanFiredYday = lt.tm_yday;
      adhanFiredMask = 0;
    }
    adhanFiredMask |= (uint8_t)(1u << b);
    adhanSaveFired();
  }
  
  static bool adhanAlreadyFired(int id) {
    int b = prayerBit(id);
    if (b < 0) return true;
    if (!prayerEnsureToday()) return true;
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    if (adhanFiredYday != lt.tm_yday) return false;
    return (adhanFiredMask & (1u << b)) != 0;
  }
  
  static bool adhanAiBusy() {
    lockSh();
    const AiShared& a = sh.ai;
    bool speaking = sh.active && sh.first.surah == 0;
    bool busy = a.open && (a.busy || a.recReady || speaking ||
                           a.phase == AI_RECORDING || a.phase == AI_LISTENED ||
                           a.phase == AI_THINKING || a.phase == AI_ANSWER);
    unlockSh();
    return busy;
  }
  
  static void adhanRequestBeeps() {
    lockSh();
    sh.beepLeft = 3;
    unlockSh();
  }
  
  static bool proCacheValid() {
    if (!proCached) return false;
    time_t now = timeWallNow();
    if (now > 1700000000L && proCachedEpoch > 1700000000UL)
      return ((uint32_t)now - proCachedEpoch) <= PRO_MAX_AGE_S;
    if (proCachedEpoch < 1700000000UL)
      return ((millis() / 1000UL) - proCachedEpoch) <= PRO_MAX_AGE_S;
    return false;
  }
  
  static void buildClaimUrlFromCode() {
    if (!claimCode[0]) return;
    snprintf(claimUrl, sizeof(claimUrl), "%s/?c=%s", CONTENT_BASE_URL, claimCode);
  }
  
  static void fillSubscribeQrUrl(char* out, size_t n) {
    if (!out || n == 0) return;
    if (subscribeUrl[0]) snprintf(out, n, "%s", subscribeUrl);
    else snprintf(out, n, "%s/?g=pro", CONTENT_BASE_URL);
  }
  
  static void fillDeviceQrUrl(char* out, size_t n) {
    if (!out || n == 0) return;
    if (!deviceLinked) {
      if (claimUrl[0]) snprintf(out, n, "%s", claimUrl);
      else if (claimCode[0]) {
        buildClaimUrlFromCode();
        snprintf(out, n, "%s", claimUrl);
      } else out[0] = 0;
      return;
    }
    fillSubscribeQrUrl(out, n);
  }
  
  static void linkSavePrefs() {
    Preferences p;
    if (!p.begin("pro", false)) return;
    p.putBool("linked", (bool)deviceLinked);
    p.putString("code", claimCode);
    p.putString("plan", planName);
    p.putString("sub", subscribeUrl);
    p.putString("claim", claimUrl);
    p.end();
  }
  
  static void proSavePrefs() {
    Preferences p;
    if (!p.begin("pro", false)) return;
    p.putBool("ok", (bool)proCached);
    p.putULong("at", proCachedEpoch);
    p.putString("claim", claimUrl);
    p.putBool("linked", (bool)deviceLinked);
    p.putString("code", claimCode);
    p.putString("plan", planName);
    p.putString("sub", subscribeUrl);
    p.end();
  }
  
  static void proLoadPrefs() {
    Preferences p;
    if (!p.begin("pro", true)) return;
    proCached = p.getBool("ok", false);
    proCachedEpoch = p.getULong("at", 0);
    deviceLinked = p.getBool("linked", false);
    String c = p.getString("claim", "");
    String code = p.getString("code", "");
    String plan = p.getString("plan", "free");
    String sub = p.getString("sub", "");
    p.end();
    snprintf(claimUrl, sizeof(claimUrl), "%s", c.c_str());
    snprintf(claimCode, sizeof(claimCode), "%s", code.c_str());
    snprintf(planName, sizeof(planName), "%s", plan.c_str());
    snprintf(subscribeUrl, sizeof(subscribeUrl), "%s", sub.c_str());
    if (!claimUrl[0] && claimCode[0]) buildClaimUrlFromCode();
    if (!proCacheValid()) proCached = false;
  }
  
  static void proSet(bool on) {
    proCached = on;
    time_t now = timeWallNow();
    if (now > 1700000000L) proCachedEpoch = (uint32_t)now;
    else proCachedEpoch = millis() / 1000UL;
    proSavePrefs();
  }
  
  static void proApplyHelloBody() {
    int pro = jsonInt(aiBody, "\"pro\"", -1);
    int linked = jsonInt(aiBody, "\"linked\"", -1);
    bool prefsDirty = false;
    bool wasLinked = deviceLinked;
  
    char code[8];
    if (jsonFind(aiBody, "claim_code", code, sizeof(code)) && code[0]) {
      code[6] = 0;   // keep 6-char claim codes
      if (strcmp(claimCode, code) != 0) {
        snprintf(claimCode, sizeof(claimCode), "%s", code);
        prefsDirty = true;
      }
      char built[72];
      snprintf(built, sizeof(built), "%s/?c=%s", CONTENT_BASE_URL, claimCode);
      if (strcmp(claimUrl, built) != 0) {
        snprintf(claimUrl, sizeof(claimUrl), "%s", built);
        prefsDirty = true;
      }
    } else {
      char curl[72];
      if (jsonFind(aiBody, "claim_url", curl, sizeof(curl)) && curl[0]) {
        if (strcmp(claimUrl, curl) != 0) {
          snprintf(claimUrl, sizeof(claimUrl), "%s", curl);
          prefsDirty = true;
        }
      }
    }
  
    char sub[72];
    if (jsonFind(aiBody, "subscribe_url", sub, sizeof(sub)) && sub[0]) {
      if (strcmp(subscribeUrl, sub) != 0) {
        snprintf(subscribeUrl, sizeof(subscribeUrl), "%s", sub);
        prefsDirty = true;
      }
    }
  
    char plan[8];
    if (jsonFind(aiBody, "plan", plan, sizeof(plan)) && plan[0]) {
      if (strcmp(planName, plan) != 0) {
        snprintf(planName, sizeof(planName), "%s", plan);
        prefsDirty = true;
      }
    } else if (pro >= 0) {
      const char* pn = (pro != 0) ? "pro" : "free";
      if (strcmp(planName, pn) != 0) {
        snprintf(planName, sizeof(planName), "%s", pn);
        prefsDirty = true;
      }
    }
  
    if (linked >= 0) {
      deviceLinked = (linked != 0);
      if (deviceLinked != wasLinked) prefsDirty = true;
      if (deviceLinked && !wasLinked) claimHelloResult = 1;
      else if (!deviceLinked) claimHelloResult = -1;
    }
  
    int cver = jsonInt(aiBody, "\"companion_version\"", -1);
    if (cver >= 0) {
      companionWantVer = (uint32_t)cver;
      if (companionWantVer != companionVer) companionNeedFetch = true;
    }
    // [FIX-C1] pull Salawat URL from companion a few times after flash (not forever)
    if ((salawatNeedUrl || !salawatUrl[0]) && salawatUrlTries < 3)
      companionNeedFetch = true;
 
    if (prefsDirty) linkSavePrefs();
    if (pro >= 0) proSet(pro != 0);
    else if (prefsDirty) proSavePrefs();
  }
  
  static void proStatusFetch(uint32_t gen) {
    client.stop();
    helloRunning = true;
    int code = aiGetRequest(gen, "/api/device/pro-status") ? aiReadReply(gen) : 0;
    helloRunning = false;
    aiClient.stop();
    if (code == 200) {
      int p = jsonInt(aiBody, "\"pro\"", 0);
      proSet(p != 0);
      proPollResult = p ? 1 : -1;
    } else {
      proPollResult = -2;
    }
  }
 
  // [FIX-D] persist companion RAM settings so reboot does not revert to compiled defaults
  static void companionSavePack() {
    CompanionPack pk;
    memset(&pk, 0, sizeof(pk));
    pk.magic = COMPANION_PACK_MAGIC;
    pk.ver = companionVer;
    pk.salawatEvery = salawatEveryMin;
    pk.salawatOn = salawatOn ? 1 : 0;
    pk.salawatVol = salawatVol;
    pk.quietS = salawatQuietStart;
    pk.quietE = salawatQuietEnd;
    pk.days = salawatDays;
    pk.azkarMin[0] = (uint16_t)azkarMorningMin;
    pk.azkarMin[1] = (uint16_t)azkarAfternoonMin;
    pk.azkarMin[2] = (uint16_t)azkarNightMin;
    pk.azkarMin[3] = (uint16_t)azkarWakingMin;
    pk.azkarOn[0] = azkarMorningOn ? 1 : 0;
    pk.azkarOn[1] = azkarAfternoonOn ? 1 : 0;
    pk.azkarOn[2] = azkarNightOn ? 1 : 0;
    pk.azkarOn[3] = azkarWakingOn ? 1 : 0;
    pk.azkarVol[0] = azkarMorningVol;
    pk.azkarVol[1] = azkarAfternoonVol;
    pk.azkarVol[2] = azkarNightVol;
    pk.azkarVol[3] = azkarWakingVol;
    pk.azkarAfter = azkarAfterPrayerOn ? 1 : 0;
    pk.azkarSpeak = azkarSpeak ? 1 : 0;
    pk.azkarLimit = azkarItemLimit;
    pk.hadithDailyCount = hadithDailyCount;
    pk.hadithDailyTimeCount = hadithDailyTimeCount;
    for (int i = 0; i < 5; i++)
      snprintf(pk.hadithDailyTimes[i], sizeof(pk.hadithDailyTimes[i]), "%s", hadithDailyTimes[i]);
    pk.prayerManual = prayerManualMode ? 1 : 0;
    for (int i = 0; i < 5; i++) {
      pk.prayerManMin[i] = prayerManualMin[i];
      pk.prayerOn[i] = ds.prayerOn[i] ? 1 : 0;
    }
    for (int i = 0; i < 6; i++) pk.adj[i] = ds.adj[i];
    pk.featBits = (uint8_t)((featHijri ? 1 : 0) | (featFridayKahf ? 2 : 0) | (featFridaySalawat ? 4 : 0) |
                             (featRamadan ? 8 : 0) | (featFastMonThu ? 16 : 0) | (featFastWhite ? 32 : 0) |
                             (featDailyAyah ? 64 : 0) | (featDailyDua ? 128 : 0));
    pk.featBits2 = (uint8_t)((featNames99 ? 1 : 0) | (featTasbih ? 2 : 0));
    pk.tasbihTarget = tasbihTarget;
    pk.quranSleep = quranSleepMin;
    pk.quranGoal = quranGoalAyahs;
    pk.quranMemo = quranMemoRepeat;
    pk.suhoorOff = suhoorOffsetMin;
    Preferences p;
    if (!p.begin("comp", false)) return;
    p.putBytes("pack", &pk, sizeof(pk));
    p.putUInt("ver", companionVer);
    // URL only when non-default (Preferences string; not in packed struct)
    if (salawatUrl[0] && strcmp(salawatUrl, SALAWAT_DEFAULT_URL) != 0)
      p.putString("swu", salawatUrl);
    else
      p.remove("swu");
    p.end();
  }
 
  static void companionLoadPack() {
    Preferences p;
    if (!p.begin("comp", true)) return;
    companionVer = p.getUInt("ver", 0);
    salawatUserLock = p.getBool("swlock", false);
    CompanionPack pk;
    size_t n = p.getBytesLength("pack");
    if (n == sizeof(pk) && p.getBytes("pack", &pk, sizeof(pk)) == sizeof(pk) &&
        pk.magic == COMPANION_PACK_MAGIC) {
      salawatEveryMin = pk.salawatEvery ? pk.salawatEvery : 5;
      salawatOn = pk.salawatOn != 0;
      salawatVol = pk.salawatVol ? pk.salawatVol : 70;
      salawatQuietStart = pk.quietS;
      salawatQuietEnd = pk.quietE;
      if (pk.days) salawatDays = pk.days;
      azkarMorningMin = pk.azkarMin[0];
      azkarAfternoonMin = pk.azkarMin[1];
      azkarNightMin = pk.azkarMin[2];
      azkarWakingMin = pk.azkarMin[3];
      azkarMorningOn = pk.azkarOn[0] != 0;
      azkarAfternoonOn = pk.azkarOn[1] != 0;
      azkarNightOn = pk.azkarOn[2] != 0;
      azkarWakingOn = pk.azkarOn[3] != 0;
      azkarMorningVol = pk.azkarVol[0] ? pk.azkarVol[0] : 70;
      azkarAfternoonVol = pk.azkarVol[1] ? pk.azkarVol[1] : 70;
      azkarNightVol = pk.azkarVol[2] ? pk.azkarVol[2] : 70;
      azkarWakingVol = pk.azkarVol[3] ? pk.azkarVol[3] : 70;
      azkarAfterPrayerOn = pk.azkarAfter != 0;
      azkarSpeak = pk.azkarSpeak != 0;
      if (pk.azkarLimit >= 1 && pk.azkarLimit <= 32) azkarItemLimit = pk.azkarLimit;
      hadithDailyCount = pk.hadithDailyCount;
      hadithDailyTimeCount = pk.hadithDailyTimeCount;
      for (int i = 0; i < 5; i++)
        snprintf(hadithDailyTimes[i], sizeof(hadithDailyTimes[i]), "%s", pk.hadithDailyTimes[i]);
      prayerManualMode = pk.prayerManual != 0;
      for (int i = 0; i < 5; i++) {
        prayerManualMin[i] = pk.prayerManMin[i];
        ds.prayerOn[i] = pk.prayerOn[i] != 0;
      }
      for (int i = 0; i < 6; i++) ds.adj[i] = pk.adj[i];
      featHijri = (pk.featBits & 1) != 0;
      featFridayKahf = (pk.featBits & 2) != 0;
      featFridaySalawat = (pk.featBits & 4) != 0;
      featRamadan = (pk.featBits & 8) != 0;
      featFastMonThu = (pk.featBits & 16) != 0;
      featFastWhite = (pk.featBits & 32) != 0;
      featDailyAyah = (pk.featBits & 64) != 0;
      featDailyDua = (pk.featBits & 128) != 0;
      featNames99 = (pk.featBits2 & 1) != 0;
      featTasbih = (pk.featBits2 & 2) != 0;
      if (pk.tasbihTarget == 33 || pk.tasbihTarget == 99 || pk.tasbihTarget == 100)
        tasbihTarget = pk.tasbihTarget;
      quranSleepMin = pk.quranSleep;
      quranGoalAyahs = pk.quranGoal;
      quranMemoRepeat = pk.quranMemo ? pk.quranMemo : 1;
      suhoorOffsetMin = pk.suhoorOff;
      prayerYday = -1;
    }
    String swu = p.getString("swu", "");
    p.end();
    if (swu.length() > 0 && swu.length() < sizeof(salawatUrl)) {
      snprintf(salawatUrl, sizeof(salawatUrl), "%s", swu.c_str());
      salawatNeedUrl = false;
    } else if (!salawatUrl[0]) {
      snprintf(salawatUrl, sizeof(salawatUrl), "%s", SALAWAT_DEFAULT_URL);
    }
  }
 
  // Compact companion settings (~2 KB). Apply prayer toggles/adj only; ignore large fields.
  static void companionFetch(uint32_t gen) {
    client.stop();
    helloRunning = true;
    char cpath[56];
    snprintf(cpath, sizeof(cpath), "/api/device/companion?v=%u", (unsigned)companionVer);
    int code = aiGetRequest(gen, cpath) ? aiReadReply(gen) : 0;
    helloRunning = false;
    aiClient.stop();
    if (code != 200) return;
    // Tiny unchanged ACK — keep current prefs, still mark applied.
    if (jsonInt(aiBody, "\"unchanged\"", 0) == 1) {
      companionWantVer = (uint32_t)jsonInt(aiBody, "\"companion_version\"", (int)companionVer);
      companionVer = companionWantVer ? companionWantVer : companionVer;
      companionNeedFetch = false;
      return;
    }
 #if DOC_HEAP_LOG
    LOGF("companion apply heap=%u maxblk=%u minEver=%u\n",
         (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap(), (unsigned)heapMinEver);
 #endif
    // Prefer nested \"fajr\":{\"on\": — scan within each prayer object only (no cross-bleed)
    static const char* names[5] = { "\"fajr\"", "\"dhuhr\"", "\"asr\"", "\"maghrib\"", "\"isha\"" };
    const char* prayers = strstr(aiBody, "\"prayers\"");
    if (prayers) {
      bool anyManual = false;
      for (int i = 0; i < 5; i++) {
        const char* p = strstr(prayers, names[i]);
        if (!p) continue;
        const char* next = nullptr;
        for (int j = i + 1; j < 5; j++) {
          next = strstr(p + 1, names[j]);
          if (next) break;
        }
        const char* end = next ? next : (p + 180);
        const char* on = strstr(p, "\"on\"");
        if (on && on < end && on - p < 48) {
          int v = jsonInt(on, "\"on\"", ds.prayerOn[i] ? 1 : 0);
          ds.prayerOn[i] = (v != 0);
        }
        const char* adj = strstr(p, "\"adj\"");
        if (adj && adj < end && adj - p < 64) {
          int a = jsonInt(adj, "\"adj\"", ds.adj[i < 5 ? (i == 0 ? 0 : i + 1) : 0]);
          int idx = (i == 0) ? 0 : (i + 1);
          if (idx < 6) ds.adj[idx] = (int8_t)a;
        }
        // [FIX-9.0] manual HH:MM — must stay inside this prayer's slice
        const char* man = strstr(p, "\"manual\"");
        if (man && man < end && man - p < 120) {
          const char* colon = strchr(man + 8, ':');  // after "manual"
          if (colon && colon < end) {
            colon++;
            while (*colon == ' ') colon++;
            if (*colon == '"') {
              char tbuf[8] = "";
              jsonString(colon + 1, tbuf, sizeof(tbuf));
              int tm = parseHmToMin(tbuf);
              if (tm >= 0) { prayerManualMin[i] = (int16_t)tm; anyManual = true; }
              else prayerManualMin[i] = -1;
            } else {
              prayerManualMin[i] = -1;  // null / false
            }
          }
        } else {
          prayerManualMin[i] = -1;
        }
      }
      prayerManualMode = anyManual;
      dsSavePrefs();
      prayerYday = -1;
    }
    int vol = jsonInt(aiBody, "\"adhan_vol\"", -1);
    if (vol >= 5 && vol <= 100) {
      // keep for later Adhan-specific volume; do not override Quran volume yet
    }
    const char* sw = strstr(aiBody, "\"salawat\"");
    if (sw) {
      // Device Settings lock: do not overwrite On/interval from sync.
      if (!salawatUserLock) {
        salawatOn = jsonInt(sw, "\"on\"", salawatOn ? 1 : 0) != 0;
        int ev = jsonInt(sw, "\"every\"", (int)salawatEveryMin);
        if (ev >= 1 && ev <= 180) salawatEveryMin = (uint16_t)ev;
      }
      int sv = jsonInt(sw, "\"vol\"", (int)salawatVol);
      if (sv >= 5 && sv <= 100) salawatVol = (uint8_t)sv;
      const char* qarr = strstr(sw, "\"quiet\"");
      if (qarr && qarr - sw < 120) {
        const char* lb = strchr(qarr, '[');
        if (lb) {
          int a = atoi(lb + 1);
          const char* comma = strchr(lb, ',');
          int b = comma ? atoi(comma + 1) : (int)salawatQuietEnd;
          if (a >= 0 && a <= 23) salawatQuietStart = (uint8_t)a;
          if (b >= 0 && b <= 23) salawatQuietEnd = (uint8_t)b;
        }
      }
      const char* darr = strstr(sw, "\"days\"");
      if (darr && darr - sw < 160) {
        const char* lb = strchr(darr, '[');
        uint8_t mask = 0;
        if (lb) {
          const char* p = lb + 1;
          for (int i = 0; i < 7; i++) {
            while (*p == ' ' || *p == ',') p++;
            if (*p == '1') mask |= (uint8_t)(1u << i);
            else if (*p == '0') {}
            p = strchr(p, ',');
            if (!p && i < 6) break;
            if (p) p++;
          }
        }
        if (mask) salawatDays = mask;
      }
      const char* ukey = strstr(sw, "\"url\"");
      if (ukey && ukey - sw < 280) {
        const char* colon = strchr(ukey, ':');
        while (colon && *colon != '"') colon++;
        if (colon && *colon == '"') {
          char u[128];
          jsonString(colon + 1, u, sizeof(u));
          if (u[0] && strcmp(u, salawatUrl) != 0) {
            snprintf(salawatUrl, sizeof(salawatUrl), "%s", u);
            salawatCacheWant = true;
          } else if (u[0]) {
            snprintf(salawatUrl, sizeof(salawatUrl), "%s", u);
          }
        }
      }
    }
    const char* az = strstr(aiBody, "\"azkar\"");
    if (az && az - aiBody < 2200) {
      const char* sessKeys[] = { "\"morning\"", "\"afternoon\"", "\"night\"", "\"waking\"" };
      bool* sessOn[] = { &azkarMorningOn, &azkarAfternoonOn, &azkarNightOn, &azkarWakingOn };
      int* sessMin[] = { &azkarMorningMin, &azkarAfternoonMin, &azkarNightMin, &azkarWakingMin };
      uint32_t* sessItem[] = { &azkarMorningItem, &azkarAfternoonItem, &azkarNightItem, &azkarWakingItem };
      uint8_t* sessVol[] = { &azkarMorningVol, &azkarAfternoonVol, &azkarNightVol, &azkarWakingVol };
      for (int si = 0; si < 4; si++) {
        const char* p = strstr(az, sessKeys[si]);
        if (!p || p - az > 900) continue;
        const char* brace = strchr(p, '{');
        const char* colon = strchr(p, ':');
        if (brace && colon && brace < colon + 8) {
          *sessOn[si] = jsonInt(brace, "\"on\"", *sessOn[si] ? 1 : 0) != 0;
          char tbuf[8] = "";
          jsonFind(brace, "time", tbuf, sizeof(tbuf));
          int tm = parseHmToMin(tbuf);
          if (tm >= 0) *sessMin[si] = tm;
          int iid = jsonInt(brace, "\"item\"", (int)*sessItem[si]);
          if (iid >= 0) *sessItem[si] = (uint32_t)iid;
          int vv = jsonInt(brace, "\"vol\"", (int)*sessVol[si]);
          if (vv >= 5 && vv <= 100) *sessVol[si] = (uint8_t)vv;
        } else {
          *sessOn[si] = jsonInt(az, sessKeys[si], *sessOn[si] ? 1 : 0) != 0;
        }
      }
      azkarAfterPrayerOn = jsonInt(az, "\"after_prayer\"", 0) != 0;
      azkarSpeak = jsonInt(az, "\"speak\"", 1) != 0;
      int ac = jsonInt(az, "\"count\"", (int)azkarItemLimit);
      if (ac >= 1 && ac <= 32) azkarItemLimit = (uint8_t)ac;
    }
    const char* hd = strstr(aiBody, "\"hadith_daily\"");
    if (hd && hd - aiBody < 2200) {
      int dc = jsonInt(hd, "\"count\"", (int)hadithDailyCount);
      if (dc < 0) dc = 0;
      if (dc > 5) dc = 5;
      hadithDailyCount = (uint8_t)dc;
      hadithDailyTimeCount = 0;
      const char* tarr = strstr(hd, "\"times\"");
      if (tarr && tarr - hd < 220) {
        const char* lb = strchr(tarr, '[');
        if (lb) {
          const char* p = lb;
          while (hadithDailyTimeCount < 5) {
            const char* q1 = strchr(p, '"');
            if (!q1) break;
            const char* q2 = strchr(q1 + 1, '"');
            if (!q2) break;
            size_t len = (size_t)(q2 - q1 - 1);
            if (len >= 4 && len < 6) {
              snprintf(hadithDailyTimes[hadithDailyTimeCount], sizeof(hadithDailyTimes[0]),
                       "%.*s", (int)len, q1 + 1);
              hadithDailyTimeCount++;
            }
            p = q2 + 1;
            if (*p == ']') break;
          }
        }
      }
    }
    silentUntil = (uint32_t)jsonInt(aiBody, "\"silent_until\"", (int)silentUntil);
    companionParseFeatures(aiBody);
    companionParseQuran(aiBody);
    lightApplyHello(aiBody);
    {
      const char* tb = strstr(aiBody, "\"tasbih\"");
      if (tb && tb - aiBody < 2200) {
        int tt = jsonInt(tb, "\"target\"", (int)tasbihTarget);
        if (tt == 33 || tt == 99 || tt == 100) tasbihTarget = (uint16_t)tt;
      }
      Preferences tp;
      tp.begin("tsb", false);
      tp.putUShort("tgt", tasbihTarget);
      tp.end();
    }
    companionVer = companionWantVer ? companionWantVer
                                   : (uint32_t)jsonInt(aiBody, "\"companion_version\"", (int)companionVer);
    // [FIX-C1] ensure Salawat has a playable URL after apply
    if (!salawatUrl[0]) {
      snprintf(salawatUrl, sizeof(salawatUrl), "%s", SALAWAT_DEFAULT_URL);
    }
    if (salawatUrlTries < 250) salawatUrlTries++;
    if (salawatUrl[0]) {
      salawatNeedUrl = false;
      salawatCacheWant = true;
    }
    companionSavePack();   // [FIX-D]
    uiApplyCompanionBlock(aiBody);
    featApplyMenu();
    uiGoStartScreen();
    companionNeedFetch = false;
 #if DOC_HEAP_LOG
    LOGF("companion v%u applied, heap=%u maxblk=%u min=%u loopHWM=%u\n",
         (unsigned)companionVer, (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap(),
         (unsigned)heapMinEver, (unsigned)uxTaskGetStackHighWaterMark(nullptr));
 #endif
  }
 
 // Periodic check-in: shows the device online and fetches remote settings.
 static void helloStep() {
   static uint32_t last = 0, wait = 3000, version = 0;
   lockSh();
   bool idle = !sh.active && !sh.ai.open;
   uint32_t gen = sh.ai.gen;
   unlockSh();
   if (!idle || WiFi.status() != WL_CONNECTED) return;
   bool force = claimNeedNow;
   if (!force && millis() - last < wait) return;
   claimNeedNow = false;
   client.stop();
   char helloBody[220];
   {
     char ssClean[33] = "";
     if (WiFi.status() == WL_CONNECTED) {
       String ss = WiFi.SSID();
       size_t j = 0;
       for (size_t i = 0; i < ss.length() && j + 1 < sizeof(ssClean); i++) {
         char c = ss[i];
         if (c == '"' || c == '\\') continue;
         ssClean[j++] = c;
       }
       ssClean[j] = 0;
     }
     int rssi = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;
     const char* wst = (wifiNetStatus == 2) ? "online"
                     : (WiFi.status() == WL_CONNECTED) ? "no_internet" : "offline";
     snprintf(helloBody, sizeof(helloBody),
              "{\"ssid\":\"%s\",\"rssi\":%d,\"wifi\":\"%s\",\"light\":%d,\"light_ts\":%lu,\"companion_ver\":%lu}",
              ssClean, rssi, wst, lightOn ? 1 : 0, (unsigned long)lightTs, (unsigned long)companionVer);
   }
   size_t helloLen = strlen(helloBody);
   helloRunning = true;
   int code = aiOpenRequest(gen, "/api/device/hello", "application/json", helloLen) &&
              aiSend(gen, helloBody, helloLen)
              ? aiReadReply(gen) : 0;
   helloRunning = false;
   aiClient.stop();
   last = millis();
   if (code != 200) {
     lockSh();
     bool cutOff = sh.active || sh.docWant || gen != sh.ai.gen;
     unlockSh();
     if (cutOff) { wait = 5000; return; }       // the user pressed something: try again soon
     LOGF("hello failed: %d netFail=%u wifi=%d free=%u maxblk=%u\n",
          code, (unsigned)netFailReason, (int)WiFi.status(),
          (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMaxAllocHeap());
     if (code == 401 || code == 403) {
       claimFailReason = 4;                     // Wrong device ID/token
     } else if (netFailReason == 1) {
       claimFailReason = 1;                     // Low memory
     } else if (WiFi.status() != WL_CONNECTED || netFailReason == 2) {
       claimFailReason = 2;                     // No internet
       wifiNetStatus = 0;
     } else if (netFailReason == 3 || code == 0 || code == 502 || code == 503 || code == 504) {
       claimFailReason = 3;                     // Server waking up (Render cold start)
       wifiNetStatus = 1;
     } else {
       claimFailReason = 3;
       wifiNetStatus = 1;
     }
     if (!deviceLinked) claimHelloResult = -2;
     wait = 60000UL;
     dirty = true;
     return;
   }
   claimFailReason = 0;
   netFailReason = 0;
   wifiNetStatus = 2;
   wifiLastHelloOk = millis();
   wifiFailMsg[0] = 0;
   // [FIX-B6] idle linked poll ~45s so app settings arrive quickly; busy path keeps HELLO_MS
   wait = HELLO_IDLE_MS;
    proApplyHelloBody();                 // always refresh Pro / claim / link
    lightApplyHello(aiBody);
    wifiApplyHelloCmd(aiBody);
    // [FIX-9.2.2] Server/app must never change device clock or timezone.
   uint32_t v = (uint32_t)jsonInt(aiBody, "\"config_version\"", 0);
    if (v == 0) v = 1;
    if (v == version && version != 0) return;     // apply only when changed
   version = v;
  
    DeviceSettings pending;
    dsDefaults(pending);
    pending.configVersion = v;
    pending.volume = jsonInt(aiBody, "\"volume\"", -1);
    pending.reciter = jsonInt(aiBody, "\"reciter\"", -1);
    pending.lat = jsonFloat(aiBody, "\"latitude\"", pending.lat);
    pending.lon = jsonFloat(aiBody, "\"longitude\"", pending.lon);
    char tmp[96];
    if (jsonFind(aiBody, "content_url", tmp, sizeof(tmp)) && tmp[0])
      snprintf(pending.contentUrl, sizeof(pending.contentUrl), "%s", tmp);
    // Keep device timezone; cloud must not change it.
    snprintf(pending.timezone, sizeof(pending.timezone), "%s", ds.timezone);
    if (jsonFind(aiBody, "method", tmp, sizeof(tmp))) pending.method = methodFromName(tmp);
    if (jsonFind(aiBody, "asr", tmp, sizeof(tmp))) pending.asr = asrFromName(tmp);
    if (jsonFind(aiBody, "high_lat", tmp, sizeof(tmp))) pending.highLat = highLatFromName(tmp);
    pending.adj[PT_FAJR] = (int8_t)jsonInt(aiBody, "\"adj_fajr\"", 0);
    pending.adj[PT_SUNRISE] = (int8_t)jsonInt(aiBody, "\"adj_sunrise\"", 0);
    pending.adj[PT_DHUHR] = (int8_t)jsonInt(aiBody, "\"adj_dhuhr\"", 0);
    pending.adj[PT_ASR] = (int8_t)jsonInt(aiBody, "\"adj_asr\"", 0);
    pending.adj[PT_MAGHRIB] = (int8_t)jsonInt(aiBody, "\"adj_maghrib\"", 0);
    pending.adj[PT_ISHA] = (int8_t)jsonInt(aiBody, "\"adj_isha\"", 0);
    pending.prayerOn[0] = jsonInt(aiBody, "\"prayer_fajr\"", 1) != 0;
    pending.prayerOn[1] = jsonInt(aiBody, "\"prayer_dhuhr\"", 1) != 0;
    pending.prayerOn[2] = jsonInt(aiBody, "\"prayer_asr\"", 1) != 0;
    pending.prayerOn[3] = jsonInt(aiBody, "\"prayer_maghrib\"", 1) != 0;
    pending.prayerOn[4] = jsonInt(aiBody, "\"prayer_isha\"", 1) != 0;
  
   lockSh();
    cfgPending = pending;
    sh.cfgVolume = pending.volume;
    sh.cfgReciter = pending.reciter;
   sh.cfgNew = true;
   unlockSh();
 }
 
 // true if there was a recording to handle
 static bool aiNetStep() {
   lockSh();
   bool have = sh.ai.recReady;
   uint32_t gen = sh.ai.recGen;
   if (have) { sh.ai.recReady = false; sh.ai.busy = true; }
   unlockSh();
   if (!have) return false;
   if (!aiStale(gen)) aiAnswerQuestion(gen);
   lockSh(); bool speaking = sh.active && sh.first.surah == 0; unlockSh();
   if (!speaking) aiClient.stop();              // else reuse it to fetch the voice
   recFree();
   lockSh(); sh.ai.busy = false; unlockSh();
   return true;
 }
 
 static bool salawatCacheStep();
 
 static void netTask(void*) {
   uint32_t doneGen = 0;
   uint32_t companionNext = 0;
   for (;;) {
     if (aiNetStep()) continue;
 
     lockSh();
     uint32_t gen = sh.gen;
     bool aiOpen = sh.ai.open;
     bool run = sh.active && gen != doneGen;
     Clip c = sh.first;
     bool continuous = sh.continuous;
     unlockSh();
 
     if (aiOpen && client.connected()) client.stop();   // give the AI the memory
 
     // [FIX-9.2] 1) Audio the user asked for always comes first.
     if (run) {
       doneGen = gen;
       // CONTENT_SURAH and Quran both use "client"; AI voice and Pro audio use aiClient.
       for (;;) {
         bool aborted = false;
         PError err = fetchClip(gen, c, aborted);
         if (aborted) break;
         if (err != PE_NONE || !continuous) {
           lockSh();
           if (gen == sh.gen) {
             sh.netError = err;
             sh.errorClip = c;
             sh.netFinished = true;
           }
           unlockSh();
           break;
         }
         c = nextClip(c);
       }
       client.stop();                         // never leave two secure links open
       aiClient.stop();
       continue;
     }
 
     // 2) Then a list / page the user is waiting for.
     lockSh();
     bool busy = sh.active || sh.ai.open;
     uint32_t aiGen = sh.ai.gen;
     bool wantDoc = sh.docWant && !busy;
     uint32_t docGen = sh.docGen;
     unlockSh();
     if (wantDoc) {
       docFetchOnce(docGen);
       vTaskDelay(pdMS_TO_TICKS(5));
       continue;
     }
 
     // 3) Background jobs only when nothing else is happening. They never block the above.
     if (!busy && WiFi.status() == WL_CONNECTED) {
       if (proPollWant) {
         proPollWant = false;
         proStatusFetch(aiGen);
       } else if (companionNeedFetch && deviceLinked &&
                  (int32_t)(millis() - companionNext) >= 0) {
         companionNext = millis() + 15000UL;  // retry soon so Device screens apply <~60s
         companionFetch(aiGen);
       } else {
         weatherFetchOnce();
         salawatCacheStep();
         helloStep();
       }
     }
     vTaskDelay(pdMS_TO_TICKS(20));
   }
 }
 
 // =====================================================================
 //                    AUDIO TASK (ring -> MP3 -> I2S)
 // =====================================================================
 static uint8_t  inBuf[IN_SIZE + 64];
 static size_t   inLen = 0;
  static int16_t* const pcm = (int16_t*)workBuf;          // decoder output, then stereo I2S block
 static uint32_t i2sRate = 44100;
 static int32_t  curGain = 0;            // Q15
 static uint32_t clipRate = 0;           // locked by the first good frame
 static uint32_t clipSamples = 0;
 static uint32_t clipKbps = 0;
 
 static bool i2sInit() {
   i2s_chan_config_t cc = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    cc.dma_desc_num = 6;
    cc.dma_frame_num = 384;                 // 9 KB total, ~52 ms at 44.1 kHz
   cc.auto_clear = true;                   // silence (not a loop) when we stop writing
   if (i2s_new_channel(&cc, &i2sTx, nullptr) != ESP_OK) return false;
 
   i2s_std_config_t sc = {};
   sc.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(i2sRate);
   sc.slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO);
   sc.gpio_cfg.mclk = I2S_GPIO_UNUSED;
   sc.gpio_cfg.bclk = (gpio_num_t)I2S_BCLK;
   sc.gpio_cfg.ws   = (gpio_num_t)I2S_LRC;
   sc.gpio_cfg.dout = (gpio_num_t)I2S_DOUT;
   sc.gpio_cfg.din  = I2S_GPIO_UNUSED;
   if (i2s_channel_init_std_mode(i2sTx, &sc) != ESP_OK) return false;
   return i2s_channel_enable(i2sTx) == ESP_OK;
 }
 
 static void i2sClose(i2s_chan_handle_t& h) {
   if (!h) return;
   i2s_channel_disable(h);
   i2s_del_channel(h);
   h = nullptr;
 }
 
 // The ESP32-C3 has one I2S unit: it is either the speaker or the microphone.
 static bool micInit() {
   i2s_chan_config_t cc = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
   cc.dma_desc_num = 6;
   cc.dma_frame_num = 256;
   if (i2s_new_channel(&cc, nullptr, &i2sRx) != ESP_OK) return false;
 
   i2s_std_config_t sc = {};
   sc.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(MIC_RATE);
   sc.slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO);
   sc.gpio_cfg.mclk = I2S_GPIO_UNUSED;
   sc.gpio_cfg.bclk = (gpio_num_t)I2S_BCLK;
   sc.gpio_cfg.ws   = (gpio_num_t)I2S_LRC;
   sc.gpio_cfg.dout = I2S_GPIO_UNUSED;
   sc.gpio_cfg.din  = (gpio_num_t)MIC_DIN;
   if (i2s_channel_init_std_mode(i2sRx, &sc) != ESP_OK) return false;
   gpio_set_pull_mode((gpio_num_t)MIC_DIN, GPIO_PULLDOWN_ONLY);   // unused slot reads 0
   return i2s_channel_enable(i2sRx) == ESP_OK;
 }
 
 static void i2sSetRate(uint32_t rate) {
   if (rate == i2sRate) return;
   i2s_std_clk_config_t clk = I2S_STD_CLK_DEFAULT_CONFIG(rate);
   i2s_channel_disable(i2sTx);
   i2s_channel_reconfig_std_clock(i2sTx, &clk);
   i2s_channel_enable(i2sTx);
   i2sRate = rate;
 }
 
 static void i2sWrite(const int16_t* d, size_t bytes) {
   const uint8_t* p = (const uint8_t*)d;
   while (bytes > 0) {
     size_t w = 0;
     esp_err_t e = i2s_channel_write(i2sTx, p, bytes, &w, pdMS_TO_TICKS(500));
     p += w;
     bytes -= w;
     if (e != ESP_OK && w == 0) break;
   }
 }
 
 // Top up the decoder window from the current clip only.
 static void refillInput(uint32_t gen) {
   lockSh();
   if (gen == sh.gen && sh.qCount > 0) {
     ClipEntry& e = sh.q[sh.qHead];
     uint32_t limit = e.done ? e.end : sh.wr;
     size_t have = (size_t)(limit - sh.rd);
     size_t room = IN_SIZE - inLen;
     size_t k = have < room ? have : room;
     if (k > 0) {
       size_t at = sh.rd % RING_SIZE;
       size_t first = (k < RING_SIZE - at) ? k : RING_SIZE - at;
       memcpy(inBuf + inLen, ringBuf + at, first);
       memcpy(inBuf + inLen + first, ringBuf, k - first);
       inLen += k;
       sh.rd += k;
     }
   }
   unlockSh();
 }
 
 static void dropInput(size_t n) {
   if (n > inLen) n = inLen;
   memmove(inBuf, inBuf + n, inLen - n);
   inLen -= n;
 }
 
 // Decode one MP3 frame and play it, ramping the gain toward "target".
 // false = not enough data for a whole frame.
 static bool playFrame(int32_t target) {
   while (inLen >= 8) {
     int off = MP3FindSyncWord(inBuf, (int)inLen);
     if (off < 0) { dropInput(inLen - 1); return false; }
     if (off > 0) { dropInput(off); continue; }
 
     unsigned char* ptr = inBuf;
     int left = (int)inLen;
     int err = MP3Decode(mp3, &ptr, &left, pcm, 0);
 
     if (err == ERR_MP3_INDATA_UNDERFLOW) {
       if (inLen >= IN_SIZE) { dropInput(1); continue; }
       return false;
     }
     size_t used = inLen - (size_t)left;
     if (err != ERR_MP3_NONE) {
       dropInput((err == ERR_MP3_MAINDATA_UNDERFLOW && used > 0) ? used : 1);
       continue;
     }
     dropInput(used > 0 ? used : 1);
 
     MP3FrameInfo fi;
     MP3GetLastFrameInfo(mp3, &fi);
     if (fi.outputSamps <= 0 || fi.nChans < 1 || fi.samprate < 8000) continue;
     if (clipRate == 0) { clipRate = fi.samprate; clipKbps = fi.bitrate / 1000; }
     else if ((uint32_t)fi.samprate != clipRate) continue;   // false sync inside junk
     i2sSetRate(clipRate);
 
     int frames = fi.outputSamps / fi.nChans;
     int32_t step = 32767 / (int32_t)(clipRate * FADE_MS / 1000) + 1;
     // mono mix, volume ramp, duplicate to L+R (in place)
     if (fi.nChans == 2)
       for (int i = 0; i < frames; i++) pcm[i] = (int16_t)(((int32_t)pcm[2 * i] + pcm[2 * i + 1]) / 2);
     for (int i = 0; i < frames; i++) {
       if (curGain < target)      { curGain += step; if (curGain > target) curGain = target; }
       else if (curGain > target) { curGain -= step; if (curGain < target) curGain = target; }
       pcm[i] = (int16_t)(((int32_t)pcm[i] * curGain) >> 15);
     }
     for (int i = frames - 1; i >= 0; i--) pcm[2 * i + 1] = pcm[2 * i] = pcm[i];
 
     i2sWrite(pcm, (size_t)frames * 4);
     clipSamples += frames;
     return true;
   }
   return false;
 }
 
 // Fade to zero using one more frame, so Stop / Pause / Next never click.
 static void fadeOut() {
   if (curGain > 0) playFrame(0);
   curGain = 0;
 }
 
 static void publish(uint32_t gen, PState state, const Clip* clip) {
   lockSh();
   if (gen == sh.gen) {
     sh.st.gen = gen;
     sh.st.state = state;
     if (clip) {
       sh.st.clip = *clip;
       float prog = 0.0f;
       uint32_t total = 0;
       if (sh.qCount > 0) {
         ClipEntry& e = sh.q[sh.qHead];
         if (e.len > 0) {
           uint32_t used = sh.rd - e.start;
           used = used > inLen ? used - inLen : 0;
           prog = (float)used / (float)e.len;
           if (prog > 1.0f) prog = 1.0f;
           if (clipKbps > 0) total = (uint32_t)((uint64_t)e.len * 8 / clipKbps);
         }
       }
       sh.st.progress = prog;
       sh.st.totalMs = total;
       sh.st.elapsedMs = clipRate ? (uint32_t)((uint64_t)clipSamples * 1000 / clipRate) : 0;
     }
   }
   unlockSh();
 }
 
 // ---------------- microphone ----------------
 static bool     micOn = false;
 static uint32_t micWarm = 0;
 static bool     recActive = false;   // the audio task owns an unfinished recording
 static uint32_t recGen = 0;
 static size_t   recGood = 0;         // bytes of complete FLAC blocks
 
 static void recFreeIfMine() {
   if (recActive) { recActive = false; recFree(); }
 }
 
 struct MicBufs {                     // allocated only while the mic is on
   int32_t raw[256 * 2];
   int16_t block[FLAC_BLOCK];
   uint8_t frame[2200];
 };
 static MicBufs* micBufs = nullptr;
 
 static void micStop() {
   if (!micOn) return;
   recFreeIfMine();
   i2sClose(i2sRx);
   free(micBufs);
   micBufs = nullptr;
   micOn = false;
   lockSh(); sh.ai.micReady = false; unlockSh();
   while (!i2sInit()) { i2sClose(i2sTx); vTaskDelay(pdMS_TO_TICKS(200)); }
 }
 
 static void micStep() {
   static size_t   fill = 0;
   static uint32_t frameNo = 0, held = 0, tail = 0;
   static int32_t  dc = 0;
   static int      peak = 0;
 
   if (!micOn) {
     static const int16_t quiet[256] = {};
     for (uint32_t i = 0; i < i2sRate / 10 / 128 + 1; i++) i2sWrite(quiet, sizeof(quiet));
     i2sClose(i2sTx);
     pinMode(I2S_DOUT, OUTPUT);              // amplifier data line low = silent speaker
     digitalWrite(I2S_DOUT, LOW);
     if (mp3) { MP3FreeDecoder(mp3); mp3 = nullptr; }   // more room for the AI
     if (!micBufs) micBufs = (MicBufs*)malloc(sizeof(MicBufs));
     if (!micBufs || !micInit()) {
       i2sClose(i2sRx);
       lockSh(); uint32_t g = sh.ai.gen; unlockSh();
       aiFail(g, "Mic start failed");
       vTaskDelay(pdMS_TO_TICKS(500));
       micOn = true;                          // so micStop() restores the speaker
       return;
     }
     micOn = true;
     micWarm = 0;
     dc = 0;
   }
   if (!i2sRx || !micBufs) { vTaskDelay(pdMS_TO_TICKS(20)); return; }
   int32_t* const raw = micBufs->raw;
   int16_t* const block = micBufs->block;
   uint8_t* const frame = micBufs->frame;
 
   size_t bytes = 0;
   i2s_channel_read(i2sRx, raw, sizeof(micBufs->raw), &bytes, pdMS_TO_TICKS(100));
   int n = bytes / 8;
   if (n <= 0) { vTaskDelay(pdMS_TO_TICKS(5)); return; }
 
   static int16_t mono[256];
   int blockPeak = 0;
   for (int i = 0; i < n; i++) {
     // only one slot carries the microphone, the other reads zero
     int32_t x = (raw[2 * i] >> MIC_SHIFT) + (raw[2 * i + 1] >> MIC_SHIFT);
     dc += (x - (dc >> 8));                   // remove the mic's DC offset
     int32_t y = x - (dc >> 8);
     if (y > 32767) y = 32767;
     if (y < -32768) y = -32768;
     mono[i] = (int16_t)y;
     int a = y < 0 ? -y : y;
     if (a > blockPeak) blockPeak = a;
   }
   if (micWarm < MIC_WARMUP) { micWarm += n; return; }
 
   lockSh();
   sh.ai.micReady = true;
   bool want = sh.ai.phase == AI_RECORDING;
   uint32_t gen = sh.ai.gen;
   unlockSh();
 
   if (!want) { recFreeIfMine(); return; }
 
   if (!recActive || recGen != gen) {         // a new question starts
     recFree();
     recActive = true;
     recGen = gen;
     fill = 0; frameNo = 0; held = 0; tail = 0; peak = 0; recGood = 0;
     if (!talkHeld) {                         // released before the mic was ready
       recActive = false;
       aiFail(gen, "Hold 5 and speak");
       return;
     }
   }
 
   if (talkHeld) { held += tail + n; tail = 0; }
   else tail += n;
   if (blockPeak > peak) peak = blockPeak;
 
   bool full = false;
   for (int i = 0; i < n && !full; i++) {
     block[fill++] = mono[i];
     if (fill == FLAC_BLOCK) {
       size_t len = flacFrame(block, frameNo, frame);
       lockSh();
       if (gen == sh.ai.gen) {
         if (recAppend(frame, len)) { rec.samples += FLAC_BLOCK; frameNo++; }
         else full = true;                    // memory limit: send what we have
       }
       unlockSh();
       if (full) rec.len = recGood;           // drop a half-stored block
       else recGood = rec.len;
       fill = 0;
       if (rec.samples + FLAC_BLOCK > REC_MAX) full = true;
     }
   }
 
   int level = blockPeak / 80;
   lockSh();
   if (gen == sh.ai.gen) {
     sh.ai.level = level > 100 ? 100 : level;
     sh.ai.recMs = (uint32_t)((uint64_t)(rec.samples + fill) * 1000 / MIC_RATE);
   }
   unlockSh();
 
   if (!full && (talkHeld || tail < REC_TAIL)) return;
 
   // ---- finished ----
   recActive = false;
   if (held < REC_MIN) { recFree(); aiFail(gen, "Hold 5 and speak"); return; }
   if (peak < REC_SILENT) { recFree(); aiFail(gen, "Mic silent: check it"); return; }
   if (fill > 0 && !full) {                   // pad and store the last block
     memset(block + fill, 0, (FLAC_BLOCK - fill) * sizeof(int16_t));
     size_t len = flacFrame(block, frameNo, frame);
     lockSh();
     if (gen == sh.ai.gen && recAppend(frame, len)) { rec.samples += FLAC_BLOCK; recGood = rec.len; }
     unlockSh();
     rec.len = recGood;
   }
   lockSh();
   if (gen == sh.ai.gen) {
     sh.ai.phase = AI_LISTENED;
     sh.ai.recGen = gen;
     sh.ai.recReady = true;                   // the network task owns it now
     unlockSh();
   } else {
     unlockSh();
     recFree();
   }
 }
 
 static void audioTask(void*) {
   static int16_t zeros[256];
   uint32_t gen = 0;
   bool haveClip = false;
   bool buffering = true;
   uint32_t gapLeft = 0;          // silence still to play (in sample frames)
   uint8_t lastSurah = 0;
   Clip cur = {1, 1, 0};
 
   for (;;) {
     lockSh();
     uint32_t g = sh.gen;
     bool active = sh.active;
     bool paused = sh.paused;
     float v = sh.volume;
     bool wantMic = sh.ai.open;
     unlockSh();
     int32_t volGain = (int32_t)(v * v * 32767.0f);     // natural-feeling volume curve
 
     if (g != gen) {                       // new session or Stop
       fadeOut();
       gen = g;
       inLen = 0;
       haveClip = false;
       buffering = true;
       gapLeft = 0;
       lastSurah = 0;
     }
     if (wantMic && !active) { micStep(); continue; }
     if (micOn) micStop();
      if (!active) {
        // Soft offline beeps (Adhan fallback). Never runs during AI mic or playback.
        lockSh(); uint8_t beeps = sh.beepLeft; unlockSh();
        if (beeps > 0 && i2sTx) {
          i2sSetRate(22050);
          const int toneN = 22050 * 120 / 1000;     // ~120 ms
          const int gapN  = 22050 * 120 / 1000;
          for (int i = 0; i < toneN; i++) {
            int16_t s = ((i / 12) & 1) ? 1800 : -1800;   // soft ~880 Hz
            pcm[0] = pcm[1] = s;
            i2sWrite(pcm, 4);
          }
          for (int i = 0; i < gapN; i++) {
            pcm[0] = pcm[1] = 0;
            i2sWrite(pcm, 4);
          }
          lockSh();
          if (sh.beepLeft > 0) sh.beepLeft--;
          unlockSh();
          continue;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
        continue;
      }
 
     if (paused) {
       fadeOut();
       publish(gen, PS_PAUSED, nullptr);
       vTaskDelay(pdMS_TO_TICKS(10));
       continue;
     }
 
     if (!haveClip) {
       lockSh();
       bool have = sh.qCount > 0;
       Clip c = have ? sh.q[sh.qHead].clip : cur;
       bool finished = !have && sh.netFinished && gen == sh.gen;
       if (finished) {
         sh.active = false;
         sh.st.state = sh.netError ? PS_ERROR : PS_FINISHED;
         sh.st.error = sh.netError;
         if (sh.netError) sh.st.clip = sh.errorClip;
       }
       unlockSh();
       if (finished) { curGain = 0; continue; }
       if (!have) {
         publish(gen, PS_BUFFERING, nullptr);
         vTaskDelay(pdMS_TO_TICKS(10));
         continue;
       }
       cur = c;
       haveClip = true;
       inLen = 0;
       clipRate = 0;
       clipSamples = 0;
       clipKbps = 0;
       if (lastSurah) gapLeft = i2sRate * (lastSurah == cur.surah ? GAP_AYAH_MS : GAP_SURAH_MS) / 1000;
       lastSurah = cur.surah;
       // fresh decoder state for every file
       if (mp3) MP3FreeDecoder(mp3);
       mp3 = MP3InitDecoder();
     }
 
     if (!mp3) {                           // very unlikely: retry the allocation
       vTaskDelay(pdMS_TO_TICKS(50));
       mp3 = MP3InitDecoder();
       continue;
     }
 
     if (gapLeft > 0) {                    // pause between ayahs, still responsive
       uint32_t n = gapLeft < 128 ? gapLeft : 128;
       i2sWrite(zeros, n * 4);
       gapLeft -= n;
       continue;
     }
 
     lockSh();
     if (gen != sh.gen || sh.qCount == 0) { unlockSh(); continue; }
     bool done = sh.q[sh.qHead].done;
     size_t buffered = (size_t)(sh.wr - sh.rd);
     unlockSh();
 
     if (buffering) {
       if (!done && buffered + inLen < PREBUFFER) {
         publish(gen, PS_BUFFERING, &cur);
         vTaskDelay(pdMS_TO_TICKS(10));
         continue;
       }
       buffering = false;
     }
 
     refillInput(gen);
 
     lockSh();
     if (gen != sh.gen || sh.qCount == 0) { unlockSh(); continue; }
     done = sh.q[sh.qHead].done;
     uint32_t limit = done ? sh.q[sh.qHead].end : sh.wr;
     size_t unread = (size_t)(limit - sh.rd);
     unlockSh();
 
     bool runningDry = !done && (unread + inLen) < LOW_WATER;
     bool played = playFrame(runningDry ? 0 : volGain);
 
     if (runningDry) {
       curGain = 0;
       buffering = true;                   // wait for a healthy buffer again
       continue;
     }
 
     if (played) {
       publish(gen, PS_PLAYING, &cur);
     } else if (done && unread == 0) {     // clip finished
       publish(gen, PS_PLAYING, &cur);
       lockSh();
       if (gen == sh.gen && sh.qCount > 0) {
         sh.rd = sh.q[sh.qHead].end;
         sh.qHead = (sh.qHead + 1) % CLIP_SLOTS;
         sh.qCount--;
       }
       unlockSh();
       haveClip = false;
     } else {
       vTaskDelay(1);
     }
   }
 }
 
 // =====================================================================
 //                            UI STATE
 // =====================================================================
 // screen declared earlier for Part 6/7 helpers
 Screen prevScreen = SCR_HOME;
  int homeSel = 0;   // 0 Quran .. 7 Settings
  int homeTop = 0;   // first visible home row
 int setSel = 0;    // 0 Reciter, 1 Volume, 2 Wi-Fi, 3 Light, 4 Device Info
  static const int HOME_VISIBLE = 4;
 
 PlayMode playMode = MODE_SURAH;
 
 int reciterIdx = 0;
 float volLevel = 0.70f;  // 0.05 .. 1.00
 
 bool paused = false;
 bool stepPending = false;    // Next/Prev pressed, waiting before loading
 uint32_t stepAt = 0;
 uint32_t playGen = 0;
 Status ui = {};              // latest player status
 const char* bootReason = "?";
 
 BootPhase bootPhase = BOOT_WIFI;
 uint32_t bootStart = 0;
 
 // AI page
 Screen aiReturn = SCR_HOME, aiReturnPrev = SCR_HOME;
 AiPhase aiPhase = AI_IDLE;
 bool aiReady = false, aiBusy = false;
 uint8_t aiLevel = 0;
 uint32_t aiRecMs = 0, aiShownId = 0;
 char aiError[24] = "";
 static const int AI_COLS = 25, AI_ROWS = 5, AI_MAXLINES = 90;
 char aiLines[AI_MAXLINES][AI_COLS + 1];
 int aiLineCount = 0, aiScroll = 0;
 
 // =====================================================================
 //                              UI DRAWING
 //   Display 128x64, text drawn with setFontPosTop() (y = top of text)
 //   Layout:  0-9 status bar | 10 line | 12-53 content | 54 line | 56-62 footer
 // =====================================================================
 
 static void txtC(int y, const char* s) {
   u8g2.drawStr((128 - u8g2.getStrWidth(s)) / 2, y, s);
 }
 
 // ---------------- Wi-Fi + Light helpers (compact) ----------------
 static void lightLoadPrefs() {
   Preferences p;
   p.begin("lite", true);
   lightOn = p.getBool("on", true);
   lightTs = p.getUInt("ts", 0);
   p.end();
 }
 
 static void lightSavePrefs() {
   Preferences p;
   p.begin("lite", false);
   p.putBool("on", lightOn);
   p.putUInt("ts", lightTs);
   p.end();
 }
 
 static void lightApply() {
   if (!ledReady) return;
   if (!lightOn) ledcWrite(LED_PIN, 0);
 }
 
 static void wifiLoadHold() {
   Preferences p;
   p.begin("wifi", true);
   wifiHold = p.getBool("hold", false);
   p.end();
 }
 
 static void wifiSetHold(bool hold) {
   wifiHold = hold;
   Preferences p;
   p.begin("wifi", false);
   p.putBool("hold", hold);
   p.end();
 }
 
 static void wifiUpsertSaved(const char* ssid, const char* pass) {
   if (!ssid || !ssid[0]) return;
   Preferences p;
   p.begin("wifi", false);
   p.putString("ssid", ssid);
   p.putString("pass", pass ? pass : "");
   uint8_t n = (uint8_t)p.getUChar("n", 0);
   if (n > WIFI_SAVED_MAX) n = 0;
   int found = -1;
   char key[4], buf[WIFI_SSID_MAX + 1];
   for (uint8_t i = 0; i < n; i++) {
     snprintf(key, sizeof(key), "s%u", (unsigned)i);
     String s = p.getString(key, "");
     if (s.equals(ssid)) { found = (int)i; break; }
   }
   if (found < 0) {
     if (n >= WIFI_SAVED_MAX) {
       for (uint8_t i = 1; i < WIFI_SAVED_MAX; i++) {
         snprintf(key, sizeof(key), "s%u", (unsigned)i);
         String s = p.getString(key, "");
         snprintf(buf, sizeof(buf), "s%u", (unsigned)(i - 1));
         p.putString(buf, s);
         snprintf(key, sizeof(key), "p%u", (unsigned)i);
         String pw = p.getString(key, "");
         snprintf(buf, sizeof(buf), "p%u", (unsigned)(i - 1));
         p.putString(buf, pw);
       }
       found = WIFI_SAVED_MAX - 1;
       n = WIFI_SAVED_MAX;
     } else {
       found = (int)n;
       n++;
     }
   }
   snprintf(key, sizeof(key), "s%u", (unsigned)found);
   p.putString(key, ssid);
   snprintf(key, sizeof(key), "p%u", (unsigned)found);
   p.putString(key, pass ? pass : "");
   p.putUChar("n", n);
   p.end();
 }
 
 static uint8_t wifiSavedCount() {
   Preferences p;
   p.begin("wifi", true);
   uint8_t n = (uint8_t)p.getUChar("n", 0);
   if (n == 0) {
     String s = p.getString("ssid", "");
     if (s.length()) n = 1;
   }
   p.end();
   return n > WIFI_SAVED_MAX ? WIFI_SAVED_MAX : n;
 }
 
 static bool wifiSavedGet(uint8_t i, char* ssid, size_t sn, char* pass, size_t pn) {
   Preferences p;
   p.begin("wifi", true);
   uint8_t n = (uint8_t)p.getUChar("n", 0);
   if (n == 0) {
     String s = p.getString("ssid", "");
     String pw = p.getString("pass", "");
     p.end();
     if (i != 0 || !s.length()) return false;
     snprintf(ssid, sn, "%s", s.c_str());
     if (pass && pn) snprintf(pass, pn, "%s", pw.c_str());
     return true;
   }
   if (i >= n || i >= WIFI_SAVED_MAX) { p.end(); return false; }
   char key[4];
   snprintf(key, sizeof(key), "s%u", (unsigned)i);
   String s = p.getString(key, "");
   snprintf(key, sizeof(key), "p%u", (unsigned)i);
   String pw = p.getString(key, "");
   p.end();
   if (!s.length()) return false;
   snprintf(ssid, sn, "%s", s.c_str());
   if (pass && pn) snprintf(pass, pn, "%s", pw.c_str());
   return true;
 }
 
 static void wifiSavedForget(uint8_t i) {
   Preferences p;
   p.begin("wifi", false);
   uint8_t n = (uint8_t)p.getUChar("n", 0);
   if (n == 0) {
     String cur = p.getString("ssid", "");
     char s0[WIFI_SSID_MAX + 1];
     if (wifiSavedGet(0, s0, sizeof(s0), nullptr, 0) && i == 0) {
       p.putString("ssid", "");
       p.putString("pass", "");
       p.putUChar("n", 0);
     }
     p.end();
     return;
   }
   if (i >= n) { p.end(); return; }
   char key[4], buf[WIFI_SSID_MAX + 1];
   for (uint8_t j = i; j + 1 < n; j++) {
     snprintf(key, sizeof(key), "s%u", (unsigned)(j + 1));
     String s = p.getString(key, "");
     snprintf(buf, sizeof(buf), "s%u", (unsigned)j);
     p.putString(buf, s);
     snprintf(key, sizeof(key), "p%u", (unsigned)(j + 1));
     String pw = p.getString(key, "");
     snprintf(buf, sizeof(buf), "p%u", (unsigned)j);
     p.putString(buf, pw);
   }
   n--;
   p.putUChar("n", n);
   char cur[WIFI_SSID_MAX + 1];
   snprintf(cur, sizeof(cur), "%s", p.getString("ssid", "").c_str());
   char gone[WIFI_SSID_MAX + 1] = "";
   // active ssid cleared only if it matches forgotten — handled by caller if needed
   (void)cur; (void)gone;
   p.end();
 }
 
 static bool wifiConnectCreds(const char* ssid, const char* pass, uint32_t waitMs) {
   if (!ssid || !ssid[0]) return false;
   wifiSetHold(false);
   WiFi.mode(WIFI_STA);
   WiFi.setSleep(false);
   WiFi.setAutoReconnect(true);
   WiFi.disconnect(false, false);
   delay(50);
   WiFi.begin(ssid, pass ? pass : "");
   uint32_t t0 = millis();
   while (WiFi.status() != WL_CONNECTED && millis() - t0 < waitMs) {
     delay(100);
     yield();
   }
   if (WiFi.status() == WL_CONNECTED) {
     wifiUpsertSaved(ssid, pass ? pass : "");
     return true;
   }
   return false;
 }
 
 static bool wifiProbeInternet() {
   if (WiFi.status() != WL_CONNECTED) { wifiNetStatus = 0; return false; }
   WiFiClientSecure c;
   c.setInsecure();
   c.setTimeout(4);
   bool ok = c.connect(BACKEND_HOST, 443);
   c.stop();
   if (ok) {
     wifiNetStatus = 2;
     wifiFailMsg[0] = 0;
     return true;
   }
   wifiNetStatus = 1;
   snprintf(wifiFailMsg, sizeof(wifiFailMsg), "No internet");
   return false;
 }
 
 static void wifiDisconnectKeepLink() {
   wifiSetHold(true);
   WiFi.setAutoReconnect(false);
   WiFi.disconnect(true);
   wifiNetStatus = 0;
   wifiFailMsg[0] = 0;
   dirty = true;
 }
 
 static void wifiTrySavedFallback() {
   char ss[WIFI_SSID_MAX + 1], pw[WIFI_PASS_MAX + 1];
   uint8_t n = wifiSavedCount();
   for (uint8_t i = 0; i < n; i++) {
     if (!wifiSavedGet(i, ss, sizeof(ss), pw, sizeof(pw))) continue;
     if (wifiPrevSsid[0] && !strcmp(ss, wifiPrevSsid)) continue;
     if (wifiConnectCreds(ss, pw, 12000) && wifiProbeInternet()) {
       snprintf(wifiFailMsg, sizeof(wifiFailMsg), "Using %.16s", ss);
       return;
     }
   }
   snprintf(wifiFailMsg, sizeof(wifiFailMsg), "No internet");
   wifiNetStatus = (WiFi.status() == WL_CONNECTED) ? 1 : 0;
 }
 
 // Reconnect to any saved network whenever it is in range (unless the user disconnected).
 static void wifiKeepAlive() {
   static uint32_t lastTry = 0;
   static uint8_t slot = 0;
   if (wifiHold || wifiCmdPhase != 0 || WiFi.status() == WL_CONNECTED) {
     lastTry = millis();
     return;
   }
   if (millis() - lastTry < 15000UL) return;
   lastTry = millis();
   uint8_t n = wifiSavedCount();
   if (!n) return;
   char ss[WIFI_SSID_MAX + 1], pw[WIFI_PASS_MAX + 1] = "";
   if (!wifiSavedGet(slot++ % n, ss, sizeof(ss), pw, sizeof(pw))) return;
   WiFi.setAutoReconnect(true);
   WiFi.disconnect(false, false);
   WiFi.begin(ss, pw);
 }
 
 static void wifiCmdTick() {
   if (wifiCmdPhase == 0) return;
   if (wifiCmdPhase == 1) {
     if (WiFi.status() == WL_CONNECTED) {
       wifiCmdPhase = 2;
       wifiCmdDeadline = millis() + 45000UL;
       return;
     }
     if ((int32_t)(millis() - wifiCmdDeadline) >= 0) {
       wifiCmdPhase = 3;
     }
     return;
   }
   if (wifiCmdPhase == 2) {
     if (wifiProbeInternet()) {
       wifiCmdPhase = 0;
       wifiCmdOp = 0;
       wifiLastHelloOk = millis();
       dirty = true;
       return;
     }
     if ((int32_t)(millis() - wifiCmdDeadline) >= 0) wifiCmdPhase = 3;
     return;
   }
   if (wifiCmdPhase == 3) {
     // Restore previous working network if any (password from NVS stash, not BSS).
     if (wifiPrevSsid[0]) {
       char prevPass[WIFI_PASS_MAX + 1] = "";
       Preferences p; p.begin("wifi", true);
       snprintf(prevPass, sizeof(prevPass), "%s", p.getString("prevp", "").c_str());
       p.end();
       wifiConnectCreds(wifiPrevSsid, prevPass, 15000);
       wifiProbeInternet();
       snprintf(wifiFailMsg, sizeof(wifiFailMsg), "Reverted Wi-Fi");
     } else {
       wifiTrySavedFallback();
     }
     wifiCmdPhase = 0;
     wifiCmdOp = 0;
     dirty = true;
   }
 }
 
 static void wifiStartCmd(uint8_t op, const char* ssid, const char* pass) {
   // Remote disconnect never reaches here; keep guard anyway.
   if (op == 3) return;
   wifiCmdOp = op;
   wifiPrevSsid[0] = 0;
   char usePass[WIFI_PASS_MAX + 1] = "";
   if (pass && pass[0]) snprintf(usePass, sizeof(usePass), "%s", pass);
   if (WiFi.status() == WL_CONNECTED) {
     String cur = WiFi.SSID();
     if (cur.length()) {
       snprintf(wifiPrevSsid, sizeof(wifiPrevSsid), "%s", cur.c_str());
       Preferences p; p.begin("wifi", false);
       String curPass = p.getString("pass", "");
       p.putString("prevp", curPass);
       p.end();
     }
   }
   snprintf(wifiCmdSsid, sizeof(wifiCmdSsid), "%s", ssid ? ssid : "");
   if (op == 1 && !usePass[0]) {
     char ss[WIFI_SSID_MAX + 1], pw[WIFI_PASS_MAX + 1];
     uint8_t n = wifiSavedCount();
     for (uint8_t i = 0; i < n; i++) {
       if (wifiSavedGet(i, ss, sizeof(ss), pw, sizeof(pw)) && !strcmp(ss, wifiCmdSsid)) {
         snprintf(usePass, sizeof(usePass), "%s", pw);
         break;
       }
     }
   }
   wifiSetHold(false);
   WiFi.mode(WIFI_STA);
   WiFi.setAutoReconnect(true);
   WiFi.disconnect(false, false);
   delay(40);
   WiFi.begin(wifiCmdSsid, usePass);
   wifiCmdPhase = 1;
   wifiCmdDeadline = millis() + 20000UL;
   dirty = true;
 }
 
 static void wifiApplyHelloCmd(const char* body) {
   const char* wc = strstr(body, "\"wifi_cmd\"");
   if (!wc) return;
   char op[12] = "";
   jsonFind(wc, "op", op, sizeof(op));
   char ss[WIFI_SSID_MAX + 1] = "", pw[WIFI_PASS_MAX + 1] = "";
   jsonFind(wc, "ssid", ss, sizeof(ss));
   jsonFind(wc, "pass", pw, sizeof(pw));
   // Only device Settings may disconnect. Ignore app/website/server disconnect.
   if (!strcmp(op, "disconnect") || !strcmp(op, "off") || !strcmp(op, "hold")) return;
   if (!strcmp(op, "switch") && ss[0]) wifiStartCmd(1, ss, pw);
   else if (!strcmp(op, "add") && ss[0]) wifiStartCmd(2, ss, pw);
 }
 
 static void lightApplyHello(const char* body) {
   int lt = jsonInt(body, "\"light\"", -1);
   uint32_t ts = (uint32_t)jsonInt(body, "\"light_ts\"", 0);
   if (lt < 0) return;
   if (ts && lightTs && ts < lightTs) return;  // device newer
   if (ts == lightTs && (lt != 0) == lightOn) return;
   lightOn = (lt != 0);
   if (ts) lightTs = ts;
   lightSavePrefs();
   lightApply();
   dirty = true;
 }
 
 static const char* wifiStatusLabel() {
   if (WiFi.status() != WL_CONNECTED) return "Not connected";
   if (wifiNetStatus == 2 || (wifiLastHelloOk && millis() - wifiLastHelloOk < 700000UL))
     return "Online";
   return "No internet";
 }
 
 // ---------------- Wi-Fi setup from a phone ----------------
 static String htmlSafe(String t) {
   t.replace("&", "&amp;"); t.replace("<", "&lt;"); t.replace(">", "&gt;"); t.replace("\"", "&quot;");
   return t;
 }
 
 // [FIX-9.1] Wi-Fi setup: keep hotspot up, scan with retries, live Refresh list, phone clock, OLED Wi-Fi QR
 static char wifiScanSsids[24][33];
 static int wifiScanCount = 0;
 static volatile bool wifiScanBusy = false;
 
 static void wifiSetupFillScan() {
   wifiScanBusy = true;
   wifiScanCount = 0;
   // Stop any STA association so the radio can scan cleanly; keep AP if already up.
   WiFi.disconnect(false, false);
   delay(50);
   WiFi.scanDelete();
   int found = WiFi.scanNetworks(/*async*/ false, /*show_hidden*/ true);
   if (found < 0) {
     delay(200);
     found = WiFi.scanNetworks(false, true);
   }
   for (int i = 0; i < found && wifiScanCount < 24; i++) {
     String ss = WiFi.SSID(i);
     if (!ss.length() || ss.length() > 32) continue;
     // de-dupe
     bool dup = false;
     for (int j = 0; j < wifiScanCount; j++) {
       if (ss == wifiScanSsids[j]) { dup = true; break; }
     }
     if (dup) continue;
     snprintf(wifiScanSsids[wifiScanCount], sizeof(wifiScanSsids[0]), "%s", ss.c_str());
     wifiScanCount++;
   }
   WiFi.scanDelete();
   wifiScanBusy = false;
 }
 
 static String wifiSetupBuildPage() {
   String page;
   page.reserve(2800);
   page += F("<!doctype html><meta charset=utf-8>"
             "<meta name=viewport content='width=device-width,initial-scale=1'><title>Quran Player</title>"
             "<style>body{font-family:sans-serif;max-width:360px;margin:auto;padding:20px}"
             "input,select,button{width:100%;box-sizing:border-box;padding:12px;margin:6px 0;font-size:16px}"
             ".hint{color:#555;font-size:14px}</style>"
             "<h2>Quran Player Wi-Fi</h2>"
             "<p class=hint>Only 2.4 GHz Wi-Fi is supported.</p>"
             "<form method=post action=/save id=wf>"
             "<label>Choose your Wi-Fi</label><select name=s id=ssidList>");
   page += F("<option value=\"\">— Select a network —</option>");
   for (int i = 0; i < wifiScanCount; i++) {
     page += "<option value=\"";
     page += htmlSafe(String(wifiScanSsids[i]));
     page += "\">";
     page += htmlSafe(String(wifiScanSsids[i]));
     page += "</option>";
   }
   page += F("</select>"
             "<button type=button id=refreshWifi>Refresh Wi-Fi list</button>"
             "<p id=scanStatus class=hint></p>"
             "<label>Or type the Wi-Fi name (including hidden networks)</label>"
             "<input name=o id=ssidManual maxlength=32 placeholder='Network name' autocomplete=off>"
             "<input name=p type=password maxlength=64 placeholder='Wi-Fi password' autocomplete=new-password>"
             "<input type=hidden name=epoch id=epoch value=0>"
             "<input type=hidden name=tzoff id=tzoff value=0>"
             "<button>Connect</button></form>"
             "<p class=hint>Backup: open http://192.168.4.1 if this page did not open by itself.</p>"
             "<script>(function(){"
             "var e=document.getElementById('epoch'),o=document.getElementById('tzoff');"
             "function tick(){if(e)e.value=Math.floor(Date.now()/1000);if(o)o.value=String(-new Date().getTimezoneOffset());}"
             "tick();setInterval(tick,1000);"
             "function fill(list){var s=document.getElementById('ssidList');if(!s)return;"
             "var cur=s.value;s.innerHTML='<option value=\"\">— Select a network —</option>';"
             "(list||[]).forEach(function(n){var op=document.createElement('option');op.value=n;op.textContent=n;s.appendChild(op);});"
             "if(cur)s.value=cur;}"
             "function refresh(){var st=document.getElementById('scanStatus');if(st)st.textContent='Searching...';"
             "fetch('/scan').then(function(r){return r.json();}).then(function(j){fill(j.networks||[]);"
             "if(st)st.textContent=(j.networks&&j.networks.length)?(j.networks.length+' networks'):'No networks found — type the name below';})"
             ".catch(function(){if(st)st.textContent='Scan failed — type the name below';});}"
             "var b=document.getElementById('refreshWifi');if(b)b.onclick=refresh;"
             "setTimeout(refresh,400);"
             "})();</script>");
   return page;
 }
 
 static void drawWifiHotspotQr() {
   // Large clear QR: join open hotspot "Quran Player"
   const char* payload = "WIFI:S:Quran Player;T:nopass;;";
   uint8_t qbuf[qrcode_getBufferSize(3)];
   QRCode qr;
   u8g2.clearBuffer();
   if (qrcode_initText(&qr, qbuf, 3, ECC_LOW, payload) != 0) {
     u8g2.setFont(u8g2_font_6x10_tf);
     txtC(20, "Wi-Fi Setup");
     txtC(36, SETUP_AP_NAME);
     txtC(52, "192.168.4.1");
     u8g2.sendBuffer();
     return;
   }
   const int border = 2, scale = 2;
   int dim = (qr.size + border * 2) * scale;
   int ox = (128 - dim) / 2;
   int oy = 0;
   if (oy + dim > 54) oy = 0;
   u8g2.setDrawColor(1);
   u8g2.drawBox(ox, oy, dim, dim);
   u8g2.setDrawColor(0);
   for (uint8_t y = 0; y < qr.size; y++) {
     for (uint8_t x = 0; x < qr.size; x++) {
       if (qrcode_getModule(&qr, x, y))
         u8g2.drawBox(ox + (x + border) * scale, oy + (y + border) * scale, scale, scale);
     }
   }
   u8g2.setDrawColor(1);
   u8g2.setFont(u8g2_font_5x7_tr);
   txtC(56, "Scan Wi-Fi / 192.168.4.1");
   u8g2.sendBuffer();
 }
 
 // Opens a hotspot with a sign-in page. Never returns: it restarts the device.
 static void runWifiSetup(bool haveSaved) {
   static WebServer web(80);
   static DNSServer dns;
 
   u8g2.clearBuffer();
   u8g2.setFont(u8g2_font_6x10_tf);
   txtC(20, "Wi-Fi Setup");
   txtC(36, "Searching...");
   u8g2.sendBuffer();
 
   // Hotspot first so the phone can join while we scan (AP+STA).
   WiFi.persistent(false);
   WiFi.disconnect(true, true);
   delay(100);
   WiFi.mode(WIFI_AP_STA);
   WiFi.softAP(SETUP_AP_NAME);   // open AP — matches sticker QR WIFI:T:nopass
   delay(150);
   dns.start(53, "*", WiFi.softAPIP());
 
   // Scan with retries while AP stays up
   for (int attempt = 0; attempt < 3 && wifiScanCount == 0; attempt++) {
     wifiSetupFillScan();
     if (wifiScanCount == 0) delay(300);
   }
 
   web.on("/", []() {
     web.send(200, "text/html", wifiSetupBuildPage());
   });
   web.on("/scan", HTTP_GET, []() {
     if (!wifiScanBusy) wifiSetupFillScan();
     String json = "{\"networks\":[";
     for (int i = 0; i < wifiScanCount; i++) {
       if (i) json += ',';
       json += '"';
       // JSON-escape minimal
       for (const char* p = wifiScanSsids[i]; *p; p++) {
         if (*p == '"' || *p == '\\') json += '\\';
         json += *p;
       }
       json += '"';
     }
     json += "]}";
     web.send(200, "application/json", json);
   });
   web.on("/save", HTTP_POST, []() {
     String name = web.arg("o");
     name.trim();
     if (!name.length()) {
       name = web.arg("s");
       name.trim();
     }
     // Allow spaces / special chars in SSID (ESP32 max 32 bytes)
     if (!name.length() || name.length() > 32 || web.arg("p").length() > 64) {
       web.send(400, "text/plain", "Check the Wi-Fi name and password, then go back.");
       return;
     }
     String pass = web.arg("p");
     // Keep AP up (AP_STA). Try the password before saving so a bad try never erases NVS.
     WiFi.setAutoReconnect(false);
     WiFi.begin(name.c_str(), pass.c_str());
     uint32_t t0 = millis();
     while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000UL) {
       delay(100);
       yield();
     }
     if (WiFi.status() != WL_CONNECTED) {
       WiFi.disconnect(false, false);
       web.send(200, "text/html",
                "<meta name=viewport content='width=device-width'>"
                "<h3 style='color:#b00'>Wrong password</h3>"
                "<p>That network did not accept the password. "
                "Your previous saved network was not changed.</p>"
                "<p><a href='/'>Try again</a></p>");
       return;
     }
     wifiSetHold(false);
     wifiUpsertSaved(name.c_str(), pass.c_str());
     long epoch = atol(web.arg("epoch").c_str());
     int tzoff = atoi(web.arg("tzoff").c_str());
     timeApplyPhoneClock(epoch, tzoff);
     web.send(200, "text/html", "<meta name=viewport content='width=device-width'><h3>Connected</h3>"
              "<p>Saved. The player will restart and open Home.</p>");
     delay(1500);
     ESP.restart();
   });
   web.onNotFound([]() {
     web.sendHeader("Location", "http://192.168.4.1/");
     web.send(302, "text/plain", "");
   });
   web.begin();
   drawWifiHotspotQr();
 
   uint32_t lastQr = 0;
   uint32_t lastBgTry = 0;
   uint8_t bgSlot = 0;
   for (;;) {
     dns.processNextRequest();
     web.handleClient();
     // Background STA retry only when no phone is on the setup hotspot.
     if (haveSaved && WiFi.softAPgetStationNum() == 0) {
       if (WiFi.status() == WL_CONNECTED) {
         wifiSetHold(false);
         ESP.restart();
       } else if (millis() - lastBgTry > 20000UL) {
         lastBgTry = millis();
         char ss[WIFI_SSID_MAX + 1], pw[WIFI_PASS_MAX + 1] = "";
         uint8_t n = wifiSavedCount();
         if (n && wifiSavedGet(bgSlot++ % n, ss, sizeof(ss), pw, sizeof(pw))) {
           WiFi.setAutoReconnect(true);
           WiFi.begin(ss, pw);
         }
       }
     }
     if (millis() - lastQr > 2000UL) {
       drawWifiHotspotQr();
       lastQr = millis();
     }
     delay(2);
   }
 }
 
 static void fmtTime(uint32_t ms, char* o, size_t n) {
   unsigned long s = ms / 1000UL;
   if (s >= 3600UL) snprintf(o, n, "%lu:%02lu:%02lu", s / 3600UL, (s / 60UL) % 60UL, s % 60UL);
   else             snprintf(o, n, "%02lu:%02lu", s / 60UL, s % 60UL);
 }
 
 enum { ICON_BOOK = 0, ICON_AYAH = 1, ICON_GEAR = 2 };
 
 // small icons, about 12 x 7 px, (x,y) = top-left
 static void drawIcon(int id, int x, int y) {
   if (id == ICON_BOOK || id == ICON_AYAH) {
     u8g2.drawFrame(x, y, 6, 7);
     u8g2.drawFrame(x + 6, y, 6, 7);
     if (id == ICON_AYAH) {
       u8g2.drawHLine(x + 1, y + 2, 4);
       u8g2.drawHLine(x + 1, y + 4, 4);
       u8g2.drawHLine(x + 7, y + 2, 4);
       u8g2.drawHLine(x + 7, y + 4, 4);
     }
   } else {
     int cx = x + 5, cy = y + 3;
     u8g2.drawCircle(cx, cy, 2);
     u8g2.drawPixel(cx, cy - 3); u8g2.drawPixel(cx, cy + 3);
     u8g2.drawPixel(cx - 3, cy); u8g2.drawPixel(cx + 3, cy);
   }
 }
 
 // mosque logo, 15 x 9 px
 static void drawMosque(int x, int y) {
   u8g2.drawVLine(x, y + 2, 7);
   u8g2.drawVLine(x + 14, y + 2, 7);
   u8g2.drawPixel(x, y + 1);
   u8g2.drawPixel(x + 14, y + 1);
   u8g2.drawCircle(x + 7, y + 6, 4, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
   u8g2.drawVLine(x + 3, y + 6, 3);
   u8g2.drawVLine(x + 11, y + 6, 3);
   u8g2.drawHLine(x, y + 8, 15);
   u8g2.drawPixel(x + 7, y);
   u8g2.drawPixel(x + 7, y + 1);
 }
 
 static void drawArrow(int y) {
   u8g2.drawTriangle(118, y + 2, 118, y + 7, 122, y + 4);
 }
 
 void drawStatusBar() {
   u8g2.setFont(u8g2_font_6x10_tr);
 
   char tb[8];
    if (timeIsSynced()) {
      time_t now = timeWallNow();
      struct tm lt;
      localtime_r(&now, &lt);
      if (uiTime24) snprintf(tb, sizeof(tb), "%02d:%02d", lt.tm_hour, lt.tm_min);
      else {
        int hp = lt.tm_hour % 12;
        if (hp == 0) hp = 12;
        snprintf(tb, sizeof(tb), "%d:%02d%c", hp, lt.tm_min, lt.tm_hour >= 12 ? 'p' : 'a');
      }
    } else {
      snprintf(tb, sizeof(tb), "--:--");
    }
    u8g2.drawStr(0, 0, tb);
    if (featHijri && timeSynced) {
      char hj[12];
      hijriFmt(hj, sizeof(hj));
      if (hj[0]) u8g2.drawStr(42, 0, hj);
    }
 
   // wifi bars
   int bars = 0;
   if (WiFi.status() == WL_CONNECTED) {
     int r = WiFi.RSSI();
     bars = (r > -55) ? 4 : (r > -67) ? 3 : (r > -78) ? 2 : 1;
   }
   int wx = 128 - 15;
   for (int i = 0; i < 4; i++) {
     int h = 2 + i * 2;
     if (i < bars) u8g2.drawBox(wx + i * 4, 8 - h, 3, h);
     else u8g2.drawPixel(wx + i * 4 + 1, 7);
   }
 
   u8g2.drawHLine(0, 10, 128);
 }
 
 void drawFooter(const char* left, const char* mid, const char* right) {
   u8g2.drawHLine(0, 54, 128);
   u8g2.setFont(u8g2_font_5x7_tr);
   if (left)  u8g2.drawStr(0, 56, left);
   if (mid)   txtC(56, mid);
   if (right) u8g2.drawStr(128 - u8g2.getStrWidth(right), 56, right);
 }
 
 // ---------------- BOOT SPLASH ----------------
 void drawBootSplash() {
   drawStatusBar();
   drawMosque(12, 14);
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(31, 14, "Quran Player");
   if (WiFi.status() != WL_CONNECTED) {
     txtC(28, "Connect your device");
     txtC(40, "to Wi-Fi");
     drawFooter(nullptr, "OK Setup", nullptr);
   } else {
     txtC(30, status);
     char rb[28];
     snprintf(rb, sizeof(rb), "Reset: %s", bootReason);
     u8g2.setFont(u8g2_font_5x7_tr);
     txtC(44, rb);
     drawFooter(nullptr, nullptr, nullptr);
   }
 }
 
  // Weather (Open-Meteo) — last good reading kept in RAM; fetch only when idle.
  static float wxTempC = -999.0f;
  static int16_t wxCode = -1;
  static uint32_t wxLastMs = 0;
  static bool wxHave = false;

  static void drawWxIcon(int x, int y, int code) {
    // Tiny 8x8 weather glyph from WMO weather_code.
    if (code < 0) {
      u8g2.drawFrame(x, y, 8, 8);
      return;
    }
    if (code == 0) { // clear
      u8g2.drawDisc(x + 4, y + 4, 3);
    } else if (code <= 3) { // cloudy
      u8g2.drawCircle(x + 3, y + 4, 3);
      u8g2.drawBox(x + 2, y + 4, 6, 3);
    } else if (code < 70) { // rain-ish
      u8g2.drawCircle(x + 3, y + 3, 3);
      u8g2.drawVLine(x + 2, y + 6, 2);
      u8g2.drawVLine(x + 5, y + 6, 2);
    } else {
      u8g2.drawFrame(x + 1, y + 2, 6, 4);
      u8g2.drawPixel(x + 3, y + 6);
      u8g2.drawPixel(x + 5, y + 6);
    }
  }

  static void drawBattIcon(int x, int y) {
    // No battery ADC on this board — outline + "--".
    u8g2.drawFrame(x, y + 1, 14, 7);
    u8g2.drawBox(x + 14, y + 3, 2, 3);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(x + 2, y, "--");
  }

  static void weatherFetchOnce() {
    if (WiFi.status() != WL_CONNECTED) return;
    if (session || contentPlaying || salawatPlaying || helloRunning) return;
    if (wxHave && (millis() - wxLastMs) < 1800000UL) return; // 30 min
    if (!tlsHeapOk()) return;
    client.stop();
    aiClient.stop();
    client.setInsecure();
    client.setHandshakeTimeout(10);
    if (!client.connect("api.open-meteo.com", 443, 7000)) {
      client.stop();
      wxLastMs = millis(); // backoff even on fail
      return;
    }
    char path[168];
    snprintf(path, sizeof(path),
             "/v1/forecast?latitude=%.4f&longitude=%.4f&current=temperature_2m,weather_code&temperature_unit=celsius",
             (double)ds.lat, (double)ds.lon);
    char req[280];
    int n = snprintf(req, sizeof(req),
                     "GET %s HTTP/1.1\r\nHost: api.open-meteo.com\r\nUser-Agent: QuranPlayer/" FW_VERSION "\r\n"
                     "Connection: close\r\n\r\n", path);
    if (n <= 0 || client.write((const uint8_t*)req, (size_t)n) != (size_t)n) {
      client.stop();
      wxLastMs = millis();
      return;
    }
    // Read a small chunk of the body into a stack buffer (keep heap low).
    char buf[384];
    size_t blen = 0;
    uint32_t t0 = millis();
    bool body = false;
    uint8_t nl = 0;
    while (millis() - t0 < 6000 && blen + 1 < sizeof(buf)) {
      while (client.available() && blen + 1 < sizeof(buf)) {
        char c = (char)client.read();
        if (!body) {
          if (c == '\n') {
            nl++;
            if (nl >= 2) body = true;
          } else if (c != '\r') {
            nl = 0;
          }
          continue;
        }
        buf[blen++] = c;
      }
      if (!client.connected() && !client.available()) break;
      vTaskDelay(pdMS_TO_TICKS(5));
    }
    buf[blen] = 0;
    client.stop();
    wxLastMs = millis();
    const char* tp = strstr(buf, "\"temperature_2m\"");
    const char* cp = strstr(buf, "\"weather_code\"");
    if (tp) {
      const char* colon = strchr(tp, ':');
      if (colon) {
        float t = strtof(colon + 1, nullptr);
        if (t > -80 && t < 80) { wxTempC = t; wxHave = true; }
      }
    }
    if (cp) {
      const char* colon = strchr(cp, ':');
      if (colon) wxCode = (int16_t)atoi(colon + 1);
    }
  }

  // ---------------- HOME (carousel: Home dashboard + enabled screens) ----------------
  void drawHome() {
    if (homeSlide > 0) { homeSlide -= 4; if (homeSlide < 0) homeSlide = 0; dirty = true; }
    if (homeSlide < 0) { homeSlide += 4; if (homeSlide > 0) homeSlide = 0; dirty = true; }
    if (navCount < 1) uiRebuildNav();
    if (homeSel < 0) homeSel = 0;
    if (homeSel >= (int)navCount) homeSel = navCount ? navCount - 1 : 0;
    uint8_t cur = navKeys[homeSel];
    int ox = homeSlide;

    if (cur == NAV_HOME) {
      // ---- Dashboard ----
      // Top row: Wi-Fi bars + battery
      int bars = 0;
      if (WiFi.status() == WL_CONNECTED) {
        int r = WiFi.RSSI();
        bars = (r > -55) ? 4 : (r > -67) ? 3 : (r > -78) ? 2 : 1;
      }
      for (int i = 0; i < 4; i++) {
        int h = 2 + i * 2;
        int bx = ox + 2 + i * 4;
        if (i < bars) u8g2.drawBox(bx, 8 - h, 3, h);
        else u8g2.drawPixel(bx + 1, 7);
      }
      drawBattIcon(ox + 110, 0);

      // Large time
      char big[10];
      if (!timeIsSynced()) snprintf(big, sizeof(big), "--:--");
      else {
        time_t now = timeWallNow();
        struct tm lt; localtime_r(&now, &lt);
        if (uiTime24) snprintf(big, sizeof(big), "%02d:%02d", lt.tm_hour, lt.tm_min);
        else {
          int hp = lt.tm_hour % 12; if (hp == 0) hp = 12;
          snprintf(big, sizeof(big), "%d:%02d", hp, lt.tm_min);
        }
      }
      u8g2.setFont(u8g2_font_10x20_tf);
      int tw = u8g2.getStrWidth(big);
      u8g2.drawStr(ox + (128 - tw) / 2, 14, big);

      // Gregorian + Hijri
      u8g2.setFont(u8g2_font_5x7_tr);
      if (timeIsSynced()) {
        time_t now = timeWallNow();
        struct tm lt; localtime_r(&now, &lt);
        char gd[22];
        snprintf(gd, sizeof(gd), "%02d/%02d/%04d", lt.tm_mday, lt.tm_mon + 1, lt.tm_year + 1900);
        u8g2.drawStr(ox + 2, 38, gd);
        if (featHijri) {
          char hj[16];
          hijriFmt(hj, sizeof(hj));
          if (hj[0]) {
            char hb[24];
            snprintf(hb, sizeof(hb), "H %s", hj);
            u8g2.drawStr(ox + 128 - u8g2.getStrWidth(hb) - 2, 38, hb);
          }
        }
      } else {
        u8g2.drawStr(ox + 2, 38, "Date --");
      }

      // Weather
      drawWxIcon(ox + 2, 48, wxHave ? wxCode : -1);
      char wt[16];
      if (wxHave) snprintf(wt, sizeof(wt), "%.0fC", (double)wxTempC);
      else snprintf(wt, sizeof(wt), "--C");
      u8g2.drawStr(ox + 12, 49, wt);

      // Next prayer if room
      if (timeSynced && prayerEnsureToday()) {
        int nx = prayerNextIndex();
        if (nx >= 0 && nx < 5) {
          static const char* pn[5] = { "Fajr", "Dhuhr", "Asr", "Maghrib", "Isha" };
          int mins = prayerMin[nx];
          char pr[28];
          snprintf(pr, sizeof(pr), "%s %02d:%02d", pn[nx], mins / 60, mins % 60);
          u8g2.drawStr(ox + 128 - u8g2.getStrWidth(pr) - 2, 49, pr);
        }
      }

      // Dots: which screen in carousel
      int dots = (int)navCount;
      if (dots > 8) dots = 8;
      int dx0 = ox + (128 - dots * 6) / 2;
      for (int i = 0; i < dots; i++) {
        if (i == homeSel) u8g2.drawDisc(dx0 + i * 6 + 2, 61, 2);
        else u8g2.drawCircle(dx0 + i * 6 + 2, 61, 2);
      }
    } else {
      // ---- Feature card (optional / Quran / Ustaz / Settings) ----
      drawStatusBar();
      u8g2.setFont(u8g2_font_6x10_tr);
      const char* lab = (cur < MK_COUNT) ? MENU_LABELS[cur] : "?";
      u8g2.drawRFrame(ox + 8, 18, 112, 28, 4);
      int lw = u8g2.getStrWidth(lab);
      u8g2.drawStr(ox + (128 - lw) / 2, 26, lab);
      u8g2.setFont(u8g2_font_5x7_tr);
      txtC(48, "OK to open");
      // Dots
      int dots = (int)navCount;
      if (dots > 8) dots = 8;
      int dx0 = ox + (128 - dots * 6) / 2;
      for (int i = 0; i < dots; i++) {
        if (i == homeSel) u8g2.drawDisc(dx0 + i * 6 + 2, 61, 2);
        else u8g2.drawCircle(dx0 + i * 6 + 2, 61, 2);
      }
    }
    if (homeToast[0] && millis() < homeToastUntil) {
      u8g2.setFont(u8g2_font_5x7_tr);
      txtC(56, homeToast);
    } else if (homeToast[0] && millis() >= homeToastUntil) {
      homeToast[0] = 0;
    }
  }
 
  static void drawTasbih() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(14, "Tasbih");
    char tgt[20];
    snprintf(tgt, sizeof(tgt), "Target %u", (unsigned)tasbihTarget);
    u8g2.setFont(u8g2_font_5x7_tr);
    txtC(24, tgt);
    char cnt[16];
    snprintf(cnt, sizeof(cnt), "%d", tasbihCount);
    u8g2.setFont(u8g2_font_10x20_tf);
    if (tasbihFlashMs > millis()) u8g2.setDrawColor(2);
    txtC(36, cnt);
    if (tasbihFlashMs > millis()) u8g2.setDrawColor(1);
    drawFooter("<Back", "1 +", "OK Reset");
  }

  static void teachFreeHeap() {
    if (teachHeap) { free(teachHeap); teachHeap = nullptr; }
    teachPageCount = 0;
    teachPageIdx = 0;
    for (int i = 0; i < 8; i++) teachPagePtr[i] = nullptr;
    teachAudioUrl[0] = 0;
    teachLessonTitle[0] = 0;
    teachLines = 0;
    teachLineScroll = 0;
  }

  static void teachClose() {
    teachFreeHeap();
    teachFolder[0] = 0;
    teachCount = 0;
    teachMode = 0;
    teachPhase = LP_LOAD;
    LOGF("teach close heap=%u\n", (unsigned)ESP.getFreeHeap());
  }

  static void teachOpen(const char* folder) {
    if (!folder || !folder[0]) return;
    teachFreeHeap();
    teachCount = 0;
    snprintf(teachFolder, sizeof(teachFolder), "%s", folder);
    teachPhase = LP_LOAD;
    teachMode = 0;
    teachSel = teachScroll = 0;
    goScreen(SCR_TEACH);
    LOGF("teach open %s heap=%u\n", teachFolder, (unsigned)ESP.getFreeHeap());
    char path[48];
    snprintf(path, sizeof(path), "teach/%s/index.json", teachFolder);
    docRequest(path);
  }

  static void teachOpenDaily() {
    teachOpen("daily");
  }

  static int teachParsePages(const char* json) {
    teachFreeHeap();
    const char* p = strstr(json, "\"pages\"");
    if (!p) return 0;
    p = strchr(p, '[');
    if (!p) return 0;
    // Estimate: keep one small heap block for all page strings (~1.2 KB max).
    teachHeap = (char*)malloc(1200);
    if (!teachHeap) return 0;
    size_t used = 0;
    int n = 0;
    p++;
    while (n < 8 && *p && *p != ']') {
      while (*p == ' ' || *p == ',' || *p == '\n' || *p == '\r' || *p == '\t') p++;
      if (*p == ']') break;
      if (*p != '"') break;
      char tmp[900];
      p = jsonString(p + 1, tmp, sizeof(tmp));
      size_t len = strlen(tmp);
      if (used + len + 1 >= 1200) break;
      teachPagePtr[n] = teachHeap + used;
      memcpy(teachHeap + used, tmp, len + 1);
      used += len + 1;
      n++;
    }
    teachPageCount = n;
    teachPageIdx = 0;
    return n;
  }

  static void teachShowPage() {
    teachLines = 0;
    teachLineScroll = 0;
    if (teachPageIdx < 0) teachPageIdx = 0;
    if (teachPageCount > 0 && teachPageIdx >= teachPageCount) teachPageIdx = teachPageCount - 1;
    const char* txt = (teachPageCount > 0 && teachPagePtr[teachPageIdx]) ? teachPagePtr[teachPageIdx] : "";
    wrapLines(txt, textLines, 40, &teachLines);
  }

  static void teachLoadLesson(int idx) {
    if (idx < 0 || idx >= teachCount) return;
    teachFreeHeap();
    teachMode = 1;
    teachPhase = LP_LOAD;
    teachSel = idx;
    char path[56];
    snprintf(path, sizeof(path), "teach/%s/%s.json", teachFolder, teachIds[idx]);
    docRequest(path);
  }

  static void teachParseIndex(const char* buf) {
    teachCount = 0;
    const char* p = buf;
    while (teachCount < 16 && (p = strstr(p, "\"id\"")) != nullptr) {
      const char* colon = strchr(p + 4, ':');
      if (!colon) break;
      colon++;
      while (*colon == ' ' || *colon == '\t') colon++;
      char id[8] = "";
      if (*colon == '"') jsonString(colon + 1, id, sizeof(id));
      else {
        int v = atoi(colon);
        if (v > 0) snprintf(id, sizeof(id), "%03d", v);
      }
      char title[22] = "";
      const char* tkey = strstr(p, "\"title\"");
      const char* nextId = strstr(p + 4, "\"id\"");
      if (tkey && (!nextId || tkey < nextId)) {
        const char* tc = strchr(tkey + 7, ':');
        if (tc) {
          tc++;
          while (*tc == ' ' || *tc == '\t') tc++;
          if (*tc == '"') jsonString(tc + 1, title, sizeof(title));
        }
      }
      if (id[0]) {
        snprintf(teachIds[teachCount], sizeof(teachIds[0]), "%s", id);
        snprintf(teachTitles[teachCount], sizeof(teachTitles[0]), "%s", title[0] ? title : id);
        teachCount++;
      }
      p += 4;
    }
    if (teachCount <= 0) {
      teachPhase = LP_EMPTY;
      return;
    }
    // Daily: open today's lesson directly
    if (!strcmp(teachFolder, "daily")) {
      time_t now = timeWallNow();
      struct tm lt; localtime_r(&now, &lt);
      int pick = (lt.tm_yday >= 0 ? lt.tm_yday : 0) % teachCount;
      teachLoadLesson(pick);
      return;
    }
    teachPhase = LP_READY;
    teachMode = 0;
    teachSel = 0;
    teachScroll = 0;
  }

  static void drawTeach() {
    drawStatusBar();
    if (teachPhase == LP_LOAD) {
      u8g2.setFont(u8g2_font_6x10_tr);
      txtC(28, "Loading...");
      drawFooter("<Back", nullptr, nullptr);
      return;
    }
    if (teachPhase == LP_ERR || teachPhase == LP_EMPTY) {
      u8g2.setFont(u8g2_font_6x10_tr);
      txtC(28, teachPhase == LP_EMPTY ? "No lessons" : status);
      drawFooter("<Back", nullptr, nullptr);
      return;
    }
    if (teachMode == 0) {
      u8g2.setFont(u8g2_font_5x7_tr);
      char head[28];
      snprintf(head, sizeof(head), "%.16s %d/%d", teachFolder, teachSel + 1, teachCount);
      u8g2.drawStr(0, 12, head);
      if (teachSel < teachScroll) teachScroll = teachSel;
      if (teachSel >= teachScroll + 3) teachScroll = teachSel - 2;
      for (int i = 0; i < 3; i++) {
        int idx = teachScroll + i;
        if (idx >= teachCount) break;
        char line[28];
        snprintf(line, sizeof(line), "%c%.20s", idx == teachSel ? '>' : ' ', teachTitles[idx]);
        u8g2.drawStr(0, 22 + i * 10, line);
      }
      drawFooter("<Back", "1/2", "OK Open");
      return;
    }
    // Lesson page view
    u8g2.setFont(u8g2_font_5x7_tr);
    char head[28];
    snprintf(head, sizeof(head), "%d/%d %.14s",
             teachPageCount > 0 ? teachPageIdx + 1 : 0,
             teachPageCount > 0 ? teachPageCount : 0,
             teachLessonTitle);
    u8g2.drawStr(0, 12, head);
    int maxScroll = teachLines - 3;
    if (maxScroll < 0) maxScroll = 0;
    if (teachLineScroll > maxScroll) teachLineScroll = maxScroll;
    for (int i = 0; i < 3; i++) {
      int li = teachLineScroll + i;
      if (li >= 0 && li < teachLines) u8g2.drawStr(0, 22 + i * 10, textLines[li]);
    }
    if (teachAudioUrl[0])
      drawFooter("<List", "1/2 Page", contentPlaying ? "3 Stop" : "3 Play");
    else
      drawFooter("<List", "1/2 Page", nullptr);
  }

  static float qiblaBearingDeg(float lat, float lon) {
    const float kLat = 21.4225f * (float)M_PI / 180.0f;
    const float kLon = 39.8262f * (float)M_PI / 180.0f;
    float phi1 = lat * (float)M_PI / 180.0f;
    float dLon = kLon - lon * (float)M_PI / 180.0f;
    float y = sinf(dLon) * cosf(kLat);
    float x = cosf(phi1) * sinf(kLat) - sinf(phi1) * cosf(kLat) * cosf(dLon);
    float brng = atan2f(y, x) * 180.0f / (float)M_PI;
    if (brng < 0) brng += 360.0f;
    return brng;
  }

  static void drawQibla() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(14, "Qibla");
    bool hasLoc = (fabsf(ds.lat) > 0.01f || fabsf(ds.lon) > 0.01f);
    if (!hasLoc) {
      u8g2.setFont(u8g2_font_5x7_tr);
      txtC(30, "Set location in app");
      drawFooter("<Back", nullptr, nullptr);
      return;
    }
    float deg = qiblaBearingDeg(ds.lat, ds.lon);
    char line[28];
    snprintf(line, sizeof(line), "%.0f deg from N", (double)deg);
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(30, line);
    u8g2.setFont(u8g2_font_5x7_tr);
    txtC(44, "use a compass to face");
    txtC(54, "this direction");
    drawFooter("<Back", nullptr, nullptr);
  }

  static void drawRamadanCd() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(14, "Ramadan");
    if (!timeSynced) {
      u8g2.setFont(u8g2_font_5x7_tr);
      txtC(32, "Time not set");
      drawFooter("<Back", nullptr, nullptr);
      return;
    }
    time_t now = timeWallNow();
    struct tm lt; localtime_r(&now, &lt);
    int hy, hm, hd;
    gregToHijri(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, hy, hm, hd);
    char line[32];
    u8g2.setFont(u8g2_font_5x7_tr);
    if (hm == 9) {
      snprintf(line, sizeof(line), "Day %d of Ramadan", hd);
      txtC(28, line);
      int left = 30 - hd;
      if (left < 0) left = 0;
      snprintf(line, sizeof(line), "%d days left (approx)", left);
      txtC(42, line);
    } else {
      // Approximate days until next Ramadan (month 9 day 1)
      int months = (hm < 9) ? (9 - hm) : (12 - hm + 9);
      int approxDays = months * 29 + (1 - hd);
      if (approxDays < 0) approxDays = 0;
      snprintf(line, sizeof(line), "~%d days to Ramadan", approxDays);
      txtC(30, line);
      txtC(44, "(lunar approx.)");
    }
    drawFooter("<Back", nullptr, nullptr);
  }
  
  // ---------------- ADHAN ----------------
  void drawAdhan() {
    drawStatusBar();
    if (adhanAlert) {
      char line[28];
      u8g2.setFont(u8g2_font_6x10_tr);
      txtC(16, "Time for");
      snprintf(line, sizeof(line), "%s", prayerName(adhanWhich));
      txtC(30, line);
      if (adhanRun == AR_PLAYING) txtC(44, status);
      else if (adhanRun == AR_BEEP) txtC(44, "Beep...");
      else txtC(44, "Stopped");
      if (adhanRun == AR_HOLD)
        drawFooter("<Home", adhanCanResume ? "OK Resume" : nullptr, "5 AI");
      else
        drawFooter("4 Stop", nullptr, "5 AI");
      return;
    }
    u8g2.setFont(u8g2_font_5x7_tr);
    if (!prayerEnsureToday()) {
      u8g2.setFont(u8g2_font_6x10_tr);
      txtC(28, "Time not set");
      drawFooter("<Back", nullptr, "5 AI");
      return;
    }
    if (adhanScroll < 0) adhanScroll = 0;
    if (adhanScroll > 2) adhanScroll = 2;
    for (int i = 0; i < 4; i++) {
      int id = adhanScroll + i;
      if (id >= PT_COUNT) break;
      int y = 12 + i * 10;
      char line[28], clock[8];
      fmtPrayerClock(prayerMin[id], clock, sizeof(clock));
      bool enabled = (id == PT_SUNRISE) ? false : prayerEnabled(id);
      if (id == adhanSel) u8g2.drawRFrame(0, y, 128, 10, 3);
      snprintf(line, sizeof(line), "%s %s%s", prayerName(id), clock, enabled ? "" : " off");
      u8g2.setFont(u8g2_font_6x10_tr);
      u8g2.drawStr(2, y + 1, line);
    }
    bool canStop = (adhanRun == AR_PLAYING || adhanRun == AR_BEEP);
    drawFooter("<Back", "1/2", canStop ? "OK Stop" : "OK Play");
  }
  
  // ---- content library UI (Huruf / Hadith / Q&A) ----
  static int hurufIdx = 0;
  
  static LibPhase hadithPhase = LP_LOAD;
  static int hadithCount = 0, hadithIdx = 0;
  static uint16_t hadithNums[64];
  // hadithTitle/Text/Source/Lines/textLines/hadithLine declared earlier
  
  enum QaMode : uint8_t { QA_TOPICS = 0, QA_ITEM = 1 };
  static QaMode qaMode = QA_TOPICS;
  static LibPhase qaPhase = LP_LOAD;
  static int qaTopicCount = 0, qaTopicSel = 0, qaItemCount = 0, qaItemIdx = 0, qaScroll = 0;
  static char qaTopicId[16][24];
  static char qaTopicName[16][28];
  static int qaTopicCounts[16];
  static char qaQuestion[304], qaSource[160];
 static char (&qaAnswer)[1504] = hadithText;
 
 static LibPhase azkarPhase = LP_LOAD;
 static int azkarCount = 0, azkarIdx = 0, azkarScroll = 0;
 static uint32_t azkarIds[32];
 static int azkarRepeat = 1, azkarLines = 0;
 // [FIX-MEM] azkarBody[1504] removed — audio-only UI never displayed it
 static char azkarReciter[40];
 static bool azkarTriedPublic = false;
 static bool azkarPicking = false;
 static int azkarPickSel = 0;
 static const char* const AZKAR_SESS_KEYS[] = {
   "morning", "afternoon", "night", "waking", "general", "after_prayer"
 };
 static const char* const AZKAR_SESS_LABELS[] = {
   "Morning", "Evening", "Before sleep", "Waking up", "General", "After prayer"
 };
 static const int AZKAR_SESS_COUNT = 6;
  static int qaLines = 0;
  static char (*const qaLine)[26] = textLines;
  
  enum SongMode : uint8_t { SONG_LIST = 0, SONG_PLAY = 1 };
  static SongMode songMode = SONG_LIST;
  static LibPhase songPhase = LP_LOAD;
  static int songCount = 0, songIdx = 0, songPageSize = 10;
  static int songPage = -1;            // 1-based page currently cached; -1 = none
  static int songPageLoading = 0;      // page requested via docFetch
  static char songIds[10][8];
  static char songTitles[10][62];
  static char songArtists[10][42];
  static int songPageCount = 0;        // entries in current page cache
  static bool songNeedPage = false;
  
  static void wrapLines(const char* text, char lines[][26], int maxLines, int* outCount) {
    *outCount = 0;
    while (*text && *outCount < maxLines) {
      int len = 0, cut = -1;
      while (text[len] && text[len] != '\n' && len < 25) {
        if (text[len] == ' ') cut = len;
        len++;
      }
      if (len == 25 && text[len] && text[len] != ' ' && text[len] != '\n' && cut > 0) len = cut;
      memcpy(lines[*outCount], text, len);
      lines[*outCount][len] = 0;
      (*outCount)++;
      text += len;
      while (*text == ' ') text++;
      if (*text == '\n') text++;
    }
  }
  
  static void startContentMp3(const char* rel) {
    if (session) stopPlayback("Stopped");
    lockSh();
    snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", rel);
    unlockSh();
    Clip c = { CONTENT_SURAH, 1, 0 };
    playGen = playerStart(c, false);
    session = true;
    paused = false;
    stepPending = false;
    contentPlaying = true;
    status = "Loading...";
    dirty = true;
  }
  
  static void stopContentAudio() {
    contentPlaying = false;
    salawatPlaying = false;
    azkarTimedActive = false;
    azkarRestoreVol();
    if (salawatPrevVol >= 0.0f) {
      playerVolume(salawatPrevVol);
      salawatPrevVol = -1.0f;
    }
    if (session) {
      Status s = playerStatus();
      if (s.clip.surah == CONTENT_SURAH) stopPlayback("Ready");
    }
  }
  
  static void hurufOpen() {
    hurufIdx = 0;
    stopContentAudio();
    if (!mediaCacheOk) mediaRequest();
  }
  
  static int parseHmToMin(const char* s) {
    if (!s || !s[0]) return -1;
    int h = atoi(s);
    const char* c = strchr(s, ':');
    if (!c) return -1;
    int m = atoi(c + 1);
    if (h < 0 || h > 23 || m < 0 || m > 59) return -1;
    return h * 60 + m;
  }
 
  static bool azkarTimeDue(int targetMin, int nowMin) {
    if (targetMin < 0) return false;
    int d = nowMin - targetMin;
    if (d < 0) d += 24 * 60;
    return d <= 2;
  }
 
  static void azkarRestoreVol() {
    if (azkarPrevVol >= 0) {
      playerVolume((float)azkarPrevVol / 100.0f);
      azkarPrevVol = -1;
    }
  }
 
  static void azkarOpen(const char* session, bool autoPlay) {
    azkarPicking = false;
    if (session && session[0])
      snprintf(azkarActiveSession, sizeof(azkarActiveSession), "%s", session);
    azkarTriedPublic = false;
    azkarAutoPlay = autoPlay;
    azkarAdvance = true;
    azkarPhase = LP_LOAD;
    azkarCount = azkarIdx = azkarScroll = 0;
    hadithTitle[0] = hadithSource[0] = azkarReciter[0] = 0;
    azkarRepeat = 1;
    azkarLines = 0;
    itemAudioUrl[0] = 0;
    char path[48];
    // [FIX-9.2.1] GitHub Pages: azkar/{session}/index.json (not Render)
    snprintf(path, sizeof(path), "%s/index.json", azkarActiveSession);
    azkarDocRequest(path);
  }
 
  static void azkarLoadItem() {
    if (azkarCount <= 0) { azkarPhase = LP_EMPTY; return; }
    if (azkarIdx < 0) azkarIdx = 0;
    if (azkarIdx >= azkarCount) azkarIdx = azkarCount - 1;
    azkarPhase = LP_LOAD;
    azkarScroll = 0;
    itemAudioUrl[0] = 0;
    char path[24];
    snprintf(path, sizeof(path), "%lu.json", (unsigned long)azkarIds[azkarIdx]);
    azkarDocRequest(path);
  }
 
  static void azkarOpenSingle(const char* session, uint32_t itemId, uint8_t vol, bool timed) {
    azkarPicking = false;
    if (session && session[0])
      snprintf(azkarActiveSession, sizeof(azkarActiveSession), "%s", session);
    azkarTriedPublic = false;
    azkarAutoPlay = true;
    azkarAdvance = false;  // one chosen recording for the session
    azkarTimedActive = timed;
    azkarPhase = LP_LOAD;
    azkarCount = 1;
    azkarIds[0] = itemId;
    azkarIdx = azkarScroll = 0;
    hadithTitle[0] = hadithSource[0] = azkarReciter[0] = 0;
    azkarRepeat = 1;
    azkarLines = 0;
    itemAudioUrl[0] = 0;
    if (vol >= 5 && vol <= 100) {
      lockSh(); azkarPrevVol = (int)(sh.volume * 100.0f + 0.5f); unlockSh();
      if (azkarPrevVol < 5) azkarPrevVol = (int)(volLevel * 100.0f + 0.5f);
      playerVolume((float)vol / 100.0f);
    }
    azkarLoadItem();
  }
 
  static void azkarOpenPicker() {
    stopContentAudio();
    azkarRestoreVol();
    azkarTimedActive = false;
    azkarPicking = true;
    azkarPhase = LP_READY;
    azkarAutoPlay = false;
    azkarAdvance = true;
    azkarCount = 0;
    itemAudioUrl[0] = 0;
    hadithTitle[0] = hadithSource[0] = azkarReciter[0] = 0;
  }
 
  static void azkarMarkFired(uint8_t bit) {
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (azkarFiredYday != lt.tm_yday) {
      azkarFiredYday = lt.tm_yday;
      azkarFiredMask = 0;
    }
    azkarFiredMask |= (uint8_t)(1u << bit);
    Preferences p;
    p.begin("azk", false);
    p.putInt("fday", azkarFiredYday);
    p.putUChar("fmask", azkarFiredMask);
    p.end();
  }
 
  static void azkarLoadFired() {
    Preferences p;
    p.begin("azk", true);
    azkarFiredYday = p.getInt("fday", -1);
    azkarFiredMask = p.getUChar("fmask", 0);
    p.end();
  }
 
  static void azkarTriggerTimed(const char* session, uint8_t firedBit,
                                uint32_t itemId, uint8_t vol) {
    if (!timeSynced) return;
    if (!reminderMayStart()) return;  // wait if Adhan/AI/busy; retry next tick
    if (!azkarSpeak) { azkarMarkFired(firedBit); return; }
    azkarMarkFired(firedBit);
    if (session && session[0])
      snprintf(azkarActiveSession, sizeof(azkarActiveSession), "%s", session);
    if (itemId > 0) {
      azkarOpenSingle(session, itemId, vol, true);
    } else {
      azkarTimedActive = true;
      azkarOpen(session, true);
      azkarAdvance = false;  // one clip for timed session when no item chosen
    }
    if (screen != SCR_AZKAR) goScreen(SCR_AZKAR);
    dirty = true;
  }
 
  static void azkarTick() {
    if (bootPhase != BOOT_DONE) return;
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT || screen == SCR_LINKED) return;
    if (!timeSynced) return;
    if (salawatPlaying) return;
    // Busy / Adhan / AI: leave mask clear so we play after they finish
    if (!reminderMayStart()) return;
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (azkarFiredYday != lt.tm_yday) {
      azkarFiredYday = lt.tm_yday;
      azkarFiredMask = 0;
      Preferences p;
      p.begin("azk", false);
      p.putInt("fday", azkarFiredYday);
      p.putUChar("fmask", 0);
      p.end();
    }
    int nowMin = lt.tm_hour * 60 + lt.tm_min;
    if (azkarWakingOn && azkarTimeDue(azkarWakingMin, nowMin) && !(azkarFiredMask & 8u))
      azkarTriggerTimed("waking", 3, azkarWakingItem, azkarWakingVol);
    else if (azkarMorningOn && azkarTimeDue(azkarMorningMin, nowMin) && !(azkarFiredMask & 1u))
      azkarTriggerTimed("morning", 0, azkarMorningItem, azkarMorningVol);
    else if (azkarAfternoonOn && azkarTimeDue(azkarAfternoonMin, nowMin) && !(azkarFiredMask & 2u))
      azkarTriggerTimed("afternoon", 1, azkarAfternoonItem, azkarAfternoonVol);
    else if (azkarNightOn && azkarTimeDue(azkarNightMin, nowMin) && !(azkarFiredMask & 4u))
      azkarTriggerTimed("night", 2, azkarNightItem, azkarNightVol);
  }
 
  static void hadithOpen() {
    hadithPhase = LP_LOAD;
    hadithCount = hadithIdx = hadithScroll = 0;
    hadithTitle[0] = hadithText[0] = hadithSource[0] = 0;
    hadithLines = 0;
    hadithDailyIndexWant = false;
    hadithDailyItemWant = false;
    stopContentAudio();
    proDocRequest("hadith/index.json");
  }
 
  static int hadithDailyPickIdx() {
    if (hadithCount <= 0) return -1;
    for (int pass = 0; pass < 2; pass++) {
      for (int i = 0; i < hadithCount; i++) {
        uint16_t num = hadithNums[i];
        if (num > 0 && num <= 64) {
          if (!(hadithDailySeen & (1ULL << (num - 1)))) return i;
        } else {
          return i;
        }
      }
      hadithDailySeen = 0;
    }
    return 0;
  }
 
  static void hadithDailySaveSeen() {
    Preferences p;
    p.begin("hd", false);
    p.putULong64("seen", hadithDailySeen);
    p.end();
  }
 
  static void hadithDailyLoadPrefs() {
    Preferences p;
    p.begin("hd", true);
    hadithDailyFiredYday = p.getInt("fday", -1);
    hadithDailyFiredMask = p.getUChar("fmask", 0);
    hadithDailySeen = p.getULong64("seen", 0);
    p.end();
  }
 
  static void hadithDailyMarkFired(uint8_t slot) {
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (hadithDailyFiredYday != lt.tm_yday) {
      hadithDailyFiredYday = lt.tm_yday;
      hadithDailyFiredMask = 0;
    }
    if (slot < 8) hadithDailyFiredMask |= (uint8_t)(1u << slot);
    Preferences p;
    p.begin("hd", false);
    p.putInt("fday", hadithDailyFiredYday);
    p.putUChar("fmask", hadithDailyFiredMask);
    p.end();
  }
 
  static void hadithDailyOpenIdx(int idx) {
    if (idx < 0 || idx >= hadithCount) return;
    hadithIdx = idx;
    hadithScroll = 0;
    hadithPhase = LP_LOAD;
    uint16_t num = hadithNums[idx];
    if (num > 0 && num <= 64) {
      hadithDailySeen |= (1ULL << (num - 1));
      hadithDailySaveSeen();
    }
    hadithDailyItemWant = true;
    hadithLoadItem();
    if (screen != SCR_HADITH) goScreen(SCR_HADITH);
    dirty = true;
  }
 
  static void hadithDailyBegin() {
    if (!proCacheValid()) {
      if (!hadithDailyGoProOnce) {
        hadithDailyGoProOnce = true;
        openProGate(PF_HADITH);
      }
      return;
    }
    if (hadithCount <= 0) {
      hadithDailyIndexWant = true;
      proDocRequest("hadith/index.json");
      return;
    }
    int idx = hadithDailyPickIdx();
    if (idx >= 0) hadithDailyOpenIdx(idx);
  }
 
  static void hadithDailyTick() {
    if (bootPhase != BOOT_DONE) return;
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT || screen == SCR_LINKED) return;
    if (!deviceLinked) return;
    if (!uiKeyEnabled(MK_HADITH)) return;  // screen off in app → no Hadith background work
    if (hadithDailyCount <= 0) return;
    if (!reminderMayStart()) return;
    if (salawatPlaying) return;
    if (!proCacheValid()) return;
 
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (hadithDailyFiredYday != lt.tm_yday) {
      hadithDailyFiredYday = lt.tm_yday;
      hadithDailyFiredMask = 0;
      hadithDailyGoProOnce = false;
      Preferences p;
      p.begin("hd", false);
      p.putInt("fday", hadithDailyFiredYday);
      p.putUChar("fmask", 0);
      p.end();
    }
    if (hadithDailyTimeCount <= 0) return;
 
    char nowHm[6];
    snprintf(nowHm, sizeof(nowHm), "%02d:%02d", lt.tm_hour, lt.tm_min);
    int maxSlots = hadithDailyTimeCount;
    if (maxSlots > (int)hadithDailyCount) maxSlots = hadithDailyCount;
    for (int i = 0; i < maxSlots; i++) {
      if (hadithDailyFiredMask & (uint8_t)(1u << i)) continue;
      if (strcmp(nowHm, hadithDailyTimes[i]) != 0) continue;
      hadithDailyMarkFired((uint8_t)i);
      hadithDailyBegin();
      break;
    }
  }
  
  static void hadithLoadItem() {
    if (hadithCount <= 0) { hadithPhase = LP_EMPTY; return; }
    if (hadithIdx < 0) hadithIdx = 0;
    if (hadithIdx >= hadithCount) hadithIdx = hadithCount - 1;
    hadithPhase = LP_LOAD;
    hadithScroll = 0;
    stopContentAudio();
    char path[40];
    uint16_t num = (hadithIdx >= 0 && hadithIdx < hadithCount) ? hadithNums[hadithIdx] : (uint16_t)(hadithIdx + 1);
    snprintf(path, sizeof(path), "hadith/%03u.json", (unsigned)num);
    proDocRequest(path);
  }
  
 static bool qaPublic = true;   // [FIX-9.2.1] always GitHub Pages after Pro gate
 
 static void qaOpen() {
   qaPublic = true;
   qaMode = QA_TOPICS;
   qaPhase = LP_LOAD;
   qaTopicCount = qaTopicSel = qaItemCount = qaItemIdx = qaScroll = 0;
   stopContentAudio();
   docRequest("qa/index.json");
 }
  
 static void qaLoadItem() {
   if (qaItemCount <= 0) { qaPhase = LP_EMPTY; return; }
   if (qaItemIdx < 0) qaItemIdx = 0;
   if (qaItemIdx >= qaItemCount) qaItemIdx = qaItemCount - 1;
   qaPhase = LP_LOAD;
   qaScroll = 0;
   stopContentAudio();
   char path[48];
   snprintf(path, sizeof(path), "qa/%s/%03d.json", qaTopicId[qaTopicSel], qaItemIdx + 1);
   if (qaPublic) docRequest(path);
   else proDocRequest(path);
 }
  
  static int songPageOf(int idx) {
    if (songPageSize < 1) songPageSize = 10;
    return (idx / songPageSize) + 1;
  }
  
  static int songSlotOf(int idx) {
    if (songPageSize < 1) songPageSize = 10;
    return idx % songPageSize;
  }
  
  static bool songCacheHas(int idx) {
    if (idx < 0 || idx >= songCount || songPage < 1) return false;
    return songPageOf(idx) == songPage && songSlotOf(idx) < songPageCount;
  }
  
  static void songsRequestPage(int page) {
    if (page < 1) page = 1;
    songPhase = LP_LOAD;
    songPageLoading = page;
    songNeedPage = true;
    char path[72];
    snprintf(path, sizeof(path), "songs/page%03d.json?v=%lu",
             page, (unsigned long)contentVerSongs);
    docRequest(path);
  }
  
  static void songsEnsureIdx() {
    if (songCount <= 0) { songPhase = LP_EMPTY; return; }
    if (songIdx < 0) songIdx = 0;
    if (songIdx >= songCount) songIdx = songCount - 1;
    if (songCacheHas(songIdx)) {
      songPhase = LP_READY;
      songNeedPage = false;
      return;
    }
    songsRequestPage(songPageOf(songIdx));
  }
  
  static void songsOpen() {
    songMode = SONG_LIST;
    songPhase = LP_LOAD;
    songCount = songIdx = 0;
    songPage = -1;
    songPageCount = 0;
    songPageSize = 10;
    stopContentAudio();
    char path[72];
    snprintf(path, sizeof(path), "songs/index.json?v=%lu", (unsigned long)contentVerSongs);
    docRequest(path);
  }
  
  static void songsPlayCurrent() {
    if (!songCacheHas(songIdx)) { songsEnsureIdx(); return; }
    int slot = songSlotOf(songIdx);
    songMode = SONG_PLAY;
    if (songUrls[slot][0]) startContentMp3(songUrls[slot]);
    else {
      char path[56];
      snprintf(path, sizeof(path), "songs/%s.mp3?v=%lu",
               songIds[slot], (unsigned long)contentVerSongs);
      startContentMp3(path);
    }
  }
  
  static void songsPlayNextOrStop() {
    if (songIdx + 1 < songCount) {
      songIdx++;
      if (!songCacheHas(songIdx)) {
        // load page first; play after doc arrives
        songMode = SONG_PLAY;
        songNeedPage = true;
        songsRequestPage(songPageOf(songIdx));
        status = "Loading...";
        dirty = true;
        return;
      }
      songsPlayCurrent();
    } else {
      contentPlaying = false;
      session = false;
      status = "Done";
      dirty = true;
    }
  }
  
  static bool mediaExtractUrl(const char* json, const char* section, const char* key,
                              char* out, size_t outSz) {
    out[0] = 0;
    if (!json || !section || !key || outSz < 8) return false;
    char needle[28];
    snprintf(needle, sizeof(needle), "\"%s\"", section);
    const char* sec = strstr(json, needle);
    if (!sec) return false;
    snprintf(needle, sizeof(needle), "\"%s\"", key);
    const char* p = strstr(sec, needle);
    if (!p) return false;
    p += strlen(needle);
    while (*p && *p != ':') p++;
    if (*p != ':') return false;
    p++;
    while (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t') p++;
    if (*p == '"') {
      jsonString(p + 1, out, outSz);
      return out[0] != 0;
    }
    if (*p == '{') {
      char tmp[420];
      size_t n = 0;
      int depth = 0;
      for (const char* q = p; *q && n + 1 < sizeof(tmp); q++) {
        tmp[n++] = *q;
        if (*q == '{') depth++;
        else if (*q == '}') {
          depth--;
          if (depth == 0) break;
        }
      }
      tmp[n] = 0;
      return jsonFind(tmp, "url", out, outSz);
    }
    return false;
  }
  
 static bool hurufSavedUrl(const char* key, char* out, size_t outSz) {
   out[0] = 0;
   if (!LittleFS.exists(MEDIA_FS_PATH)) return false;
   File f = LittleFS.open(MEDIA_FS_PATH, "r");
   if (!f) return false;
   String s = f.readString();
   f.close();
   return mediaExtractUrl(s.c_str(), "huruf", key, out, outSz) && out[0];
 }
 
  static void mediaSaveAdhanPrefs() {
    Preferences p;
    p.begin("media", false);
    p.putString("adhan", adhanSavedUrl[0]);
    p.putString("fajr", adhanSavedUrl[1]);
    p.putULong("mver", contentVerMedia);
    p.end();
  }
  
  static void mediaLoadAdhanPrefs() {
    Preferences p;
    p.begin("media", true);
    String a = p.getString("adhan", "");
    String f = p.getString("fajr", "");
    contentVerMedia = p.getULong("mver", 1);
    p.end();
    snprintf(adhanSavedUrl[0], sizeof(adhanSavedUrl[0]), "%s", a.c_str());
    snprintf(adhanSavedUrl[1], sizeof(adhanSavedUrl[1]), "%s", f.c_str());
  }
  
  static void mediaRequest() {
    char path[64];
    snprintf(path, sizeof(path), "media.json?v=%lu", (unsigned long)contentVerMedia);
    docRequest(path);
  }
  
  static void startContentAudio(const char* relOrUrl) {
    startContentMp3(relOrUrl);
  }
  
  static void contentPollDocs() {
    lockSh();
    bool done = sh.docDone;
    bool ok = sh.docOk;
    uint8_t err = sh.docErr;
    char* buf = sh.docBuf;      // safe: refilled only after a new docRequest below
    sh.docDone = false;
    unlockSh();
    if (!done) return;
  
    // media.json may arrive on any screen (boot / Adhan / Huruf refresh)
    // [FIX-MEM] parse media.json into adhanSavedUrl only (no 4KB mediaCache copy)
   if (strstr(buf, "\"adhan\"") && strstr(buf, "\"huruf\"") && !strstr(buf, "\"songs\"")) {
     contentVerMedia = (uint32_t)jsonInt(buf, "\"version\"", (int)contentVerMedia);
     mediaCacheOk = true;
     {                                          // keep the list for Huruf links
       File mf = LittleFS.open(MEDIA_FS_PATH, "w");
       if (mf) { mf.write((const uint8_t*)buf, strlen(buf)); mf.close(); }
     }
      char u0[252], u1[252];
      if (mediaExtractUrl(buf, "adhan", "adhan", u0, sizeof(u0))) {
        if (!u0[0] || strstr(u0, "assabile.com") || strstr(u0, "islamcan.com"))
          snprintf(adhanSavedUrl[0], sizeof(adhanSavedUrl[0]), "adhan/adhan.mp3");
        else
          snprintf(adhanSavedUrl[0], sizeof(adhanSavedUrl[0]), "%s", u0);
      }
      if (mediaExtractUrl(buf, "adhan", "fajr", u1, sizeof(u1))) {
        if (!u1[0] || strstr(u1, "assabile.com") || strstr(u1, "islamcan.com"))
          snprintf(adhanSavedUrl[1], sizeof(adhanSavedUrl[1]), "adhan/fajr.mp3");
        else
          snprintf(adhanSavedUrl[1], sizeof(adhanSavedUrl[1]), "%s", u1);
      }
      mediaSaveAdhanPrefs();
      dirty = true;
      return;
    }

    if (screen == SCR_TEACH && strstr(sh.docReq, "teach/")) {
      if (!ok) {
        teachPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
        status = docErrLabel(err);
        dirty = true;
        return;
      }
      if (strstr(sh.docReq, "index.json")) {
        teachParseIndex(buf);
        dirty = true;
        return;
      }
      jsonFind(buf, "title", teachLessonTitle, sizeof(teachLessonTitle));
      teachAudioUrl[0] = 0;
      jsonFind(buf, "audio", teachAudioUrl, sizeof(teachAudioUrl));
      if (!teachAudioUrl[0]) jsonFind(buf, "url", teachAudioUrl, sizeof(teachAudioUrl));
      int pages = teachParsePages(buf);
      if (pages <= 0 && teachAudioUrl[0]) {
        teachHeap = (char*)malloc(40);
        if (teachHeap) {
          snprintf(teachHeap, 40, "(Audio lesson)");
          teachPagePtr[0] = teachHeap;
          teachPageCount = 1;
          teachPageIdx = 0;
        }
      }
      if (teachPageCount <= 0 && !teachAudioUrl[0]) {
        teachPhase = LP_EMPTY;
        dirty = true;
        return;
      }
      teachShowPage();
      teachPhase = LP_READY;
      teachMode = 1;
      dirty = true;
      return;
    }
  
    if (screen == SCR_AZKAR) {
      if (!ok) {
        // [FIX-9.2.1] replay last cached index when Pages fetch fails
        if (strstr(sh.docReq, "index.json")) {
          char fsPath[40];
          snprintf(fsPath, sizeof(fsPath), "/azk-%s.json", azkarActiveSession);
          if (LittleFS.exists(fsPath)) {
            File mf = LittleFS.open(fsPath, "r");
            if (mf) {
              size_t n = mf.readBytes(buf, sizeof(sh.docBuf) - 1);
              mf.close();
              buf[n] = 0;
              ok = true;
            }
          }
        }
        if (!ok) {
          azkarPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
          status = docErrLabel(err);
          dirty = true;
          return;
        }
      }
      if (strstr(buf, "\"items\"") && strstr(buf, "\"count\"")) {
        azkarCount = 0;
        const char* p = buf;
        // Browse up to 32 items (all reciters). Reminder auto-play still uses enabled-first order from API.
        while (azkarCount < 32 && (p = strstr(p, "\"id\"")) != nullptr) {
          int id = jsonParseIdAt(p);
          p += 4;  // advance past this "id" key so we find the next
          if (id > 0) azkarIds[azkarCount++] = (uint32_t)id;
        }
        if (azkarCount <= 0) {
          azkarTriedPublic = true;
          azkarPhase = LP_EMPTY;
          status = "No azkar on Pages";
          dirty = true;
          return;
        }
        // Cache last good index for offline / Pages blip
        {
          char fsPath[40];
          snprintf(fsPath, sizeof(fsPath), "/azk-%s.json", azkarActiveSession);
          File mf = LittleFS.open(fsPath, "w");
          if (mf) { mf.write((const uint8_t*)buf, strlen(buf)); mf.close(); }
        }
        azkarIdx = 0;
        if (azkarCount <= 1) azkarAdvance = false;
        azkarLoadItem();
        return;
      }
      if (strstr(buf, "\"title\"") || strstr(buf, "\"url\"") || strstr(buf, "\"reciter\"")) {
        jsonFind(buf, "title", hadithTitle, sizeof(hadithTitle));
        jsonFind(buf, "reciter", azkarReciter, sizeof(azkarReciter));
        jsonFind(buf, "url", itemAudioUrl, sizeof(itemAudioUrl));
        // [FIX-MEM] azkarBody removed (audio-only)
        azkarLines = 0;
        // Never show a URL on the OLED — title/reciter only.
        if (!strncmp(hadithTitle, "http", 4)) hadithTitle[0] = 0;
        if (!hadithTitle[0] && azkarReciter[0] && strncmp(azkarReciter, "http", 4))
          snprintf(hadithTitle, sizeof(hadithTitle), "%.22s", azkarReciter);
        azkarPhase = LP_READY;
        dirty = true;
        if (azkarAutoPlay && itemAudioUrl[0] && !contentPlaying && adhanRun == AR_IDLE) {
          startContentMp3(itemAudioUrl);
          azkarAutoPlay = false;
        }
        return;
      }
    }
 
    if (screen == SCR_AYAH || screen == SCR_DUA || screen == SCR_NAMES || dcItemWant) {
      if (!ok) {
        dcItemWant = false;
        if (err == DOC_NOTFOUND && screen == SCR_AYAH) {
          docRequest("ayah/today.json");
          return;
        }
        dcPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
        status = docErrLabel(err);
        dirty = true;
        return;
      }
      if ((strstr(buf, "\"count\"") || strstr(buf, "\"items\"")) && !dcItemWant &&
          (!strcmp(dcKind, "dua") || !strcmp(dcKind, "names") || !strcmp(dcKind, "ayah"))) {
        dcCount = 0;
        const char* p = buf;
        while (dcCount < 64 && (p = strstr(p, "\"id\"")) != nullptr) {
          int id = jsonParseIdAt(p);
          p += 4;
          if (id > 0) dcIds[dcCount++] = (uint32_t)id;
        }
        if (dcCount <= 0 && !strcmp(dcKind, "ayah")) {
          // ayah index may use number instead of id
          int count = jsonInt(buf, "\"count\"", 0);
          if (count > 0) {
            dcIds[0] = 1;
            dcCount = 1;
          }
        }
        if (dcCount <= 0) {
          dcPhase = LP_EMPTY;
          status = "Add in Admin";
          dirty = true;
          return;
        }
        dcIdx = dcCount > 0 ? (dcDayItem % dcCount) : 0;
        dcAutoPlay = true;
        dcLoadItem();
        return;
      }
      jsonFind(buf, "title", hadithTitle, sizeof(hadithTitle));
      if (!hadithTitle[0]) jsonFind(buf, "translit", hadithTitle, sizeof(hadithTitle));
      jsonFind(buf, "url", itemAudioUrl, sizeof(itemAudioUrl));
      hadithText[0] = 0;
      dcLines = 0;
      dcPhase = LP_READY;
      dcItemWant = false;
      dirty = true;
      if (dcAutoPlay && itemAudioUrl[0] && !contentPlaying && adhanRun == AR_IDLE) {
        startContentMp3(itemAudioUrl);
        dcAutoPlay = false;
      }
      return;
    }
 
    if (screen == SCR_HADITH || hadithDailyIndexWant || hadithDailyItemWant) {
      if (!ok) {
        if (err == DOC_PRO && !hadithDailyIndexWant && !hadithDailyItemWant) { openProGate(PF_HADITH); return; }
        hadithDailyIndexWant = hadithDailyItemWant = false;
        if (screen == SCR_HADITH) {
          hadithPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
          status = docErrLabel(err);
          dirty = true;
        }
        return;
      }
      if (strstr(buf, "\"count\"") && strstr(buf, "\"items\"")) {
        hadithCount = jsonInt(buf, "\"count\"", 0);
        contentVerHadith = (uint32_t)jsonInt(buf, "\"version\"", (int)contentVerHadith);
        hadithCount = 0;
        const char* p = buf;
        while (hadithCount < 64 && (p = strstr(p, "\"number\"")) != nullptr) {
          int num = jsonInt(p, "\"number\"", 0);
          if (num > 0) hadithNums[hadithCount++] = (uint16_t)num;
          p += 8;
        }
        if (hadithDailyIndexWant) {
          hadithDailyIndexWant = false;
          if (hadithCount <= 0) return;
          int idx = hadithDailyPickIdx();
          if (idx >= 0) hadithDailyOpenIdx(idx);
          return;
        }
        if (hadithCount <= 0) { hadithPhase = LP_EMPTY; dirty = true; return; }
        hadithIdx = 0;
        hadithLoadItem();
        dirty = true;
        return;
      }
      jsonFind(buf, "title", hadithTitle, sizeof(hadithTitle));
      jsonFind(buf, "text", hadithText, sizeof(hadithText));
      jsonFind(buf, "source", hadithSource, sizeof(hadithSource));
      itemAudioUrl[0] = 0;
      jsonFind(buf, "url", itemAudioUrl, sizeof(itemAudioUrl));
      wrapLines(hadithText, hadithLine, 40, &hadithLines);
      hadithPhase = LP_READY;
      if (hadithDailyItemWant && itemAudioUrl[0] && !contentPlaying && adhanRun == AR_IDLE) {
        startContentMp3(itemAudioUrl);
      }
      hadithDailyItemWant = false;
      dirty = true;
      return;
    }
  
    if (screen == SCR_QA) {
      if (!ok) {
        if (err == DOC_PRO) { openProGate(PF_QA); return; }
        if (!qaPublic && (err == DOC_NOCONTENT || err == DOC_NOTFOUND)) {
          qaPublic = true;
          if (qaMode == QA_TOPICS) docRequest("qa/index.json");
          else qaLoadItem();
          return;
        }
        qaPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
        status = docErrLabel(err);
        dirty = true;
        return;
      }
      if (qaMode == QA_TOPICS && strstr(buf, "\"topics\"")) {
        contentVerQa = (uint32_t)jsonInt(buf, "\"version\"", (int)contentVerQa);
        qaTopicCount = 0;
        const char* p = buf;
        while (qaTopicCount < 16 && (p = strstr(p, "\"id\"")) != nullptr) {
          char id[24], name[28];
          if (!jsonFind(p, "id", id, sizeof(id))) { p += 4; continue; }
          if (!jsonFind(p, "name", name, sizeof(name))) name[0] = 0;
          qaTopicCounts[qaTopicCount] = jsonInt(p, "\"count\"", 0);
          snprintf(qaTopicId[qaTopicCount], sizeof(qaTopicId[0]), "%s", id);
          snprintf(qaTopicName[qaTopicCount], sizeof(qaTopicName[0]), "%s", name[0] ? name : id);
          qaTopicCount++;
          p += 4;
        }
        if (qaTopicCount <= 0) {
          if (!qaPublic) { qaPublic = true; docRequest("qa/index.json"); return; }
          qaPhase = LP_EMPTY; dirty = true; return;
        }
        qaTopicSel = 0;
        qaPhase = LP_READY;
        dirty = true;
        return;
      }
      jsonFind(buf, "question", qaQuestion, sizeof(qaQuestion));
      jsonFind(buf, "answer", qaAnswer, sizeof(qaAnswer));
      jsonFind(buf, "source", qaSource, sizeof(qaSource));
      itemAudioUrl[0] = 0;
      jsonFind(buf, "url", itemAudioUrl, sizeof(itemAudioUrl));
      char combined[1808];
      snprintf(combined, sizeof(combined), "Q: %s\n%s", qaQuestion, qaAnswer);
      wrapLines(combined, qaLine, 48, &qaLines);
      qaPhase = LP_READY;
      dirty = true;
      return;
    }
  
    // [FIX-9.2.1] salawat.json from Pages (never Render companion URL for audio)
    if (strstr(buf, "\"voices\"") && strstr(buf, "\"salawat\"")) {
      char u[200] = "";
      const char* v = strstr(buf, "\"salawat\"");
      if (v && jsonFind(v, "url", u, sizeof(u)) && !strncmp(u, "https://", 8)) {
        if (!strstr(u, "zobj.net") && !strstr(u, "special=")) {
          snprintf(salawatUrl, sizeof(salawatUrl), "%s", u);
          salawatNeedUrl = false;
          salawatCacheWant = true;
        }
      }
      dirty = true;
      return;
    }

    if (screen == SCR_SONGS) {
      if (!ok) {
        songPhase = (err == DOC_NOCONTENT || err == DOC_NOTFOUND) ? LP_EMPTY : LP_ERR;
        status = docErrLabel(err);
        dirty = true;
        return;
      }
      if (strstr(buf, "\"pageSize\"") || (strstr(buf, "\"count\"") && !strstr(buf, "\"songs\""))) {
        contentVerSongs = (uint32_t)jsonInt(buf, "\"version\"", (int)contentVerSongs);
        songCount = jsonInt(buf, "\"count\"", 0);
        songPageSize = jsonInt(buf, "\"pageSize\"", 10);
        if (songPageSize < 1) songPageSize = 10;
        if (songCount <= 0) { songPhase = LP_EMPTY; dirty = true; return; }
        songIdx = 0;
        songsEnsureIdx();
        dirty = true;
        return;
      }
      if (strstr(buf, "\"songs\"")) {
        songPageCount = 0;
        const char* p = buf;
        while (songPageCount < 10 && (p = strstr(p, "\"id\"")) != nullptr) {
          char id[8], title[62], artist[42], url[252];
          if (!jsonFind(p, "id", id, sizeof(id))) { p += 4; continue; }
          if (!jsonFind(p, "title", title, sizeof(title))) title[0] = 0;
          if (!jsonFind(p, "artist", artist, sizeof(artist))) artist[0] = 0;
          if (!jsonFind(p, "url", url, sizeof(url))) url[0] = 0;
          snprintf(songIds[songPageCount], sizeof(songIds[0]), "%s", id);
          snprintf(songTitles[songPageCount], sizeof(songTitles[0]), "%s", title);
          snprintf(songArtists[songPageCount], sizeof(songArtists[0]), "%s", artist);
          snprintf(songUrls[songPageCount], sizeof(songUrls[0]), "%s", url);
          songPageCount++;
          p += 4;
        }
        songPage = songPageLoading > 0 ? songPageLoading : songPageOf(songIdx);
        songPhase = (songPageCount > 0) ? LP_READY : LP_EMPTY;
        songNeedPage = false;
        if (songMode == SONG_PLAY && songCacheHas(songIdx) && !session) {
          songsPlayCurrent();
        }
        dirty = true;
      }
    }
  }
  
  void drawHuruf() {
    drawStatusBar();
    if (hurufIdx < 0) hurufIdx = 0;
    if (hurufIdx >= HURUF_COUNT) hurufIdx = HURUF_COUNT - 1;
    int x = (128 - HURUF_W) / 2;
    u8g2.drawXBM(x, 12, HURUF_W, HURUF_H, HURUF_BITS[hurufIdx]);
    char mid[20];
    snprintf(mid, sizeof(mid), "%02d %s", hurufIdx + 1, HURUF_NAMES[hurufIdx]);
    drawFooter("1/2 Letter", mid, contentPlaying ? "OK Stop" : "OK Play");
  }
  
  // Pro lock: white QR on OLED (lit = white), quiet-zone border, short claim URL (v3).
  static void drawProQr(const char* url) {
    if (!url || !url[0]) { txtC(28, "No claim link"); return; }
    uint8_t qbuf[qrcode_getBufferSize(3)];
    QRCode qr;
    if (qrcode_initText(&qr, qbuf, 3, ECC_LOW, url) != 0) {
      txtC(28, "QR too long");
      return;
    }
    const int border = 2, scale = 1;
    int dim = (qr.size + border * 2) * scale;
    int ox = (128 - dim) / 2;
    int oy = 12;
    u8g2.setDrawColor(1);
    u8g2.drawBox(ox, oy, dim, dim);          // white background + border
    u8g2.setDrawColor(0);
    for (uint8_t y = 0; y < qr.size; y++) {
      for (uint8_t x = 0; x < qr.size; x++) {
        if (qrcode_getModule(&qr, x, y))
          u8g2.drawPixel(ox + (x + border) * scale, oy + (y + border) * scale);
      }
    }
    u8g2.setDrawColor(1);
  }
  
 // Large QR: 2 pixels per module on a full-height white box, text on the right.
 static void drawQrBig(const char* url) {
   uint8_t qbuf[qrcode_getBufferSize(3)];
   QRCode qr;
   if (!url || !url[0] || qrcode_initText(&qr, qbuf, 3, ECC_LOW, url) != 0) {
     u8g2.drawStr(0, 28, "No link");
     return;
   }
   u8g2.setDrawColor(1);
   u8g2.drawBox(0, 0, 64, 64);
   u8g2.setDrawColor(0);
   for (uint8_t y = 0; y < qr.size; y++)
     for (uint8_t x = 0; x < qr.size; x++)
       if (qrcode_getModule(&qr, x, y)) u8g2.drawBox(3 + x * 2, 3 + y * 2, 2, 2);
   u8g2.setDrawColor(1);
 }
 
 void drawPro() {
   char url[80];
   // Not linked yet: the link code connects the player to the account first.
   if (!deviceLinked && claimUrl[0] && strlen(claimUrl) <= 53)
     snprintf(url, sizeof(url), "%s", claimUrl);
   else
     fillSubscribeQrUrl(url, sizeof(url));
   drawQrBig(url);
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(70, 0, "Go Pro");
   u8g2.setFont(u8g2_font_5x7_tr);
   u8g2.drawStr(70, 16, "Scan with");
   u8g2.drawStr(70, 25, "phone");
   if (proChecking) u8g2.drawStr(70, 37, "Checking");
   u8g2.drawStr(70, 47, "OK Check");
   u8g2.drawStr(70, 56, "4 Back");
 }
  
  static const char* claimFailLabel() {
    switch (claimFailReason) {
      case 1: return "Low memory";
      case 2: return "No internet";
      case 3: return "Server waking up";
      case 4: return "Wrong ID/token";
      default: return "Connecting...";
    }
  }
 
  void drawClaim() {
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(0, "Scan to connect");
    char url[80];
    fillDeviceQrUrl(url, sizeof(url));
    if (url[0]) drawProQr(url);
    else txtC(28, "Getting code...");
    u8g2.setFont(u8g2_font_5x7_tr);
    if (claimCode[0]) {
      char line[20];
      snprintf(line, sizeof(line), "Code %s", claimCode);
      txtC(46, line);
    } else if (claimFailReason) {
      txtC(46, claimFailLabel());
    } else {
      txtC(46, "Waiting...");
    }
    drawFooter("4 Wi-Fi", "OK Check", nullptr);
  }
  
  void drawClaimWait() {
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(16, "Please wait");
    txtC(30, claimFailLabel());
    u8g2.setFont(u8g2_font_5x7_tr);
    txtC(42, "4 = Wi-Fi setup");
    drawFooter("4 Wi-Fi", "OK Retry", nullptr);
  }
  
  void drawLinked() {
    u8g2.setFont(u8g2_font_6x10_tr);
    txtC(28, "Connected");
    drawFooter(nullptr, nullptr, nullptr);
  }
  
  void drawDevInfo() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_5x7_tr);
    char line[40];
    snprintf(line, sizeof(line), "ID %s", PRODUCT_ID);
    u8g2.drawStr(0, 12, line);
    snprintf(line, sizeof(line), "Claim %s", claimCode[0] ? claimCode : "-");
    u8g2.drawStr(0, 22, line);
    snprintf(line, sizeof(line), "Link %s", deviceLinked ? "yes" : "no");
    u8g2.drawStr(0, 32, line);
    int slotMax = qrnBmN + (qrnBmN < 5 ? 1 : 0);
    if (slotMax > 0 && qrnBmSel >= 0 && qrnBmSel < qrnBmN) {
      snprintf(line, sizeof(line), "Bm %d %s:%u", qrnBmSel + 1,
               NAMES[qrnBmSurah[qrnBmSel] - 1], (unsigned)qrnBmAyah[qrnBmSel]);
      u8g2.drawStr(0, 42, line);
    } else if (qrnBmN < 5) {
      snprintf(line, sizeof(line), "Bm + save place");
      u8g2.drawStr(0, 42, line);
    } else {
      snprintf(line, sizeof(line), "Bm full (5)");
      u8g2.drawStr(0, 42, line);
    }
    if (featHijri) {
      char hj[24];
      hijriFmt(hj, sizeof(hj));
      if (hj[0]) {
        snprintf(line, sizeof(line), "Hijri %s", hj);
        u8g2.drawStr(0, 52, line);
      }
    }
    drawFooter("1/2 Bm", "OK Go/Save", "5 QR");
  }
  
 void drawDevQr() {
   char url[80];
   fillDeviceQrUrl(url, sizeof(url));
   drawQrBig(url);
   u8g2.setFont(u8g2_font_5x7_tr);
   u8g2.drawStr(70, 0, deviceLinked ? "Go Pro" : "Connect");
   u8g2.drawStr(70, 12, "Scan me");
   if (!deviceLinked) u8g2.drawStr(70, 24, claimCode);
   u8g2.drawStr(70, 47, "OK Back");
   u8g2.drawStr(70, 56, "4 Wi-Fi");
 }
  
  void drawAzkar() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    if (azkarPicking) {
      u8g2.drawStr(0, 12, "Azkar session");
      u8g2.setFont(u8g2_font_5x7_tr);
      int start = (azkarPickSel > 2) ? azkarPickSel - 2 : 0;
      for (int i = 0; i < 4 && start + i < AZKAR_SESS_COUNT; i++) {
        int idx = start + i;
        char line[28];
        snprintf(line, sizeof(line), "%c%s", (idx == azkarPickSel) ? '>' : ' ', AZKAR_SESS_LABELS[idx]);
        u8g2.drawStr(0, 24 + i * 9, line);
      }
      drawFooter("<Back", "1/2", "3 Open");
      return;
    }
    if (azkarPhase == LP_LOAD) { txtC(28, "Loading..."); drawFooter("<Back", "1/2", "3"); return; }
    if (azkarPhase == LP_EMPTY) { txtC(28, "Empty"); drawFooter("<Back", "1/2 Sess", "5 AI"); return; }
    if (azkarPhase == LP_ERR) { txtC(28, status); drawFooter("<Back", "1/2 Sess", "5 AI"); return; }
    char head[28];
    snprintf(head, sizeof(head), "%.8s %d/%d", azkarActiveSession, azkarIdx + 1, azkarCount);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(0, 12, head);
    u8g2.setFont(u8g2_font_6x10_tr);
    if (hadithTitle[0]) u8g2.drawStr(0, 28, hadithTitle);
    else if (azkarReciter[0]) u8g2.drawStr(0, 28, azkarReciter);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(0, 44, contentPlaying ? "Playing" : "Stopped");
    drawFooter("<Back", "1/2 Prev/Next", contentPlaying ? "3 Stop" : "3 Play");
  }
 
  void drawHadith() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    if (hadithPhase == LP_LOAD) { txtC(28, "Loading..."); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (hadithPhase == LP_EMPTY) { txtC(28, "Empty"); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (hadithPhase == LP_ERR) { txtC(28, status); drawFooter("<Back", nullptr, "5 AI"); return; }
    char head[32];
    snprintf(head, sizeof(head), "#%d %s", hadithIdx + 1, hadithTitle);
    u8g2.setFont(u8g2_font_5x7_tr);
    u8g2.drawStr(0, 12, head);
   for (int i = 0; i < 3; i++) {
      int li = hadithScroll + i;
      if (li >= hadithLines) break;
      u8g2.drawStr(0, 22 + i * 8, hadithLine[li]);
    }
    if (hadithSource[0]) {
      char src[28];
      snprintf(src, sizeof(src), "%.24s", hadithSource);
      u8g2.drawStr(0, 46, src);
    }
    drawFooter("1/2 Scroll", contentPlaying ? "OK Stop" : "OK Play", "5 AI");
  }
  
  void drawQA() {
    drawStatusBar();
     u8g2.setFont(u8g2_font_6x10_tr);
    if (qaPhase == LP_LOAD) { txtC(28, "Loading..."); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (qaPhase == LP_EMPTY) { txtC(28, "Empty"); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (qaPhase == LP_ERR) { txtC(28, status); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (qaMode == QA_TOPICS) {
      if (qaTopicSel < 0) qaTopicSel = 0;
      if (qaTopicSel >= qaTopicCount) qaTopicSel = qaTopicCount - 1;
      int top = qaTopicSel - 1;
      if (top < 0) top = 0;
      if (top > qaTopicCount - 3) top = qaTopicCount - 3;
      if (top < 0) top = 0;
      for (int i = 0; i < 3; i++) {
        int idx = top + i;
        if (idx >= qaTopicCount) break;
        int y = 14 + i * 12;
        if (idx == qaTopicSel) u8g2.drawRFrame(0, y, 128, 11, 2);
        u8g2.drawStr(4, y + 2, qaTopicName[idx]);
      }
      drawFooter("1/2 Topic", "OK Open", "5 AI");
      return;
    }
    u8g2.setFont(u8g2_font_5x7_tr);
    char head[28];
    snprintf(head, sizeof(head), "%s %d/%d", qaTopicName[qaTopicSel], qaItemIdx + 1, qaItemCount);
    u8g2.drawStr(0, 12, head);
    for (int i = 0; i < 3; i++) {
      int li = qaScroll + i;
      if (li >= qaLines) break;
      u8g2.drawStr(0, 22 + i * 8, qaLine[li]);
    }
    if (qaSource[0]) {
      char src[28];
      snprintf(src, sizeof(src), "%.24s", qaSource);
      u8g2.drawStr(0, 46, src);
    }
    drawFooter("1/2 Scroll", contentPlaying ? "OK Stop" : "OK Play", "5 AI");
  }
  
  static void drawScrollLine(int y, const char* text) {
    if (!text || !text[0]) return;
    int w = u8g2.getStrWidth(text);
    if (w <= 128) { u8g2.drawStr(0, y, text); return; }
    int span = w + 24;
    int off = (int)((millis() / 45) % (uint32_t)span);
    u8g2.drawStr(4 - off, y, text);
  }
  
  void drawSongs() {
    drawStatusBar();
    u8g2.setFont(u8g2_font_6x10_tr);
    if (songPhase == LP_LOAD) { txtC(28, "Loading..."); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (songPhase == LP_EMPTY) { txtC(28, "Empty"); drawFooter("<Back", nullptr, "5 AI"); return; }
    if (songPhase == LP_ERR) { txtC(28, status); drawFooter("<Back", nullptr, "5 AI"); return; }
  
    if (songMode == SONG_LIST) {
      char head[28];
      snprintf(head, sizeof(head), "%d/%d", songIdx + 1, songCount);
      u8g2.setFont(u8g2_font_5x7_tr);
      u8g2.drawStr(0, 12, head);
      if (songCacheHas(songIdx)) {
        int slot = songSlotOf(songIdx);
        u8g2.setFont(u8g2_font_6x10_tr);
        drawScrollLine(24, songTitles[slot]);
        u8g2.setFont(u8g2_font_5x7_tr);
        if (songArtists[slot][0]) drawScrollLine(38, songArtists[slot]);
      } else {
        txtC(28, "Loading...");
      }
      drawFooter("1/2 Song", "OK Play", "5 AI");
      return;
    }
  
    // Player view
    if (!songCacheHas(songIdx)) {
      txtC(28, "Loading...");
      drawFooter("<List", nullptr, "5 AI");
      return;
    }
    int slot = songSlotOf(songIdx);
    u8g2.setFont(u8g2_font_6x10_tr);
    drawScrollLine(12, songTitles[slot]);
    u8g2.setFont(u8g2_font_5x7_tr);
    if (songArtists[slot][0]) drawScrollLine(24, songArtists[slot]);
    else {
      char pos[20];
      snprintf(pos, sizeof(pos), "%d/%d", songIdx + 1, songCount);
      u8g2.drawStr(0, 24, pos);
    }
  
    bool live = session && ui.gen == playGen && ui.clip.surah == CONTENT_SURAH;
    u8g2.drawRFrame(2, 34, 124, 5, 2);
    int fw = live ? (int)(ui.progress * 120.0f) : 0;
    if (fw > 0) u8g2.drawBox(4, 35, fw, 3);
    char e[12], tt[12], buf[28];
    fmtTime(live ? ui.elapsedMs : 0, e, sizeof(e));
    if (live && ui.totalMs > 0) fmtTime(ui.totalMs, tt, sizeof(tt));
    else strcpy(tt, "--:--");
    snprintf(buf, sizeof(buf), "%s / %s", e, tt);
    txtC(42, buf);
    drawFooter("1/2 Prev/Next", paused ? "OK Play" : "OK Pause", "< Stop");
 }
 
 // ---------------- PLAYER ----------------
 static void drawPrevIcon(int cx) {
   u8g2.drawBox(cx - 5, 44, 2, 7);
   u8g2.drawTriangle(cx - 3, 47, cx + 1, 44, cx + 1, 50);
   u8g2.drawTriangle(cx + 1, 47, cx + 5, 44, cx + 5, 50);
 }
 static void drawNextIcon(int cx) {
   u8g2.drawBox(cx + 4, 44, 2, 7);
   u8g2.drawTriangle(cx + 3, 47, cx - 1, 44, cx - 1, 50);
   u8g2.drawTriangle(cx - 1, 47, cx - 5, 44, cx - 5, 50);
 }
 
 void drawPlayer() {
   char buf[32];
   drawStatusBar();
 
   u8g2.setFont(u8g2_font_6x10_tr);
   snprintf(buf, sizeof(buf), "Surah %s", NAMES[surah - 1]);
   txtC(12, buf);
   u8g2.setFont(u8g2_font_5x7_tr);
   snprintf(buf, sizeof(buf), "(Ayah %d / %d)", ayah, AYAHS[surah - 1]);
   txtC(22, buf);
 
   // only show progress that belongs to what is on screen
   bool live = session && !stepPending && ui.gen == playGen &&
               ui.clip.surah == surah && ui.clip.ayah == ayah;
 
   u8g2.drawRFrame(2, 29, 124, 5, 2);
   int fw = live ? (int)(ui.progress * 120.0f) : 0;
   if (fw > 0) u8g2.drawBox(4, 30, fw, 3);
 
   char e[12], tt[12];
   fmtTime(live ? ui.elapsedMs : 0, e, sizeof(e));
   if (live && ui.totalMs > 0) fmtTime(ui.totalMs, tt, sizeof(tt));
   else strcpy(tt, "--:--");
   snprintf(buf, sizeof(buf), "%s / %s", e, tt);
   u8g2.setFont(u8g2_font_5x7_tr);
   txtC(35, buf);
 
   // controls: prev | play/pause (highlighted) | next
   u8g2.drawRFrame(20, 42, 24, 11, 3);
   u8g2.drawRFrame(52, 42, 24, 11, 3);
   u8g2.drawRFrame(53, 43, 22, 9, 2);
   u8g2.drawRFrame(84, 42, 24, 11, 3);
   drawPrevIcon(32);
   drawNextIcon(96);
   if (session && !paused) {           // pause icon
     u8g2.drawBox(61, 44, 2, 7);
     u8g2.drawBox(65, 44, 2, 7);
   } else {                            // play icon
     u8g2.drawTriangle(61, 44, 61, 50, 67, 47);
   }
 
   const char* st = status;
   if (session && !paused && !strcmp(status, "Playing")) st = "Now Playing...";
   drawFooter("<Back", st, "5 AI");
 }
 
 // ---------------- AYAHS ----------------
 void drawAyahs() {
   char buf[32];
   drawStatusBar();
   drawIcon(ICON_BOOK, 2, 12);
   u8g2.setFont(u8g2_font_6x10_tr);
   snprintf(buf, sizeof(buf), "Surah %s", NAMES[surah - 1]);
   u8g2.drawStr(18, 12, buf);
 
   int total = AYAHS[surah - 1];
   int start = ayah - 1;
   if (start > total - 2) start = total - 2;
   if (start < 1) start = 1;
 
   for (int i = 0; i < 3; i++) {
     int a = start + i;
     if (a > total) break;
     int y = 22 + i * 10;
     bool sel = (a == ayah);
     if (sel) u8g2.drawRFrame(0, y, 128, 10, 3);
     snprintf(buf, sizeof(buf), "Ayah %d", a);
     u8g2.setFont(u8g2_font_6x10_tr);
     u8g2.drawStr(5, y + 1, buf);
     if (sel) drawArrow(y);
   }
   snprintf(buf, sizeof(buf), "%d / %d", ayah, total);
   drawFooter("< Back", buf, "OK Play");
 }
 
 // ---------------- SETTINGS ----------------
 void drawSettings() {
   char buf[28];
   drawStatusBar();
   drawIcon(ICON_GEAR, 2, 12);
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(18, 12, "Settings");
 
   const int N = 7;
   if (setSel < setTop) setTop = setSel;
   if (setSel >= setTop + 3) setTop = setSel - 2;
   for (int row = 0; row < 3; row++) {
     int i = setTop + row;
     if (i >= N) break;
     int y = 22 + row * 11;
     if (setSel == i) u8g2.drawRFrame(0, y, 128, 10, 3);
     if (i == 0) {
       u8g2.drawStr(5, y + 1, "Reciter");
       snprintf(buf, sizeof(buf), "<%s>", RECITERS[reciterIdx].name);
       u8g2.drawStr(123 - u8g2.getStrWidth(buf), y + 1, buf);
     } else if (i == 1) {
       int pct = (int)(volLevel * 100.0f + 0.5f);
       u8g2.drawStr(5, y + 1, "Volume");
       snprintf(buf, sizeof(buf), "%d%%", pct);
       u8g2.drawStr(123 - u8g2.getStrWidth(buf), y + 1, buf);
     } else if (i == 2) {
       u8g2.drawStr(5, y + 1, "Wi-Fi");
       const char* ws = wifiStatusLabel();
       u8g2.setFont(u8g2_font_5x7_tr);
       u8g2.drawStr(123 - u8g2.getStrWidth(ws), y + 2, ws);
       u8g2.setFont(u8g2_font_6x10_tr);
     } else if (i == 3) {
       u8g2.drawStr(5, y + 1, "Light");
       snprintf(buf, sizeof(buf), "%s", lightOn ? "On" : "Off");
       u8g2.drawStr(123 - u8g2.getStrWidth(buf), y + 1, buf);
     } else if (i == 4) {
       u8g2.drawStr(5, y + 1, "Time");
       snprintf(buf, sizeof(buf), "%s", timeManualMode ? "Manual" : "Auto");
       u8g2.drawStr(123 - u8g2.getStrWidth(buf), y + 1, buf);
     } else if (i == 5) {
       u8g2.drawStr(5, y + 1, "Salawat");
       snprintf(buf, sizeof(buf), "%s", salawatOn ? "On" : "Off");
       u8g2.drawStr(123 - u8g2.getStrWidth(buf), y + 1, buf);
     } else {
       u8g2.drawStr(5, y + 1, "Device Info");
     }
   }
   const char* mid = (setSel == 2 || setSel == 4 || setSel == 5 || setSel == 6) ? "OK Open"
                     : (setSel == 3 ? "OK Toggle" : "OK Row");
   drawFooter("<Back", "1/2 change", mid);
 }

 void drawTimeSettings() {
   char buf[32];
   drawStatusBar();
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(0, 10, "Time");
   const char* rows[5];
   char r0[24], r1[24], r2[24], r3[24], r4[24];
   snprintf(r0, sizeof(r0), "Mode: %s", timeManualMode ? "Manual" : "Automatic");
   snprintf(r1, sizeof(r1), "Hour: %d", timeEditHour);
   snprintf(r2, sizeof(r2), "Minute: %02d", timeEditMin);
   snprintf(r3, sizeof(r3), "AM/PM: %s", timeEditPm ? "PM" : "AM");
   snprintf(r4, sizeof(r4), "Save");
   rows[0] = r0; rows[1] = r1; rows[2] = r2; rows[3] = r3; rows[4] = r4;
   if (timeMenuSel > 4) timeMenuSel = 4;
   for (int i = 0; i < 4; i++) {
     int idx = timeMenuSel < 4 ? i : i + 1;
     if (idx > 4) break;
     int y = 20 + i * 9;
     if (idx == timeMenuSel) u8g2.drawHLine(0, y + 7, 128);
     u8g2.setFont(u8g2_font_5x7_tr);
     u8g2.drawStr(2, y, rows[idx]);
   }
   if (!timeIsSynced()) {
     u8g2.setFont(u8g2_font_5x7_tr);
     txtC(56, "Need internet time base");
   }
   drawFooter("<Back", "1/2", "OK");
   (void)buf;
 }

 void drawSalawatSettings() {
   char buf[28];
   drawStatusBar();
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(0, 10, "Salawat");
   if (salawatMenuSel > 2) salawatMenuSel = 2;
   const char* items[3];
   char a[24], b[24];
   snprintf(a, sizeof(a), "On/Off: %s", salawatOn ? "On" : "Off");
   snprintf(b, sizeof(b), "Every: %u min", (unsigned)salawatEveryMin);
   items[0] = a; items[1] = b; items[2] = "Play now";
   for (int i = 0; i < 3; i++) {
     int y = 22 + i * 10;
     if (i == salawatMenuSel) u8g2.drawRFrame(0, y, 128, 10, 3);
     u8g2.drawStr(4, y + 1, items[i]);
   }
   drawFooter("<Back", "1/2", "OK");
   (void)buf;
 }
 
 void drawWifiMenu() {
   char line[40];
   drawStatusBar();
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(0, 10, "Wi-Fi");
   if (WiFi.status() == WL_CONNECTED) {
     String ss = WiFi.SSID();
     snprintf(line, sizeof(line), "%.20s", ss.c_str());
   } else {
     snprintf(line, sizeof(line), "-");
   }
   u8g2.setFont(u8g2_font_5x7_tr);
   u8g2.drawStr(0, 20, line);
   u8g2.drawStr(0, 28, wifiStatusLabel());
   if (wifiFailMsg[0]) {
     snprintf(line, sizeof(line), "%.24s", wifiFailMsg);
     u8g2.drawStr(0, 36, line);
   }
   const char* items[] = { "Disconnect", "Change Wi-Fi", "Saved networks" };
   if (wifiMenuSel > 2) wifiMenuSel = 2;
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawRFrame(0, 42, 128, 10, 3);
   u8g2.drawStr(4, 43, items[wifiMenuSel]);
   drawFooter("<Back", "1/2", "OK");
 }
 
 void drawWifiSaved() {
   char ss[WIFI_SSID_MAX + 1];
   drawStatusBar();
   u8g2.setFont(u8g2_font_6x10_tr);
   u8g2.drawStr(0, 10, "Saved Wi-Fi");
   uint8_t n = wifiSavedCount();
   if (!n) {
     txtC(30, "None saved");
     drawFooter("<Back", nullptr, "OK Setup");
     return;
   }
   if (wifiSavedSel >= n) wifiSavedSel = n - 1;
   u8g2.setFont(u8g2_font_5x7_tr);
   for (uint8_t i = 0; i < n && i < 4; i++) {
     if (!wifiSavedGet(i, ss, sizeof(ss), nullptr, 0)) continue;
     int y = 20 + i * 8;
     if (i == wifiSavedSel) u8g2.drawHLine(0, y + 7, 128);
     char line[28];
     snprintf(line, sizeof(line), "%u. %.20s", (unsigned)(i + 1), ss);
     u8g2.drawStr(0, y, line);
   }
   drawFooter("<Back", "OK Connect", "5 Forget");
 }
 
 // ---------------- AI ----------------
 // Word-wrap text into aiLines.
 void aiWrap(const char* t) {
   while (*t && aiLineCount < AI_MAXLINES) {
     int len = 0, cut = -1;
     while (t[len] && t[len] != '\n' && len < AI_COLS) {
       if (t[len] == ' ') cut = len;
       len++;
     }
     if (len == AI_COLS && t[len] && t[len] != ' ' && t[len] != '\n' && cut > 0) len = cut;
     memcpy(aiLines[aiLineCount], t, len);
     aiLines[aiLineCount][len] = 0;
     aiLineCount++;
     t += len;
     while (*t == ' ') t++;
     if (*t == '\n') t++;
   }
 }
 
 void drawAI() {
   char buf[32];
   drawStatusBar();
   const char* right = "5 Talk";
   const char* mid = nullptr;
   u8g2.setFont(u8g2_font_6x10_tr);
 
   switch (aiPhase) {
     case AI_IDLE:
       drawMosque(25, 13);
       u8g2.drawStr(44, 13, "Deen AI");
       txtC(27, "Ask about religion");
       txtC(41, aiBusy ? "Please wait..." : aiReady ? "Hold 5 and speak" : "Starting mic...");
       break;
 
     case AI_RECORDING: {
       txtC(13, aiReady ? "Listening..." : "Get ready...");
       u8g2.drawRFrame(4, 26, 120, 10, 3);
       int w = aiLevel * 114 / 100;
       if (w > 0) u8g2.drawBox(7, 29, w, 4);
       snprintf(buf, sizeof(buf), "%lu s / %lu s", (unsigned long)(aiRecMs / 1000),
                (unsigned long)(REC_MAX / MIC_RATE));
       txtC(41, buf);
       right = nullptr;
       mid = "Release=send";
       break;
     }
 
     case AI_LISTENED:
     case AI_THINKING: {
       static const char* const dots[4] = {"", ".", "..", "..."};
       const char* d = dots[(millis() / 350) % 4];
       if (aiPhase == AI_THINKING) {
         u8g2.setFont(u8g2_font_5x7_tr);
         for (int i = 0; i < aiLineCount && i < 3; i++) u8g2.drawStr(0, 13 + i * 8, aiLines[i]);
         u8g2.setFont(u8g2_font_6x10_tr);
         snprintf(buf, sizeof(buf), "Thinking%s", d);
         u8g2.drawStr(34, 41, buf);
       } else {
         snprintf(buf, sizeof(buf), "Hearing you%s", d);
         u8g2.drawStr(25, 27, buf);
       }
       right = nullptr;
       break;
     }
 
     case AI_ANSWER: {
       u8g2.setFont(u8g2_font_5x7_tr);
       for (int i = 0; i < AI_ROWS && aiScroll + i < aiLineCount; i++)
         u8g2.drawStr(0, 13 + i * 8, aiLines[aiScroll + i]);
       int maxScroll = aiLineCount - AI_ROWS;
       if (maxScroll > 0) {                        // scroll bar
         int h = 40 * AI_ROWS / aiLineCount;
         if (h < 4) h = 4;
         u8g2.drawVLine(127, 13 + (40 - h) * aiScroll / maxScroll, h);
         mid = "1/2 Scroll";
       }
       break;
     }
 
     case AI_ERROR:
       txtC(20, aiError);
       txtC(38, "Hold 5 to retry");
       break;
   }
   drawFooter("<Back", mid, right);
 }
 
 void drawUI() {
   u8g2.clearBuffer();
   u8g2.setFontPosTop();
   u8g2.setDrawColor(1);
   if (bootPhase != BOOT_DONE) {
     drawBootSplash();
   } else {
     switch (screen) {
       case SCR_HOME:     drawHome();     break;
       case SCR_PLAYER:   drawPlayer();   break;
       case SCR_AYAHS:    drawAyahs();    break;
       case SCR_SETTINGS: drawSettings(); break;
       case SCR_AI:       drawAI();       break;
        case SCR_ADHAN:    drawAdhan();    break;
       case SCR_HURUF:    drawHuruf();  break;
       case SCR_HADITH:   drawHadith(); break;
       case SCR_QA:       drawQA();     break;
       case SCR_SONGS:    drawSongs();  break;
        case SCR_AZKAR:    drawAzkar();  break;
        case SCR_TASBIH:   drawTasbih(); break;
        case SCR_AYAH:     drawDailyContent("Daily Ayah"); break;
        case SCR_DUA:      drawDailyContent("Daily Dua"); break;
        case SCR_NAMES:    drawDailyContent("99 Names"); break;
        case SCR_WIFI:     drawWifiMenu(); break;
        case SCR_WIFI_SAVED: drawWifiSaved(); break;
        case SCR_TIME:     drawTimeSettings(); break;
        case SCR_SALAWAT_SET: drawSalawatSettings(); break;
        case SCR_TEACH:    drawTeach(); break;
        case SCR_QIBLA:    drawQibla(); break;
        case SCR_RAMADAN_CD: drawRamadanCd(); break;
        case SCR_PRO:      drawPro();    break;
       case SCR_CLAIM:    drawClaim();  break;
       case SCR_CLAIM_WAIT: drawClaimWait(); break;
       case SCR_LINKED:   drawLinked(); break;
       case SCR_DEVINFO:  drawDevInfo(); break;
       case SCR_DEVQR:    drawDevQr();  break;
     }
   }
   if (playErrUntil && bootPhase == BOOT_DONE) {      // why the sound stopped
     u8g2.setDrawColor(0);
     u8g2.drawBox(1, 16, 126, 32);
     u8g2.setDrawColor(1);
     u8g2.drawFrame(1, 16, 126, 32);
     u8g2.setFont(u8g2_font_6x10_tr);
     txtC(21, playErr);
     u8g2.setFont(u8g2_font_5x7_tr);
     txtC(35, playErrInfo);
   }
   u8g2.sendBuffer();
 }
 
 // =====================================================================
 //                          PLAYBACK CONTROL
 // =====================================================================
 void stopPlayback(const char* msg) {
   playerStop();
   session = false;
   paused = false;
   stepPending = false;
   status = msg;
   dirty = true;
 }
 
 void startPlayback() {
   stepPending = false;
   paused = false;
   if (!audioOk) { status = "No audio mem"; dirty = true; return; }
   if (playMode == MODE_AYAH && quranMemoRepeat > 1) quranMemoLeft = quranMemoRepeat;
   else quranMemoLeft = 0;
   quranPlayStartMs = millis();
   Clip c = {(uint8_t)surah, (uint16_t)ayah, (uint8_t)reciterIdx};
   playGen = playerStart(c, playMode == MODE_SURAH);
   session = true;
   status = "Loading...";
   dirty = true;
   qrnSavePlace();
 }
 
 void togglePlay() {
   if (!session) { startPlayback(); return; }
   if (stepPending) { startPlayback(); return; }   // OK = load it now
   paused = !paused;
   playerPause(paused);
   status = paused ? "Paused" : "Playing";
   dirty = true;
 }
 
 void changeSurah(int delta) {
   surah += delta;
   while (surah < 1) surah += 114;
   while (surah > 114) surah -= 114;
   ayah = 1;
   qrnSavePlace();
   dirty = true;
 }
 
 void changeAyah(int delta) {
   int dir = delta > 0 ? 1 : -1;
   for (int i = 0; i < abs(delta); i++) {
     ayah += dir;
     if (ayah < 1) {
       surah = (surah <= 1) ? 114 : surah - 1;
       ayah = AYAHS[surah - 1];
     } else if (ayah > AYAHS[surah - 1]) {
       surah = (surah >= 114) ? 1 : surah + 1;
       ayah = 1;
     }
   }
   qrnSavePlace();
   dirty = true;
 }
 
 // Next / Prev: fade out at once, update the screen, load after presses settle.
 void stepTrack(int d) {
   bool was = session;
   if (was) playerStop();
   if (playMode == MODE_SURAH) changeSurah(d);
   else changeAyah(d);
   if (was) {
     stepPending = true;
     stepAt = millis() + STEP_DELAY_MS;
     paused = false;
     status = "Loading...";
   } else {
     status = "Ready";
   }
 }
 
 void goScreen(Screen s) {
   if (screen == SCR_AI && s != SCR_AI) { playerStop(); aiSetOpen(false); }
    if (screen != s && (screen == SCR_HURUF || screen == SCR_HADITH || screen == SCR_QA ||
                        screen == SCR_SONGS || screen == SCR_AZKAR || screen == SCR_TASBIH ||
                        screen == SCR_AYAH || screen == SCR_DUA || screen == SCR_NAMES ||
                        screen == SCR_TEACH)) {
      docCancel();
      stopContentAudio();
      if (screen == SCR_TEACH) teachClose();
    }
    if (s == SCR_HOME && session && !adhanAlert) stopPlayback("Ready");   // Home = silence
   if (s != screen) prevScreen = screen;
   screen = s;
   if (!session) status = "Ready";
   dirty = true;
 }
 
  static void openAIUngated() {
   if (session) stopPlayback("Stopped");       // player keeps its place
    aiReturn = (screen == SCR_PRO) ? SCR_HOME : screen;
   aiReturnPrev = prevScreen;
   aiSetOpen(true);
   aiPhase = AI_IDLE;
   aiReady = false;
   aiLineCount = aiScroll = 0;
   goScreen(SCR_AI);
 }
  
 
  
  static void openProFeature(ProFeat f) {
    ProFeat feat = f;
    proPending = PF_NONE;
    proChecking = false;
    if (feat == PF_AI) openAIUngated();
    else if (feat == PF_HADITH) { hadithOpen(); goScreen(SCR_HADITH); }
    else if (feat == PF_QA) { qaOpen(); goScreen(SCR_QA); }
  }
  
  // Lock screen + request online pro-status poll.
  static void openProGate(ProFeat f) {
    proPending = f;
    proNeedNow = false;
    proLastPollMs = millis();
    proChecking = (WiFi.status() == WL_CONNECTED);
    if (proChecking) proPollWant = true;
    goScreen(SCR_PRO);
  }
  
  // [FIX-9.2.1] Use saved Pro result immediately (30 days). Refresh in background.
  // Never wait on Render to open Hadith/Q&A. If never Pro, show big Pro QR now.
  // Ustaz must never call this.
  static void tryOpenPro(ProFeat f) {
    if (proCacheValid()) {
      openProFeature(f);
      // Soft background refresh when Wi-Fi is up (does not block UI).
      if (WiFi.status() == WL_CONNECTED) {
        proNeedNow = true;
        proPollWant = true;
      }
      return;
    }
    openProGate(f);
  }
  
 static void claimPollUi() {
   // [FIX-9.2] Linking never takes over the screen. Home stays Home.
   if (claimHelloResult != 0) {
     claimHelloResult = 0;
     dirty = true;
   }
 }
  
  static void proPollUi() {
    if (proRequiredFlag) {
      proRequiredFlag = false;
      if (screen == SCR_AI) { playerStop(); aiSetOpen(false); }
      if (proPending == PF_NONE) proPending = PF_AI;
      openProGate(proPending);
      dirty = true;
    }
    if (proPollResult != 0) {
      int8_t r = proPollResult;
      proPollResult = 0;
      proChecking = false;
      if (r == 1) {
        if (proPending != PF_NONE) openProFeature(proPending);
        else if (screen == SCR_PRO) goScreen(SCR_HOME);
        dirty = true;
      } else if (r == -2 && proCacheValid()) {
        if (proPending != PF_NONE) openProFeature(proPending);
      } else if (r == -1 || r == -2) {
        if (screen != SCR_PRO) openProGate(proPending != PF_NONE ? proPending : PF_AI);
        dirty = true;
      }
    }
    // While lock screen is open: poll every 15s (KEY3 also sets proNeedNow).
    if (screen == SCR_PRO && WiFi.status() == WL_CONNECTED) {
      if (proNeedNow || (millis() - proLastPollMs >= PRO_POLL_MS)) {
        proNeedNow = false;
        proLastPollMs = millis();
        proChecking = true;
        proPollWant = true;
        dirty = true;
      }
    }
  }
  
  void openAI() {
    tryOpenPro(PF_AI);
  }
 
 void closeAI() {
   goScreen(aiReturn);
   prevScreen = aiReturnPrev;
 }
 
 void aiWrap(const char* t);
 
 void pollAI() {
   if (screen != SCR_AI) return;
   lockSh();
   const AiShared& a = sh.ai;
   AiPhase p = a.phase;
   bool ready = a.micReady, busy = a.busy;
   uint8_t level = a.level;
   uint32_t ms = a.recMs, id = a.answerId;
   bool newPhase = p != aiPhase;
   bool newAnswer = p == AI_ANSWER && id != aiShownId;
   if (newAnswer) { aiLineCount = aiScroll = 0; aiWrap(a.answer); }
   if (p == AI_ERROR) memcpy(aiError, a.error, sizeof(aiError));
   unlockSh();
 
   if (newPhase || ready != aiReady || busy != aiBusy) dirty = true;
   if (newPhase && p == AI_THINKING) aiLineCount = 0;
   if (newAnswer) { aiShownId = id; dirty = true; }
   aiPhase = p;
   aiReady = ready;
   aiBusy = busy;
   aiLevel = level;
   aiRecMs = ms;
 }
 
 void goBack() {
    if (adhanAlert && (adhanRun == AR_PLAYING || adhanRun == AR_BEEP || adhanRun == AR_WAIT_AI)) {
      adhanEnterHold();
      return;
    }
    if (adhanAlert && adhanRun == AR_HOLD) {
      adhanDismiss();
      return;
    }
    if (screen == SCR_PRO) {
      proPending = PF_NONE;
      proChecking = false;
      goScreen(SCR_HOME);
      return;
    }
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT || screen == SCR_LINKED)
      return;                                   // menu locked until linked
    if (screen == SCR_DEVQR) {
      goScreen(SCR_DEVINFO);
      return;
    }
    if (screen == SCR_DEVINFO) {
      goScreen(SCR_SETTINGS);
      return;
    }
    if (screen == SCR_QA && qaMode == QA_ITEM) {
      stopContentAudio();
      docCancel();
      qaMode = QA_TOPICS;
      qaPhase = LP_READY;
      dirty = true;
      return;
    }
    if (screen == SCR_SONGS && songMode == SONG_PLAY) {
      stopContentAudio();
      songMode = SONG_LIST;
      status = "Ready";
      dirty = true;
      return;
    }
    if (screen == SCR_TEACH && teachMode == 1) {
      stopContentAudio();
      docCancel();
      teachFreeHeap();
      teachMode = 0;
      teachPhase = LP_READY;
      dirty = true;
      return;
    }
   if (salawatPlaying) {
     stopContentAudio();
     lastSalawatMs = millis();
   }
   if (session) stopPlayback("Stopped");
    contentPlaying = false;
   switch (screen) {
     case SCR_HOME:   break;
     case SCR_AI:     closeAI(); break;
     case SCR_PLAYER: goScreen(prevScreen == SCR_AYAHS ? SCR_AYAHS : SCR_HOME); break;
     default:         goScreen(SCR_HOME); break;
   }
 }
 
 static void homeOpenMenuKey(uint8_t key) {
   switch (key) {
     case MK_QURAN:
       playMode = MODE_SURAH;
       ayah = 1;
       goScreen(SCR_PLAYER);
       break;
     case MK_USTAZ:
       openAI();   // Ustaz AI teacher
       break;
     case MK_ADHAN:
       adhanScroll = 0;
       adhanSel = 0;
       {
         int nx = prayerNextIndex();
         if (nx >= 0) {
           adhanSel = nx;
           adhanScroll = (nx > 1) ? nx - 1 : 0;
         }
       }
       mediaRequest();
       goScreen(SCR_ADHAN);
       break;
     case MK_AZKAR:
       azkarOpenPicker();
       goScreen(SCR_AZKAR);
       break;
     case MK_HURUF:
       hurufOpen();
       goScreen(SCR_HURUF);
       break;
     case MK_HADITH:
       tryOpenPro(PF_HADITH);
       break;
     case MK_QA:
       tryOpenPro(PF_QA);
       break;
     case MK_SONGS:
       songsOpen();
       goScreen(SCR_SONGS);
       break;
     case MK_SETTINGS:
       goScreen(SCR_SETTINGS);
       break;
     case MK_TASBIH:
       if (featTasbih) goScreen(SCR_TASBIH);
       break;
     case MK_AYAH:
       if (featDailyAyah) dailyContentOpen("ayah");
       break;
     case MK_DUA:
       if (featDailyDua) dailyContentOpen("dua");
       break;
     case MK_NAMES:
       if (featNames99) dailyContentOpen("names");
       break;
     case MK_QIBLA:
       goScreen(SCR_QIBLA);
       break;
     case MK_RAMADAN_CD:
       goScreen(SCR_RAMADAN_CD);
       break;
     case MK_DAILY:
       teachOpenDaily();
       break;
     case MK_FAITH: case MK_PILLARS: case MK_PRAYER_G: case MK_RAMADAN_G:
     case MK_HAJJ: case MK_CALENDAR: case MK_PROPHETS: case MK_MANNERS:
     case MK_FAMILY: case MK_JANAZAH: case MK_QURAN_B: case MK_QUIZ:
     case MK_NEWMUSLIM: case MK_LECTURES: {
       const char* folder = teachFolderForMk(key);
       if (folder) teachOpen(folder);
       break;
     }
     default:
       break;
   }
 }
 
 static bool uiStartNeedsPro(const char* s) {
   return !strcmp(s, "hadith") || !strcmp(s, "qa");
 }
 
 static void uiGoStartScreen() {
   if (!uiStartPending || uiStartApplied) return;
   if (bootPhase != BOOT_DONE) return;
   if (!deviceLinked) return;
   if (!uiStart[0] || !strcmp(uiStart, "home")) {
     uiStartApplied = true;
     uiStartPending = false;
     return;
   }
   if (uiStartNeedsPro(uiStart) && !proCacheValid()) return;
   if (uiStartNeedsPro(uiStart) && !proCached) {
     goScreen(SCR_HOME);
     uiStartApplied = true;
     uiStartPending = false;
     return;
   }
   if (!strcmp(uiStart, "quran")) {
     playMode = MODE_SURAH;
     ayah = 1;
     goScreen(SCR_PLAYER);
   } else if (!strcmp(uiStart, "ustaz")) {
     goScreen(SCR_AYAHS);
   } else if (!strcmp(uiStart, "adhan")) {
     adhanScroll = 0;
     adhanSel = 0;
     int nx = prayerNextIndex();
     if (nx >= 0) {
       adhanSel = nx;
       adhanScroll = (nx > 1) ? nx - 1 : 0;
     }
     mediaRequest();
     goScreen(SCR_ADHAN);
   } else if (!strcmp(uiStart, "huruf")) {
     hurufOpen();
     goScreen(SCR_HURUF);
   } else if (!strcmp(uiStart, "songs")) {
     songsOpen();
     goScreen(SCR_SONGS);
   } else if (!strcmp(uiStart, "azkar")) {
     azkarOpen("morning", true);
     goScreen(SCR_AZKAR);
   } else if (!strcmp(uiStart, "hadith")) {
     tryOpenPro(PF_HADITH);
   } else if (!strcmp(uiStart, "qa")) {
     tryOpenPro(PF_QA);
   } else if (!strcmp(uiStart, "tasbih")) {
     goScreen(SCR_TASBIH);
   } else {
     int id = uiKeyFromName(uiStart, strlen(uiStart));
     if (id >= 0) homeOpenMenuKey((uint8_t)id);
     else goScreen(SCR_HOME);
   }
   uiStartApplied = true;
   uiStartPending = false;
   dirty = true;
 }
 
 void finishBoot() {
   if (session) stopPlayback("Ready");
   bootPhase = BOOT_DONE;
   screen = prevScreen = SCR_HOME;
   homeSel = 0;
    homeTop = 0;
   surah = 1;
   ayah = 1;
   playMode = MODE_SURAH;
   status = "Ready";
   uiStartPending = true;
   uiStartApplied = false;
   dirty = true;
   uiGoStartScreen();
 }
  
  static void applyCloudSettings() {
    lockSh();
    bool cfg = sh.cfgNew;
    DeviceSettings pending = cfgPending;
    int cv = sh.cfgVolume, cr = sh.cfgReciter;
    sh.cfgNew = false;
    unlockSh();
    if (!cfg) return;
  
    char keepTz[40];
    snprintf(keepTz, sizeof(keepTz), "%s", ds.timezone);
    bool urlChanged = strcmp(ds.contentUrl, pending.contentUrl) != 0;
    bool placeChanged = (fabsf(ds.lat - pending.lat) > 0.0001f) ||
                        (fabsf(ds.lon - pending.lon) > 0.0001f) ||
                        ds.method != pending.method || ds.asr != pending.asr ||
                        ds.highLat != pending.highLat ||
                        memcmp(ds.adj, pending.adj, sizeof(ds.adj)) != 0;
    ds = pending;
    snprintf(ds.timezone, sizeof(ds.timezone), "%s", keepTz);
    dsSavePrefs();
    if (urlChanged) contentParseUrl(ds.contentUrl);
    if (placeChanged) prayerYday = -1;
    if (cv >= 5 && cv <= 100) { volLevel = cv / 100.0f; playerVolume(volLevel); }
    if (cr >= 0 && cr < RECITER_COUNT) reciterIdx = cr;
    dirty = true;
    LOGF("cloud cfg v%u applied\n", (unsigned)ds.configVersion);
  }
  
  static void adhanManualStop() {
    if (session) stopPlayback("Ready");
    contentPlaying = false;
    adhanRun = AR_IDLE;
    adhanManualSess = false;
    adhanWhich = -1;
    status = "Ready";
    dirty = true;
  }
 
  static void adhanBeginPlay(int prayerId, bool markFired) {
    adhanWhich = prayerId;
    adhanManualSess = !markFired;
    if (markFired) {
      adhanMarkFired(prayerId);
      adhanAlert = true;
      adhanCanResume = (surah >= 1 && surah <= 114);
      adhanResumeSurah = surah;
      adhanResumeAyah = ayah;
      adhanResumeReciter = reciterIdx;
      adhanResumeMode = playMode;
      adhanResumeScreen = (screen == SCR_AI) ? aiReturn : screen;
      if (adhanResumeScreen == SCR_ADHAN || adhanResumeScreen == SCR_AI ||
          adhanResumeScreen == SCR_HURUF || adhanResumeScreen == SCR_HADITH ||
          adhanResumeScreen == SCR_QA || adhanResumeScreen == SCR_SONGS ||
          adhanResumeScreen == SCR_PRO || adhanResumeScreen == SCR_CLAIM ||
          adhanResumeScreen == SCR_CLAIM_WAIT || adhanResumeScreen == SCR_LINKED ||
          adhanResumeScreen == SCR_DEVINFO || adhanResumeScreen == SCR_DEVQR ||
          adhanResumeScreen == SCR_AZKAR || adhanResumeScreen == SCR_TASBIH ||
          adhanResumeScreen == SCR_AYAH || adhanResumeScreen == SCR_DUA ||
          adhanResumeScreen == SCR_NAMES)
        adhanResumeScreen = SCR_PLAYER;
      adhanResumeWantPlay = session && !paused && surah >= 1 && surah <= 114;
    } else {
      adhanAlert = false;
    }
 
    if (screen == SCR_AI) aiSetOpen(false);
    if (session) stopPlayback(markFired ? "Adhan" : "Stopped");
    contentPlaying = false;
    if (screen == SCR_SONGS) songMode = SONG_LIST;
 
    const bool fajr = (prayerId == PT_FAJR);
    const char* saved = adhanSavedUrl[fajr ? 1 : 0];
    char file[256];
    if (saved[0] && !strstr(saved, "assabile.com") && !strstr(saved, "islamcan.com"))
      snprintf(file, sizeof(file), "%s", saved);
    else
      snprintf(file, sizeof(file), "%s", fajr ? "adhan/fajr.mp3" : "adhan/adhan.mp3");
    lockSh();
    snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", file);
    unlockSh();
 
    Clip c = { CONTENT_SURAH, (uint16_t)(fajr ? 2 : 1), 0 };
    playGen = playerStart(c, false);
    session = true;
    paused = false;
    stepPending = false;
    status = markFired ? "Adhan..." : "Playing...";
    adhanRun = AR_PLAYING;
    if (markFired) goScreen(SCR_ADHAN);
    dirty = true;
  }
 
  static void adhanManualPlay(int prayerId) {
    if (prayerId == PT_SUNRISE) return;
    if (adhanRun == AR_PLAYING && adhanManualSess) adhanManualStop();
    adhanBeginPlay(prayerId, false);
  }
  
  static void adhanStartBeepFallback(int prayerId) {
    if (session) stopPlayback("Adhan");
    adhanWhich = prayerId;
    adhanMarkFired(prayerId);
    adhanAlert = true;
    adhanRequestBeeps();
    adhanRun = AR_BEEP;
    status = "Time for prayer";
    goScreen(SCR_ADHAN);
    dirty = true;
  }
  
  static void adhanEnterHold() {
    if (session) stopPlayback("Stopped");
    adhanRun = AR_HOLD;
    adhanAlert = true;
    status = "Stopped";
    dirty = true;
  }
  
  static void adhanDismiss() {
    adhanRun = AR_IDLE;
    adhanAlert = false;
    adhanWhich = -1;
    goScreen(SCR_HOME);
    dirty = true;
  }
  
  static void adhanResumePrev() {
    adhanRun = AR_IDLE;
    adhanAlert = false;
    if (!adhanCanResume) { goScreen(SCR_HOME); return; }
    surah = adhanResumeSurah;
    ayah = adhanResumeAyah;
    reciterIdx = adhanResumeReciter;
    playMode = adhanResumeMode;
    goScreen(adhanResumeScreen == SCR_AYAHS ? SCR_AYAHS : SCR_PLAYER);
    if (adhanResumeWantPlay && adhanResumeScreen != SCR_AYAHS) startPlayback();
    dirty = true;
  }
  
  static bool salawatInQuiet(int hour) {
    if (salawatQuietStart == salawatQuietEnd) return false;
    if (salawatQuietStart < salawatQuietEnd)
      return hour >= salawatQuietStart && hour < salawatQuietEnd;
    return hour >= salawatQuietStart || hour < salawatQuietEnd;
  }
 
  static bool salawatInAdhanWindow() {
    if (!prayerEnsureToday()) return false;
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    int now = lt.tm_hour * 60 + lt.tm_min;
    static const int order[5] = { PT_FAJR, PT_DHUHR, PT_ASR, PT_MAGHRIB, PT_ISHA };
    for (int i = 0; i < 5; i++) {
      int id = order[i];
      if (!prayerEnabled(id)) continue;
      int t = prayerMin[id];
      if (now >= t - ADHAN_WINDOW_MIN && now < t + ADHAN_WINDOW_MIN) return true;
    }
    return false;
  }
 
  static bool salawatDayEnabled() {
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    return (salawatDays & (uint8_t)(1u << lt.tm_wday)) != 0;
  }
 
  static void salawatBeginPlay() {
    if (session) stopPlayback("Stopped");
    salawatPlaying = true;
    salawatPrevVol = -1.0f;
    lockSh();
    salawatPrevVol = sh.volume;
    unlockSh();
    playerVolume((float)salawatVol / 100.0f);
    const char* playPath = nullptr;
    // Prefer GitHub URL; on prior URL failure use LittleFS copy.
    if (!salawatFsFallback && WiFi.status() == WL_CONNECTED && salawatUrl[0]) {
      playPath = salawatUrl;
    } else if (LittleFS.exists(SALAWAT_FS_PATH)) {
      playPath = SALAWAT_FS_PATH;
      salawatFsFallback = false;
    } else if (WiFi.status() == WL_CONNECTED && salawatUrl[0]) {
      playPath = salawatUrl;
      salawatFsFallback = false;
    } else {
      salawatPlaying = false;
      lastSalawatMs = millis();
      return;
    }
    if (strncmp(playPath, "https://", 8) == 0) {
      lockSh();
      snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", playPath);
      unlockSh();
    } else if (playPath[0] == '/') {
      lockSh();
      snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", playPath);
      unlockSh();
    } else if (strncmp(playPath, "/api/", 5) == 0) {
      lockSh();
      snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", playPath);
      unlockSh();
    } else {
      lockSh();
      snprintf(sh.contentPath, sizeof(sh.contentPath), "%s", playPath);
      unlockSh();
    }
    Clip c = { CONTENT_SURAH, 3, 0 };
    playGen = playerStart(c, false);
    session = true;
    paused = false;
    stepPending = false;
    contentPlaying = true;
    status = "Salawat";
    dirty = true;
  }
 
  static bool salawatCacheStep() {
    if (!salawatCacheWant || salawatUrl[0] == 0) return false;
    if (WiFi.status() != WL_CONNECTED || session || adhanRun != AR_IDLE || adhanAiBusy()) return false;
    lockSh();
    bool busy = sh.active || sh.docWant || sh.ai.open;
    unlockSh();
    if (busy) return false;
    if (strncmp(salawatUrl, "https://", 8) != 0) {
      salawatCacheWant = false;
      return false;
    }
    char hostBuf[96], path[200];
    if (!parseHttpsUrl(salawatUrl, hostBuf, sizeof(hostBuf), path, sizeof(path))) {
      salawatCacheWant = false;
      return false;
    }
    static uint32_t lastTry = 0;
    if (lastTry && millis() - lastTry < 60000UL) return false;   // do not hammer on failure
    lastTry = millis();
    client.stop();
    aiClient.stop();
    if (!tlsHeapOk()) return false;
    client.useBuiltinCACertBundle();
    if (!client.connect(hostBuf, 443, 8000)) { client.stop(); return false; }
    char req[360];
    int n = snprintf(req, sizeof(req),
                     "GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: QuranPlayer/" FW_VERSION "\r\n"
                     "Accept: */*\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n",
                     path, hostBuf);
    if (client.write((const uint8_t*)req, n) != (size_t)n) { client.stop(); return false; }
    char line[160];
    lockSh();
    uint32_t cgen = sh.gen;
    unlockSh();
    if (!readLine(client, stale, cgen, line, sizeof(line), STALL_MS)) {
      client.stop(); return false;
    }
    int code = strchr(line, ' ') ? atoi(strchr(line, ' ') + 1) : 0;
    if (code != 200) { client.stop(); salawatCacheWant = false; return false; }
    long clen = -1;
    for (;;) {
      if (!readLine(client, stale, cgen, line, sizeof(line), STALL_MS)) break;
      if (!line[0]) break;
      const char* v;
      if (headerIs(line, "Content-Length", &v)) clen = atol(v);
    }
    if (clen > (long)SALAWAT_MAX_BYTES || clen == 0) { client.stop(); salawatCacheWant = false; return false; }
    File out = LittleFS.open(SALAWAT_FS_PATH, "w");
    if (!out) { client.stop(); return false; }
    uint8_t buf[256];
    uint32_t total = 0;
    uint32_t lastData = millis();
    while (client.connected() || client.available()) {
      if (stale(cgen) || millis() - lastData > STALL_MS) {      // user pressed play, or stalled
        out.close(); LittleFS.remove(SALAWAT_FS_PATH); client.stop(); return false;
      }
      int avail = client.available();
      if (avail <= 0) { vTaskDelay(1); continue; }
      lastData = millis();
      int got = client.read(buf, avail > (int)sizeof(buf) ? (int)sizeof(buf) : avail);
      if (got <= 0) break;
      if (total + (uint32_t)got > SALAWAT_MAX_BYTES) { out.close(); LittleFS.remove(SALAWAT_FS_PATH); client.stop(); salawatCacheWant = false; return false; }
      out.write(buf, got);
      total += (uint32_t)got;
    }
    out.close();
    client.stop();
    salawatCacheWant = false;
    LOGF("salawat cached %u bytes\n", (unsigned)total);
    return true;
  }
 
  static void salawatTick() {
    if (bootPhase != BOOT_DONE) return;
    if (salawatPlaying) {                       // finished or failed: restore the volume
      bool over = !session;
      bool err = false;
      if (session) {
        Status s = playerStatus();
        err = (s.gen == playGen && s.state == PS_ERROR);
        over = err;
      }
      if (over) {
        stopContentAudio();
        salawatPlaying = false;
        if (err && !salawatFsFallback && LittleFS.exists(SALAWAT_FS_PATH)) {
          salawatFsFallback = true;
          salawatBeginPlay();
          return;
        }
        salawatFsFallback = false;
        lastSalawatMs = millis();
      }
    }
    if (!salawatOn || !timeSynced) return;
    if (silentPeriod()) return;
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT || screen == SCR_LINKED) return;
 
 
 
    if (salawatPlaying) return;
    if (adhanRun != AR_IDLE) return;
 
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (!salawatDayEnabled()) return;
    if (salawatInQuiet(lt.tm_hour)) return;
    if (salawatInAdhanWindow()) return;
    // [FIX-C1] built-in default URL so Salawat plays out of the box
    if (!salawatUrl[0])
      snprintf(salawatUrl, sizeof(salawatUrl), "%s", SALAWAT_DEFAULT_URL);
    if (!salawatUrl[0] && !LittleFS.exists(SALAWAT_FS_PATH)) return;
 
    uint16_t every = salawatEveryMin;
    if (featFridaySalawat && lt.tm_wday == 5) {
      if (salawatEverySave == 0) salawatEverySave = salawatEveryMin;
      every = 5;
    } else if (salawatEverySave > 0) {
      salawatEveryMin = salawatEverySave;
      salawatEverySave = 0;
      every = salawatEveryMin;
    }
    uint32_t need = (uint32_t)every * 60000UL;
    if (lastSalawatMs == 0) lastSalawatMs = millis();
    if (millis() - lastSalawatMs < need) return;
 
    // Busy: wait and play soon after — do not burn the interval slot.
    if (!reminderMayStart()) return;
 
    salawatBeginPlay();
    lastSalawatMs = millis();
    salawatCacheWant = true;
  }
 
  static void adhanTick() {
    if (bootPhase != BOOT_DONE) return;
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT || screen == SCR_LINKED) return;
  
    if (adhanRun == AR_BEEP) {
      lockSh(); uint8_t left = sh.beepLeft; unlockSh();
      if (left == 0) adhanEnterHold();
      return;
    }
  
    if (adhanRun == AR_PLAYING) {
      if (!session) {
        Status s = playerStatus();
        if (adhanManualSess) {
          if (s.gen == playGen && s.state == PS_ERROR) status = "Error";
          adhanManualStop();
        } else if (s.gen == playGen && s.state == PS_ERROR)
          adhanStartBeepFallback(adhanWhich);
        else
          adhanEnterHold();
      }
      return;
    }
  
    if (adhanRun == AR_WAIT_AI) {
      if (!adhanAiBusy() || millis() - adhanWaitStart >= ADHAN_AI_WAIT_MS) {
        if (WiFi.status() != WL_CONNECTED) adhanStartBeepFallback(adhanWhich);
        else adhanBeginPlay(adhanWhich, true);
      }
      return;
    }
  
    if (adhanRun != AR_IDLE) return;
    if (!prayerEnsureToday()) return;
  
    time_t nowt = timeWallNow();
    struct tm lt; localtime_r(&nowt, &lt);
    if (adhanFiredYday != lt.tm_yday) {
      adhanFiredYday = lt.tm_yday;
      adhanFiredMask = 0;
      adhanSaveFired();
    }
  
    int now = lt.tm_hour * 60 + lt.tm_min;
    static const int order[5] = { PT_FAJR, PT_DHUHR, PT_ASR, PT_MAGHRIB, PT_ISHA };
    for (int i = 0; i < 5; i++) {
      int id = order[i];
      if (!prayerEnabled(id) || adhanAlreadyFired(id)) continue;
      int t = prayerMin[id];
      if (now < t || now >= t + ADHAN_WINDOW_MIN) continue;
  
      adhanWhich = id;
      if (adhanAiBusy()) {
        adhanRun = AR_WAIT_AI;
        adhanWaitStart = millis();
        LOGF("adhan waiting for AI (%s)\n", prayerName(id));
      } else if (WiFi.status() != WL_CONNECTED) {
        adhanStartBeepFallback(id);
      } else {
        adhanBeginPlay(id, true);
      }
      break;
    }
  }
 
 // Copy what the audio engine is doing into the UI.
 void pollPlayer() {
   if (!session || stepPending) return;
   Status s = playerStatus();
   if (s.gen != playGen) return;
   ui = s;
 
   const char* msg = status;
   if (s.state == PS_FINISHED) {
      if (s.clip.surah >= 1 && s.clip.surah <= 114 && playMode == MODE_AYAH && quranMemoLeft > 1) {
        quranMemoLeft--;
        startPlayback();
        return;
      }
     session = false;
     paused = false;
      if (s.clip.surah == CONTENT_SURAH) {
        contentPlaying = false;
        if (screen == SCR_AZKAR && azkarAdvance && azkarIdx + 1 < azkarCount) {
          azkarIdx++;
          azkarAutoPlay = true;
          azkarLoadItem();
          dirty = true;
          return;
        }
        if ((screen == SCR_DUA || screen == SCR_NAMES) && dcIdx + 1 < dcCount) {
          dcIdx++;
          dcAutoPlay = true;
          dcLoadItem();
          dirty = true;
          return;
        }
        if (azkarTimedActive) { azkarTimedActive = false; azkarRestoreVol(); }
      }
     msg = "Done";
      if (screen == SCR_SONGS && songMode == SONG_PLAY && adhanRun == AR_IDLE) {
        songsPlayNextOrStop();
        return;
      }
   } else if (s.state == PS_ERROR) {
     session = false;
     paused = false;
      if (s.clip.surah == CONTENT_SURAH) {
        contentPlaying = false;
        if (azkarTimedActive) { azkarTimedActive = false; azkarRestoreVol(); }
      }
      if (s.clip.surah >= 1 && s.clip.surah <= 114) {
     surah = s.clip.surah;                 // OK retries from the ayah that failed
     ayah = s.clip.ayah;
      }
      if (s.error == PE_WIFI) msg = "No Wi-Fi";
      else if (s.error == PE_NOTFOUND) msg = "Not found";
      else if (s.error == PE_LOWMEM) msg = "Low memory";
      else if (s.error == PE_SERVER) msg = "Server error";
      else msg = "Network error";
      snprintf(playErr, sizeof(playErr), "%s", msg);
      if (s.error == PE_NOTFOUND) playErrInfo[0] = 0;
      else snprintf(playErrInfo, sizeof(playErrInfo), "code %d mem %uk",
                    (int)lastNetCode, (unsigned)(lastNetFree / 1024));
      if (!salawatPlaying) playErrUntil = millis() + 8000;   // no popup for reminders
     dirty = true;
   } else {
      if (s.clip.surah >= 1 && s.clip.surah <= 114 &&
          (s.clip.surah != surah || s.clip.ayah != ayah)) {
       surah = s.clip.surah;
       ayah = s.clip.ayah;
       dirty = true;
     }
      if (adhanRun == AR_PLAYING) msg = adhanManualSess ? "Playing..." : "Adhan...";
      else if (paused) msg = "Paused";
     else if (s.state == PS_PLAYING) msg = "Playing";
     else if (s.state == PS_BUFFERING) msg = (s.elapsedMs > 0) ? "Buffering..." : "Loading...";
     if (bootPhase == BOOT_BISMILLAH) msg = "Bismillah...";
   }
   if (quranSleepMin > 0 && session && quranUserPlaying() && quranPlayStartMs > 0 &&
       millis() - quranPlayStartMs >= (uint32_t)quranSleepMin * 60000UL) {
     stopPlayback("Sleep");
     quranPlayStartMs = 0;
     return;
   }
   if (msg != status && strcmp(msg, status) != 0) dirty = true;
   status = msg;
 }
 
 // =====================================================================
 //                              BUTTONS
 //   Sampled every 5 ms by a timer. A press counts after 30 ms of solid
 //   LOW, which rejects speaker / WiFi noise without ignoring real presses.
 // =====================================================================
 static QueueHandle_t keyQueue;
 
 static void buttonSample(void*) {
   // (KEY5 state is also published for press-and-hold talking)
   static uint8_t level[5];
   static bool down[5];
   static uint16_t held[5];
   static uint8_t reps[5];
   for (int i = 0; i < 5; i++) {
     if (digitalRead(BTN[i]) == LOW) { if (level[i] < 6) level[i]++; }
     else                            { if (level[i] > 0) level[i]--; }
 
     if (!down[i] && level[i] >= 6) {
       down[i] = true; held[i] = 0; reps[i] = 0;
       if (i == KEY5) talkHeld = true;
       KeyEvent ev = {(uint8_t)i, 0};
       xQueueSend(keyQueue, &ev, 0);
     } else if (down[i] && level[i] == 0) {
       down[i] = false;
       if (i == KEY5) talkHeld = false;
     } else if (down[i] && i != KEY5) {
       if (++held[i] >= 100) {                 // after 500 ms, every 120 ms
         held[i] = 76;
         if (reps[i] < 255) reps[i]++;
         KeyEvent ev = {(uint8_t)i, reps[i]};
         if (uxQueueSpacesAvailable(keyQueue) > 8) xQueueSend(keyQueue, &ev, 0);
       }
     }
   }
 }
 
 void handleKey(const KeyEvent& ev) {
   const int k = ev.key;
   const bool isRepeat = ev.repeat > 0;
   if (isRepeat && k != KEY1 && k != KEY2) return;
 
   if (bootPhase != BOOT_DONE) {
     // No skip-to-Home. KEY3 retries Wi-Fi setup when still disconnected.
     if (k == KEY3 && bootPhase == BOOT_WIFI && WiFi.status() != WL_CONNECTED)
       runWifiSetup(true);                      // never returns
     return;
   }
  
    if (screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT) {
      if (k == KEY4) {
        runWifiSetup(wifiSavedCount() > 0);     // never returns — escape hatch
      }
      if (k == KEY3) {
        claimFailReason = 0;
        claimNeedNow = true;
        claimLastPollMs = millis();
        if (screen == SCR_CLAIM_WAIT) goScreen(SCR_CLAIM);
        dirty = true;
      }
      return;                                   // menu locked except KEY4 Wi-Fi
    }
    if (screen == SCR_LINKED) return;
 
    if (azkarTimedActive && contentPlaying) {
      stopReminderPlayback();
      azkarTimedActive = false;
      dirty = true;
      if (k == KEY4) { goBack(); return; }
      return;  // any button stops scheduled Adhkar
    }
    if (salawatPlaying || (contentPlaying && screen == SCR_HADITH)) {
      stopReminderPlayback();
    }
  
    if (screen == SCR_PRO) {
      if (k == KEY4) { goBack(); return; }
      if (k == KEY3) { proNeedNow = true; proChecking = true; dirty = true; return; }
      return;                                   // ignore KEY5 / nav on lock screen
    }
  
    if (screen == SCR_DEVQR) {
      if (k == KEY4) runWifiSetup(wifiSavedCount() > 0);  // never returns
      if (k == KEY3) { goBack(); return; }
      return;
    }
 
    if (screen == SCR_DEVINFO) {
      if (k == KEY4) { goBack(); return; }
      if (k == KEY5) { goScreen(SCR_DEVQR); return; }
      {
        int slotMax = qrnBmN + (qrnBmN < 5 ? 1 : 0);
        if (slotMax < 1) slotMax = 1;
        if (k == KEY1) {
          qrnBmSel = (qrnBmSel + slotMax - 1) % slotMax;
          dirty = true;
          return;
        }
        if (k == KEY2) {
          qrnBmSel = (qrnBmSel + 1) % slotMax;
          dirty = true;
          return;
        }
      }
      if (k == KEY3) {
        if (qrnBmN > 0 && qrnBmSel < qrnBmN) {
          surah = qrnBmSurah[qrnBmSel];
          ayah = qrnBmAyah[qrnBmSel];
          playMode = MODE_AYAH;
          goScreen(SCR_PLAYER);
        } else if (qrnBmN < 5) {
          qrnAddBookmark((uint8_t)surah, (uint16_t)ayah);
        }
        dirty = true;
        return;
      }
      return;
    }
   if (k == KEY4) {
     // Always responsive: stop voice and leave AI immediately (even while thinking).
     if (screen == SCR_AI) {
       playerStop();
       lockSh();
       sh.ai.gen++;
       sh.ai.busy = false;
       sh.ai.recReady = false;
       sh.ai.phase = AI_IDLE;
       sh.ai.open = false;
       unlockSh();
       aiClient.stop();
     }
     goBack();
     return;
   }
   if (k == KEY5) {
 
      if (adhanAlert) {                         // clear Adhan so AI does not overlap
        if (session) stopPlayback("Stopped");
        adhanRun = AR_IDLE;
        adhanAlert = false;
        adhanWhich = -1;
      }
     if (screen != SCR_AI) openAI();            // 1st press: open the page
     else {                                     // on the page: new question (cancels thinking/speaking)
       playerStop();
       aiClient.stop();                         // free TLS so cancel is fast
       if (aiTalk()) pollAI();
     }
     dirty = true;
     return;
   }
  
    if (adhanAlert && adhanRun == AR_HOLD && k == KEY3) {
      adhanResumePrev();
      return;
    }
    if (adhanAlert && adhanRun != AR_IDLE && adhanRun != AR_HOLD) {
      if (k == KEY3) { adhanEnterHold(); return; }
      return;                                   // ignore nav while Adhan plays
    }
 
   const int dir = (k == KEY1) ? -1 : +1;
   switch (screen) {
     case SCR_AI: {
       int maxScroll = aiLineCount - AI_ROWS;
       if (aiPhase == AI_ANSWER && maxScroll > 0) {
         aiScroll += (k == KEY3) ? AI_ROWS : dir;          // OK = next page
         if (aiScroll > maxScroll) aiScroll = maxScroll;
         if (aiScroll < 0) aiScroll = 0;
         dirty = true;
       }
       break;
     }
 
     case SCR_HOME: {
       int nvis = (int)navCount;
       if (nvis < 1) { uiRebuildNav(); nvis = (int)navCount; }
       if (nvis < 1) nvis = 1;
       // KEY1 = left, KEY2 = right (horizontal carousel)
       if (k == KEY1) {
         homeSel = (homeSel + nvis - 1) % nvis;
         homeSlide = 18;
       }
       if (k == KEY2) {
         homeSel = (homeSel + 1) % nvis;
         homeSlide = -18;
       }
       if (k == KEY3 && homeSel >= 0 && homeSel < nvis) {
         uint8_t mk = navKeys[homeSel];
         if (mk == NAV_HOME) {
           // already on dashboard — stay
         } else {
           homeOpenMenuKey(mk);
         }
       }
       dirty = true;
       break;
     }
 
     case SCR_TASBIH:
       if (timeSynced) {
         time_t now = timeWallNow();
         struct tm lt; localtime_r(&now, &lt);
         if (tasbihDayYday != lt.tm_yday) {
           tasbihCount = 0;
           tasbihHitToday = false;
           tasbihDayYday = lt.tm_yday;
         }
       }
       if (k == KEY1) {
         tasbihCount++;
         if (tasbihCount >= (int)tasbihTarget && !tasbihHitToday) {
           tasbihHitToday = true;
           tasbihFlashMs = millis() + 800;
           lockSh(); sh.beepLeft = 2; unlockSh();
         }
         tsbSavePrefs();
         dirty = true;
       }
       if (k == KEY2 && tasbihCount > 0) { tasbihCount--; tsbSavePrefs(); dirty = true; }
       if (k == KEY3) { tasbihCount = 0; tasbihHitToday = false; tsbSavePrefs(); dirty = true; }
       break;

     case SCR_TEACH:
       if (teachPhase != LP_READY) break;
       if (teachMode == 0) {
         if (k == KEY1 && teachSel > 0) { teachSel--; dirty = true; }
         if (k == KEY2 && teachSel + 1 < teachCount) { teachSel++; dirty = true; }
         if (k == KEY3) teachLoadLesson(teachSel);
       } else {
         if (k == KEY1) {
           if (teachLineScroll > 0) { teachLineScroll--; dirty = true; }
           else if (teachPageIdx > 0) {
             teachPageIdx--;
             teachShowPage();
             dirty = true;
           }
         }
         if (k == KEY2) {
           int maxScroll = teachLines - 3;
           if (maxScroll < 0) maxScroll = 0;
           if (teachLineScroll < maxScroll) { teachLineScroll++; dirty = true; }
           else if (teachPageIdx + 1 < teachPageCount) {
             teachPageIdx++;
             teachShowPage();
             dirty = true;
           }
         }
         if (k == KEY3 && teachAudioUrl[0]) {
           if (contentPlaying) stopContentAudio();
           else if (reminderMayStart() || !session) startContentMp3(teachAudioUrl);
           dirty = true;
         }
       }
       break;

     case SCR_QIBLA:
     case SCR_RAMADAN_CD:
       break;
 
     case SCR_AYAH:
     case SCR_DUA:
     case SCR_NAMES:
       if (dcPhase != LP_READY) break;
       if (k == KEY3 && itemAudioUrl[0]) {
         if (contentPlaying) stopContentAudio();
         else if (reminderMayStart() || !session) startContentMp3(itemAudioUrl);
       } else if (k == KEY1 || k == KEY2) {
         if (!strcmp(dcKind, "ayah")) {
           int maxScroll = dcLines - 3;
           if (maxScroll < 0) maxScroll = 0;
           if (k == KEY1 && dcScroll > 0) dcScroll--;
           else if (k == KEY2 && dcScroll < maxScroll) dcScroll++;
         } else {
           if (contentPlaying) stopContentAudio();
           if (k == KEY1 && dcIdx > 0) { dcIdx--; dcAutoPlay = true; dcLoadItem(); }
           else if (k == KEY2 && dcIdx + 1 < dcCount) { dcIdx++; dcAutoPlay = true; dcLoadItem(); }
         }
         dirty = true;
       }
       break;
 
      case SCR_ADHAN:
        if (k == KEY1) {
          adhanSel = (adhanSel + PT_COUNT - 1) % PT_COUNT;
          if (adhanSel < adhanScroll) adhanScroll = adhanSel;
          dirty = true;
        }
        if (k == KEY2) {
          adhanSel = (adhanSel + 1) % PT_COUNT;
          if (adhanSel >= adhanScroll + 4) adhanScroll = adhanSel - 3;
          dirty = true;
        }
        if (k == KEY3) {
          if (adhanSel == PT_SUNRISE) return;
          if (adhanRun == AR_PLAYING && adhanManualSess && adhanWhich == adhanSel) {
            adhanManualStop();
            return;
          }
          adhanManualPlay(adhanSel);
          return;
        }
        break;
  
      case SCR_HURUF:
        if (k == KEY1 || k == KEY2) {
          stopContentAudio();
          hurufIdx = (hurufIdx + (k == KEY1 ? HURUF_COUNT - 1 : 1)) % HURUF_COUNT;
          dirty = true;
        } else if (k == KEY3) {
          if (contentPlaying) stopContentAudio();
          else {
            char path[256];
            char key[4];
            snprintf(key, sizeof(key), "%02d", hurufIdx + 1);
            path[0] = 0;
           // [FIX-9.2.1] media.json first; else hardcoded working letter links (no Render)
           if (!hurufSavedUrl(key, path, sizeof(path))) {
             static const char* const HURUF_FILE[28] = {
               "alif","ba","ta","tha","jiim","hha","kha","daal","thaal","ra","zay","siin",
               "shiin","saad","daad","taa","thaa","ayn","ghayn","fa","qaf","kaf","lam",
               "miim","nuun","ha","waw","ya"
             };
             if (hurufIdx >= 0 && hurufIdx < 28)
               snprintf(path, sizeof(path),
                        "https://arabicreadingcourse.com/audio/isolated-letters/%s.mp3",
                        HURUF_FILE[hurufIdx]);
             else
               snprintf(path, sizeof(path), "huruf/%02d.mp3", hurufIdx + 1);
             if (!mediaCacheOk) mediaRequest();  // refresh list in background
           }
           startContentMp3(path);
          }
        }
        break;
 
      case SCR_AZKAR:
        if (azkarPicking) {
          if (k == KEY1) azkarPickSel = (azkarPickSel + AZKAR_SESS_COUNT - 1) % AZKAR_SESS_COUNT;
          else if (k == KEY2) azkarPickSel = (azkarPickSel + 1) % AZKAR_SESS_COUNT;
          else if (k == KEY3) azkarOpen(AZKAR_SESS_KEYS[azkarPickSel], true);
          dirty = true;
          break;
        }
        if (azkarPhase == LP_EMPTY || azkarPhase == LP_ERR) {
          if (k == KEY1 || k == KEY2) { azkarOpenPicker(); dirty = true; }
          break;
        }
        if (azkarPhase != LP_READY) break;
        if (k == KEY3) {
          if (contentPlaying) stopContentAudio();
          else if (itemAudioUrl[0]) startContentMp3(itemAudioUrl);
        } else if (k == KEY1 || k == KEY2) {
          if (contentPlaying) stopContentAudio();
          if (k == KEY1 && azkarIdx > 0) { azkarIdx--; azkarAutoPlay = true; azkarLoadItem(); }
          else if (k == KEY2 && azkarIdx + 1 < azkarCount) { azkarIdx++; azkarAutoPlay = true; azkarLoadItem(); }
          dirty = true;
        }
        break;
  
      case SCR_HADITH:
        if (hadithPhase != LP_READY) break;
        if (k == KEY3) {
          if (contentPlaying) stopContentAudio();
          else if (itemAudioUrl[0]) startContentMp3(itemAudioUrl);
          else {
            char path[40];
            uint16_t num = hadithNums[hadithIdx];
            // [FIX-9.2.1] Pages relative MP3 — never Render
            snprintf(path, sizeof(path), "hadith/%03u.mp3", (unsigned)num);
            startContentMp3(path);
          }
        } else {
          int maxScroll = hadithLines - 3;
          if (maxScroll < 0) maxScroll = 0;
          if (k == KEY1) {
            if (hadithScroll > 0) hadithScroll--;
            else if (hadithIdx > 0) { hadithIdx--; hadithLoadItem(); }
          } else if (k == KEY2) {
            if (hadithScroll < maxScroll) hadithScroll++;
            else if (hadithIdx + 1 < hadithCount) { hadithIdx++; hadithLoadItem(); }
          }
          dirty = true;
        }
        break;
  
      case SCR_QA:
        if (qaPhase == LP_LOAD || qaPhase == LP_ERR) break;
        if (qaMode == QA_TOPICS) {
          if (k == KEY1) qaTopicSel = (qaTopicSel + qaTopicCount - 1) % qaTopicCount;
          if (k == KEY2) qaTopicSel = (qaTopicSel + 1) % qaTopicCount;
          if (k == KEY3) {
            qaItemCount = qaTopicCounts[qaTopicSel];
            qaItemIdx = 0;
            qaMode = QA_ITEM;
            qaLoadItem();
          }
          dirty = true;
        } else if (qaPhase == LP_READY) {
          if (k == KEY3) {
            if (contentPlaying) stopContentAudio();
            else if (itemAudioUrl[0]) startContentMp3(itemAudioUrl);
            else {
              char path[72];
              // [FIX-9.2.1] Pages relative MP3 — never Render
              snprintf(path, sizeof(path), "qa/%s/%03d.mp3",
                       qaTopicId[qaTopicSel], qaItemIdx + 1);
              startContentMp3(path);
            }
          } else {
            int maxScroll = qaLines - 3;
            if (maxScroll < 0) maxScroll = 0;
            if (k == KEY1) {
              if (qaScroll > 0) qaScroll--;
              else if (qaItemIdx > 0) { qaItemIdx--; qaLoadItem(); }
            } else if (k == KEY2) {
              if (qaScroll < maxScroll) qaScroll++;
              else if (qaItemIdx + 1 < qaItemCount) { qaItemIdx++; qaLoadItem(); }
            }
            dirty = true;
          }
        }
        break;
  
      case SCR_SONGS:
        if (songPhase == LP_LOAD || songPhase == LP_ERR || songPhase == LP_EMPTY) break;
        if (songMode == SONG_LIST) {
          if (k == KEY1 && songIdx > 0) { songIdx--; songsEnsureIdx(); dirty = true; }
          else if (k == KEY2 && songIdx + 1 < songCount) { songIdx++; songsEnsureIdx(); dirty = true; }
          else if (k == KEY3) songsPlayCurrent();
        } else {
          if (k == KEY3) {
            if (session) togglePlay();
            else songsPlayCurrent();
          } else if (k == KEY1 || k == KEY2) {
            stopContentAudio();
            if (k == KEY1 && songIdx > 0) songIdx--;
            else if (k == KEY2 && songIdx + 1 < songCount) songIdx++;
            if (!songCacheHas(songIdx)) {
              songNeedPage = true;
              songsRequestPage(songPageOf(songIdx));
              status = "Loading...";
              dirty = true;
            } else {
              songsPlayCurrent();
            }
          }
        }
        break;
  
     case SCR_PLAYER:
       if (k == KEY3) togglePlay();
       else stepTrack(dir);
       break;
 
     case SCR_AYAHS:
       if (k == KEY3) {
         playMode = MODE_AYAH;
         goScreen(SCR_PLAYER);
         startPlayback();
       } else {
         changeAyah(ev.repeat > 15 ? dir * 5 : dir);    // hold longer = jump by 5
       }
       break;
 
     case SCR_SETTINGS:
       if (k == KEY3) {
         if (setSel == 2) { wifiMenuSel = 0; goScreen(SCR_WIFI); }
         else if (setSel == 3) {
           lightOn = !lightOn;
           lightTs = (uint32_t)time(nullptr);
           if (!lightTs) lightTs = millis() / 1000UL + 1700000000UL;
           lightSavePrefs();
           lightApply();
         } else if (setSel == 4) {
           timeMenuSel = 0;
           if (timeIsSynced()) {
             time_t now = timeWallNow();
             struct tm lt; localtime_r(&now, &lt);
             int h = lt.tm_hour;
             timeEditPm = h >= 12;
             h = h % 12; if (h == 0) h = 12;
             timeEditHour = h;
             timeEditMin = lt.tm_min;
           }
           goScreen(SCR_TIME);
         } else if (setSel == 5) {
           salawatMenuSel = 0;
           goScreen(SCR_SALAWAT_SET);
         } else if (setSel == 6) goScreen(SCR_DEVINFO);
         else setSel = (setSel + 1) % 7;
       } else if (setSel == 0) {
         reciterIdx = (reciterIdx + dir + RECITER_COUNT) % RECITER_COUNT;
       } else if (setSel == 1) {
         volLevel += 0.05f * dir;
         if (volLevel < 0.05f) volLevel = 0.05f;
         if (volLevel > 1.0f) volLevel = 1.0f;
         playerVolume(volLevel);
       } else {
         setSel = (setSel + dir + 7) % 7;
       }
       dirty = true;
       break;

     case SCR_TIME:
       if (k == KEY4) { goScreen(SCR_SETTINGS); break; }
       if (k == KEY1 || k == KEY2) {
         if (timeMenuSel == 0) {
           // left/right change mode when on mode row via OK; here navigate rows
           timeMenuSel = (uint8_t)((timeMenuSel + (k == KEY2 ? 1 : 4)) % 5);
         } else {
           timeMenuSel = (uint8_t)((timeMenuSel + (k == KEY2 ? 1 : 4)) % 5);
         }
         dirty = true;
         break;
       }
       if (k == KEY3) {
         if (timeMenuSel == 0) {
           timeManualMode = !timeManualMode;
           if (!timeManualMode) timeSkewSec = 0;
           timeSaveClockPrefs();
         } else if (timeMenuSel == 1) {
           timeEditHour++;
           if (timeEditHour > 12) timeEditHour = 1;
         } else if (timeMenuSel == 2) {
           timeEditMin = (timeEditMin + 1) % 60;
         } else if (timeMenuSel == 3) {
           timeEditPm = !timeEditPm;
         } else if (timeMenuSel == 4) {
           if (!timeIsSynced()) {
             homeToastShow("Wait for time", 2500);
           } else {
             time_t sys = time(nullptr);
             struct tm lt; localtime_r(&sys, &lt);
             int h24 = timeEditHour % 12;
             if (timeEditPm) h24 += 12;
             lt.tm_hour = h24;
             lt.tm_min = timeEditMin;
             lt.tm_sec = 0;
             time_t want = mktime(&lt);
             timeSkewSec = (int32_t)(want - sys);
             timeManualMode = true;
             timeSaveClockPrefs();
             prayerYday = -1;
             homeToastShow("Time saved", 2000);
             goScreen(SCR_SETTINGS);
           }
         }
         dirty = true;
       }
       break;

     case SCR_SALAWAT_SET:
       if (k == KEY4) { goScreen(SCR_SETTINGS); break; }
       if (k == KEY1 || k == KEY2) {
         salawatMenuSel = (uint8_t)((salawatMenuSel + (k == KEY2 ? 1 : 2)) % 3);
         dirty = true;
         break;
       }
       if (k == KEY3) {
         salawatUserLock = true;
         if (salawatMenuSel == 0) {
           salawatOn = !salawatOn;
         } else if (salawatMenuSel == 1) {
           static const uint16_t opts[] = { 5, 10, 15, 30, 60 };
           int cur = 0;
           for (int i = 0; i < 5; i++) if (opts[i] == salawatEveryMin) cur = i;
           salawatEveryMin = opts[(cur + 1) % 5];
         } else {
           if (reminderMayStart() || !session) {
             lastSalawatMs = 0;
             salawatBeginPlay();
           } else {
             homeToastShow("Busy — soon", 2000);
             lastSalawatMs = 0;
           }
         }
         Preferences p;
         if (p.begin("comp", false)) {
           p.putBool("swlock", salawatUserLock);
           p.end();
         }
         companionSavePack();
         dirty = true;
       }
       break;
 
     case SCR_WIFI:
       if (k == KEY4) { goBack(); break; }
       if (k == KEY1 || k == KEY2) {
         wifiMenuSel = (uint8_t)((wifiMenuSel + (k == KEY2 ? 1 : 2)) % 3);
         dirty = true;
         break;
       }
       if (k == KEY3) {
         if (wifiMenuSel == 0) {
           wifiDisconnectKeepLink();
           runWifiSetup(true);  // stay on setup until connected again
         } else if (wifiMenuSel == 1) {
           runWifiSetup(wifiSavedCount() > 0);  // never returns
         } else {
           wifiSavedSel = 0;
           goScreen(SCR_WIFI_SAVED);
         }
         dirty = true;
       }
       break;
 
     case SCR_WIFI_SAVED: {
       uint8_t n = wifiSavedCount();
       if (k == KEY4) { goScreen(SCR_WIFI); break; }
       if (!n) {
         if (k == KEY3) runWifiSetup(false);
         break;
       }
       if (k == KEY1 || k == KEY2) {
         wifiSavedSel = (uint8_t)((wifiSavedSel + (k == KEY2 ? 1 : n - 1)) % n);
         dirty = true;
         break;
       }
       if (k == KEY5) {
         wifiSavedForget(wifiSavedSel);
         if (wifiSavedSel >= wifiSavedCount() && wifiSavedSel) wifiSavedSel--;
         dirty = true;
         break;
       }
       if (k == KEY3) {
         char ss[WIFI_SSID_MAX + 1], pw[WIFI_PASS_MAX + 1];
         if (wifiSavedGet(wifiSavedSel, ss, sizeof(ss), pw, sizeof(pw))) {
           status = "Connecting...";
           dirty = true;
           drawUI();
           if (wifiConnectCreds(ss, pw, 15000)) {
             if (wifiProbeInternet()) homeToastShow("Online", 2000);
             else {
               snprintf(wifiFailMsg, sizeof(wifiFailMsg), "No internet");
               wifiTrySavedFallback();
               homeToastShow(wifiFailMsg[0] ? wifiFailMsg : "No internet", 3000);
             }
           } else {
             snprintf(wifiFailMsg, sizeof(wifiFailMsg), "Bad password?");
             homeToastShow("Connect failed", 3000);
           }
           goScreen(SCR_WIFI);
         }
         dirty = true;
       }
       break;
     }
   }
 }
 
 // =====================================================================
 //                             LED / SETUP / LOOP
 // =====================================================================
 // Idle -> solid ON. Playing -> slow triangle breathe. Light Off = duty 0 always.
 void ledTick() {
   if (!ledReady) return;
   static uint32_t lastDuty = 999;
   uint32_t duty = 0;
   if (lightOn) {
     duty = 255;
     if (screen == SCR_AI && aiPhase == AI_RECORDING) {
       duty = (millis() / 120) & 1 ? 255 : 0;        // fast blink while listening
     } else if (session && !paused) {
       uint32_t t = millis() % 3200UL;
       duty = (t < 1600UL) ? (t * 255UL / 1600UL) : ((3200UL - t) * 255UL / 1600UL);
     }
   }
   if (duty != lastDuty) { ledcWrite(LED_PIN, duty); lastDuty = duty; }
 }
 
 const char* resetReasonStr() {
   switch (esp_reset_reason()) {
     case ESP_RST_POWERON:   return "Power on";
     case ESP_RST_SW:        return "Software";
     case ESP_RST_PANIC:     return "CRASH";
     case ESP_RST_INT_WDT:
     case ESP_RST_TASK_WDT:
     case ESP_RST_WDT:       return "Watchdog";
     case ESP_RST_BROWNOUT:  return "BROWNOUT";
     case ESP_RST_DEEPSLEEP: return "Deep sleep";
     default:                return "Other";
   }
 }
 
 void setup() {
   delay(200);                     // let GPIO9 strap settle before driving LED
 #if ARDUINO_USB_CDC_ON_BOOT
   Serial.begin(115200);
   Serial.setTxTimeoutMs(0);        // never stall when no PC is listening
 #endif
 
   for (int i = 0; i < 5; i++) pinMode(BTN[i], INPUT_PULLUP);
   lightLoadPrefs();
   // GPIO9 is a boot pin — attach PWM only after delay, then apply saved light.
   ledcAttach(LED_PIN, LED_PWM_FREQ, LED_PWM_RES);
   ledReady = true;
   ledcWrite(LED_PIN, lightOn ? 255 : 0);
   u8g2.setBusClock(400000);
   u8g2.begin();
 
   bootReason = resetReasonStr();
   LOGF("Reset reason: %s\n", bootReason);
   status = "Starting...";
   drawUI();
   esp_reset_reason_t rr = esp_reset_reason();
   if (rr == ESP_RST_BROWNOUT || rr == ESP_RST_PANIC || rr == ESP_RST_INT_WDT ||
       rr == ESP_RST_TASK_WDT || rr == ESP_RST_WDT) {
     delay(2500);              // leave time to read it
   }
 
   wifiLoadHold();
   Preferences prefs;
   prefs.begin("wifi", false);
   String ssid = prefs.getString("ssid", "");
   String pass = prefs.getString("pass", "");
   prefs.end();
   // No Wi-Fi, user Disconnect (hold), or KEY4 held -> setup until connected.
   if (!ssid.length() || wifiHold || digitalRead(BTN[3]) == LOW)
     runWifiSetup(ssid.length() > 0);
  
    if (!LittleFS.begin(true)) LOGF("LittleFS mount failed\n");
    dsLoadPrefs();
    uiLoadPrefs();
    proLoadPrefs();
    contentParseUrl(ds.contentUrl);
    timeApplyZone();
    timeLoadClockPrefs();
    // Restore saved timezone only — never restore an old phone epoch as "now".
    {
      Preferences p;
      if (p.begin("deen", false)) {
        p.remove("pepoch");
        int off = p.getInt("tzoff", 99999);
        p.end();
        if (off != 99999 && off >= -14 * 60 && off <= 14 * 60) {
          char z[40];
          posixFromUtcOffsetMin(off, z, sizeof(z));
          if (strcmp(ds.timezone, z) != 0) {
            snprintf(ds.timezone, sizeof(ds.timezone), "%s", z);
            timeApplyZone();
          }
        }
      }
    }
    adhanLoadFired();
    azkarLoadFired();
    hadithDailyLoadPrefs();
    tsbLoadPrefs();
    qrnLoadPrefs();
    mediaLoadAdhanPrefs();
    companionLoadPack();   // [FIX-D] restore Salawat/Azkar/features after reboot
    if (!salawatUrl[0])
      snprintf(salawatUrl, sizeof(salawatUrl), "%s", SALAWAT_DEFAULT_URL);
 
   mtx = xSemaphoreCreateMutex();
   keyQueue = xQueueCreate(24, sizeof(KeyEvent));
   sh.volume = volLevel;
    sh.beepLeft = 0;
    sh.contentPath[0] = 0;
 
   // Audio memory first, before WiFi takes the big blocks. Allocated once.
   audioOk = i2sInit();
   mp3 = MP3InitDecoder();
   audioOk = audioOk && mp3 != nullptr;
 
   WiFi.mode(WIFI_STA);
   WiFi.setSleep(false);
   if (wifiHold) {
     WiFi.setAutoReconnect(false);
     // Stay offline until user picks a network — do not unlink or wipe settings.
   } else {
     WiFi.setAutoReconnect(true);
     WiFi.begin(ssid.c_str(), pass.c_str());
   }
 
   // priorities: audio 5 > loop 3 > network 2
   vTaskPrioritySet(nullptr, 3);
   if (audioOk) audioOk = xTaskCreate(audioTask, "audio", 8192, nullptr, 5, nullptr) == pdPASS;
   if (audioOk) audioOk = xTaskCreate(netTask, "net", 12288, nullptr, 2, nullptr) == pdPASS;
 
   const esp_timer_create_args_t ta = {
     .callback = buttonSample, .arg = nullptr, .dispatch_method = ESP_TIMER_TASK,
     .name = "keys", .skip_unhandled_events = true
   };
   esp_timer_handle_t th;
   esp_timer_create(&ta, &th);
   esp_timer_start_periodic(th, 5000);
 
   status = audioOk ? "WiFi..." : "No audio mem";
   bootStart = millis();
   dirty = true;
 
   uint32_t heapFree = ESP.getFreeHeap();
   if (heapFree < heapMinEver) heapMinEver = heapFree;
   LOGF("heap setup: free=%u min=%u sketch=%s\n",
        (unsigned)heapFree, (unsigned)heapMinEver, FW_VERSION);
 }
 
 void loop() {
   KeyEvent ev;
   if (xQueueReceive(keyQueue, &ev, pdMS_TO_TICKS(10)) == pdTRUE) {
     do { handleKey(ev); } while (xQueueReceive(keyQueue, &ev, 0) == pdTRUE);
   }
 
   // ---- boot: Wi-Fi required -> Bismillah -> Home (never skip without Wi-Fi) ----
   if (bootPhase == BOOT_WIFI) {
     if (WiFi.status() == WL_CONNECTED && audioOk) {
       bootPhase = BOOT_BISMILLAH;
       playMode = MODE_AYAH;
       surah = 1;
       ayah = 1;
       startPlayback();
       status = "Bismillah...";
     } else if (!audioOk && millis() - bootStart > 3000) {
       status = "No audio mem";
       dirty = true;
     } else if (millis() - bootStart > BOOT_WIFI_MS) {
       // Still no Wi-Fi: stay on setup QR until connected (never open Home).
       runWifiSetup(wifiSavedCount() > 0);
     }
   }
 
   if (stepPending && (int32_t)(millis() - stepAt) >= 0) startPlayback();
 
   pollPlayer();
   pollAI();
 
    applyCloudSettings();
    adhanTick();
    salawatTick();
    azkarTick();
    hadithDailyTick();
    fridayTick();
    ramadanTick();
    fastingTick();
    wifiCmdTick();
    wifiKeepAlive();
    contentPollDocs();
 
    static bool mediaBootRefreshDone = false;
    static bool salawatJsonWant = false;
    if (!mediaBootRefreshDone && bootPhase == BOOT_DONE &&
        WiFi.status() == WL_CONNECTED) {
      lockSh();
      bool idle = !sh.docWant && !sh.active && !sh.ai.open;
      unlockSh();
      if (idle) {
        mediaBootRefreshDone = true;
        mediaRequest();
        salawatJsonWant = true;  // [FIX-9.2.1] Pages salawat.json next idle
      }
    }
    if (salawatJsonWant && bootPhase == BOOT_DONE && WiFi.status() == WL_CONNECTED) {
      lockSh();
      bool idle = !sh.docWant && !sh.active && !sh.ai.open;
      unlockSh();
      if (idle) {
        salawatJsonWant = false;
        docRequest("salawat.json");
      }
    }
 
    static uint32_t lastHeapSample = 0;
    if (millis() - lastHeapSample > 10000) {
      lastHeapSample = millis();
      uint32_t h = ESP.getFreeHeap();
      if (h < heapMinEver) heapMinEver = h;
    }
    claimPollUi();
    proPollUi();
    uiGoStartScreen();
 
   if (bootPhase == BOOT_BISMILLAH && !session) finishBoot();
 
   // Hard rule: on Home, nothing plays (Bismillah uses the splash, not Home)
    // Exception: Adhan alert may briefly use SCR_ADHAN, not Home.
    if (bootPhase == BOOT_DONE && screen == SCR_HOME && session && !adhanAlert && !salawatPlaying)
      stopPlayback("Ready");
  
    // Keep NTP status fresh once Wi-Fi is up (non-blocking).
    static uint32_t lastTimePoll = 0;
    if (WiFi.status() == WL_CONNECTED && millis() - lastTimePoll > 2000) {
      lastTimePoll = millis();
      bool was = timeSynced;
      if (timeIsSynced() != was) dirty = true;
    }
 
   ledTick();
 
   if (playErrUntil && (int32_t)(millis() - playErrUntil) >= 0) {
     playErrUntil = 0;
     dirty = true;
   }
 
   // redraw on change; progress 2x per second; clock / WiFi bars every 5 s
   static uint32_t lastDraw = 0;
   uint32_t now = millis();
   bool moving = bootPhase == BOOT_DONE && screen == SCR_PLAYER && session && !paused;
   uint32_t period = moving ? 500 : 5000;
    if (screen == SCR_SONGS && songPhase == LP_READY) period = 200;  // title scroll + progress
   if (screen == SCR_AI) {
     if (aiPhase == AI_RECORDING) period = 150;
     else if (aiPhase == AI_LISTENED || aiPhase == AI_THINKING) period = 350;
   }
    if (screen == SCR_ADHAN || adhanAlert || adhanRun == AR_WAIT_AI) period = 500;
    if (screen == SCR_PRO || screen == SCR_CLAIM || screen == SCR_CLAIM_WAIT ||
        screen == SCR_LINKED) period = 500;
   if (dirty || now - lastDraw >= period) {
     dirty = false;
     lastDraw = now;
     drawUI();
   }
 }