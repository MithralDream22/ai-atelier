"""Indexing, searching, tagging, move tracking and main-project auto-assignment."""
import os
import shutil

import pytest

from conftest import novelai_comment, save_novelai_png


def ids_for(app, **q):
    q = {k: str(v) for k, v in q.items()}
    return app.list_images(q)["ids"]


def test_scan_and_search(lib):
    save_novelai_png(lib.folder / "one.png", novelai_comment(seed=1))
    save_novelai_png(lib.folder / "two.png", novelai_comment(seed=2, chars=[], base="1boy, forest"))
    (lib.folder / "sub").mkdir()
    save_novelai_png(lib.folder / "sub" / "three.png", novelai_comment(seed=3))
    lib.scanner.add_folder(str(lib.folder))
    assert lib.scanner.wait_until_idle()

    assert len(ids_for(lib.app)) == 3
    assert len(ids_for(lib.app, q="char:blue hair")) == 2
    assert len(ids_for(lib.app, q="forest")) == 1
    assert len(ids_for(lib.app, q="-forest")) == 2
    assert len(ids_for(lib.app, q="seed:3")) == 1
    assert len(ids_for(lib.app, q="nchars:2")) == 2
    assert len(ids_for(lib.app, dir=str(lib.folder / "sub"))) == 1
    assert len(ids_for(lib.app, dir=str(lib.folder), recursive=0)) == 2


def test_tags_survive_move_and_rename(lib):
    src = save_novelai_png(lib.folder / "keep.png", novelai_comment(seed=10))
    lib.scanner.add_folder(str(lib.folder))
    assert lib.scanner.wait_until_idle()
    (iid,) = ids_for(lib.app)
    pid = lib.app.project_create("Series A")
    lib.db.apply_tags([iid], fav=True, status=2, add_projects=[pid])

    (lib.folder / "moved").mkdir()
    shutil.move(str(src), str(lib.folder / "moved" / "renamed.png"))
    lib.scanner.request(None)
    assert lib.scanner.wait_until_idle()

    d = lib.app.image_detail(iid)
    assert d["path"].endswith(os.path.join("moved", "renamed.png"))
    assert (d["fav"], d["status"], d["projects"]) == (1, 2, [pid])


def test_main_project_auto_assigns_only_new_images(lib):
    save_novelai_png(lib.folder / "old.png", novelai_comment(seed=20))
    lib.scanner.add_folder(str(lib.folder))
    assert lib.scanner.wait_until_idle()                       # first scan of a new folder never auto-assigns
    pid = lib.app.project_create("Current")
    lib.app.set_main_project(pid)

    new = save_novelai_png(lib.folder / "new.png", novelai_comment(seed=21))
    lib.scanner.request_paths([str(new)])    # what the folder watcher does
    assert lib.scanner.wait_until_idle()
    in_project = ids_for(lib.app, project=pid)
    assert len(in_project) == 1
    assert lib.app.image_detail(in_project[0])["name"] == "new.png"

    lib.app.set_main_project(None)
    later = save_novelai_png(lib.folder / "later.png", novelai_comment(seed=22))
    lib.scanner.request_paths([str(later)])
    assert lib.scanner.wait_until_idle()
    assert len(ids_for(lib.app, project=pid)) == 1


def test_archived_project_cannot_be_main(lib):
    pid = lib.app.project_create("Old")
    with lib.db.write_lock:
        lib.db.conn().execute("UPDATE projects SET archived=1 WHERE id=?", (pid,))
        lib.db.conn().commit()
    try:
        lib.app.set_main_project(pid)
        raise AssertionError("archived project accepted as main project")
    except ValueError:
        pass


def test_notes_crud_and_search(lib):
    pid = lib.app.project_create("Notes")
    nid = lib.db.note_create(pid, "Ideas", "- [ ] kitchen scene\n- [x] hallway")
    lib.db.note_update(nid, body="- [x] kitchen scene")
    assert lib.db.note_get(nid)["body"] == "- [x] kitchen scene"
    assert [n["id"] for n in lib.db.notes_list(pid, "kitchen")] == [nid]
    assert lib.db.notes_list(pid, "nothing-like-this") == []
    lib.db.note_delete(nid)
    assert lib.db.notes_list(pid) == []


def test_thumbnail(lib, tmp_path):
    from atelier.thumbs import make_thumb
    src = save_novelai_png(tmp_path / "big.png", novelai_comment(), size=(600, 900))
    dst = tmp_path / "t" / "1.webp"
    make_thumb(str(src), str(dst), 128)
    from PIL import Image
    with Image.open(dst) as im:
        assert max(im.size) == 128


def test_note_conflict_guard(lib):
    db = lib.db
    pid = lib.app.project_create("Notes", "#ff0000")
    nid = db.note_create(pid, "Plan", "first")
    loaded = db.note_get(nid)
    # the other app saves first …
    stamp = db.note_update(nid, body="from the other app", base_updated=loaded["updated"])
    assert stamp and stamp > loaded["updated"]
    # … so a save based on the old version is refused with the current text
    from atelier.db import NoteConflict
    with pytest.raises(NoteConflict) as exc:
        db.note_update(nid, body="stale edit", base_updated=loaded["updated"])
    assert exc.value.current["body"] == "from the other app"
    # forcing overwrites; pinning never conflicts
    db.note_update(nid, body="mine", base_updated=loaded["updated"], force=True)
    db.note_update(nid, pinned=True, base_updated=0)
    assert db.note_get(nid)["body"] == "mine"
    sig = db.notes_signature()
    db.note_delete(nid)
    assert db.notes_signature() != sig


def test_note_stamp_always_increases(lib, monkeypatch):
    """Two saves within one tick of a coarse clock (Windows) must still get different stamps."""
    import atelier.db
    db = lib.db
    nid = db.note_create(lib.app.project_create("Clock", "#00ff00"), "t", "a")
    monkeypatch.setattr(atelier.db.time, "time", lambda: 1000.0)
    first = db.note_update(nid, body="b")
    second = db.note_update(nid, body="c")
    assert second > first >= 1000.0
