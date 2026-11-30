import tempfile
import unittest
from pathlib import Path

from PIL import Image

from imgtrim_core.trim_api import TrimMargins, trim_image_to_path


def make_exif(orientation):
    exif = Image.Exif()
    exif[0x0112] = orientation
    return exif


class TrimMetadataTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.dir = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def test_jpeg_keeps_exif_orientation_and_dpi(self):
        source = self.dir / "a.jpg"
        Image.new("RGB", (40, 20), (255, 0, 0)).save(
            source, exif=make_exif(6), dpi=(300, 300)
        )
        output = self.dir / "out.jpg"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(result.size, (38, 18))
            self.assertEqual(result.getexif().get(0x0112), 6)
            self.assertEqual(round(result.info["dpi"][0]), 300)

    def test_png_keeps_dpi_and_icc_profile(self):
        from PIL import ImageCms

        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        source = self.dir / "b.png"
        Image.new("RGB", (10, 10), (0, 255, 0)).save(
            source, dpi=(144, 144), icc_profile=icc
        )
        output = self.dir / "out.png"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(result.info.get("icc_profile"), icc)
            self.assertEqual(round(result.info["dpi"][0]), 144)

    def test_image_without_metadata_still_saves(self):
        source = self.dir / "c.bmp"
        Image.new("RGB", (8, 8), (0, 0, 255)).save(source)
        output = self.dir / "out.bmp"
        trim_image_to_path(source, output, TrimMargins(2, 2, 2, 2))
        with Image.open(output) as result:
            self.assertEqual(result.size, (4, 4))

    def test_rgba_to_jpeg_conversion_keeps_metadata(self):
        source = self.dir / "d.png"
        Image.new("RGBA", (12, 12), (1, 2, 3, 128)).save(source, dpi=(96, 96))
        output = self.dir / "out.jpg"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(result.mode, "RGB")
            self.assertEqual(round(result.info["dpi"][0]), 96)


if __name__ == "__main__":
    unittest.main()


class TrimMultiFrameTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.dir = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def _frames(self):
        return [
            Image.new("RGB", (20, 10), color)
            for color in ((255, 0, 0), (0, 0, 255), (0, 255, 0))
        ]

    def test_animated_png_keeps_every_frame_and_timing(self):
        frames = self._frames()
        source = self.dir / "a.png"
        frames[0].save(
            source, save_all=True, append_images=frames[1:],
            duration=[100, 200, 300], loop=0,
        )
        output = self.dir / "out.png"
        trim_image_to_path(source, output, TrimMargins(1, 1, 2, 2))
        with Image.open(output) as result:
            self.assertEqual(result.n_frames, 3)
            self.assertEqual(result.size, (16, 8))
            self.assertEqual(result.info.get("duration"), 100)

    def test_animated_webp_keeps_every_frame(self):
        frames = self._frames()
        source = self.dir / "a.webp"
        frames[0].save(
            source, save_all=True, append_images=frames[1:], duration=100
        )
        output = self.dir / "out.webp"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(result.n_frames, 3)
            self.assertEqual(result.size, (18, 8))

    def test_multipage_tiff_keeps_every_page(self):
        frames = self._frames()
        source = self.dir / "a.tif"
        frames[0].save(source, save_all=True, append_images=frames[1:])
        output = self.dir / "out.tif"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(result.n_frames, 3)

    def test_single_frame_image_is_unchanged_path(self):
        source = self.dir / "s.png"
        Image.new("RGB", (20, 10)).save(source)
        output = self.dir / "out.png"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            self.assertEqual(getattr(result, "n_frames", 1), 1)

    def test_animated_webp_keeps_unequal_frame_durations(self):
        frames = self._frames()
        source = self.dir / "d.webp"
        frames[0].save(
            source, save_all=True, append_images=frames[1:],
            duration=[100, 250, 400], lossless=True,
        )
        output = self.dir / "out.webp"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            seen = []
            for index in range(result.n_frames):
                result.seek(index)
                result.load()
                seen.append(result.info["duration"])
        self.assertEqual(seen, [100, 250, 400])

    def test_translucent_apng_is_not_composited_twice(self):
        base = Image.new("RGBA", (20, 10), (255, 0, 0, 255))
        half = Image.new("RGBA", (20, 10), (0, 0, 255, 128))
        source = self.dir / "t.png"
        base.save(
            source, save_all=True, append_images=[half, half],
            duration=100, blend=1, disposal=0,
        )
        with Image.open(source) as original:
            original.seek(1)
            expected = original.convert("RGBA").crop((1, 1, 19, 9))
        output = self.dir / "out.png"
        trim_image_to_path(source, output, TrimMargins(1, 1, 1, 1))
        with Image.open(output) as result:
            result.seek(1)
            self.assertEqual(result.convert("RGBA").tobytes(), expected.tobytes())
