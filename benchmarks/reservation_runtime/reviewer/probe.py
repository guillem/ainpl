"""Independent review using only public CLI, raw JSONL pipes, SQL and process signals."""
from contextlib import closing
from pathlib import Path
import json, os, shutil, signal, sqlite3, subprocess, sys, tempfile, time

root = Path.cwd()
scratch = Path(tempfile.mkdtemp(dir=root / "target", prefix="independent-"))
db = scratch / "seats.db"
asset = scratch / "policy.wasm"
hidden = scratch / "offline.wasm"
shutil.copy2(root / "target/runtime-review/policy.wasm", asset)
peers = []
def launch():
    p = subprocess.Popen([sys.executable, "-B", "examples/reservations/service.py", "--trace", "--arm", "ainpl", "--db", str(db), "--wasm", str(asset), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)
    peers.append(p)
    assert read(p) == {"pid":p.pid,"ready":True,"sqlite_version":sqlite3.sqlite_version}
    return p
def send(p,cmd):
    p.stdin.write(json.dumps(cmd)+"\n")
    p.stdin.flush()
def read(p):
    return json.loads(p.stdout.readline())
def ask(p,cmd):
    send(p,cmd)
    return read(p)
def status(p,cmd,s,owner=None,exit=0):
    got=ask(p,cmd)
    assert got=={"exit":exit,"reply":{"owner":owner,"status":s}},(cmd,got,s,owner)
def event(p,name,after):
    while True:
        data=json.loads(p.stderr.readline())
        if data["at_ns"] >= after and data["event"]==name:
            assert data["pid"]==p.pid
            return data
def stats(p):
    return ask(p,{"op":"stats"})["stats"]
def state():
    with closing(sqlite3.connect(db)) as c:
        return c.execute("SELECT performance,seat,owner FROM reservations ORDER BY 1,2").fetchall()
def finish(p):
    p.stdin.close()
    assert p.wait(timeout=8)==0
def terminate(_sig,_frame):
    raise TimeoutError()
signal.signal(signal.SIGALRM,terminate)
signal.alarm(35)
obs={}
try:
    a=launch()
    b=launch()
    status(a,["init"],"ready")
    with closing(sqlite3.connect(db,isolation_level=None,timeout=0)) as third:
        third.execute("BEGIN IMMEDIATE")
        t=time.monotonic_ns()
        send(a,["book",901,303,471])
        send(b,["book",901,303,582])
        for p in (a,b):
            entry=event(p,"connection",t)
            assert (entry["journal_mode"],entry["synchronous"],entry["busy_timeout"],entry["read_uncommitted"])==("wal",2,1500,0)
            event(p,"begin_immediate",t)
        third.execute("COMMIT")
    replies=[read(p) for p in (a,b)]
    assert sorted(r["reply"]["status"] for r in replies)==["booked","conflict"]
    k=[r["reply"]["status"] for r in replies].index("booked")
    winner,loser = ([471,582][k],[582,471][k])
    assert all(r["exit"]==0 and r["reply"]["owner"]==winner for r in replies)
    assert state()==[(901,303,winner)]
    obs["race"]={"host_pids":[a.pid,b.pid],"winning_customer":winner,"actual_replies":replies,"persisted":state()}
    warm=stats(a)
    rival=stats(b)
    assert warm["worker_pid"]!=rival["worker_pid"] and warm["instance_decisions"]==1
    asset.rename(hidden)
    status(a,["cancel",901,303,loser,"--confirm"],"forbidden",winner)
    status(a,["cancel",901,303,winner],"confirmation_required",winner)
    status(a,["cancel",901,303,winner,"--confirm"],"cancelled")
    status(a,["book",901,303,loser],"booked",loser)
    still=stats(a)
    assert warm["worker_pid"]==still["worker_pid"]
    assert [still[k] for k in ["starts","modules","instances","decisions","instance_decisions"]]==[1,1,1,5,5]
    obs["artifact_absent_with_warm_worker"]={"before":warm,"after":still,"persisted":state()}
    worker=still["worker_pid"]
    assert os.getpgid(worker)==a.pid
    os.kill(worker,signal.SIGSTOP)
    t=time.monotonic_ns()
    send(a,["cancel",901,303,loser,"--confirm"])
    assert event(a,"policy_call",t)["function"]=="cancel_plan"
    with closing(sqlite3.connect(db,isolation_level=None,timeout=0)) as probe:
        try: probe.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            assert exc.sqlite_errorcode & 255 == sqlite3.SQLITE_BUSY
        else: raise AssertionError("no in-flight write lock")
    os.kill(worker,signal.SIGKILL)
    failed=read(a)
    assert failed=={"exit":1,"reply":{"status":"policy_error","owner":None}}
    assert state()==[(901,303,loser)]
    status(b,["book",901,304,winner],"booked",winner)
    status(a,["cancel",901,303,loser,"--confirm"],"policy_error",exit=1)
    assert state()==[(901,303,loser),(901,304,winner)]
    hidden.rename(asset)
    status(a,["cancel",901,303,loser,"--confirm"],"cancelled")
    status(a,["book",901,303,winner],"booked",winner)
    after=stats(a)
    assert after["worker_pid"]!=worker
    assert [after[k] for k in ["starts","modules","instances","decisions","instance_decisions"]]==[3,2,2,7,2]
    obs["cancel_during_worker_loss"]={"failed_reply":failed,"new_runtime":after,"stored_after_rebook":state()}
    finish(a)
    finish(b)
    for pid in [rival["worker_pid"],after["worker_pid"]]:
        try: os.kill(pid,0)
        except ProcessLookupError: pass
        else: raise AssertionError("worker survived EOF")
    c=launch()
    status(c,["show",901,303],"held",winner)
    assert stats(c)["starts"]==0
    finish(c)
    obs["after_restart"]=state()
finally:
    for p in peers:
        if p.poll() is None:
            os.killpg(p.pid,signal.SIGKILL)
            p.wait(timeout=5)
(scratch/"result.json").write_text(json.dumps(obs,indent=2)+"\n")
print(scratch)
print(json.dumps(obs))
