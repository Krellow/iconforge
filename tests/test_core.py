from PIL import Image, ImageDraw

from iconforge.render import render_master, render_sizes
from iconforge.search import match_score, parse_line


def logo(opaque=False):
    img = Image.new("RGBA", (200, 120), (255, 255, 255, 255) if opaque else (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((60, 20, 140, 100), fill=(220, 30, 50, 255))
    return img


def test_parse_line():
    assert parse_line("GitHub") == {"name": "GitHub", "url": ""}
    assert parse_line("1337x.to") == {"name": "1337x", "url": "https://1337x.to"}
    assert parse_line("FileChef | filechef.org") == {"name": "FileChef", "url": "https://filechef.org"}
    assert parse_line("Jackett github.com/Jackett/Jackett")["url"] == "https://github.com/Jackett/Jackett"
    assert parse_line("# comment") is None


def test_match_score():
    assert match_score("GitHub", "github") == 1.0
    assert match_score("github", "git") == 0  # too short a prefix
    assert match_score("jackett", "jackett-light") > 0.6


def test_render_sizes_and_corners():
    out = render_sizes(render_master(logo(), {}))
    assert set(out) == {256}
    icon = out[256]
    assert icon.size == (256, 256)
    assert icon.getpixel((0, 0))[3] == 0          # rounded corner is transparent
    assert icon.getpixel((128, 128))[3] == 255    # centre is filled


def test_auto_bg_extends_opaque_logo():
    m = render_master(logo(opaque=True), {"padding": 10})
    assert m.getpixel((60, 512))[:3] == (255, 255, 255)


def test_color_key_removal_and_label():
    m = render_master(logo(opaque=True), {"remove_bg": {"mode": "color"}, "bg": {"mode": "solid", "color": "#000000"},
                                         "label": {"text": "Test"}})
    assert m.getpixel((60, 300))[:3] == (0, 0, 0)


def test_transparent_bg_keeps_logo_only():
    m = render_master(logo(), {"bg": {"mode": "transparent"}})
    assert m.getpixel((5, 5))[3] == 0


def test_key_out_green_and_magenta():
    from iconforge.bgremove import key_out
    for screen, bg in (("green", (0, 255, 0)), ("magenta", (255, 0, 255))):
        im = Image.new("RGB", (64, 64), bg)
        im.paste((200, 30, 30) if screen == "green" else (30, 200, 30), (16, 16, 48, 48))
        out = key_out(im, screen)
        assert out.getpixel((2, 2))[3] == 0            # screen is transparent
        assert out.getpixel((32, 32))[3] == 255        # logo stays opaque


def test_screen_colour_avoids_logo_colour():
    from iconforge.bgremove import _screen_for
    green_logo = Image.new("RGBA", (32, 32), (20, 200, 40, 255))
    red_logo = Image.new("RGBA", (32, 32), (200, 20, 40, 255))
    assert _screen_for(green_logo) == "magenta"
    assert _screen_for(red_logo) == "green"
