"""Profile photos are drawn again, never kept as uploaded (ADR-033, ADR-028 row 20)."""

from __future__ import annotations

import io
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from ihub.auth.errors import InvalidRequestError
from ihub.auth.models import Avatar
from ihub.auth.profile import AVATAR_SIZE, MAX_AVATAR_PIXELS, reencode_avatar
from tests.auth_helpers import Harness, make_harness
from tests.image_samples import SCRIPT, image, png_claiming


def opened(data: bytes) -> Image.Image:
    picture = Image.open(io.BytesIO(data))
    picture.load()
    return picture


def refused(data: bytes) -> str:
    with pytest.raises(InvalidRequestError) as error:
        reencode_avatar(data)
    return error.value.reason


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_every_accepted_type_becomes_a_small_webp(fmt: str) -> None:
    out = opened(reencode_avatar(image(fmt, size=(1200, 600))))
    assert out.format == "WEBP"
    assert out.size == (AVATAR_SIZE, AVATAR_SIZE // 2)


def test_small_photos_keep_their_size_and_transparency() -> None:
    out = opened(reencode_avatar(image("PNG", size=(40, 30), mode="RGBA")))
    assert out.size == (40, 30)
    assert out.mode == "RGBA"
    assert opened(reencode_avatar(image("PNG", size=(4, 4), mode="P"))).mode == "RGB"


def test_metadata_and_hidden_scripts_are_left_behind() -> None:
    text = PngImagePlugin.PngInfo()
    text.add_text("Comment", SCRIPT.decode())
    exif = Image.Exif()
    exif[0x010E] = SCRIPT.decode()  # ImageDescription
    exif[0x8825] = {2: (15.0, 25.0, 0.0)}  # GPS: where the photo was taken
    samples = [
        image("PNG", pnginfo=text),
        image("JPEG", exif=exif.tobytes(), comment=SCRIPT),
        image("WEBP", exif=exif.tobytes(), xmp=b"<x:xmpmeta>" + SCRIPT + b"</x:xmpmeta>"),
        image("PNG") + SCRIPT,  # a polyglot: an image that is also an HTML page
        image("JPEG", icc_profile=b"\x00" * 128 + SCRIPT),
    ]
    for sample in samples:
        assert SCRIPT in sample
        clean = reencode_avatar(sample)
        assert SCRIPT not in clean
        assert b"<script" not in clean.lower()
        info = opened(clean).info
        assert not {"exif", "xmp", "icc_profile", "comment"} & info.keys()


def test_the_camera_turn_is_applied_before_exif_is_dropped() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: turned 90 degrees
    out = opened(reencode_avatar(image("JPEG", size=(40, 20), exif=exif.tobytes())))
    assert out.size == (20, 40)


def test_only_the_first_frame_of_an_animation_is_kept() -> None:
    frames = [Image.new("RGB", (8, 8), colour) for colour in ("red", "blue", "green")]
    out = io.BytesIO()
    frames[0].save(out, format="WEBP", save_all=True, append_images=frames[1:])
    clean = opened(reencode_avatar(out.getvalue()))
    assert getattr(clean, "n_frames", 1) == 1


def test_a_decompression_bomb_is_refused_before_it_is_decoded() -> None:
    bombs = [
        png_claiming(100_000, 100_000),  # 10 gigapixels: Pillow's own limit refuses it
        png_claiming(10_000, 6_000),  # 60 megapixels: over ours, under Pillow's
        png_claiming(9_500, 10_000),  # 95 megapixels: between Pillow's warning and error
    ]
    for bomb in bombs:
        assert len(bomb) < 2_000
        started = time.perf_counter()
        assert refused(bomb) == "photo_too_large"
        assert time.perf_counter() - started < 1  # nothing was decoded
    side = int(MAX_AVATAR_PIXELS**0.5)
    assert refused(png_claiming(side + 1, side + 1)) == "photo_too_large"


@pytest.mark.parametrize(
    "data",
    [
        image("PNG")[:40],  # cut short
        image("JPEG")[:30],
        b"\x89PNG\r\n\x1a\n" + image("JPEG"),  # a PNG label on something else
        b"\xff\xd8\xff" + image("PNG"),
        b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64,
    ],
)
def test_damaged_or_disguised_files_are_refused(data: bytes) -> None:
    assert refused(data) == "photo_unreadable"


def test_other_types_are_refused_before_decoding() -> None:
    assert refused(image("GIF")) == "photo_type"
    assert refused(b"<svg onload='alert(1)'/>") == "photo_type"


# Photos stored before this change -------------------------------------------------------------


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return make_harness(tmp_path)


def test_a_photo_stored_as_uploaded_is_drawn_again_when_first_asked_for(h: Harness) -> None:
    me = h.service.principal(h.sign_in_by_email().access_token)
    h.service.set_avatar(me, image("PNG"))
    legacy = Avatar("image/png", image("PNG") + SCRIPT, datetime.now(UTC))
    h.store.avatars.put(me.user_id, legacy)
    served = h.service.avatar(me)
    assert served.content_type == "image/webp"
    assert SCRIPT not in served.data
    stored = h.store.avatars.get(me.user_id)
    assert stored is not None
    assert stored.content_type == "image/webp"


def test_a_stored_photo_that_cannot_be_drawn_again_is_deleted(h: Harness) -> None:
    me = h.service.principal(h.sign_in_by_email().access_token)
    h.service.set_avatar(me, image("PNG"))
    broken = Avatar("image/png", b"\x89PNG\r\n\x1a\n" + SCRIPT, datetime.now(UTC))
    h.store.avatars.put(me.user_id, broken)
    with pytest.raises(Exception, match="No profile photo"):
        h.service.avatar(me)
    assert h.store.avatars.get(me.user_id) is None
    user = h.store.users.get(me.user_id)
    assert user is not None
    assert user.avatar_updated_at is None
