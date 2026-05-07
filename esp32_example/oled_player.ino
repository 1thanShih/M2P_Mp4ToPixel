/* M2P Converter — ESP32 OLED Player example
 * Target: ESP32 / ESP32-S3 / ESP8266 with SSD1306 OR SH1106 128x64 OLED (I2C)
 * Framework: Arduino
 * Libraries:
 *   - Adafruit_GFX        (>=1.11)
 *   - Adafruit_SSD1306    (>=2.5)   // for SSD1306
 *
 * Drop your auto-generated header next to this .ino:
 *   #include "movie_frames.h"
 * The header defines:
 *   MOVIE_W, MOVIE_H, MOVIE_FPS, MOVIE_FRAMES, MOVIE_BPF
 *   movie_frames[MOVIE_FRAMES][MOVIE_BPF]   (PROGMEM)
 *
 * Wiring (I2C):
 *   ESP32 GPIO21 (SDA) -> OLED SDA
 *   ESP32 GPIO22 (SCL) -> OLED SCL
 *   3V3                -> OLED VCC
 *   GND                -> OLED GND
 */

#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#include "movie_frames.h"   // <-- rename to whatever you exported

#define OLED_W   128
#define OLED_H   64
#define OLED_RST -1          // most boards have no reset pin
#define OLED_ADDR 0x3C       // 0x3C is most common, 0x3D on some modules

Adafruit_SSD1306 display(OLED_W, OLED_H, &Wire, OLED_RST);

// Frame timing
const uint32_t FRAME_PERIOD_US = (uint32_t)(1000000.0 / (float)MOVIE_FPS);

uint32_t lastFrameMicros = 0;
uint16_t frameIdx = 0;

// scratch buffer in RAM for the current frame
uint8_t frameBuf[MOVIE_BPF];

void setup() {
  Serial.begin(115200);
  delay(50);

  Wire.begin();                // default SDA/SCL pins for the board
  Wire.setClock(400000);       // 400 kHz I2C — keeps frame upload fast

  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println(F("SSD1306 init failed — check wiring / address"));
    while (true) { delay(1000); }
  }
  display.clearDisplay();
  display.display();

  Serial.printf("M2P player: %ux%u, %u frames @ %g fps\n",
                MOVIE_W, MOVIE_H, MOVIE_FRAMES, (double)MOVIE_FPS);
  lastFrameMicros = micros();
}

void loop() {
  uint32_t now = micros();
  if ((uint32_t)(now - lastFrameMicros) < FRAME_PERIOD_US) return;
  lastFrameMicros = now;

  // Copy the frame from PROGMEM into RAM (drawBitmap can take PROGMEM directly,
  // but copying once and using a fast bitmap path is more predictable on ESP32).
  memcpy_P(frameBuf, movie_frames[frameIdx], MOVIE_BPF);

  display.clearDisplay();
  // X, Y, bitmap, w, h, color
  display.drawBitmap(
    (OLED_W - MOVIE_W) / 2,
    (OLED_H - MOVIE_H) / 2,
    frameBuf,
    MOVIE_W, MOVIE_H,
    SSD1306_WHITE
  );
  display.display();

  frameIdx++;
  if (frameIdx >= MOVIE_FRAMES) frameIdx = 0;
}
