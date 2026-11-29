"""From the repo root: VENV/bin/python -B probe.py <verify-output-dir> <new-probe-dir>."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import sqlite3
from statistics import median
import sys

ROOT = Path.cwd()
APP = ROOT / 'examples/reservations'
ARMS = ('ainpl-embedded', 'ainpl', 'python')


def traced_host():
    """Observe the unmodified application and real Python-to-Wasmtime C bindings."""
    db = Path(sys.argv[sys.argv.index('--db') + 1])
    events = []

    def audit(name, args):
        if name == 'ctypes.dlopen' and args[0] and 'wasmtime' in str(args[0]):
            events.append(['native-library', Path(args[0]).name])
        if name in ('os.posix_spawn', 'os.fork', 'os.forkpty', 'os.exec',
                    'os.system', 'subprocess.Popen', '_posixsubprocess.fork_exec'):
            raise RuntimeError('child launch in embedded host: ' + name)

    def observe(frame, event, arg):
        if event != 'call':
            return
        mod = frame.f_globals.get('__name__', '')
        if not mod.startswith('wasmtime.'):
            return
        method = frame.f_code.co_qualname
        if method in ('wasmtime_instance_new', 'wasmtime_func_call'):
            events.append([method])
        elif method == 'Instance.__init__':
            events.append([method, id(frame.f_locals['self']), id(frame.f_locals['store'])])
        elif method == 'Func.__call__':
            loc = frame.f_locals
            events.append([method, id(loc['self']), id(loc['store']), list(loc['params'])])
        elif method == 'Module.__init__':
            events.append([method, hashlib.sha256(frame.f_locals['wasm']).hexdigest()])

    sys.addaudithook(audit)
    sys.setprofile(observe)
    sys.path.insert(0, str(APP))
    try:
        runpy.run_path(str(APP / 'service.py'), run_name='__main__')
    finally:
        sys.setprofile(None)
        db.with_suffix(f'.{os.getpid()}.json').write_text(json.dumps(events, indent=2))


def individual_probe(replay, out):
    sys.path.insert(0, str(ROOT / 'benchmarks'))
    from reservation_runtime.client import Client

    db = out / 'seats.db'
    artifact = out / 'changeable.wasm'
    original = (replay / 'policy.wasm').read_bytes()
    artifact.write_bytes(original)
    record = {'events': [], 'contenders': [], 'wasm_sha256': hashlib.sha256(original).hexdigest()}

    def reopened():
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
            return [list(row) for row in conn.execute(
                'select performance, seat, owner from reservations order by performance,seat')]

    def check(host, cmd, status, expected, *, code=0, owner=None):
        result = host.call(cmd)
        assert result['reply'] == {'status': status, 'owner': owner} and result['exit'] == code, (cmd, result)
        actual = reopened()
        assert actual == expected, (cmd, result, actual, expected)
        record['events'].append([host.pid, cmd, result['reply'], actual])

    with Client('ainpl-embedded', db, artifact, binary=Path(__file__).resolve(), trace=True) as a, \
            Client('ainpl-embedded', db, artifact, trace=True) as b:
        seats = (713, 829)
        check(a, ['init'], 'ready', [])
        a.wait_event('begin_immediate')
        with closing(sqlite3.connect(db, isolation_level=None)) as gate:
            gate.execute('begin immediate')
            for peer, actor in ((a, 311), (b, 512)):
                peer.send(['book', *seats, actor])
            for peer in (a, b):
                conn = peer.wait_event('connection')
                assert (conn['busy_timeout'], conn['read_uncommitted'], conn['synchronous'],
                        conn['journal_mode']) == (1500, 0, 2, 'wal'), conn
                assert Path(conn['database']) == db
                conn['database'] = db.name
                record['contenders'].append([peer.pid, conn, peer.wait_event('begin_immediate')])
            gate.execute('commit')
        left, right = a.recv(), b.recv()
        assert left['exit'] == right['exit'] == 0
        assert {msg['reply']['status'] for msg in (left, right)} == {'booked', 'conflict'}
        winner = 311 if left['reply']['status'] == 'booked' else 512
        loser = 512 if winner == 311 else 311
        held = [[*seats, winner]]
        assert left['reply']['owner'] == right['reply']['owner'] == winner and reopened() == held
        record['race'] = [left['reply'], right['reply'], held]
        artifact.write_bytes(b'\x00asm\x01broken-for-review')
        check(a, ['cancel', *seats, loser, '--confirm'], 'forbidden', held, owner=winner)
        check(a, ['cancel', *seats, winner], 'confirmation_required', held, owner=winner)
        check(a, ['cancel', *seats, winner, '--confirm'], 'cancelled', [])
        check(a, ['book', *seats, loser], 'booked', [[*seats, loser]], owner=loser)
        with Client('ainpl-embedded', db, artifact) as c:
            check(c, ['book', 713, 830, 191], 'policy_error', [[*seats, loser]], code=1)
            artifact.write_bytes(original)
            check(c, ['book', 713, 830, 191], 'booked', [[*seats, loser], [713, 830, 191]], owner=191)
    with Client('ainpl-embedded', db, artifact) as restarted:
        check(restarted, ['show', *seats], 'held', [[*seats, loser], [713, 830, 191]], owner=loser)
    observed = json.loads(db.with_suffix(f'.{a.pid}.json').read_text())
    ct = Counter(event[0] for event in observed)
    funcs = [e for e in observed if e[0] == 'Func.__call__']
    assert ct['native-library'] and ct['Module.__init__'] == ct['Instance.__init__'] == ct['wasmtime_instance_new'] == 1, observed
    assert [e for e in observed if e[0] == 'Module.__init__'][0][1] == record['wasm_sha256']
    assert len(funcs) == ct['wasmtime_func_call'] == 5
    assert len({e[2] for e in funcs}) == 1
    assert funcs[0][1] == funcs[4][1] and funcs[1][1] == funcs[2][1] == funcs[3][1] != funcs[0][1]
    record['observed_binding_calls'] = observed
    return record


def crosscheck_timing(replay):
    path = replay / 'timing'
    def lines(filename):
        return [json.loads(l) for l in (path / filename).read_text().splitlines()]
    def dbrows(db):
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
            assert c.execute('pragma journal_mode').fetchone() == ('wal',)
            assert c.execute('pragma integrity_check').fetchall() == [('ok',)]
            return {(p, s): owner for p, s, owner in c.execute('select performance,seat,owner from reservations')}
    def quantiles(vals):
        return [median(vals), sorted(vals)[math.ceil(.95 * len(vals)) - 1]]
    cold = defaultdict(list)
    for x in lines('cold.jsonl'):
        arm = x['arm']
        assert x['event']['exit'] == 0 and x['event']['reply'] == {'status':'booked', 'owner':501}
        assert dbrows(path / x['db_file']) == {(1,1):501}
        cold[arm].append((x['received_ns'] - x['launched_ns']) / 1e6)
    grouped = defaultdict(list)
    for x in lines('requests.jsonl'):
        grouped[x['round'], x['workload'], x['arm']].append(x)
    warm = defaultdict(lambda: {'booked':0,'conflict':0,'elapsed':0,'latencies':[],'writer':[]})
    for cell in lines('cells.jsonl'):
        arm, workload = cell['arm'], cell['workload']
        agg = warm[arm, workload]
        agg['elapsed'] += cell['stopped_ns'] - cell['started_ns']
        state = {}
        for event in grouped[cell['round'], workload, arm]:
            cmd, reply = event['command'], event['reply']
            assert event['exit'] == 0
            seat = tuple(cmd[1:3])
            if reply['status'] == 'booked':
                assert cmd[3] == reply['owner'] and seat not in state
                state[seat] = cmd[3]
            elif reply['status'] == 'cancelled':
                assert state.pop(seat) == cmd[3]
            else:
                assert reply['status'] == 'conflict' and cmd[3] != reply['owner']
            if event['phase'] == 'steady':
                agg[reply['status']] += 1
                agg['latencies'].append((event['received_ns'] - event['sent_ns']) / 1e6)
                m = event['metrics']
                agg['writer'].append((m['done_ns'] - m['acquired_ns']) / 1e6)
        for event in grouped[cell['round'], workload, arm]:
            if event['reply']['status'] == 'conflict':
                assert state[tuple(event['command'][1:3])] == event['reply']['owner']
        assert state == dbrows(path / cell['db_file'])
    result = {}
    for arm in ARMS:
        assert len(cold[arm]) == 36
        entry = {'cold_total_ms_p50_p95':quantiles(cold[arm])}
        for load in ('low','hot'):
            w = warm[arm,load]
            assert len(w['latencies']) == 144
            entry[load] = {'actual_booked': w['booked'], 'actual_conflicts': w['conflict'],
                           'successful_bookings_per_s': w['booked'] * 1e9 / w['elapsed'],
                           'reply_p50_p95_ms': quantiles(w['latencies']),
                           'writer_p50_p95_ms': quantiles(w['writer'])}
        result[arm] = entry
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replay', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    replay, out = args.replay.resolve(), args.out.resolve()
    out.mkdir(exist_ok=False)
    result = {'independent': individual_probe(replay, out), 'timing':crosscheck_timing(replay)}
    (out / 'observations.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result['timing'], indent=2))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--db']:
        traced_host()
    else:
        main()
