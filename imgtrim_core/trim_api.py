from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageSequence, PngImagePlugin


SUPPORTED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
}


@dataclass(frozen=True)
class TrimMargins:
    top: int
    bottom: int
    left: int
    right: int

    def validate_non_negative(self):
        if any(
            value < 0
            for value in (
                self.top,
                self.bottom,
                self.left,
                self.right,
            )
        ):
            raise ValueError(
                "トリミング量に負の値は指定できません。"
            )


@dataclass(frozen=True)
class TrimBatchItem:
    index: int
    total: int
    input_path: Path
    output_path: Path | None
    success: bool
    error: str | None = None


def collect_image_files(
    input_dir,
    output_dir,
    *,
    include_subfolders=False
):
    input_dir = Path(
        input_dir
    )
    output_dir = Path(
        output_dir
    )

    if include_subfolders:
        candidates = input_dir.rglob("*")
    else:
        candidates = input_dir.iterdir()

    files = []

    try:
        output_resolved = output_dir.resolve()
    except Exception:
        output_resolved = output_dir

    for path in candidates:
        if not path.is_file():
            continue

        if (
            path.suffix.lower()
            not in SUPPORTED_EXTENSIONS
        ):
            continue

        try:
            path.resolve().relative_to(
                output_resolved
            )
            continue
        except ValueError:
            pass

        files.append(
            path
        )

    files.sort(
        key=lambda p: str(p).lower()
    )

    return files


def build_output_path(
    input_path,
    input_dir,
    output_dir,
    *,
    include_subfolders=False
):
    input_path = Path(
        input_path
    )
    input_dir = Path(
        input_dir
    )
    output_dir = Path(
        output_dir
    )

    if include_subfolders:
        relative_path = input_path.relative_to(
            input_dir
        )
        return output_dir / relative_path

    return output_dir / input_path.name


def trim_image(
    image,
    margins
):
    if not isinstance(
        margins,
        TrimMargins
    ):
        margins = TrimMargins(
            top=margins["top"],
            bottom=margins["bottom"],
            left=margins["left"],
            right=margins["right"],
        )

    margins.validate_non_negative()

    width, height = image.size

    new_width = (
        width
        - margins.left
        - margins.right
    )
    new_height = (
        height
        - margins.top
        - margins.bottom
    )

    if (
        new_width <= 0
        or new_height <= 0
    ):
        raise ValueError(
            f"画像サイズ {width}x{height} に対して"
            "トリミング量が大きすぎます。"
        )

    return image.crop(
        (
            margins.left,
            margins.top,
            width - margins.right,
            height - margins.bottom,
        )
    )


def collect_preserved_metadata(
    image
):
    """トリミングで失いたくない埋め込み情報を元画像から取り出す。

    EXIF（向きを含む）・ICC プロファイル・DPI を対象にする。Image.save は
    これらを自動では引き継がないため、保存時に明示して渡す。
    """
    info = getattr(
        image,
        "info",
        {}
    )
    metadata = {}

    for key in (
        "exif",
        "icc_profile",
        "dpi"
    ):
        value = info.get(
            key
        )

        if value:
            metadata[key] = value

    return metadata


def save_trimmed_image(
    image,
    output_path,
    metadata=None
):
    output_path = Path(
        output_path
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    if (
        output_path.suffix.lower()
        in {".jpg", ".jpeg"}
        and image.mode in {"RGBA", "LA", "P"}
    ):
        image = image.convert(
            "RGB"
        )

    image.save(
        output_path,
        **(metadata or {})
    )

    return output_path


def collect_frame_save_options(
    image
):
    """複数フレーム画像（APNG・アニメーションWebP・複数ページTIFF）を
    全フレームのまま保存するための引数を返す。単一フレームなら空。"""
    if getattr(
        image,
        "n_frames",
        1
    ) <= 1:
        return {}

    options = {
        "save_all": True,
    }
    durations = []

    for frame in ImageSequence.Iterator(
        image
    ):
        # seek だけでは WebP のフレーム時間が入らないため、読み込んでから参照する。
        frame.load()
        durations.append(
            frame.info.get(
                "duration"
            )
        )

    if all(
        value is not None
        for value in durations
    ):
        options["duration"] = durations

    if image.format == "PNG":
        # 取り出したフレームは合成済みの全面画像なので、元の差分用の
        # blend / disposal を引き継がず、そのまま置き換えて保存する。
        options["blend"] = PngImagePlugin.Blend.OP_SOURCE
        options["disposal"] = PngImagePlugin.Disposal.OP_NONE

    loop = image.info.get(
        "loop"
    )

    if loop is not None:
        options["loop"] = loop

    return options


def trim_image_to_path(
    input_path,
    output_path,
    margins
):
    with Image.open(input_path) as img:
        metadata = collect_preserved_metadata(
            img
        )
        frame_options = collect_frame_save_options(
            img
        )

        if not frame_options:
            cropped = trim_image(
                img,
                margins
            )

            return save_trimmed_image(
                cropped,
                output_path,
                metadata
            )

        frames = [
            trim_image(
                frame.copy(),
                margins
            )
            for frame in ImageSequence.Iterator(
                img
            )
        ]

        return save_trimmed_image(
            frames[0],
            output_path,
            {
                **metadata,
                **frame_options,
                "append_images": frames[1:],
            }
        )


def run_trim_batch(
    input_dir,
    output_dir,
    margins,
    *,
    include_subfolders=False,
    files=None
):
    input_dir = Path(
        input_dir
    )
    output_dir = Path(
        output_dir
    )

    if files is None:
        files = collect_image_files(
            input_dir,
            output_dir,
            include_subfolders=include_subfolders
        )

    total = len(files)

    for index, input_path in enumerate(
        files,
        start=1
    ):
        output_path = build_output_path(
            input_path,
            input_dir,
            output_dir,
            include_subfolders=include_subfolders
        )

        try:
            trim_image_to_path(
                input_path,
                output_path,
                margins
            )

            yield TrimBatchItem(
                index=index,
                total=total,
                input_path=input_path,
                output_path=output_path,
                success=True
            )

        except Exception as exc:
            yield TrimBatchItem(
                index=index,
                total=total,
                input_path=input_path,
                output_path=output_path,
                success=False,
                error=str(exc)
            )
