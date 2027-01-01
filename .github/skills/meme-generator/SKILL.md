---
name: meme-generator
description: Caption images and videos, add text panels, trim, crop, stack or join clips, cut out people, generate fake iMessage/WhatsApp/Snapchat chat videos, and make front/back movie covers from short YAML or JSON jobs. Use when creating or editing a meme/v1, chat/v1 or cover/v1 job, or choosing a caption look or font.
---

# Meme Generator

Write a job file, preview it, then render it. Run everything from the project root.

1. **Look up the source.** `uv run .github/scripts/get_media_info.py <file>` gives size and duration. For Stash and Hydrus use the `find_*` and `get_*_info` scripts beside it; each has `--help`.
2. **Write the job** as YAML, starting from the closest file in `config/examples/`.
3. **Preview**: `uv run .github/scripts/run_meme_job.py <job> --preview-only --release` prints a PNG path. Open the PNG and check that all text is present and readable.
4. **Render**: the same command without `--preview-only`. Done when it prints the output path without a `font size reduced` message.

Add `--presets <file>` when the project has its own styles. `--validate` checks a job without touching media.

## Captions and panels (`meme/v1`)

```yaml
format: meme/v1
input: media/examples/video.mp4
output: render/captioned.mp4
steps:
  - op: trim
    start: 1
    end: 5
  - op: caption
    style: snapchat
    text: Wow that actually works 😂
```

`caption` draws over the media, and long text shrinks to fit. `panel` adds space beside the media (`side: top|bottom|left|right`) and grows to fit its text. Use one `captions` step with `items` for several timed captions.

| `style` | Look | Use with |
| --- | --- | --- |
| `snapchat` | Translucent full-width bar | `caption` |
| `tiktok` | White rounded box behind each line | `caption` |
| `classic` | Big outlined meme text; set `at: top` or `bottom` | `caption` |
| `subtitle` | Small outlined text near the bottom | `caption` |
| `story` | Plain left-aligned text; set `background` | `panel` |
| `outlined` | Bold outlined dialogue; set `color` or color tags | `panel` |

Override any style field on the step:

- `font`: a name from `uv run .github/scripts/fonts.py`, with an optional weight such as `montserrat-extrabold`. Fonts download on first use. Installed Windows fonts and font file paths also work.
- `size`: pixels, or a share of the media's shorter side such as `"5%"`. Prefer the percentage.
- `at`: `top`, `center`, `bottom`, or a height from `0` (top) to `1` (bottom).
- `color`, `background`: quote them in YAML (`"#ff69b4"`), because `#` starts a comment.

Text supports `**bold**`, `*italic*`, `[color=#ff3333]word[/color]` and emoji. For several paragraphs use a YAML block (`text: |-`); each line break starts a new paragraph.

Read [compact-format.md](../../../docs/compact-format.md) for joining, stacking, quality settings, Stash markers, Hydrus searches or caching.

## Chat videos (`chat/v1`)

Start from `chat_imessage.yaml`, `chat_whatsapp.yaml`, `chat_snapchat.yaml` or `chat_snapchat_group.yaml` in `config/examples/`; `theme` picks the app. The video scrolls through an existing conversation.

- `from: me` is the phone's owner. Two or more other senders make it a group chat.
- `open: true` plays the media fullscreen. Give videos `start` and `end`, and images `show` (seconds).
- `backdrop: blur|black` fills the space around opened media, for the whole chat or one message.
- `day` adds a date label. `time` sets the WhatsApp or Snapchat time and carries over to later messages; in Snapchat a new time starts a new name block.
- For a snap with a caption bar, render it first with the `snapchat` caption style and use that output as `media`.
- `speed` changes reading and scrolling pace; `pause` overrides the rest on one message.

## Covers (`cover/v1`)

Start from `cover_front_back.yaml` in `config/examples/`. Prefer Stash as the source, then local files; Hydrus also works for any image or video.

- `group: stash:group:<id>` fills in the back text (synopsis) and performers. Only write `back.text` or `back.performers` to override them.
- `front.subject` from a video needs `steps` with `frame`, then `cutout`.
- `layer: behind-head` needs `front.head`, an oval in cover positions from `0` to `1`. Check it in the preview and adjust.
- `--publish` replaces the group's images in Stash. Use it only when the user asks for it.

`uv run .github/scripts/run_meme_job.py --schema chat` or `--schema cover` lists every field; `--schema` does the same for `meme/v1`.
