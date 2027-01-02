# Meme Generator

Turns a short YAML or JSON job file into a captioned image or video, a fake chat video, or a movie-style cover.
Three job types: `meme/v1` (edit and caption media), `chat/v1` (iMessage, WhatsApp or Snapchat conversation) and `cover/v1` (front and back cover).

## Setup (once)

Needs Windows, [uv](https://docs.astral.sh/uv/), and `ffmpeg` and `ffprobe` on PATH.

```powershell
uv venv
uv pip install -r requirements.txt
```

Fonts and emoji download on first use.

## Make something in 4 steps

Run all commands from the project root.

1. **Check the source** for its size and duration:
   ```powershell
   uv run .github/scripts/get_media_info.py media/examples/video.mp4
   ```
2. **Copy the closest example** from the table below, save it as a new `.yaml` file and edit it.
3. **Preview.** This prints the path of a PNG. Open it and check the text and its position:
   ```powershell
   uv run .github/scripts/run_meme_job.py my-job.yaml --preview-only --release
   ```
4. **Render.** This prints the path of the finished file:
   ```powershell
   uv run .github/scripts/run_meme_job.py my-job.yaml --release
   ```

To check a job without rendering, use `--validate` instead.

## Pick an example

| I want | Start from |
| --- | --- |
| Snapchat caption bar | [look_snapchat.yaml](config/examples/look_snapchat.yaml) |
| TikTok captions that change over time | [look_tiktok.yaml](config/examples/look_tiktok.yaml) |
| Classic top and bottom text | [look_classic.yaml](config/examples/look_classic.yaml) |
| Long story below the media | [look_story_panel.yaml](config/examples/look_story_panel.yaml) |
| Dialogue beside the media | [look_outlined_panel.yaml](config/examples/look_outlined_panel.yaml) |
| Cut a video | [video_trim.json](config/examples/video_trim.json) |
| Crop the edges | [crop_media_basic.json](config/examples/crop_media_basic.json) |
| Clips one after another | [video_concat_two_trimmed.json](config/examples/video_concat_two_trimmed.json) |
| Media side by side | [video_image_stack_horizontal.json](config/examples/video_image_stack_horizontal.json) |
| Smaller file, lower quality | [pipeline_video_trim_scale_multi_overlay_quality_balanced.json](config/examples/pipeline_video_trim_scale_multi_overlay_quality_balanced.json) |
| iMessage chat | [chat_imessage.yaml](config/examples/chat_imessage.yaml) |
| WhatsApp group chat | [chat_whatsapp.yaml](config/examples/chat_whatsapp.yaml) |
| Snapchat chat | [chat_snapchat.yaml](config/examples/chat_snapchat.yaml) |
| Snapchat group chat, dark mode | [chat_snapchat_group.yaml](config/examples/chat_snapchat_group.yaml) |
| Front and back cover | [cover_front_back.yaml](config/examples/cover_front_back.yaml) |

## YAML rules that prevent most errors

- Write text as a block: `text: |-`, with the text indented on the next line. Otherwise text starting with `*`, `[`, `-` or `#`, or containing `: `, can break the file.
- Quote colors (`"#ff69b4"`), percentages (`"5%"`) and 24-hour times (`"21:14"`).
- Use forward slashes in paths: `C:/Videos/clip.mp4`.
- Use only the fields listed here or in the examples. Unknown fields are rejected.

## Meme jobs

```yaml
format: meme/v1
input: media/examples/video.mp4
output: render/my-video.mp4
steps:
  - op: trim
    start: 1
    end: 5
  - op: scale
    max_long_side: 960
  - op: caption
    style: tiktok
    at: 0.8
    text: |-
      **When** the tests pass 😂
```

Steps run in order, each on the result of the one before. All times are in seconds and count from the start of that result, so after the trim above, `0` is second 1 of the source.

| `op` | Does | Fields |
| --- | --- | --- |
| `trim` | Keeps part of a video | `start`, `end`; optional `boomerang: true` |
| `frame` | Turns one moment of a video into an image | `at` in seconds |
| `cutout` | Removes the background of an image and trims the empty edges | None; the output must be `.png` or `.webp` |
| `scale` | Shrinks to a maximum size | `max_long_side` in pixels |
| `crop` | Cuts off edges | `left`, `right`, `top`, `bottom` in pixels |
| `flip` | Mirrors | `direction: horizontal` or `vertical` |
| `caption` | One text over the media; shrinks to fit | `text`, `style`; on video also `start`, `end` |
| `captions` | Several timed texts over a video | `style`, `items` (each with `text`, `start`, `end`) |
| `panel` | Text area next to the media; grows to fit | `text`, `style`, `side: top`, `bottom`, `left` or `right` |
| `stack` | Puts another file beside or below | `with`, `direction: horizontal` or `vertical` |
| `concat` | Plays other videos afterwards | `with` (a list) |

In `stack` and `concat`, `with` takes a file path, or `input` plus its own `steps` to edit that file first.

The output extension must match the result: `.mp4` for video, `.png` or `.jpg` for images. GIFs work as input, not as output. The output must not be one of the inputs.

### Styles

| `style` | Look | Use with | Default position |
| --- | --- | --- | --- |
| `snapchat` | See-through bar across the full width | `caption`, `captions` | `0.75` |
| `tiktok` | White rounded box behind each line | `caption`, `captions` | `0.25` |
| `classic` | Big white text with black outline | `caption`, `captions` | `top` |
| `subtitle` | Small outlined text | `caption`, `captions` | `0.9` |
| `story` | Plain text, left-aligned | `panel` | `top` |
| `outlined` | Bold outlined text, left-aligned | `panel` | `top` |

Add any of these to the step to change the style:

| Field | Values |
| --- | --- |
| `at` | `top`, `center`, `bottom`, or a number from `0` (top) to `1` (bottom). Use it to keep text off faces. |
| `align` | `left`, `center`, `right` |
| `size` | `"5%"` of the shorter side (recommended), or pixels such as `40` |
| `font` | A name from the list below |
| `color`, `background` | A quoted color, such as `"#ff69b4"` |
| `gradient` | Two or more text colors from top to bottom, such as `["#ffb343", "#ba8231"]` |
| `shadow` | `true`, `false`, or `soft` for a blurred glow |

Inside text: `**bold**`, `*italic*`, `[color=#ff3333]red[/color]` and emoji. Each line break starts a new paragraph.

### Fonts

`anton`, `bebasneue`, `oswald`, `archivoblack`, `montserrat`, `poppins`, `roboto`, `inter`, `nunitosans`, `tiktoksans`, `arimo`, `comicneue`, `bangers`, `caveat`

Some take a weight, such as `montserrat-extrabold`. Installed Windows fonts also work by name. To see what each font is for, or draw them all into one image:

```powershell
uv run .github/scripts/fonts.py
uv run .github/scripts/fonts.py --sheet render/fonts.png
```

## Chat jobs

```yaml
format: chat/v1
theme: snapchat
contact: Alex
output: render/my-chat.mp4
messages:
  - from: Alex
    day: Today
    time: "16:52"
    text: |-
      you have to see this
  - from: Alex
    media: media/examples/video.mp4
    open: true
    start: 0
    end: 3
  - from: me
    time: "16:54"
    text: |-
      no way 😂
```

Job fields:

| Field | Meaning |
| --- | --- |
| `theme` | `imessage`, `whatsapp` or `snapchat` |
| `contact` | Name at the top |
| `avatar` | Optional profile picture (image path) |
| `dark` | `true` for dark mode |
| `clock` | Phone clock, such as `"9:41"` |
| `backdrop` | Fill around opened media: `blur` (default) or `black` |
| `speed` | Scrolling and reading speed; `2` is twice as fast |

Message fields:

| Field | Meaning |
| --- | --- |
| `from` | `me` for the phone's owner, otherwise a name. Two or more other names make a group chat. |
| `text`, `media` | At least one is required. Chat text supports emoji but not bold, italic or color. |
| `open` | `true` shows the media fullscreen, then closes it |
| `start`, `end` | Part of an opened video to play |
| `show` | Seconds an opened image stays up |
| `mute` | `true` plays an opened video without sound |
| `day` | Date label above the message |
| `time` | Shown in WhatsApp and Snapchat; applies to later messages until changed |
| `pause` | Seconds to stay on this message |

For a snap with a caption bar, first render the media with `style: snapchat`, then use that output as `media`.

## Cover jobs

```yaml
format: cover/v1
group: stash:group:230
background: "#2b3a67"
front:
  output: render/my-cover-front.png
  subject:
    input: stash:scene:123
    steps:
      - op: frame
        at: 10
      - op: cutout
  head:
    left: 0.3
    right: 0.7
    top: 0.05
    bottom: 0.4
  texts:
    - layer: behind-head
      text: |-
        My title
    - style: cover-subtitle
      text: |-
        *A second line*
back:
  output: render/my-cover-back.png
```

Preview and render it like any other job. The preview is one PNG with both sides next to each other, named after the first output plus `-preview`. Leave out `front` or `back` to make only one side.

### What comes from Stash

With `group` set, anything missing from `back` is filled in from that Stash group. What you write in the job always wins.

| Left out of `back` | Filled in with | To override |
| --- | --- | --- |
| `text` | The group's synopsis | Write your own `text` |
| `performers` | Everyone in the group's scenes, with their Stash name and picture | List them yourself, or use `performers: []` for none |

Without `group`, give `back` a `text`, `performers` or both. A performer without a picture in Stash is shown by name only.

### Cover fields

| Field | Meaning |
| --- | --- |
| `group` | Optional Stash group: `stash:group:<id>` |
| `size` | Width x height in pixels; `1240x1754` by default |
| `background` | A quoted color, or a list of at least two colors for a vertical gradient from top to bottom, e.g. `["#5e6171", "#1b2d44"]`. |
| `shading` | How a single-color background gets darker towards the bottom: `default`, `soft` or `flat`. Ignored for a color list. Change these or add your own in [config/presets.yaml](config/presets.yaml). |
| `front.subject` | A file, or `input` plus `steps` to edit it first. A video needs a `frame` step. It is scaled to the cover's height. |
| `front.headroom` | Empty space above the subject for the title, as a share of the cover height (e.g. `0.12`); the subject is pushed down and scaled to fit. |
| `front.bottom_margin` | Empty space below the subject, as a share of the cover height (e.g. `0` to reach the bottom edge); negative values bleed past and crop at the bottom edge. Defaults to `0.055`. |
| `front.subject_align` | Horizontal subject placement: `left`, `center` (default), or `right`. |
| `front.head` | Oval around the head; needed for `behind-head`. `left`, `right`, `top`, `bottom` are positions on the cover from `0` to `1`. |
| `front.texts` | Each has `text`, `layer` and any style field |
| `back.text` | Text in the upper half; also takes style fields |
| `back.heading` | Line above the performers; `Starring:` by default |
| `back.performers` | Up to 6. Each is `stash:performer:<id>`, or a `name` with an optional `image`. Backgrounds are removed automatically. |

| `layer` | Text is drawn |
| --- | --- |
| `front` | Over everything (default) |
| `behind-head` | Over the body, but behind the head |
| `behind-subject` | Behind the whole person |

Cover styles are `cover-title` (gold, the default), `cover-subtitle` (silver), `cover-text` and `cover-credits`. Setting `color` replaces a style's gradient.

### Put the cover into Stash

Add `--publish` to the render command. It **replaces** the front and back image of the job's `group`; a side missing from the job keeps its current image. Without `--publish`, Stash is never changed.

```powershell
uv run .github/scripts/run_meme_job.py my-cover.yaml --release --publish
```

### Save a cut-out person for reuse

```yaml
format: meme/v1
input: stash:performer:79
output: C:/People/Performer_001.png
steps:
  - op: cutout
```

Pictures that already have a transparent background are used as they are, so you can give the saved file to `image` later. The first cutout downloads a model of about 1 GB (`bria-rmbg`, which needs a paid license for commercial use). Cutouts are slow but cached, so changing only text is quick.

### Put text behind a real outline

`segments` finds the exact outline of a head, arm or person from a box you draw around it. Use it instead of the `front.head` oval:

```yaml
front:
  subject:
    input: stash:scene:123
    steps:
      - op: frame
        at: 10
      - op: cutout
  segments:
    - name: head
      hints:
        - box: [0.25, 0.05, 0.75, 0.45]
  texts:
    - behind: [head]
      text: |-
        The title
```

`box` is `[left, top, right, bottom]` from `0` to `1`, measured on the subject picture **after its steps**, not on the cover. Draw it around the whole part: a box over only the hair finds only the hair. Several `hints` in one segment are added together. `behind` can list several segments, and replaces `layer` for that text.

The first use downloads the SAM ViT-H model (about 670 MB). It runs on the CPU and takes around 20 seconds per box, then stays cached until the picture or a box changes.

## Media from Stash or Hydrus

These work anywhere a file path does: `stash:scene:123`, `stash:image:123`, `stash:performer:123` (their picture), `hydrus:file_id:123`, `hydrus:hash:<sha256>`.

Set the connection first:

| Service | Environment variables |
| --- | --- |
| Stash | `STASH_GRAPHQL_ENDPOINT`, and `STASH_API_KEY` if needed |
| Hydrus | `HYDRUS_ACCESS_KEY`; `HYDRUS_API_URL` if it is not the local default |

To find IDs, use `find_stash_scene.py`, `find_stash_performer.py`, `find_hydrus_file.py` or `get_stash_scene_info.py` in `.github/scripts/`. Run any of them with `--help`. A group's ID is the number in its Stash address, such as `/groups/230`.

## When something goes wrong

| Problem | Fix |
| --- | --- |
| `Extra inputs are not permitted` | The field name is misspelled or not allowed there |
| `Asset not found` | Check the path; it is relative to the project root |
| `trim range must satisfy...` | `end` is past the end of the video; check its duration |
| `video output requires a video suffix` | Use `.mp4` as the output |
| `unknown style` | Use a style from the table, or pass your own with `--presets` |
| Warning: `font size reduced` | The text was too long and was shrunk; shorten it or use a `panel` |
| Text covers something important | Change `at` |
| `is a video; add a frame step` | Put `op: frame` with `at` before `cutout` |
| Cover text goes over the face | Enlarge or move `front.head` |
| Result looks outdated | Add `--force` |

## More

- Every field: `uv run .github/scripts/run_meme_job.py --schema` (for chats, `--schema chat`; for covers, `--schema cover`)
- Your own styles: `--presets my-presets.json`, explained in [compact-format.md](docs/compact-format.md) along with quality settings, Stash markers and caching
- Convert JSON jobs to YAML: `uv run .github/scripts/job_files.py <file or folder>`
- Run the tests: `uv run python -m unittest discover -s tests`
