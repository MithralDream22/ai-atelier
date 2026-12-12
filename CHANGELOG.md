# Changelog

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
