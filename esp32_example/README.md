# ESP32 OLED Player Example

播放從 M2P Converter 匯出的點陣動畫。

## 你需要

- ESP32 開發板（任一款，ESP32-DevKitC / ESP32-S3 / WROOM 都可以）
- SSD1306 128×64 I2C OLED 模組（或 SH1106，把 `Adafruit_SSD1306` 換成 `Adafruit_SH110X`）
- 4 條杜邦線

## 接線（I2C）

```
ESP32 GPIO21 (SDA) -> OLED SDA
ESP32 GPIO22 (SCL) -> OLED SCL
ESP32 3V3          -> OLED VCC
ESP32 GND          -> OLED GND
```

如果開機後 OLED 沒反應：
1. 用 I2C scanner 確認位址是 `0x3C` 還是 `0x3D`，改 `OLED_ADDR`。
2. 確認 OLED 模組是 3.3V 相容的（大部分都是，但有些是 5V-only）。

## Arduino IDE 安裝

Library Manager 安裝：
- `Adafruit GFX Library`
- `Adafruit SSD1306`

## 使用步驟

1. 用 M2P Converter 匯出 `movie_frames.h`（陣列名稱欄位填 `movie`）。
2. 把 `movie_frames.h` 放到 `oled_player.ino` 旁邊。
3. 編譯上傳。

## 記憶體注意

每幀大小 = `(W + 7) / 8 × H` bytes。128×64 = 1024 bytes/幀。

ESP32 的 Flash 通常有 4MB，所以理論上可以塞 ~4000 幀（約 4 分鐘 @ 15fps）。如果你的影片更長，建議：

- 降到 10 fps
- 縮小成 128×32 或 64×48
- 或改用 SD 卡讀取（請看 `extras/sd_player.ino` — 待補）

## 同步播放音檔

ESP32 用 I2S DAC 或外接 MAX98357 可以同時播放從 M2P 匯出的 MP3。常見做法：

- 把 MP3 放到 SD 卡，用 `ESP8266Audio` 函式庫的 `AudioFileSourceSD` + `AudioGeneratorMP3` 解碼
- 在 `loop()` 裡每呼叫一次 `audio->loop()` 就順便看是不是該換 OLED 影格

簡化版範例之後可以再寫一份；目前這份只負責畫面。
