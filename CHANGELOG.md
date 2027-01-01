# Changelog

## 1.8.0

- **Delete rejected…** under the statuses: moves every rejected image to the trash, except favorites and
  images in a project. It shows how many go and how many stay before anything happens.
- **Models** in the sidebar: every model in your library with its count; click one to show only its
  images. "Model" is also a sort order.
- The **Projects** and **Models** lists fold away with a click on their heading.
- **Right-click menu** on images: view, favorite, status, add to project, send to Dreamweaver, GIMP,
  show in folder, copy image / prompt / path, copy or move to a folder, trash. Right-clicking outside the
  selection selects that image first; inside it, the menu works on all selected images.

## 1.7.0

- **Send to Dreamweaver:** a button in the image panel and the viewer sends the image (or all selected
  images) to NAI Dreamweaver Studio, which imports it straight into its history. If Dreamweaver isn't
  open yet, the images arrive as soon as it is. New Atelier Link route `outbox`.

## 1.6.0

- **AI Atelier for Android.** The same library, search, sorting, projects and notes, in an Android app
  (Android 8 or newer). On first start it asks for access to your files and adds Pictures, Download
  and DCIM. Tap an image to view it, long-press to select several, ☰ opens filters, projects and
  folders. Share and "Open in…" replace GIMP and Show in folder; deleting moves files to an
  "AI Atelier Trash" folder. Comix Assembly on the same phone can use the library and the shared notes.
- Narrow windows get the same drawer layout on the desktop.

## 1.5.0

- **Image picker for notes:** 🖼 Image… (`Ctrl+Shift+P`) opens your library in a pop-up, starting with
  the note's project, with project, status, favorite and search filters and a size slider. Click to
  insert an image, Ctrl+click or Shift+click to insert several.
- **Notes shared with Comix Assembly:** a comic shows and edits the notes of its AI Atelier project.
  New Atelier Link routes for notes, `notes_sig` in `info`, and image lookup by file path.
- Images from other apps (such as `comix:` images) show as a labelled chip instead of a broken image.
- The conflict banner now names either companion app.
- **New icon:** teal-green, after Dreamweaver's Deep Sea theme.

## 1.4.0

- **Desktop app with its own window** (Electron) for Linux and, new, **Windows**. Python is bundled, so
  nothing else needs to be installed. The task bar shows AI Atelier's icon instead of the browser's.
  Windows gets an installer and a portable `.exe`.
- **Fixed:** after the computer slept, the server could stop itself and the window only showed
  "unable to fetch" errors until a restart. The idle check now uses a clock that pauses during sleep and
  treats every jump as a wake-up. The desktop app also starts the server again whenever it isn't
  answering.
- **Atelier Link** ([docs/LINK.md](docs/LINK.md)) for companion apps:
  - NAI Dreamweaver Studio sets a status, favorite and projects when you download an image.
  - Comix Assembly looks up images by project and status for its panels.
  - Tags can also travel inside a PNG and are applied when the file is first indexed.
- Projects have a stable id (uuid) for the companion apps, so renaming a project doesn't break the link.

## 1.3.1

- Show in folder on KDE reuses your open Dolphin window (a new tab, or the tab that already shows the
  folder) instead of opening a new window each time, selects the file, and brings Dolphin to the front,
  also on Wayland.
- Notes saved twice in quick succession on Windows now always count as changed for Posting Organizer.

## 1.3.0

- **Open in GIMP** button and `G` shortcut (finds GIMP, GIMP 3, or the Flatpak version; `--gimp` to override).
- **Copy image** button and `Ctrl+C` shortcut: copies the picture itself, ready to paste.
- Notes can be edited from Posting Organizer as well. Changes made there appear here live, and if both
  apps save the same note at once, a banner asks which version to keep instead of losing one.

## 1.2.1 — first public release

- Gallery for very large folders: SQLite index, cached WebP thumbnails, virtualised grid.
- Live folder watching. New images appear about a second after they are saved.
- Full NovelAI metadata, including V4+ character prompts, positions, per-character undesired content
  and the hidden alpha-channel copy of the metadata. Also reads A1111/Forge, ComfyUI and InvokeAI images.
- Favorites and statuses (Candidate, Final · pre-upscale, Final · upscaled, Rejected), one key each,
  for single images or bulk selections.
- Projects with a main project that new images are added to automatically, plus archiving.
- Project notes with an Obsidian-style live preview (CodeMirror 6).
- Tags follow files that are moved or renamed.
- Import of Breadboard favorites and tags.
- Linux AppImage with desktop integration (menu entry, task bar icon, KDE window rule).
- Show in folder selects the file (Dolphin, Nautilus, Nemo, Caja, Explorer, Finder and others).
