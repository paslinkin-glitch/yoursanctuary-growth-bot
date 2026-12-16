import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tempfile import TemporaryDirectory
import subprocess, os, sqlite3, contextlib
from db import GrowthDB
import shlex

def git(cwd,*args):
    return subprocess.check_output(["git","-C",str(cwd),*args], text=True, stderr=subprocess.DEVNULL).strip()

def commit(cwd, msg):
    git(cwd,"add","-A"); git(cwd,"commit","-m",msg)

@contextlib.contextmanager
def cd(path):
    old=Path.cwd()
    os.chdir(path)
    try: yield
    finally: os.chdir(old)

def configure(cwd):
    git(cwd,"config","user.name","test")
    git(cwd,"config","user.email","state-test@example.invalid")

def update_db(cwd,val):
    with sqlite3.connect(cwd/"state/growth.db") as c:
        c.execute("INSERT INTO test VALUES (?)",(val,))

def read_db(cwd):
    with sqlite3.connect(cwd/"state/growth.db") as c:
        return [row[0] for row in c.execute("SELECT value FROM test ORDER BY rowid")]

def setup(root):
    origin=root/"origin.git"; a=root/"bot"; b=root/"owner"
    git(root,"init","--bare","--initial-branch=main",str(origin))
    git(root,"clone",str(origin),str(a)); configure(a)
    (a/"state").mkdir()
    with sqlite3.connect(a/"state/growth.db") as c:
        c.execute("CREATE TABLE test(value TEXT)"); c.execute("INSERT INTO test VALUES ('initial')")
    (a/"readme").write_text("initial")
    commit(a,"initial"); git(a,"push","origin","main")
    git(root,"clone",str(origin),str(b)); configure(b)
    return a,b

def persist(a):
    with cd(a):
        GrowthDB(a/"state/growth.db").persist_cloud_state("main")

def owner_edit(b):
    (b/"readme").write_text("new owner text")
    commit(b,"owner edit"); git(b,"push","origin","main")

def remote_clone(root):
    c=root/"verify"
    git(root,"clone",str(root/"origin.git"),str(c))
    return c

for case in ("idle_behind", "normal_save", "concurrent_owner_edit", "concurrent_database_edit", "already_committed", "unrelated_local_commit", "race_after_fetch"):
    with TemporaryDirectory() as d:
        root=Path(d); a,b=setup(root)
        if case=="idle_behind":
            owner_edit(b); persist(a)
            c=remote_clone(root)
            assert git(c,"rev-parse","HEAD")==git(b,"rev-parse","HEAD") and read_db(c)==["initial"]
        elif case=="normal_save":
            update_db(a,"bot"); persist(a)
            c=remote_clone(root); assert read_db(c)==["initial","bot"]
        elif case=="concurrent_owner_edit":
            update_db(a,"bot"); owner_edit(b); persist(a)
            c=remote_clone(root); assert read_db(c)==["initial","bot"] and (c/"readme").read_text()=="new owner text"
        elif case=="concurrent_database_edit":
            update_db(a,"bot"); update_db(b,"owner"); commit(b,"owner state changed"); git(b,"push","origin","main")
            try: persist(a)
            except RuntimeError as e: assert "Remote SQLite state changed" in str(e)
            else: raise AssertionError("must fail closed")
            c=remote_clone(root); assert read_db(c)==["initial","owner"]
        elif case=="already_committed":
            update_db(a,"bot"); commit(a,"chore: update bot state [skip ci]"); owner_edit(b); persist(a)
            c=remote_clone(root); assert read_db(c)==["initial","bot"] and (c/"readme").read_text()=="new owner text"
        elif case == "race_after_fetch":
            update_db(a, "bot")
            (b/"readme").write_text("owner race")
            commit(b, "owner race")
            hook = a/".git/hooks/pre-push"
            hook.write_text("#!/bin/sh\nrm -- \"$0\"\ngit -C " + shlex.quote(str(b)) + " push origin main\n")
            hook.chmod(0o755)
            persist(a)
            c = remote_clone(root)
            assert read_db(c) == ["initial", "bot"] and (c/"readme").read_text() == "owner race"
        else:
            (a/"readme").write_text("unrelated local change"); commit(a,"unrelated local change"); owner_edit(b)
            try: persist(a)
            except RuntimeError as e: assert "Unexpected local commits" in str(e)
            else: raise AssertionError("must fail closed")
            c=remote_clone(root); assert (c/"readme").read_text()=="new owner text"
        print("PASS",case)
