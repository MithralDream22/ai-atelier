from PIL import Image, PngImagePlugin

from atelier import metadata
from conftest import BASE, NEG, novelai_comment, save_novelai_png, save_stealth_png


def test_novelai_text_chunks(tmp_path):
    p = save_novelai_png(tmp_path / "a.png", novelai_comment(seed=42))
    r = metadata.extract(str(p))
    rec = r["record"]
    assert rec["source"] == "novelai"
    assert rec["prompt"] == BASE
    assert rec["negative"] == NEG
    assert rec["seed"] == 42 and rec["steps"] == 28 and rec["scale"] == 5.0
    assert rec["model"] == "NovelAI Diffusion V4.5"
    assert rec["stealth"] is False
    assert (r["width"], r["height"]) == (64, 96)


def test_novelai_character_prompts(tmp_path):
    p = save_novelai_png(tmp_path / "a.png", novelai_comment())
    rec = metadata.extract(str(p))["record"]
    assert rec["use_coords"] is True
    assert [c["prompt"] for c in rec["chars"]] == ["girl, blue hair, grumpy", "boy, blonde hair, nervous"]
    assert rec["chars"][0]["negative"] == "smile"
    assert rec["chars"][1]["negative"] == ""
    assert (rec["chars"][1]["x"], rec["chars"][1]["y"]) == (0.7, 0.5)
    assert ["Prompt guidance rescale", "0.2"] in rec["settings"]


def test_novelai_stealth_alpha(tmp_path):
    p = save_stealth_png(tmp_path / "stealth.png", novelai_comment(seed=7), size=(120, 160))
    rec = metadata.extract(str(p))["record"]
    assert rec is not None and rec["stealth"] is True
    assert rec["seed"] == 7
    assert len(rec["chars"]) == 2


def test_a1111_parameters(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "masterpiece, 1girl\nNegative prompt: lowres\n"
                                "Steps: 20, Sampler: DPM++ 2M, CFG scale: 7, Seed: 12345, Size: 512x768, Model: animagine")
    p = tmp_path / "a1111.png"
    Image.new("RGB", (32, 48)).save(p, pnginfo=info)
    rec = metadata.extract(str(p))["record"]
    assert rec["source"] == "a1111"
    assert rec["prompt"] == "masterpiece, 1girl"
    assert rec["negative"] == "lowres"
    assert (rec["seed"], rec["steps"], rec["scale"], rec["sampler"], rec["model"]) == \
        (12345, 20, 7.0, "DPM++ 2M", "animagine")


def test_jpeg_user_comment(tmp_path):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9286] = b"UNICODE\x00" + "forest\nSteps: 30, Seed: 9, CFG scale: 5".encode("utf-16-be")
    p = tmp_path / "a.jpg"
    Image.new("RGB", (32, 48)).save(p, exif=exif)
    rec = metadata.extract(str(p))["record"]
    assert rec["prompt"] == "forest" and rec["seed"] == 9


def test_no_metadata(tmp_path):
    p = tmp_path / "plain.png"
    Image.new("RGB", (10, 10)).save(p)
    r = metadata.extract(str(p))
    assert r["record"] is None and r["fp"]


def test_search_norm():
    assert metadata.search_norm("Blue_Hair,  SMILE") == "blue hair, smile"
