"""Phone-capture simulation shared by the fixture generators.

Moved verbatim from tamper/generate_tamper_fixtures.py so the realistic set
can produce "captured upload" tiers with the exact same camera model. The RNG
call sequence must never change — the tamper fixtures are byte-stable against
it (same seed in, same JPEG out).
"""

import io

import numpy as np
from PIL import Image, ImageFilter


def capture(image, rng, pad=8, background=(24, 26, 30)):
    """Simulate a phone photograph of a rendered card: tabletop margin,
    slight perspective, lens blur, illumination ramp + vignette, sensor
    noise, and one high-quality camera JPEG pass."""

    width, height = image.size
    canvas = Image.new("RGB", (width + 2 * pad, height + 2 * pad), background)
    canvas.paste(image, (pad, pad))
    cw, ch = canvas.size

    # perspective: jitter each corner inward by up to ~2.5% of the frame
    jx, jy = 0.025 * cw, 0.025 * ch
    quad = (
        rng.uniform(0, jx), rng.uniform(0, jy),                    # NW
        rng.uniform(0, jx), ch - rng.uniform(0, jy),               # SW
        cw - rng.uniform(0, jx), ch - rng.uniform(0, jy),          # SE
        cw - rng.uniform(0, jx), rng.uniform(0, jy),               # NE
    )
    photo = canvas.transform((cw, ch), Image.QUAD, quad,
                             resample=Image.BILINEAR, fillcolor=background)
    photo = photo.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 0.8)))

    array = np.asarray(photo).astype(np.float64)
    yy, xx = np.mgrid[0:ch, 0:cw]
    ramp = (1.0
            + rng.uniform(-0.06, 0.06) * (xx / cw - 0.5) * 2
            + rng.uniform(-0.06, 0.06) * (yy / ch - 0.5) * 2)
    radius2 = ((xx - cw / 2) / (cw / 2)) ** 2 + ((yy - ch / 2) / (ch / 2)) ** 2
    vignette = 1.0 - rng.uniform(0.04, 0.10) * radius2
    array *= (ramp * vignette)[..., None]
    noise = np.random.default_rng(rng.getrandbits(32))
    array += noise.normal(0.0, rng.uniform(1.5, 3.0), array.shape)
    photo = Image.fromarray(np.clip(array, 0, 255).astype("uint8"), "RGB")

    camera_jpeg = io.BytesIO()
    photo.save(camera_jpeg, format="JPEG", quality=rng.randrange(88, 96),
               optimize=False, progressive=False)
    return Image.open(io.BytesIO(camera_jpeg.getvalue())).convert("RGB")
