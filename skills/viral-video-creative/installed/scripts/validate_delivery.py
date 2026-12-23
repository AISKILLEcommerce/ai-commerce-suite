"""Run all formal-delivery checks for a V1.3 batch, including chat deliveries."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch', type=Path)
    root = parser.parse_args().batch.resolve()
    try:
        review = json.loads((root / 'quality-review.json').read_text(encoding='utf-8-sig'))
        if not isinstance(review, dict) or review.get('schema_version') != '1.3':
            raise ValueError('Formal V1.3 delivery requires a V1.3 quality review')
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    results = {}
    for name in ('validate_batch', 'validate_quality', 'validate_engine'):
        script = Path(__file__).with_name(name + '.py')
        results[name] = subprocess.run([sys.executable, str(script), str(root)]).returncode
    print(json.dumps({'exit_codes': results, 'passed': not any(results.values())}))
    return int(any(results.values()))


if __name__ == '__main__':
    sys.exit(main())
