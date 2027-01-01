<p align="center">
  <img src="static/icon.svg" width="96" height="96" alt="AI Atelier icon">
</p>

<h1 align="center">AI Atelier</h1>

<p align="center">
  A fast, local workspace for browsing, searching and sorting AI-generated images,<br>
  with first-class support for <b>NovelAI</b> metadata.
</p>

<p align="center">
  <a href="../../releases/latest"><b>Download</b></a> ·
  <a href="#installation">Installation</a> ·
  <a href="#using-ai-atelier">Guide</a> ·
  <a href="#search-syntax">Search syntax</a> ·
  <a href="#keyboard-shortcuts">Shortcuts</a>
</p>

![AI Atelier gallery with the info panel showing a NovelAI image's base prompt and three character prompts](docs/screenshots/gallery.png)

AI Atelier is inspired by [Breadboard](https://github.com/cocktailpeanut/breadboard), which is no longer
maintained. It's built for large folders: tens of thousands of images open instantly and are searchable
by their prompts. You can sort images through a candidate → final → upscaled workflow, group them into
projects, and keep notes for each project.

Everything runs on your own computer. Your images are never uploaded or modified.

## Mission

AI Atelier is free and open-source software, built on the work of others. This is how we see that.

### Not theft

Everything changed or written here goes back to the public under FOSS licenses, the same way it reached us. AI Atelier is published under the most permissive license its components allow.

### Not plagiarism

Credit belongs to the people whose work this stands on. Every project AI Atelier builds on is listed below with its authors, its license and, where one exists, a way to support it. We take no glory for ourselves.

### Why bother

FOSS has had an ergonomics problem for decades: the code underneath is solid, but the interfaces on top often don't respect the user's time or intelligence. Gardiner Bryant puts it well in [Hammers Without Handles](https://gardinerbryant.com/hammers-without-handles-linux-ux-sucks/). Free software can compete with the best proprietary apps once its interfaces are designed with purpose, instead of resembling the controls of a German WW1 nuclear submarine. AI Atelier is that attempt for keeping a large library of AI images in order.

### Credits

| Project | Author(s) | License | Support / donate |
|---|---|---|---|
| [Breadboard](https://github.com/cocktailpeanut/breadboard) — the idea, and the favorites import | cocktailpeanut | MIT | [GitHub](https://github.com/cocktailpeanut) |
| [Python](https://www.python.org) — bundled with the desktop app | Python Software Foundation | PSF License | [Donate](https://www.python.org/psf/donations/) |
| [Pillow](https://python-pillow.org) — thumbnails and image reading | Jeffrey A. Clark and contributors | MIT-CMU | [Tidelift / Open Collective](https://opencollective.com/pillow) |
| [watchdog](https://github.com/gorakhargosh/watchdog) — live folder watching | Yesudeep Mangalapilly, Mickaël Schoentgen and contributors | Apache-2.0 | [GitHub Sponsors](https://github.com/sponsors/BoboTiG) |
| [Send2Trash](https://github.com/arsenetar/send2trash) — moving files to the trash | Andrew Senetar, Virgil Dupras and contributors | BSD-3-Clause | — |
| [CodeMirror 6](https://codemirror.net) and Lezer — the notes editor | Marijn Haverbeke and contributors | MIT | [Support CodeMirror](https://codemirror.net/#support) |
| [Electron](https://www.electronjs.org) and [electron-builder](https://www.electron.build) — the desktop app window and installers | OpenJS Foundation and contributors; electron-builder contributors | MIT | [OpenJS Foundation](https://openjsf.org) |
| [python-build-standalone](https://github.com/astral-sh/python-build-standalone) and [uv](https://docs.astral.sh/uv/) — the relocatable Python inside the app | Gregory Szorc, Astral and contributors | MPL-2.0 / MIT, Apache-2.0 | [GitHub](https://github.com/astral-sh) |

AI Atelier's own source code is MIT.

## Features

- **Fast with huge folders.** Tested with 40,000 images: the first index took about 20 seconds, and
  searches return in milliseconds. Only on-screen thumbnails are loaded, and they are cached.
- **Live folders.** New images show up about a second after they are saved.
- **Complete NovelAI metadata**, from V1 to V4.5 and newer:
  - base prompt and undesired content;
  - **character prompts** with each character's **position** and its own undesired content;
  - seed, steps, guidance, sampler, vibe transfer and character reference.
  - It also reads NovelAI's hidden copy of the metadata in the image pixels, so images whose metadata was
    stripped (for example by Discord) still work.
  - Automatic1111/Forge, ComfyUI and InvokeAI images are read too.
- **A sorting workflow:** favorite (`F`), plus a status: Candidate (`1`), Final · pre-upscale (`2`),
  Final · upscaled (`3`) or Rejected (`4`). Every action works on one image or thousands at once.
- **Projects:** group images any way you like. An image can be in several projects.
  - Set a **main project** and every newly generated image is added to it automatically.
  - **Archive** finished projects to hide them from your lists without hiding their images.
- **Project notes** with an Obsidian-style live preview: Markdown is formatted as you type.
  Notes can hold checklists, prompt blocks and images from your library.
- **Moving or renaming files is fine.** Favorites, statuses and projects follow the file.
- **Imports your Breadboard favorites.**
- **Works with its companion apps** ([Atelier Link](docs/LINK.md)):
  - **NAI Dreamweaver Studio** asks for a status and projects when you download an image, and the image
    arrives in AI Atelier already sorted.
  - **Comix Assembly** looks up images by project and status and puts them straight into comic panels.

## Installation

### Linux: AppImage

1. Download `AI-Atelier-<version>-x86_64.AppImage` from the [latest release](../../releases/latest).
2. Make it executable and start it:
   ```sh
   chmod +x AI-Atelier-*-x86_64.AppImage
   ./AI-Atelier-*-x86_64.AppImage
   ```
   You can also tick "Allow executing file as program" in your file manager's properties and double-click it.

Python is bundled; nothing else needs to be installed.

### Windows

Download from the [latest release](../../releases/latest) and run one of these:
- `AI-Atelier-Setup-<version>.exe` installs it with a Start menu entry. No administrator rights are needed.
- `AI-Atelier-<version>-portable.exe` runs without installing.

Python is bundled here too. The installer isn't code-signed, so Windows may show *"Windows protected
your PC"*. Click **More info → Run anyway**.

**Faster first index:** Windows Defender scans every file the first time AI Atelier reads it. With a
very large library, adding AI Atelier's data folder (`%APPDATA%\AI Atelier`) to Defender's exclusions
makes the first index and the thumbnails noticeably quicker.

### macOS, or from source

You need Python 3.9 or newer. Then run:

```sh
git clone <this repository's URL> ai-atelier
cd ai-atelier
bash start.sh          # Windows: start.bat
```

From source, AI Atelier opens in Chrome, Edge, Chromium, Brave or Vivaldi as an app window if one is
installed, otherwise in your default browser.

### The app window

The desktop app runs a small library server on your computer and shows it in its own window.
- The server only accepts connections from your own computer (<http://127.0.0.1:8642>).
- It starts and stops with the window. If it ever stops unexpectedly, or the computer wakes from sleep
  and it doesn't answer, the app starts it again by itself.
- **Quit AI Atelier** at the bottom of the sidebar, or closing the window, stops both.

**Linux desktop integration.** AI Atelier adds itself to your application menu with its icon, so your
task bar shows its own icon.
- On KDE Plasma it also adds a window rule called *"AI Atelier: use its own icon in the task bar"*.
- To skip this, start with `--no-desktop-entry`. To remove it, run once with `--remove-desktop-entry`.

## Using AI Atelier

### Adding your images

Click **+** next to *Folders* in the sidebar and choose the folder where your images are saved.
- Sub-folders are included, and you can add several folders.
- Supported formats: PNG, JPEG and WebP.
- The first scan reads only each file's metadata, not the pixels, so it's quick. Thumbnails are made in
  the background, starting with the ones on screen.

### Browsing

- **Click** an image to see its prompts and settings in the right-hand info panel. In the panel:
  - click any prompt tag to add it to the search; Alt- or Shift-click to exclude it;
  - click a seed, model or sampler to filter by it.
- **Double-click** an image or press **Enter** for the large viewer. Use ← / → or the mouse wheel to flip
  through images, and **Z** for 100% zoom.
- The **sidebar filters combine**: for example *Favorites only* + *Candidate* + a project + a folder.
  Untick *Include subfolders* to see only one folder level.
- **Sort** by newest, oldest, name, folder, recently sorted, largest (handy for spotting upscales),
  seed or random.

### Sorting images

| Key | Action |
|---|---|
| `F` | Favorite |
| `1` | Candidate |
| `2` | Final · pre-upscale |
| `3` | Final · upscaled |
| `4` | Rejected |
| `0` | Clear the status |

Pressing a status key again clears it. In the viewer, turn on **Auto-advance** (`A`) and it jumps to the
next image after each tag, which is the quickest way to go through a fresh batch.

To sort many images at once, select them in one of these ways, then press a key or use the buttons in the
panel:
- **Shift-click** selects a range;
- **Ctrl-click** adds or removes single images;
- **Ctrl+A** selects everything in the current view (for example, all search results).

![Eight selected images with the bulk actions panel](docs/screenshots/bulk.png)

### Cleaning up, models and the right-click menu

- **Delete rejected…** (under the statuses) moves every rejected image to the trash, except favorites and
  images that are in a project. You see how many go and how many stay before confirming.
- **Models** in the sidebar lists every model in your library; click one to see only its images. You can
  also sort by model. Click the **Projects** or **Models** heading to fold that list away.
- **Right-click** an image for a menu with everything you can do to it: view, favorite, status, project,
  Dreamweaver, GIMP, show in folder, copy image / prompt / path, copy or move to a folder, and trash. With
  several images selected, the menu works on all of them.

### Projects

- **Add images to a project:** select images and press **P**. Type to find a project, press Enter to add or
  remove the images, or type a new name to create a project. **Ctrl+A** then **P** puts a whole search
  result into a project.
- **Open a project** by clicking it in the sidebar. The project page shows how many images have each
  status, and has **Images** and **Notes** tabs.

**Main project.** Click the **"No main project"** pill above the gallery (or ☆ next to a project) to choose
a main project. While one is set:
- the pill reads **"New images → *Project*"** in the project's colour;
- a coloured line runs along the top of the gallery;
- every **new** image that appears in your folders is added to that project.

Images already in your library are never touched. Click ✕ on the pill to stop. AI Atelier always starts
with no main project.

**Archiving.** Use **⋯ → Archive** on a finished project. It disappears from the project list and the
pickers, but its images, their tags and its notes stay as they are. Archived projects are listed under
*Archived* at the bottom of the project list.

### Android

AI Atelier for Android runs the same library as the desktop app. Get the APK from the
[Android build](../../actions/workflows/android.yml) (newest run, **Artifacts**), unzip it and open the
`.apk` on your phone. On first start, allow access to all files: AI Atelier needs it to read the image
folders you add. It starts with Pictures, Download and DCIM; add others with **+** under Folders.

- Tap an image to view it; long-press to select several, then tap more to add them.
- ☰ (top left) opens statuses, projects and folders; **Info** shows the details panel.
- **Share** and **Open in…** hand an image to other apps; the back gesture closes whatever is open.
- Deleting moves files to an `AI Atelier Trash` folder in your phone's storage.
- Updates install over the previous version and keep your library. The library lives inside the app,
  so uninstalling the app removes your tags, projects and notes (not your images).

### Notes

![Project notes in live preview, with a checklist, a quote, embedded images and a prompt block](docs/screenshots/notes.png)

Each project has a **Notes** tab for planning scenes, drafting prompts, keeping character sheets or
tracking to-dos. Notes save automatically, and you can pin and search them.

- **Live preview** (the default) formats Markdown as you type; the syntax only shows on the line you are
  editing. *Source*, *Split* and *Reading* modes are also available.
- **Markdown:** `# headings`, `**bold**`, `*italic*`, `~~strike~~`, `==highlight==`, lists,
  `- [ ] checklists` (click the boxes), `> quotes`, code blocks with a copy button, and links (Ctrl+click
  to open). Lists continue when you press Enter.
- **🖼 Image…** (`Ctrl+Shift+P`) opens a picker with your library, starting with this project's images.
  Filter by project, status, favorites or search, and click an image to insert it. Ctrl+click (or
  Shift+click for a range) chooses several, then **Insert**.
- **＋ Selected images** inserts the images you selected in the Images tab as thumbnails.
- **＋ Prompt** inserts the selected image's full prompt, character prompts and settings as a copyable
  block.

Notes are shared with **Posting Organizer**, the companion app for planning posts, and with **Comix
Assembly**, where a comic shows the notes of the AI Atelier project it's linked to. All apps edit the same
notes, and changes made in one appear in the other within a couple of seconds. If both apps change the
same note at the same moment, a banner asks which version to keep instead of overwriting either.
Images that only exist in a comic show here as a small labelled chip.

### Files

With images selected, the info panel offers *Copy to folder…*, *Move to folder…* and *Move to trash…*. Moving
to the trash asks first and is recoverable. **Show in folder** opens your file manager with the image
selected.

- **Send to Dreamweaver** imports the image (or all selected images) into NAI Dreamweaver Studio's history, with its settings, ready for Re-use, Img2Img or the canvas. If Dreamweaver isn't open, the images arrive as soon as it is (Dreamweaver 1.19.0 or newer).
- **GIMP** (`G`) opens the image in GIMP. AI Atelier finds GIMP on its own, including the Flatpak version.
  If yours is somewhere unusual, start AI Atelier with `--gimp "<command>"`.
- **Copy image** (`Ctrl+C`) puts the picture itself on the clipboard, ready to paste into GIMP, a chat or
  an upload box. Images that aren't PNG are converted to PNG on the way.

### Coming from Breadboard

Add the folders you used in Breadboard, then click **Import favorites from Breadboard…** at the bottom of
the sidebar.
- Breadboard's *favorite* tag becomes a favorite, and its other tags become projects.
- Each image is read once to match it, so this can take a few minutes on a large library.

## Search syntax

Separate terms with **commas**. Every term must match. Matching ignores case, and `_` counts as a space.

| Example | Finds images where… |
|---|---|
| `blue hair, smile` | both appear in the base prompt or any character prompt |
| `-nsfw` | the term does **not** appear |
| `char:maid outfit` | the term is in a character prompt |
| `base:hallway` | the term is in the base prompt |
| `neg:lowres` | the term is in the undesired content |
| `all:watercolor` | the term is anywhere, including the file path |
| `file:2026-06` | the term is in the file path or name |
| `model:v4.5` · `sampler:euler` · `source:novelai` | the model, sampler or generator matches |
| `seed:3388330900` · `steps:>20` · `scale:<=5` | numbers match (`=`, `>`, `<`, `>=`, `<=`) |
| `width:832` · `height:>=2000` · `nchars:3` | size or number of characters matches |
| `"a, b"` | quotes keep a comma inside one term |

Prompt weights don't get in the way: `1.5::traditional media::` and `{{traditional media}}` are both found
by `traditional media`. Prefixes that aren't search fields, like `artist:name`, are searched as normal prompt
text.

## Keyboard shortcuts

| Key | Action |
|---|---|
| ← ↑ → ↓ · PgUp/PgDn · Home/End | Move (hold Shift to extend the selection) |
| Enter / Space | Open or close the viewer |
| F · 1 · 2 · 3 · 4 · 0 | Favorite · statuses · clear status |
| P | Add to / remove from projects |
| G | Open in GIMP |
| Ctrl+C | Copy the image to the clipboard |
| Ctrl+A | Select everything in the view |
| Esc | Close the viewer, then clear the selection |
| / or Ctrl+F | Search |
| R | Refresh and check folders for new images |
| I | Show or hide the info panel |
| A | Auto-advance in the viewer |
| Z | 100% zoom in the viewer |
| Del | Move to the trash (asks first) |
| Ctrl+B · Ctrl+I · Ctrl+K · Ctrl+S | Bold · italic · link · save (in notes) |

## Command-line options

Add these after the AppImage, the Windows `.exe`, `start.bat` or `bash start.sh`. `--browser` and `--remove-desktop-entry` only apply when running from source.

| Option | Effect |
|---|---|
| `--port 8700` | Use another port (default 8642) |
| `--browser tab` | Open a normal browser tab instead of an app window (`app`, `tab` or `none`) |
| `--data-dir PATH` | Keep the index, notes and thumbnails somewhere else. Companion apps look in the default folder; to move it for every app, set the `ATELIER_DATA` environment variable instead |
| `--thumb-size 512` | Sharper thumbnails (the cache gets bigger) |
| `--watch 120` | Full rescan interval in seconds; live watching handles everything in between |
| `--add PATH` | Add a folder to the library on start |
| `--gimp "flatpak run org.gimp.GIMP"` | The command that starts GIMP, if it isn't found automatically |
| `--no-desktop-entry` | Linux: don't add the menu entry, icon or KDE window rule |
| `--remove-desktop-entry` | Linux: remove them, then exit |

## Where your data lives

AI Atelier never changes your image files. Its index, tags, projects, notes and thumbnail cache are kept in:

| System | Folder |
|---|---|
| Windows | `%APPDATA%\AI Atelier` |
| macOS | `~/Library/Application Support/AI Atelier` |
| Linux | `~/.local/share/ai-atelier` |

While AI Atelier runs, the same folder holds `link.json`: how its companion apps find it
([Atelier Link](docs/LINK.md)). The desktop app keeps its window size and a log (`atelier-desktop.log`)
in `~/.config/AI Atelier` (Windows: `%APPDATA%\AI Atelier` as well).

The thumbnail cache takes about 20–25 KB per image, and the `thumbs384` folder can be deleted at any time.
To back up your sorting and notes, copy `library.db`.

## Troubleshooting

- **"Python was not found" on Windows:** reinstall Python with *Add python.exe to PATH* ticked. If that
  doesn't help, turn off the `python.exe` *App execution aliases* in Windows Settings.
- **"Could not listen on port 8642":** another program uses the port. Start with `--port 8643`.
- **An old version keeps opening:** a newer AI Atelier stops an older running version automatically. If
  something still looks outdated, use *Quit AI Atelier* and start again.
- **Show in folder on KDE:** the file opens in your existing Dolphin window, in a new tab or in the tab
  already showing that folder, and Dolphin is brought to the front. If Dolphin opens the folder but
  doesn't select the file, update Dolphin: older versions sometimes lost the selection when reusing a
  window.
- **The task bar shows the browser's icon on Linux:** start AI Atelier from a terminal. The `app window:`
  line it prints names the browser being used; include it when you report the problem.

## Development

```sh
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt pytest
python -m atelier --browser tab                   # run from source
python -m pytest                                  # run the tests
```

| Path | Contents |
|---|---|
| `atelier/` | Python backend: metadata parsers, SQLite index, scanner, folder watcher, thumbnails, HTTP API |
| `static/` | The interface: plain HTML, CSS and JavaScript, no build step |
| `static/vendor/note-editor.js` | The bundled CodeMirror 6 notes editor. Its source is in `packaging/editor/`; rebuild with `npm install && npm run build` there |
| `desktop/` | The desktop app (Electron): starts the bundled Python server and shows the window |
| `packaging/` | `bundle_python.sh` (the Python inside the desktop app), the older Python-only AppImage build, icons |
| `docs/LINK.md` | Atelier Link: how companion apps tag images and look them up |
| `tests/` | pytest suite |

**Building the desktop app:** you need [uv](https://docs.astral.sh/uv/), Node.js and an internet connection.

```sh
bash packaging/bundle_python.sh     # a private Python with the dependencies, in build/runtime/python
npm ci
npm run dist                        # Linux AppImage in dist/
npm run dist:win                    # Windows installer + portable .exe (on Windows)
```

`npm start` runs the window around your source checkout. It uses `python3` from your PATH, or the
`ATELIER_PYTHON` environment variable.

**Releases:** publishing a release on GitHub (or pushing a tag like `v1.4.0`) makes GitHub Actions build
the Linux AppImage and the Windows installer and portable `.exe`, and attach them to the release. Every
push and pull request runs the tests on Linux, Windows and macOS.

## License and credits

AI Atelier is released under the [MIT License](LICENSE). Its credits are listed under [Mission](#mission).

- The notes editor bundles [CodeMirror 6](https://codemirror.net/) and Lezer (MIT, © Marijn Haverbeke and
  others); see `static/vendor/note-editor.LICENSE.txt`.
- Inspired by [Breadboard](https://github.com/cocktailpeanut/breadboard) by cocktailpeanut.
- AI Atelier is an independent project and is not affiliated with or endorsed by NovelAI (Anlatan), or the
  makers of any other tool it reads metadata from.
