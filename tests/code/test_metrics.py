#!/usr/bin/env python3
"""Check that metrics, gate thresholds/tolerances, config numbers and
dashboard JSON reject booleans and non-finite floats (NaN, +/-Infinity).

	python3 test_metrics.py     # a few seconds

Real searches in a temporary directory, driven with the real scripts. No
GPU, no network.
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
sys.path.insert(0, os.path.join(SCRIPTS, 'dashboard'))

import autoopt
import monitor_writer
import test_runner

AUTOOPT = test_runner.AUTOOPT
RUNNER = test_runner.RUNNER

os.environ['AUTOOPT_SKIP_SPEC_CHECK'] = '1'
os.environ['AUTOOPT_SKIP_QUIET_CHECK'] = '1'

BENCH_TEMPLATE = """import argparse, json, os

inf = float('inf')

parser = argparse.ArgumentParser()
parser.add_argument('--seed', type=int, required=True)
parser.add_argument('--out', required=True)
args = parser.parse_args()

PAYLOADS = {payloads}
payload = PAYLOADS.get(args.seed, PAYLOADS[-1])
os.makedirs(args.out, exist_ok=True)
with open(os.path.join(args.out, 'metrics.json'), 'w') as out:
	json.dump(payload, out)
"""


def strict_loads(text):
	"""RFC 8259 JSON parse, matching browser JSON.parse()."""

	def forbid(token):
		raise ValueError('non-finite JSON token: ' + token)

	return json.loads(text, parse_constant=forbid)


def write_bench(directory, payloads):
	with open(os.path.join(directory, 'bench.py'), 'w') as out:
		out.write(BENCH_TEMPLATE.format(payloads=repr(payloads)))


def run_cmd(*args):
	return subprocess.run([sys.executable] + list(args), capture_output=True,
		text=True)


def add_case(search, identifier, payloads):
	test_runner.call([AUTOOPT, 'new', search, '--id', str(identifier),
		'--title', 'case {}'.format(identifier), '--category', 'MICRO'])
	directory = autoopt.iteration_dir(search, identifier)
	write_bench(directory, payloads)
	done = run_cmd(RUNNER, directory)
	return done, autoopt.load_result(search, identifier)


def main():
	suite = test_runner.Suite()
	base = tempfile.mkdtemp(prefix='metrics-')

	try:
		work = os.path.join(base, 'work')
		os.makedirs(work)
		staging = os.path.join(base, 'staging')
		os.makedirs(staging)
		write_bench(staging, {-1: {'objective': 1.0,
			'gates': {'mismatch': 0, 'snr': 20.0},
			'observers': {'obs': 5.0}}})

		test_runner.call([AUTOOPT, 'init', work, '--task', 'finite metrics',
			'--command', 'python3 bench.py --seed {seed} --out {out}',
			'--objective', 'seconds', '--direction', 'min', '--no-gpu',
			'--runs', '3', '--no-staged', '--promote', 'orchestrator',
			'--gates', json.dumps([
				{'name': 'mismatch', 'op': '==', 'threshold': 0},
				{'name': 'snr', 'op': '>=', 'threshold': 10.0},
			]),
			'--observers', 'obs',
			'--copy', os.path.join(staging, 'bench.py')])
		search = os.path.join(work, 'autooptimize')
		test_runner.call([RUNNER, autoopt.iteration_dir(search, 0)])

		# 1. Boolean gate (`false`) must not coerce to 0.0 and pass `== 0`.
		done, res = add_case(search, 1, {-1: {'objective': 0.5,
			'gates': {'mismatch': False, 'snr': 20.0},
			'observers': {'obs': 5.0}}})
		suite.check('boolean gate value False is rejected, not 0.0',
			done.returncode == 2 and res is not None
			and res['status'] == 'error' and res['n_runs'] == 0
			and 'mismatch' in res['failures'][0]['error'], res)

		# 2. +Infinity gate must not pass `>=` or write non-RFC-8259 JSON.
		done, res = add_case(search, 2, {-1: {'objective': 0.5,
			'gates': {'mismatch': 0, 'snr': float('inf')},
			'observers': {'obs': 5.0}}})
		raw_two = os.path.join(autoopt.iteration_dir(search, 2), 'result.json')
		strict_ok = False
		if os.path.isfile(raw_two):
			try:
				strict_loads(open(raw_two).read())
				strict_ok = True
			except ValueError:
				strict_ok = False
		suite.check('+Infinity gate is rejected and result.json stays valid '
			'RFC 8259 JSON', done.returncode == 2 and res is not None
			and res['status'] == 'error' and strict_ok
			and 'snr' in res['failures'][0]['error'], (done.returncode, res))

		# 3. -Infinity objective across seeds must fail cleanly, not crash.
		done, res = add_case(search, 3, {-1: {'objective': float('-inf'),
			'gates': {'mismatch': 0, 'snr': 20.0},
			'observers': {'obs': 5.0}}})
		suite.check('-Infinity objective fails seed 0 cleanly without '
			'crashing aggregation', done.returncode == 2 and res is not None
			and res['status'] == 'error' and res['n_runs'] == 0
			and 'objective' in res['failures'][0]['error'],
			(done.returncode, done.stderr[-300:], res))

		# 4. Boolean objective (`false`) must not coerce to 0.0.
		done, res = add_case(search, 4, {-1: {'objective': False,
			'gates': {'mismatch': 0, 'snr': 20.0},
			'observers': {'obs': 5.0}}})
		suite.check('boolean objective False is rejected, not 0.0',
			done.returncode == 2 and res is not None
			and res['status'] == 'error'
			and 'objective' in res['failures'][0]['error'], res)

		# 5. Boolean and +/-Infinity observers drop to None without crashing.
		done, res = add_case(search, 5, {
			0: {'objective': 0.8, 'gates': {'mismatch': 0, 'snr': 20.0},
				'observers': {'obs': False}},
			1: {'objective': 0.8, 'gates': {'mismatch': 0, 'snr': 20.0},
				'observers': {'obs': float('inf')}},
			-1: {'objective': 0.8, 'gates': {'mismatch': 0, 'snr': 20.0},
				'observers': {'obs': 4.0}},
		})
		suite.check('boolean and +Infinity observers become None like NaN',
			done.returncode == 0 and res is not None and res['status'] == 'ok'
			and res['observers']['obs']['values'] == [4.0],
			(done.returncode, done.stderr[-300:], res))

		# Valid finite tol works end-to-end before testing refused configs.
		ok_cfg = run_cmd(AUTOOPT, 'config', search, '--set',
			'gates.mismatch.tol=1e-9', '--reason', 'allow rounding')
		done, res = add_case(search, 6, {-1: {'objective': 0.7,
			'gates': {'mismatch': 5e-10, 'snr': 20.0},
			'observers': {'obs': 5.0}}})
		suite.check('finite gate tol >= 0 is accepted and enforced',
			ok_cfg.returncode == 0 and res is not None
			and res['status'] == 'ok' and res['gates']['mismatch']['pass'],
			(ok_cfg.stderr, res))

		# 6. check_config / `config --set` rejects non-finite, boolean and
		# negative gate tolerances/thresholds, keep, busy_percent and floor.
		base_cfg = autoopt.load_config(search)
		for setting in ('gates.mismatch.threshold=nan',
				'gates.mismatch.threshold=inf',
				'gates.mismatch.tol=-0.01',
				'gates.mismatch.tol=inf',
				'keep.band_k=nan',
				'busy_percent=inf',
				'floor=nan'):
			bad = run_cmd(AUTOOPT, 'config', search, '--set', setting,
				'--reason', 'test')
			suite.check('config --set refuses {}'.format(setting),
				bad.returncode == 1, bad.stdout + bad.stderr)

		for label, bad_gate in (
				('boolean threshold', {'name': 'g', 'op': '==',
					'threshold': False}),
				('boolean tol', {'name': 'g', 'op': '==', 'threshold': 0,
					'tol': True}),
				('string tol', {'name': 'g', 'op': '==', 'threshold': 0,
					'tol': '1e-6'})):
			threw = False
			try:
				autoopt.check_config(dict(base_cfg, gates=[bad_gate]))
			except SystemExit:
				threw = True
			suite.check('check_config refuses ' + label, threw, bad_gate)

		# 7. monitor_writer.dumps turns +/-Infinity into null so browser
		# JSON.parse() never receives bare Infinity tokens.
		dumped = monitor_writer.dumps({'round': 1, 'pos': float('inf'),
			'neg': float('-inf'), 'nan': float('nan'), 'ok': 0.25})
		try:
			parsed = strict_loads(dumped)
		except ValueError as err:
			parsed = str(err)
		suite.equal('monitor_writer.dumps emits strict RFC 8259 JSON on '
			'+/-Infinity', parsed, {'round': 1, 'pos': None, 'neg': None,
			'nan': None, 'ok': 0.25})
	finally:
		shutil.rmtree(base, ignore_errors=True)

	print('\n{} passed, {} failed'.format(len(suite.passed),
		len(suite.failed)))

	for failure in suite.failed:
		print('  - {}'.format(failure))

	return 1 if suite.failed else 0


if __name__ == '__main__':
	sys.exit(main())
