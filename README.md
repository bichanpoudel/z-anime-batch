<p align="center"><img src="docs/images/icon.png" width="96" alt=""></p>
<h1 align="center">Z-Anime Batch</h1>
<p align="center">A Windows app that makes many images in ComfyUI from one prompt file.</p>

![Z-Anime Batch with a demo prompt file](docs/images/app.png)

*The pictures shown are placeholders from the test server, not model output.*

## Features

- **One file, many images.** See which images are done, missing or failed. Make all missing ones or redo the ones you select.
- **Characters and places sheet.** Write a trigger word such as `mira_baker` in a prompt and the app replaces it with the saved description, so a character is described the same way every time.
- **Edit and redo one image** without changing the prompt file. Make up to 4 versions of each and pick one.
- **Quality pass.** Enlarges each image 1.5 times and redraws the details lightly.
- **Made for long runs.** Speed limit, cool-down breaks, retries, pause, and waiting for ComfyUI if it closes.
- **Starts and closes ComfyUI for you**, if you want.
- Dark and light theme, sharp on high-DPI screens.

## Install

1. Install [Python 3](https://www.python.org/downloads/) and [ComfyUI](https://github.com/comfyanonymous/ComfyUI) (Comfy Desktop or the portable version).
2. Put a model in ComfyUI. The app works with two kinds:
   - **Separate files**, such as Z-Image Turbo in `diffusion_models`, with its text encoder and VAE. This is the default.
   - **All-in-one files** in `checkpoints`, such as Z-Anime (`z-anime-distill-8step-aio-fp8`).
3. Download this repository and double-click `run_zanime_gui.bat`, or drag a prompt `.txt` onto it.

Pick your model at the top right. The default style text is photorealistic. For anime, change it in **Settings > Prompt**.

Optional: `python -m pip install pillow` gives sharper previews.

`run_zanime_batch.bat` is the console version without a window. Its settings are at the top of `zanime_batch.py`.

## Build the .exe

Run `build_app.bat`. It installs PyInstaller and Pillow, then makes `Z-Anime Batch.exe` in this folder.

## Prompt file

Use one prompt per line (saved as `1.png`, `2.png`, ...), or the script format. In that format only the `Prompt:` lines are used and the image takes the `IMAGE` number:

```
IMAGE 7 | close-up of the screen
Prompt: a phone on a wooden table, the screen glowing
```

Images go to a folder with the same name as the `.txt`. Images that already exist are skipped, so you can stop and continue any time.

## ComfyUI

The app looks for ComfyUI on ports 8000 and 8188. If it is not running, the app starts the one that Comfy Desktop installed, hidden, and writes its output to `comfyui_log.txt`. For the portable version pick `run_nvidia_gpu.bat` in **Settings > ComfyUI**.

**Describe** writes a character description from your own pictures. It needs a Qwen3.5 text encoder in ComfyUI.

## Tests

```
python -m unittest discover -s tests
```

They use a stand-in for ComfyUI, so no GPU or model is needed.

## Privacy

The app has no account, telemetry or update check. It sends prompts and reference pictures only to the ComfyUI addresses in Settings, which are on your own PC by default. Settings, sheets and images stay in the app's folder unless you choose another one for the images.

## Responsible use

Do not use it to make deceptive or sexual images of real people, or to pass off copies of someone else's characters as your own. Follow the licence of the model you use.

## Licence

[MIT](LICENSE) © 2026 Bichan Poudel. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). This is an independent project, not made by ComfyUI or the model authors.
