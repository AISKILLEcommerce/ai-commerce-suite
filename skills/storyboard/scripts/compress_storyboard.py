"""Encode a new same-size JPEG at high quality, strictly below 10 MB. Requires Pillow."""
import argparse
import io
from pathlib import Path
from PIL import Image, ImageOps

LIMIT = 10_000_000

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() not in (".jpg", ".jpeg") or args.output.exists():
        parser.error("使用新的 .jpg 或 .jpeg 路径，禁止覆盖原图或成片")
    with Image.open(args.source) as src:
        im = ImageOps.exif_transpose(src).convert("RGB")
    for quality in (96, 95, 94, 92, 90, 88, 86, 84, 82):
        stream = io.BytesIO()
        im.save(stream, format="JPEG", quality=quality, subsampling=0, optimize=True)
        data = stream.getvalue()
        if len(data) <= LIMIT:
            with Image.open(io.BytesIO(data)) as check:
                check.load()
                if check.size != im.size:
                    raise ValueError("图像尺寸变化")
            with args.output.open("xb") as output:
                output.write(data)
            if args.output.stat().st_size > LIMIT:
                raise ValueError("文件超过上限")
            print(f"{im.width}x{im.height}, {len(data)} bytes, JPEG quality={quality}")
            return
    parser.error("无法在原始尺寸且质量至少 82 时达到 10 MB，请另行等比降低尺寸、重新复核")

if __name__ == "__main__":
    main()
