"""Export one standalone, copyable SKILL.md. Standard library only."""
import re
import sys
from pathlib import Path


def render(root):
    entry = (root / 'SKILL.md').read_text(encoding='utf8')
    pattern = r'\[([^\]]+)\]\((references/[\w-]+\.md)\)'
    paths = [path for _, path in re.findall(pattern, entry)]
    available = {p.relative_to(root).as_posix() for p in (root/'references').glob('*.md')}
    if len(paths) != len(available) or set(paths) != available:
        raise ValueError('Missing or repeated reference')
    entry = re.sub(pattern, r'《\1》', entry)
    entry = entry.replace('路径相对本文件。', '本文件已内嵌全部章节。单文件场景直接按文字执行，不要求安装或运行脚本。')
    parts = [entry.rstrip()]
    for path in paths:
        part = (root / path).read_text(encoding='utf8')
        if not part.startswith('# '):
            raise ValueError(path)
        parts.append(part.rstrip())
    return '\n\n'.join(parts) + '\n'


if __name__ == '__main__':
    sys.stdout.buffer.write(render(Path(__file__).resolve().parents[1]).encode('utf8'))
