#!/usr/bin/env python3
"""Compose already generated, independently reviewed frames. Requires Pillow.
No generation, cropping, upscaling or semantic QA is performed.
"""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageOps


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--task', required=True)
    p.add_argument('--cols', required=True, type=int)
    p.add_argument('--rows', required=True, type=int)
    p.add_argument('--ratio', default='9:16')
    p.add_argument('--width', type=int, default=720)
    p.add_argument('--min-short-edge', type=int, default=432)
    p.add_argument('--gap', type=int, default=4)
    p.add_argument('--margin', type=int, default=4)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--allow-empty', action='store_true')
    p.add_argument('--blank-at', type=int, action='append', default=[],
                   help='One-based row-major blank cell; repeat for more blanks.')
    p.add_argument('frames', nargs='+', type=Path,
                   help='Row-major frames including references in their planned positions.')
    a = p.parse_args()
    def require(ok, message):
        if not ok:
            p.error(message)
    try:
        rw, rh = map(int, a.ratio.split(':'))
    except ValueError:
        p.error('ratio must be W:H')
    require(min(rw, rh, a.cols, a.rows, a.width, a.min_short_edge)>0, 'dimensions must be positive')
    require(a.gap >= 0 and a.margin >= 0, 'gap and margin must be nonnegative')
    require(a.width * rh % rw == 0, 'width does not yield an integer height for the ratio')
    w, h = a.width, a.width * rh // rw
    require(min(w,h) >= a.min_short_edge, 'target cell below minimum resolution')
    total = a.rows * a.cols
    blanks = set(a.blank_at)
    require(not (blanks and a.allow_empty), 'use only one blank placement mode')
    require(len(blanks) == len(a.blank_at) and all(1 <= n <= total for n in blanks),
            'invalid or repeated blank position')
    if a.allow_empty:
        blanks = set(range(len(a.frames)+1, total+1))
    require(len(a.frames) + len(blanks) == total, 'frame count does not match grid')
    positions = [i for i in range(total) if i+1 not in blanks]
    require(a.output.suffix.lower()=='.png', 'output must be PNG')
    manifest = a.output.with_suffix('.manifest.json')
    require(not a.output.exists() and not manifest.exists(), 'refusing to overwrite output or manifest')
    require(len({f.resolve() for f in a.frames}) == len(a.frames), 'duplicate input file')
    records, tiles, hashes = [], [], set()
    for i, f in zip(positions, a.frames):
        require(f.is_file(), f'missing input: {f}')
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        require(digest not in hashes, f'identical input bytes: {f}')
        hashes.add(digest)
        with Image.open(f) as src:
            src = ImageOps.exif_transpose(src)
            sw, sh = src.size
            require(sw*rh==sh*rw, f'wrong native aspect ratio: {f} ({sw}x{sh}); no auto-crop')
            require(sw>=w and sh>=h, f'insufficient native pixels: {f} ({sw}x{sh}); no upscale')
            tile = src.convert('RGB').resize((w,h), Image.Resampling.LANCZOS) if (sw,sh)!=(w,h) else src.convert('RGB')
        tiles.append(tile)
        records.append({'cell':f'R{i//a.cols+1}C{i%a.cols+1}', 'source':str(f), 'native_size':[sw,sh], 'sha256':digest})
    W=a.cols*w+(a.cols-1)*a.gap+2*a.margin
    H=a.rows*h+(a.rows-1)*a.gap+2*a.margin
    canvas=Image.new('RGB',(W,H),(238,238,238))
    for i,tile in zip(positions, tiles):
        canvas.paste(tile,(a.margin+(i%a.cols)*(w+a.gap), a.margin+(i//a.cols)*(h+a.gap)))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    canvas.save(a.output,format='PNG')
    result={'task_id':a.task,'grid':[a.cols,a.rows],'cell_size':[w,h],'canvas_size':[W,H], 'frames':records, 'empty_cells':len(blanks),'blank_positions':sorted(blanks), 'geometry_check':'PASS','semantic_qa':'UNVERIFIED','note':'Input provenance and visual content must be checked independently; this tool does not verify that inputs were independently generated.'}
    manifest.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
