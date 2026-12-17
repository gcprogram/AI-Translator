import unittest

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from translator import dewarp

DPI = 300


def page(bend_px: float):
    """Künstliche Buchseite: Zeilen aus „Wörtern“ (dunkle Rechtecke), zum rechten Rand hin um bis zu [bend_px] nach unten gebogen."""
    w, h = 1800, 2400
    img = np.full((h, w), 255, dtype=np.uint8)
    rng = np.random.default_rng(1)
    for row in range(24):
        base = 200 + row * 80
        x = 150
        while x < w - 150:
            length = int(rng.integers(40, 160))
            for xx in range(x, min(x + length, w - 150)):
                y = int(base + bend_px * (xx / w) ** 2)
                img[y:y + 26, xx] = 30
            x += length + 22
    return img


def line_centers(img, x0: int, x1: int) -> list[float]:
    """Mitten der dunklen Bänder in einem senkrechten Streifen."""
    dark = (img[:, x0:x1] < 128).sum(axis=1) > 0
    centers, start = [], None
    for y, d in enumerate(dark):
        if d and start is None:
            start = y
        elif not d and start is not None:
            centers.append((start + y - 1) / 2)
            start = None
    return centers


@unittest.skipIf(np is None, "numpy fehlt")
class DewarpTest(unittest.TestCase):
    def test_flat_page_stays(self):
        self.assertIsNone(dewarp.measure(page(0), DPI))

    def test_curved_lines_become_straight(self):
        img = page(60)
        bend = dewarp.measure(img, DPI)
        self.assertIsNotNone(bend)
        self.assertGreater(bend.lines, 15)
        self.assertGreater(bend.max_shift, 0.3)
        left, right = line_centers(img, 300, 360), line_centers(img, 1500, 1560)
        self.assertGreater(max(abs(a - b) for a, b in zip(left, right)), 30)  # vorher deutlich schief
        out = dewarp.apply(img, bend)
        left, right = line_centers(out, 300, 360), line_centers(out, 1500, 1560)
        self.assertEqual(len(left), len(right))
        self.assertLess(max(abs(a - b) for a, b in zip(left, right)), 6)
        self.assertIsNone(dewarp.measure(out, DPI))  # danach flach

    def test_other_resolution_and_colour(self):
        img = page(60)
        bend = dewarp.measure(img, DPI)
        small = img[::3, ::3]
        rgb = np.stack([small] * 3, axis=2)
        out = dewarp.apply(rgb, bend, 1 / 3)
        self.assertEqual(rgb.shape, out.shape)
        left, right = line_centers(out[:, :, 0], 100, 120), line_centers(out[:, :, 0], 500, 520)
        self.assertEqual(len(left), len(right))
        self.assertLess(max(abs(a - b) for a, b in zip(left, right)), 3)


if __name__ == "__main__":
    unittest.main()
