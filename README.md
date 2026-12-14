# capcut-api

**An open editing engine that lets scripts and AI agents edit real video-editor projects, safely. It starts with CapCut.**

[Português](README.pt-BR.md) · English

> Status: early (v0.1). Works on CapCut 9.9.0 for macOS. It is already used to make real client videos. Command and field names are in Portuguese for now (see the [glossary](#portuguese-glossary)).

---

## The problem

Video editors keep the edit locked inside the app. To cut a clip, add captions or balance the music, someone has to sit in front of the timeline and click. AI agents can write code, but they can't hand a human editor a project they can keep working on.

The usual workaround is to render a finished MP4 with ffmpeg or a template engine. That throws away what the editor needs most: **a project they can still open, adjust and approve in their own tool.**

## What capcut-api does

It reads and writes the CapCut project file (`draft_info.json`) directly, without opening the app. A script or an agent describes the edit as a **plan**, a JSON list of operations. The engine checks the plan, applies it and saves a normal CapCut project. The editor opens it in CapCut and keeps working as if they had made it themselves.

```text
raw footage ──► speech detection + transcription ──► JSON plan (made by a person or an agent)
                                                          │
                                                          ▼
                       capcut.py aplicar  ──►  checks · backup · atomic write
                                                          │
                                                          ▼
          CapCut project, opened and approved by a human  ──►  preview / final export (ffmpeg)
```

### What it can do today

- **Projects:** create an empty project (9:16, 16:9, 1:1, 4:5), duplicate one, list them, show the timeline as JSON.
- **Cutting:** insert, cut a time range and close the gap, split, trim, remove, reorder clips.
- **Framing:** zoom and position for each clip.
- **Captions from speech:** local transcription with Whisper (MLX), words grouped into short lines, a glossary of proper nouns, fixes for a single video, caption height per section.
- **Music and sound:** background music set automatically to a chosen loudness (LU) below the voice, measured in LUFS. Fades and sound effects.
- **Layers:** motion graphics and b-roll above the main track, muted by default.
- **Color:** a `.cube` LUT on clips, or on an adjustment layer.
- **Checking without opening the app:** `ouvir` transcribes the video as it is now cut, so you can see if a cut swallowed a word. `previa` renders a quick MP4.
- **Final export:** 1080p, 15 Mbps, through ffmpeg. It was checked against a real CapCut export of the same reel: color and loudness matched.

### Built for agents

The design assumes that an AI agent, not only a person, will be running the commands:

| Guarantee | How |
|---|---|
| **Never edits a project that is open** | If CapCut has the project open (a `.locked` file and the app is running), every write is refused. |
| **All or nothing** | The whole plan is checked before anything is written (unknown operations, wrong fields, overlaps, media past its end). If one step fails, nothing is saved. |
| **Always reversible** | Every save keeps the previous state in `backups/`. `restaurar` puts it back. |
| **Dry run** | `aplicar --simular` runs the plan and reports the result without writing. |
| **No race with the app** | If the file changed while the plan was running, the save stops. Files are written to a temporary file first, then renamed. |
| **No silent side effects** | When a cut also moves text or audio on other tracks, it shows up in `avisos` (warnings). |
| **Frame accurate** | Every time value snaps to a frame of the project. |
| **Discoverable** | `operacoes` lists every operation with its fields and description, so an agent can find out the API by itself. |
| **Honest about its limits** | The exporter refuses projects with CapCut effects, transitions, keyframes or filters it can't draw, instead of producing a wrong video. |

---

## Requirements

- macOS on Apple Silicon (transcription uses MLX)
- CapCut desktop **9.9.0** (other versions trigger a warning)
- Python 3.12 and ffmpeg from Homebrew (`/opt/homebrew/bin`)
- For transcription, captions, preview and export: a `.venv` with `mlx-whisper` and Pillow, and the `mlx-community/whisper-large-v3-turbo` model downloaded

```bash
brew install python@3.12 ffmpeg
git clone https://github.com/BrunnoMatias/capcut-api.git
cd capcut-api
python3.12 -m venv .venv
.venv/bin/pip install --no-deps mlx-whisper
.venv/bin/pip install mlx numpy scipy numba tiktoken huggingface_hub more-itertools tqdm pillow
```

The transcription runs offline (`HF_HUB_OFFLINE=1`). Download the model once beforehand:

```bash
.venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('mlx-community/whisper-large-v3-turbo')"
```

Optional environment variables:

| Variable | Default |
|---|---|
| `CAPCUT_RAIZ` | `~/Movies/CapCut/User Data/Projects/com.lveditor.draft` |
| `CAPCUT_BACKUPS` | `backups/` inside the repo |

## Usage

```text
./capcut.py status                         CapCut version, projects, which are open
./capcut.py operacoes                      every operation a plan can use
./capcut.py falas raw.mp4                  speech segments in the raw footage
./capcut.py transcrever raw.mp4            text with the time of each word
./capcut.py novo "Name" --formato 9:16     empty project
./capcut.py copiar "Name" "Name - test"    duplicate, leaving the original untouched
./capcut.py ver "Name"                     timeline as JSON
./capcut.py aplicar "Name" plan.json       run the plan (--simular writes nothing; "-" reads stdin)
./capcut.py ouvir "Name"                   transcribe the video as it is now cut
./capcut.py previa "Name" out.mp4          preview MP4, without opening CapCut
./capcut.py exportar "Name" out.mp4        final export in 1080p, 15 Mbps
./capcut.py backups "Name"                 list backups
./capcut.py restaurar "Name" [backup]      go back to a backup (the latest by default)
```

Output is JSON, so other programs can read it.

### A plan

Times are in seconds or `"mm:ss"`. A clip (`trecho`) is its number on the main track, starting at 1, or the start of its id.

```json
[
  {"op": "inserir", "arquivo": "/Volumes/SSD/take1.mp4", "entrada": 2, "saida": 14.5},
  {"op": "cortar", "de": 4, "ate": 5.2},
  {"op": "zoom", "trecho": 2, "escala": 1.15},
  {"op": "camada", "arquivo": "/path/motion-01.mov", "de": "0:03.2"},
  {"op": "legendar", "trocas": {"open ai": "OpenAI"}},
  {"op": "trilha", "arquivo": "/path/music.mp3", "abaixo_da_voz": 15},
  {"op": "lut", "arquivo": "~/Movies/CapCut/User Data/Resources/Lut/Warm/Warm.cube", "intensidade": 0.8}
]
```

Order matters: each operation sees the result of the one before it. `cortar` closes the gap, so when you make several cuts, go from the end to the start.

### Operations

| Operation | What it does |
|---|---|
| `inserir` | Put a file on the main track, from `entrada` to `saida` of the source |
| `remover` | Take a clip out and close the gap |
| `dividir` | Split the clip at time `em` |
| `cortar` | Remove everything between `de` and `ate` and close the gap |
| `aparar` | Change a clip's in or out point |
| `mover` | Move a clip to another position |
| `zoom` | Scale and position (x and y from -1 to 1) |
| `volume` | Volume in dB, or mute |
| `camada` / `limpar_camadas` | Video or image above the main track (motion, b-roll) |
| `som` / `limpar_sons` | Sound effect at a given time |
| `legenda` / `limpar_legendas` | One caption, in the style from `estilo.json` |
| `legendar` | Redo every caption from the speech in the cut video |
| `trilha` | Background music, level computed from the voice |
| `lut` / `limpar_lut` | LUT on clips |
| `camada_ajuste` | Adjustment layer with a LUT, below the motion layers |

`./capcut.py operacoes` prints the exact fields of each one.

### Settings files

- `estilo.json`: caption font, size, color, outline, position and width.
- `glossario.json`: names that transcription must spell correctly, and global fixes (`"open ai" → "OpenAI"`). The file in the repo is an example. Put your own in `glossario.local.json` (ignored by Git): when it exists, it is used instead.

## Tests

```bash
python3.12 -m unittest discover -s testes
```

41 tests. They run in a temporary folder and never touch your real projects.

## What it does not do yet

- CapCut effects, transitions, animated captions and masks.
- Splitting a clip that has keyframes or a speed change (refused, so the project isn't damaged).
- Projects with more than one timeline (`Timelines/` folder).
- Previews of long 4K timelines: ffmpeg opens every clip at once and can fail.
- Windows, and CapCut versions other than 9.9.0.

---

## Where it's going: one engine, many editors

CapCut is the first target because it's the editor most short-form creators use, and its project is plain JSON. The core idea isn't tied to CapCut, though: **a timeline model, a set of safe operations, and adapters that read and write each editor's own format.**

```text
                 ┌──────────────────────────────┐
  agents ──►     │  JSON plan  ·  safe ops      │   checks · backups · locks
  scripts ──►    │  neutral timeline model      │   transcription · loudness
                 └──────────────┬───────────────┘
        ┌──────────────┬────────┴──────┬───────────────┬──────────────┐
     CapCut      DaVinci Resolve   Premiere Pro    Final Cut Pro    Kdenlive /
  (draft_info)   (scripting API)  (XML / FCPXML)     (FCPXML)      Shotcut (MLT)
```

Roadmap (planned, not built yet):

1. **Split the core from the CapCut adapter.** Today `capcut.py` does both. The goal is a neutral timeline model with operations that work on it, and CapCut as one adapter.
2. **English API**, with the Portuguese names kept as aliases.
3. **Tests that don't need a Mac** (format and operations on fixtures), with CI.
4. **[OpenTimelineIO](https://opentimelineio.readthedocs.io/) import and export**, to reach the editors it already supports.
5. **DaVinci Resolve adapter** through its official scripting API.
6. **An MCP server** so any agent (Codex, Claude, others) can use the operations as tools.
7. **Format tracking** for each new CapCut release, with fixtures and a list of checked versions.

## Why it matters

- **For editors:** the agent does the slow, repetitive work (cutting silences, captions, music level, b-roll placement). The human keeps the creative decisions and the final approval, in their own app.
- **For agents:** a safe and discoverable way to edit real projects, instead of producing an MP4 nobody can change.
- **For the ecosystem:** an open layer where safety comes first (locks, atomic writes, backups, dry runs), so editing a project file can be handed to an agent without risking someone's work.

## Contributing

The project is young and needs help with:

- Checking the format on other CapCut versions, and on Windows
- Turning the CapCut-specific logic into an adapter
- Fixtures and tests that run without CapCut installed
- Translating the API and messages into English

Open an issue describing what you want to change before sending a large PR.

## Portuguese glossary

| Portuguese | English |
|---|---|
| projeto | project |
| plano | plan |
| trecho | clip (segment on the main track) |
| trilho / trilha principal | track / main track |
| entrada / saída | in point / out point |
| de / até | from / to (timeline time) |
| camada | layer |
| legenda / legendar | caption / caption from speech |
| trilha (operation) | background music |
| aviso | warning |
| simular | dry run |
| restaurar | restore |

## Disclaimer

This is an independent project. It is not affiliated with, endorsed by or supported by CapCut or ByteDance. "CapCut" is a trademark of its owner. The tool edits project files on your own computer. Always work on a copy of important projects (`copiar`). A CapCut update can change the format.

## License

[MIT](LICENSE)

## Author

Brunno Matias, video editor and motion designer at Estúdio VIZTA.
