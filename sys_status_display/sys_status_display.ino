#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>
#include <SPI.h>

#define TFT_CS   5
#define TFT_DC   2    // back to original wiring - no rewiring needed
#define TFT_RST  4

// ESP32 DevKit V1: onboard blue LED is on GPIO2 on most units - but that's
// the same pin as TFT_DC above, so we can't drive it as a plain LED without
// corrupting the display (DC controls command/data mode for every SPI byte
// sent to the screen). LED_BLUE is left undefined/unused on purpose - see
// note in setup().

// The red LED on DevKit V1 is a hardwired power/3.3V indicator with no GPIO
// behind it - it cannot be turned off from software. To remove it, you'd
// need to physically desolder the LED or scrape its trace/resistor, or
// just cover it (tape/paint).

#define SCREEN_W 240
#define SCREEN_H 320

Adafruit_ST7789 tft = Adafruit_ST7789(TFT_CS, TFT_DC, TFT_RST);

uint16_t COL_BG;
uint16_t COL_GREEN;
uint16_t COL_GREEN_DIM;

const unsigned long SERIAL_TIMEOUT_MS = 3000;
unsigned long lastDataMillis = 0;

struct SensorData {
  float cpuTemp = 0;
  int   cpuLoad = 0;
  float gpuTemp = 0;
  int   gpuLoad = 0;
  float ramUsed = 0;
  float ramTotal = 0;
} data, lastDrawn;

String serialBuf;

bool parseLine(const String &line) {
  float cTemp, gTemp, ramU, ramT;
  int cLoad, gLoad;

  int n = sscanf(
    line.c_str(),
    "CPU:%f,%d|GPU:%f,%d|RAM:%f,%f",
    &cTemp, &cLoad,
    &gTemp, &gLoad,
    &ramU, &ramT
  );

  if (n != 6) return false;

  data.cpuTemp = cTemp;
  data.cpuLoad = cLoad;
  data.gpuTemp = gTemp;
  data.gpuLoad = gLoad;
  data.ramUsed = ramU;
  data.ramTotal = ramT;

  return true;
}

void pollSerial() {
  while (Serial.available()) {
    char c = Serial.read();

    if (c == '\n') {
      serialBuf.trim();

      if (serialBuf.length() > 0 && parseLine(serialBuf)) {
        lastDataMillis = millis();
      }

      serialBuf = "";
    }
    else if (c != '\r') {
      serialBuf += c;

      if (serialBuf.length() > 120)
        serialBuf = "";
    }
  }
}

void drawBar(int x, int y, int w, int h, int pct) {
  tft.drawRect(x, y, w, h, COL_GREEN_DIM);

  int fillW = (w - 4) * pct / 100;
  if (fillW < 0) fillW = 0;

  tft.fillRect(x + 2, y + 2, w - 4, h - 4, COL_BG);

  if (fillW > 0) {
    tft.fillRect(x + 2, y + 2, fillW, h - 4, COL_GREEN);
  }
}

// --- Layout constants for portrait (240x320) ---
const int MARGIN     = 8;
const int CONTENT_W  = SCREEN_W - 2 * MARGIN; // 224

const int CPU_LABEL_Y = 16;
const int CPU_VAL_Y   = 30;
const int CPU_LOAD_Y  = 66;
const int CPU_BAR_Y   = 82;

const int GPU_LABEL_Y = 112;
const int GPU_VAL_Y   = 126;
const int GPU_LOAD_Y  = 162;
const int GPU_BAR_Y   = 178;

const int RAM_LABEL_Y = 208;
const int RAM_VAL_Y   = 222;
const int RAM_BAR_Y   = 250;

void drawStaticChrome() {
  tft.fillScreen(COL_BG);

  tft.setTextSize(1);
  tft.setTextColor(COL_GREEN_DIM);

  tft.setCursor(MARGIN, CPU_LABEL_Y);
  tft.print("CPU");

  tft.setCursor(MARGIN, GPU_LABEL_Y);
  tft.print("GPU");

  tft.setCursor(MARGIN, RAM_LABEL_Y);
  tft.print("RAM");
}

void drawStatsValues(bool force) {
  bool cpuChanged =
      force ||
      data.cpuTemp != lastDrawn.cpuTemp ||
      data.cpuLoad != lastDrawn.cpuLoad;

  bool gpuChanged =
      force ||
      data.gpuTemp != lastDrawn.gpuTemp ||
      data.gpuLoad != lastDrawn.gpuLoad;

  bool ramChanged =
      force ||
      data.ramUsed != lastDrawn.ramUsed ||
      data.ramTotal != lastDrawn.ramTotal;

  if (cpuChanged) {
    tft.setTextSize(3);
    tft.fillRect(MARGIN, CPU_VAL_Y, 130, 28, COL_BG);
    tft.setTextColor(COL_GREEN);
    tft.setCursor(MARGIN, CPU_VAL_Y);
    tft.printf("%d", (int)data.cpuTemp);

    tft.setTextSize(1);
    tft.setCursor(
      MARGIN + 6 * String((int)data.cpuTemp).length() * 3,
      CPU_VAL_Y + 10
    );
    tft.print("C");

    tft.fillRect(MARGIN, CPU_LOAD_Y, 150, 14, COL_BG);
    tft.setTextColor(COL_GREEN_DIM);
    tft.setCursor(MARGIN, CPU_LOAD_Y);
    tft.printf("%d%% load", data.cpuLoad);

    drawBar(MARGIN, CPU_BAR_Y, CONTENT_W, 14, data.cpuLoad);
  }

  if (gpuChanged) {
    tft.setTextSize(3);
    tft.fillRect(MARGIN, GPU_VAL_Y, 130, 28, COL_BG);
    tft.setTextColor(COL_GREEN);
    tft.setCursor(MARGIN, GPU_VAL_Y);
    tft.printf("%d", (int)data.gpuTemp);

    tft.setTextSize(1);
    tft.setCursor(
      MARGIN + 6 * String((int)data.gpuTemp).length() * 3,
      GPU_VAL_Y + 10
    );
    tft.print("C");

    tft.fillRect(MARGIN, GPU_LOAD_Y, 150, 14, COL_BG);
    tft.setTextColor(COL_GREEN_DIM);
    tft.setCursor(MARGIN, GPU_LOAD_Y);
    tft.printf("%d%% load", data.gpuLoad);

    drawBar(MARGIN, GPU_BAR_Y, CONTENT_W, 14, data.gpuLoad);
  }

  if (ramChanged) {
    tft.setTextSize(2);
    tft.fillRect(MARGIN, RAM_VAL_Y, CONTENT_W, 20, COL_BG);
    tft.setTextColor(COL_GREEN);
    tft.setCursor(MARGIN, RAM_VAL_Y);
    tft.printf("%.1f / %.1f GB", data.ramUsed, data.ramTotal);

    int ramPct = 0;
    if (data.ramTotal > 0) {
      ramPct = (int)(data.ramUsed / data.ramTotal * 100.0f);
      if (ramPct > 100) ramPct = 100;
      if (ramPct < 0) ramPct = 0;
    }
    drawBar(MARGIN, RAM_BAR_Y, CONTENT_W, 14, ramPct);
  }

  lastDrawn = data;
}

void setup() {
  Serial.begin(115200);
  delay(1000);

  // NOTE: the onboard blue LED is not driven here. On this board it shares
  // GPIO2 with TFT_DC, so trying to control it as a plain output corrupts
  // the display (every SPI byte to the screen depends on that pin's state).
  // If you confirm your blue LED is on a different, unused GPIO, add:
  //   pinMode(<pin>, OUTPUT);
  //   digitalWrite(<pin>, LOW);

  SPI.begin();

  tft.init(240, 320);
  tft.setRotation(0);   // portrait / vertical
  tft.setSPISpeed(40000000);
  tft.invertDisplay(false);

  COL_BG        = tft.color565(2, 8, 3);
  COL_GREEN     = tft.color565(60, 255, 122);
  COL_GREEN_DIM = tft.color565(20, 110, 55);

  drawStaticChrome();
  drawStatsValues(true);
}

void loop() {
  pollSerial();

  drawStatsValues(false);

  delay(100);
}
