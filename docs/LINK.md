# Atelier Link

How companion apps work with AI Atelier's library: **NAI Dreamweaver Studio** tags the images you
download, **Comix Assembly** looks images up by project and status to put them into panels. Anything
else can use it the same way.

There are two parts. Tags can travel inside the image file, which works even when AI Atelier isn't
running. While AI Atelier runs, a small local API answers questions and takes tags directly.

## 1. Tags inside a PNG

A text chunk (`iTXt`, uncompressed) with the keyword **`AI Atelier`** holding JSON:

```json
{ "v": 1, "app": "NAI Dreamweaver Studio", "status": "upscaled", "fav": true,
  "projects": [ { "uuid": "764d9fc3-…", "name": "Comic One" }, { "name": "A new project" } ] }
```

| Field | Meaning |
|---|---|
| `status` | `none`, `candidate`, `pre` (Final · pre-upscale), `upscaled` (Final · upscaled) or `rejected`. Missing = unchanged. |
| `fav` | `true` marks it a favorite. Missing = unchanged. |
| `projects` | Projects to add the image to. Matched by `uuid` first, then by name (case doesn't matter). A name AI Atelier doesn't know yet becomes a new project. |

- AI Atelier applies the chunk **once**, when it first indexes the file. Later changes made in AI
  Atelier are never overwritten by a rescan.
- Put the chunk **before the image data** (right after `IHDR`). The scanner stops reading at the first
  `IDAT` when it has found text there, as NovelAI images always have.
- JPEG and WebP can't carry it; for those, use the API below.

## 2. The local API

### Finding AI Atelier

While it runs, AI Atelier writes `link.json` into its data folder and removes it when it stops:

| System | File |
|---|---|
| Linux | `~/.local/share/ai-atelier/link.json` (or `$XDG_DATA_HOME/ai-atelier/`) |
| Windows | `%APPDATA%\AI Atelier\link.json` |
| macOS | `~/Library/Application Support/AI Atelier/link.json` |

The `ATELIER_DATA` environment variable overrides the folder, for AI Atelier and for the companion apps.

```json
{ "app": "AI Atelier", "version": "1.5.0", "link": 1, "port": 8642,
  "url": "http://127.0.0.1:8642/", "token": "…", "pid": 12345 }
```

The file can only be read by your own user. The token changes every time AI Atelier starts. If a request
fails to connect, AI Atelier stopped without cleaning up: treat it as not running.

### Requests

Every request goes to `http://127.0.0.1:<port>/api/link/…` and carries the header
`X-Atelier-Token: <token>`. Without it the answer is `401`. Requests come from the companion app's
desktop process (Node, Python…), not from a web page.

| Request | Answer |
|---|---|
| `GET info` | `{app, version, link, statuses:[{code, key, label, color}], projects:[{id, uuid, name, color, archived, count}], folders:[paths], main_project, notes_sig}` |
| `GET images?project=&status=&fav=1&q=&sort=new&offset=0&limit=200` | `{total, offset, images:[{id, name, path, width, height, status, fav, mtime, projects:[ids]}]}`. `project`: a uuid, an id or `none`. `status`: keys separated by commas. `q`: AI Atelier's search syntax. `limit` is at most 2000. `path=<absolute path>` finds the image of one file. |
| `GET image/<id>` | Everything AI Atelier knows about one image, including the prompt. |
| `GET thumb/<id>` | The WebP thumbnail. |
| `GET file/<id>` | The original file. |
| `POST tag` `{paths:[…] or path, status, fav, projects:[{uuid?, name}], create:true}` | Tags files by path. An indexed file is tagged at once. A file in a library folder that isn't indexed yet is tagged as soon as the scanner finds it. Paths outside every library folder come back in `outside`. Answer: `{applied, pending, outside, projects}` |
| `POST projects/create` `{name, color?, uuid?}` | `{id, projects}` |
| `POST folders/add` `{path}` | Adds a folder to the library. Only do this when the user asked for it. |

### Project notes (1.5.0)

Notes belong to a project and are Markdown. AI Atelier's notes table is the only copy; Posting Organizer
and Comix Assembly read and write it live.

| Request | Answer |
|---|---|
| `GET notes?project=<uuid or id>&q=` | `{notes:[{id, title, excerpt, pinned, created, updated}]}`, pinned first, then newest. `404` for an unknown project. |
| `GET note/<id>` | `{id, project_id, project_uuid, title, body, pinned, created, updated}` |
| `POST notes/create` `{project, title, body, name?}` | The new note, as above. With `name`, an unknown project uuid creates the project (keeping the uuid). |
| `POST notes/update` `{id, title?, body?, pinned?, base_updated, force?}` | `{updated}`. If the note changed since `base_updated`, `409 {error:"conflict", note}` with the current note; `force:true` overwrites. |
| `POST notes/delete` `{id}` | `{ok:true}` |
| `GET notes/signature` | `{sig}`, the same value as `notes_sig` in `info`. It changes whenever any note is created, edited or deleted. |

`updated` is a timestamp in seconds with a fraction; send it back exactly as received. `note/<id>`,
`notes/update` and `notes/delete` answer `404` when the note was deleted in another app.

Images in notes use Markdown image syntax: `![alt](image:<id>)` for library images (fetch them with
`thumb/<id>` or `file/<id>`), `![alt](comix:<asset id>)` for images that only exist in a comic. AI Atelier
shows images it can't load as their alt text.

### On Android (1.6.0)

AI Atelier for Android runs the same server inside the app, and companion apps reach it through a
content provider, `content://io.github.mithraldream22.aiatelier.link`. Going through the provider
starts AI Atelier if Android stopped it, and keeps it awake for the call. Only listed apps get in
(checked by the caller's package): today Comix Assembly (`io.github.mithraldream22.comixassembly`).

| Call | Answer (a Bundle) |
|---|---|
| `call("request", null, {method, route, body})` | `{status: int, body: String}`: the JSON answer of `/api/link/<route>`. `body` is the JSON request body for POST. |
| `call("link", null, null)` | `{json}`: what `link.json` holds on the desktop (port, token…). |
| `openInputStream(content://…link/thumb/<id>)` or `…/file/<id>` | The thumbnail (JPEG on Android) or the original file. Use this for image bytes; a Bundle can't hold large files. |

On a failure the Bundle has `status: 503` and `error`, e.g. when AI Atelier hasn't been given access
to files yet. The companion app needs
`<queries><package android:name="io.github.mithraldream22.aiatelier" /></queries>` in its manifest
(Android 11+ hides other apps' providers otherwise).

### Send to a companion app (1.7.0)

AI Atelier's **Send to Dreamweaver** button puts images into an outbox for that app. The app picks them
up by asking every couple of seconds while it runs; images wait until it does.

| Request | Answer |
|---|---|
| `GET outbox?app=dreamweaver` | `{images:[{id, name, path}]}`, then the outbox is empty. Fetch each with `file/<id>`. |

AI Atelier shows "sent" when the app asked within the last 8 seconds, otherwise it says the images will
arrive once the app is open.
