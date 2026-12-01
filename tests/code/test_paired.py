#!/usr/bin/env python3
"""Check `paired.py` sign-test verdict direction on tied pairs and CLI
parameter bounds (`--min-pairs`, `--alpha`).

	python3 test_paired.py     # a few seconds

No GPU, no network.
"""

import os
import sys
import json
import shutil
import tempfile
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, 'skills',
	'auto-optimize-code', 'scripts'))
sys.path.insert(0, SCRIPTS)

import autoopt
import test_runner as tr

PAIRED = os.path.join(SCRIPTS, 'paired.py')

PROBE = """import json, sys

side, state_prefix, spec_path = sys.argv[1], sys.argv[2], sys.argv[3]
count_path = state_prefix + '.' + side
try:
	with open(count_path) as handle:
		call_idx = int(handle.read().strip()) + 1
except OSError:
	call_idx = 0
with open(count_path, 'w') as handle:
	handle.write(str(call_idx))

spec = json.load(open(spec_path))
if call_idx == 0:
	value = spec['warm'][side]
else:
	pair = spec['pairs'][call_idx - 1]
	value = pair[side]
print(value)
"""


def run_sequence(base, name, pairs, extra_flags=(), json_mode=True):
	folder = os.path.join(base, name)
	side_a = os.path.join(folder, 'a')
	side_b = os.path.join(folder, 'b')
	os.makedirs(side_a, exist_ok=True)
	os.makedirs(side_b, exist_ok=True)
	probe_path = os.path.join(folder, 'probe.py')
	spec_path = os.path.join(folder, 'spec.json')
	state_prefix = os.path.join(folder, 'count')

	with open(probe_path, 'w') as out:
		out.write(PROBE)

	with open(spec_path, 'w') as out:
		json.dump({'warm': {'a': 1.0, 'b': 1.0},
			'pairs': [{'a': a, 'b': b} for a, b in pairs]}, out)

	cmd = '{} {} {{side}} {} {}'.format(
		sys.executable, probe_path, state_prefix, spec_path)
	argv = [sys.executable, PAIRED, '--a', side_a, '--b', side_b,
		'--cmd', cmd] + (['--json'] if json_mode else []) + list(extra_flags)
	return subprocess.run(argv, capture_output=True, text=True)


def main():
	suite = tr.Suite()
	base = tempfile.mkdtemp(prefix='paired-ties-')

	try:
		# Control: 9 unanimous wins with no ties under default --direction min.
		done = run_sequence(base, 'control-min', [(1.0, 0.9)] * 12)
		data = json.loads(done.stdout)
		suite.equal('control: 9/9 wins with no ties resolves as B better',
			(done.returncode, data['pairs'], data['b_better_in'],
			data['verdict'], data['stopped_by']),
			(0, 9, 9, 'B better', 'sign test'))

		# 1. Default flags (--direction min): 10 exact ties + 9 wins (0 losses).
		# median(diffs) == 0.0, sign_test(9, 0) = 0.00390625 < 0.005.
		seq_min_odd = [(1.0, 1.0)] * 10 + [(1.0, 0.9)] * 14
		done = run_sequence(base, 'min-odd-ties', seq_min_odd)
		data = json.loads(done.stdout)
		suite.equal('min direction: 10 ties + 9 wins (median 0) is B better',
			(done.returncode, data['pairs'], data['b_better_in'],
			data['median_b_minus_a'], data['verdict'], data['stopped_by']),
			(0, 19, 9, 0.0, 'B better', 'sign test'))

		# Plain-text summary line agrees with b_better_in on 10 ties + 9 wins.
		text_done = run_sequence(base, 'min-odd-text', seq_min_odd,
			json_mode=False)
		suite.check('plain-text summary says B better on 10 ties + 9 wins',
			text_done.returncode == 0 and 'B better in 9/19' in
			text_done.stdout and '-> B better' in text_done.stdout,
			text_done.stdout)

		# 2. Even pair count (--direction min): 11 ties + 9 wins = 20 pairs.
		seq_min_even = [(1.0, 1.0)] * 11 + [(1.0, 0.9)] * 13
		done = run_sequence(base, 'min-even-ties', seq_min_even)
		data = json.loads(done.stdout)
		suite.equal('min direction: 11 ties + 9 wins (20 pairs, median 0) is '
			'B better', (done.returncode, data['pairs'], data['b_better_in'],
			data['median_b_minus_a'], data['verdict']),
			(0, 20, 9, 0.0, 'B better'))

		# 3. Ties + 1 outlier loss + 9 wins (--direction min, --alpha 0.025):
		# diffs has nine -0.1, nine 0.0, one +5.0 -> median == 0.0, p = 0.0195.
		seq_outlier = [(1.0, 1.0)] * 9 + [(1.0, 6.0)] + [(1.0, 0.9)] * 9
		done = run_sequence(base, 'min-outlier-ties', seq_outlier,
			extra_flags=('--alpha', '0.025'))
		data = json.loads(done.stdout)
		suite.equal('min direction: 9 wins, 1 outlier loss, 9 ties (median 0) '
			'is B better', (done.returncode, data['pairs'],
			data['b_better_in'], data['median_b_minus_a'], data['verdict']),
			(0, 19, 9, 0.0, 'B better'))

		# 4. --direction max: 10 ties + 9 losses where B < A (0 wins, 9 losses).
		# median(diffs) == 0.0, sign_test(0, 9) = 0.00390625 < 0.005 -> B worse.
		seq_max_odd = [(10.0, 10.0)] * 10 + [(10.0, 9.0)] * 14
		done = run_sequence(base, 'max-odd-losses', seq_max_odd,
			extra_flags=('--direction', 'max'))
		data = json.loads(done.stdout)
		suite.equal('max direction: 10 ties + 9 losses (0 wins, median 0) is '
			'B worse', (done.returncode, data['pairs'], data['b_better_in'],
			data['median_b_minus_a'], data['verdict'], data['stopped_by']),
			(0, 19, 0, 0.0, 'B worse', 'sign test'))

		# 5. --direction max even pair count: 11 ties + 9 losses = 20 pairs.
		seq_max_even = [(10.0, 10.0)] * 11 + [(10.0, 9.0)] * 13
		done = run_sequence(base, 'max-even-losses', seq_max_even,
			extra_flags=('--direction', 'max'))
		data = json.loads(done.stdout)
		suite.equal('max direction: 11 ties + 9 losses (20 pairs, median 0) '
			'is B worse', (done.returncode, data['pairs'],
			data['b_better_in'], data['median_b_minus_a'], data['verdict']),
			(0, 20, 0, 0.0, 'B worse'))

		# 6. autoopt.run_paired propagates B better on 10 ties + 9 wins.
		rp_dir = os.path.join(base, 'run-paired')
		rp_a = os.path.join(rp_dir, 'a')
		rp_b = os.path.join(rp_dir, 'b')
		os.makedirs(rp_a, exist_ok=True)
		os.makedirs(rp_b, exist_ok=True)
		rp_probe = os.path.join(rp_dir, 'probe.py')
		rp_spec = os.path.join(rp_dir, 'spec.json')
		rp_state = os.path.join(rp_dir, 'count')

		with open(rp_probe, 'w') as out:
			out.write(PROBE)

		with open(rp_spec, 'w') as out:
			json.dump({'warm': {'a': 1.0, 'b': 1.0},
				'pairs': [{'a': a, 'b': b} for a, b in seq_min_odd]}, out)

		rp_cmd = '{} {} {{side}} {} {} # {{src}}'.format(
			sys.executable, rp_probe, rp_state, rp_spec)
		rp = autoopt.run_paired({'checks': {'time': rp_cmd}}, rp_a, rp_b,
			os.path.join(rp_dir, 'paired.log'))
		suite.equal('autoopt.run_paired records B better on 10 ties + 9 wins',
			(rp['verdict'], rp['wins'], rp['pairs'], rp['median']),
			('B better', 9, 19, 0.0))

		# 7. --min-pairs < 1 is refused before running the command.
		for bad_min in ('0', '-2'):
			done = subprocess.run([sys.executable, PAIRED, '--a', base, '--b',
				base, '--cmd', 'false', '--min-pairs', bad_min],
				capture_output=True, text=True)
			suite.check('paired.py refuses --min-pairs {}'.format(bad_min),
				done.returncode != 0 and '--min-pairs' in done.stderr and
				'failed (exit' not in done.stderr, done.stderr)

		# 8. --alpha outside (0, 1] is refused before running the command.
		for bad_alpha in ('0', '-0.01', '1.5', '5', 'nan', 'inf'):
			done = subprocess.run([sys.executable, PAIRED, '--a', base, '--b',
				base, '--cmd', 'false', '--alpha', bad_alpha],
				capture_output=True, text=True)
			suite.check('paired.py refuses --alpha {}'.format(bad_alpha),
				done.returncode != 0 and '--alpha' in done.stderr and
				'failed (exit' not in done.stderr, done.stderr)
	finally:
		shutil.rmtree(base, ignore_errors=True)

	print('\n{} passed, {} failed'.format(len(suite.passed), len(suite.failed)))

	for failure in suite.failed:
		print('  - {}'.format(failure))

	return 1 if suite.failed else 0


if __name__ == '__main__':
	sys.exit(main())
