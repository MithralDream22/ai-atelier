"""Atelier Link: tags in a PNG chunk, tags by path, the companion-app queries and the token."""
import json
import os
import threading
import urllib.error
import urllib.request

from PIL import Image, PngImagePlugin

from conftest import novelai_comment, save_novelai_png


def save_tagged_png(path, tags):
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", json.dumps(novelai_comment()))
    info.add_itxt("AI Atelier", json.dumps(tags))
    Image.new("RGB", (64, 96), (10, 200, 90)).save(path, pnginfo=info)


def scan(lib):
    lib.scanner.add_folder(str(lib.folder))
    assert lib.scanner.wait_until_idle()


def test_projects_get_uuids(lib):
    pid = lib.app.project_create("Comic A")
    p = [x for x in lib.db.projects() if x["id"] == pid][0]
    assert len(p["uuid"]) == 36


def test_chunk_tags_are_applied_once_on_first_index(lib):
    pid = lib.app.project_create("Existing")
    uid = [x for x in lib.db.projects() if x["id"] == pid][0]["uuid"]
    save_tagged_png(lib.folder / "a.png", {"v": 1, "status": "candidate", "fav": True,
                                           "projects": [{"uuid": uid, "name": "renamed elsewhere"},
                                                        {"name": "Brand New"}]})
    scan(lib)
    imgs = lib.app.link_images({})["images"]
    assert len(imgs) == 1
    img = imgs[0]
    assert img["status"] == "candidate" and img["fav"]
    names = {p["id"]: p["name"] for p in lib.db.projects()}
    assert sorted(names[i] for i in img["projects"]) == ["Brand New", "Existing"]
    # the user changes it in Atelier; a rescan must not re-apply the chunk
    lib.db.apply_tags([img["id"]], status=4, remove_projects=[pid])
    lib.scanner.request(None)
    assert lib.scanner.wait_until_idle()
    img = lib.app.link_images({})["images"][0]
    assert img["status"] == "rejected" and pid not in img["projects"]


def test_tag_by_path_before_and_after_indexing(lib):
    scan(lib)
    target = lib.folder / "later.png"
    r = lib.app.link_tag({"paths": [str(target)], "status": "upscaled", "projects": [{"name": "Panels"}]})
    assert r["pending"] == 1 and r["applied"] == 0
    save_novelai_png(str(target), novelai_comment())
    lib.scanner.request_paths([str(target)])
    assert lib.scanner.wait_until_idle()
    img = lib.app.link_images({"status": "upscaled"})["images"]
    assert [i["name"] for i in img] == ["later.png"]
    # already indexed: applied right away
    r = lib.app.link_tag({"path": str(target), "fav": True})
    assert r["applied"] == 1
    assert lib.app.link_images({"fav": "1"})["total"] == 1
    # outside the library
    elsewhere = os.path.abspath(os.path.join(os.sep, "somewhere", "else.png"))
    r = lib.app.link_tag({"path": elsewhere, "status": "candidate"})
    assert r["outside"] == [elsewhere]


def test_query_by_project_uuid_and_several_statuses(lib):
    for i, st in enumerate(["candidate", "pre", "upscaled", "rejected"]):
        save_tagged_png(lib.folder / f"{i}.png", {"status": st, "projects": [{"name": "Story"}]})
    save_novelai_png(str(lib.folder / "other.png"), novelai_comment(seed=9))
    scan(lib)
    story = [p for p in lib.db.projects() if p["name"] == "Story"][0]
    r = lib.app.link_images({"project": story["uuid"], "status": "pre,upscaled"})
    assert r["total"] == 2 and {i["status"] for i in r["images"]} == {"pre", "upscaled"}
    assert lib.app.link_images({"project": str(story["id"])})["total"] == 4
    assert lib.app.link_images({"project": "none"})["total"] == 1
    page = lib.app.link_images({"limit": "2", "offset": "1"})
    assert page["total"] == 5 and len(page["images"]) == 2


def test_link_http_needs_the_token(lib):
    from atelier.server import serve
    save_novelai_png(str(lib.folder / "x.png"), novelai_comment())
    scan(lib)
    httpd = serve(lib.app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{lib.app.port}/api/link/"
    try:
        try:
            urllib.request.urlopen(base + "info")
            raise AssertionError("no token should be refused")
        except urllib.error.HTTPError as e:
            assert e.code == 401
        req = urllib.request.Request(base + "info", headers={"X-Atelier-Token": lib.app.link.token})
        info = json.load(urllib.request.urlopen(req))
        assert info["app"] == "AI Atelier" and info["link"] == 1
        assert [s["key"] for s in info["statuses"]][:2] == ["none", "candidate"]
        req = urllib.request.Request(base + "images", headers={"X-Atelier-Token": lib.app.link.token})
        iid = json.load(urllib.request.urlopen(req))["images"][0]["id"]
        req = urllib.request.Request(base + f"file/{iid}", headers={"X-Atelier-Token": lib.app.link.token})
        assert urllib.request.urlopen(req).read()[:8] == b"\x89PNG\r\n\x1a\n"
        lib.app.link.publish(f"http://127.0.0.1:{lib.app.port}/")
        data = json.load(open(lib.app.link.path))
        assert data["token"] == lib.app.link.token and data["port"] == lib.app.port
        lib.app.link.unpublish()
    finally:
        httpd.shutdown()
