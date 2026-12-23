"""Check a storyboard timeline and explicit observations. Python 3, no image analysis."""
import json
import math
import sys
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, '重复字段 ' + key)
        result[key] = value
    return result


def validate(data):
    phase = data['phase']
    require(phase in ('plan', 'review'), 'phase 必须是 plan 或 review')
    layout = data.get('layout', 'new')
    require(layout in ('new', 'existing', 'custom'), 'layout 无效')
    rows, cols = data['rows'], data['cols']
    require(all(type(n) is int and 1 <= n <= 26 for n in (rows, cols)), '行列需为 1–26 的整数')
    grid = [chr(65+r)+str(c+1) for r in range(rows) for c in range(cols)]

    def cells(items, label):
        require(isinstance(items, list) and all(i in grid for i in items)
                and len(set(items)) == len(items), f'{label} 格位越界、重复或类型错误')
        return items

    refs, blank = cells(data['refs'], '定妆'), cells(data.get('blank', []), '空白')
    require(type(data['actors']) is bool and data['actors'] == bool(refs), '定妆需求与格位冲突')
    require(not set(refs).intersection(blank), '定妆格和空白重叠')
    story = [x for x in grid if x not in refs + blank]
    require(story, '缺少叙事格')
    if layout == 'new':
        require(story + blank + refs == grid, '新图须按叙事、可选留白、定妆排列')

    def seconds(x):
        require(type(x) in (int, float) and math.isfinite(x) and x >= 0, '时间必须是非负有限秒数')
        return x

    duration = seconds(data['duration'])
    ordered, last = [], 0
    require(isinstance(data['segments'], list), 'segments 应为列表')
    for i, segment in enumerate(data['segments'], 1):
        start, end = seconds(segment['start']), seconds(segment['end'])
        part = cells(segment['cells'], f'第{i}段')
        require(part and start == last and start < end <= duration,
                f'第{i}段为空或时间断裂、重叠、倒序、越界，上段结束 {last}s')
        ordered.extend(part)
        last = end
    require(last == duration, f'末段未覆盖全长 {duration}s')
    require(ordered == story, '叙事漏格、乱序、重复或引用了参考/空白格，应为 ' + ' → '.join(story))
    states, rules = data['states'], data['rules']
    require(isinstance(states, dict) and set(states) == set(story), '观察值须逐一覆盖全部且仅叙事格')
    require(isinstance(rules, list) and rules, '至少指定一条检查要求')
    expected = {}
    for rule in rules:
        checks = rule['expect']
        require(isinstance(checks, dict) and checks and cells(rule['cells'], '规则'), '规则不能为空')
        for pos in rule['cells']:
            require(pos in story, f'{pos} 不属于叙事')
            for key, target in checks.items():
                require(type(target) in (str, int) and str(target).strip(), f'{pos} {key} 预期值无效')
                require(expected.setdefault((pos, key), target) == target, f'{pos} {key} 规则冲突')
    require({p for p, k in expected} == set(story), '每个叙事格至少需要一项明确检查要求')
    errors = []
    for (pos, key), target in expected.items():
        require(isinstance(states[pos], dict), f'{pos} 观察记录格式错误')
        actual = states[pos].get(key)
        if type(actual) != type(target) or actual != target:
            errors.append(f'{pos} {key} 预期 {target}，记录 {actual if actual is not None else "未核验"}')
    return dict(phase=phase, order=story, exclude=refs+blank, issues=errors,
                record_check='MISMATCH' if errors else 'MATCH', visual_qa='UNVERIFIED')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('python3 check_sequence.py 任务.json')
    try:
        payload = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'), object_pairs_hook=unique_keys)
        result = validate(payload)
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as error:
        sys.exit(f'结构检查失败 {error}')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(1 if result['issues'] else 0)
