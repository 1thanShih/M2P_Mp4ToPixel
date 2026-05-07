# M2P Converter — Movie to Pixel for OLED

Convert videos into monochromatic pixel arrays for ESP32 OLED displays, while extracting the audio track as an MP3.

<div align="center">
  <!-- Replace the path with your actual image path -->
  <img src="assets/screenshot1.png" alt="App UI Screenshot" width="600"/>
</div>

## Features

- **Video Import & Preview**: Load a video and preview it frame-by-frame.
- **Fixed-Ratio Cropping**: Drag and drop a cropping box on the preview canvas that locks to your chosen OLED aspect ratio (e.g., 128×64, 128×32, custom sizes).
- **Time Range Selection**: Define specific start and end times for the export.
- **Binarization Algorithms**:
  - Threshold (adjustable from 0–255)
  - Floyd-Steinberg Error Diffusion Dithering
  - Ordered Dithering (4×4 Bayer)
- **Image Preprocessing**: Adjust Brightness, Contrast, Gamma, and Invert colors.
- **Multiple Export Formats**:
  - `frames.h` (C header file with a `const uint8_t PROGMEM` array, ready to `#include` in Arduino/ESP32).
  - Preview GIF (check the result on your PC first).
  - PNG Sequence (individual frames for detailed inspection).
  - Audio extraction as MP3.
- **FPS Control**: Cap the output FPS (10-15 FPS is generally enough and saves ESP32 flash memory).

<div align="center">
  <!-- Replace the path with your actual image path -->
  <img src="assets/preview_example.gif" alt="Export Preview GIF" width="400"/>
</div>

## Installation

```bash
cd M2P_Converter
pip install -r requirements.txt
```

*Note: `imageio-ffmpeg` will automatically download a standalone ffmpeg binary, so you **do not** need to install ffmpeg manually.*

## Usage

Run the main graphical interface:

```bash
python main.py
```

## Workflow

1. Click **Load Video** to select your source file.
2. Select your **OLED Resolution** on the right (e.g., 128×64). The cropping box on the preview will lock to a 2:1 aspect ratio.
3. Drag and resize the cropping box over the preview image.
4. Set the **Start Time**, **End Time**, and desired **Output FPS**.
5. Tweak the Binarization method, Brightness, and Contrast. Click **Refresh Preview** to see the effect instantly.
6. Check your desired output formats (C header / GIF / PNG / MP3) and click **Export**.

## Export Outputs

| Output Format | Output File | Purpose |
|---|---|---|
| C Header | `frames.h` | Include in your Arduino sketch. Contains `const uint8_t frames[N][BYTES] PROGMEM`. |
| Preview GIF | `preview.gif` | See exactly how the animation will look. |
| PNG Sequence | `png/frame_0000.png ...` | Frame-by-frame inspection. |
| MP3 Audio | `audio.mp3` | The extracted original audio track. |

## ESP32 Example

Inside `esp32_example/oled_player.ino`, you'll find an example Arduino sketch that uses the `Adafruit_SSD1306` library alongside the exported `frames.h` to play the video directly on your OLED screen.
