"""Opt-in final-image release gate; never uses an existing volume or host port.

FPMEASURE_CONTAINER_IMAGE must name an already built local image. A skipped test
does not satisfy deployment acceptance. Docker calls are bounded and raw process
errors (which could contain environment/configuration) are never printed.
"""

import json
import os
import re
import subprocess
from uuid import uuid4

import pytest


def docker(*args, input=None, timeout=20):
    try:
        result = subprocess.run(
            ["docker", *args],
            input=input,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError(
            "Docker unavailable or timed out; container gate NOT RUN"
        ) from None
    if result.returncode:
        raise RuntimeError(
            "Docker operation failed; inspect the scoped fixture privately"
        )
    return result.stdout.strip()


PROBE = r"""
import json,os,secrets,sqlite3,stat,subprocess,time,urllib.error,urllib.request
assert os.geteuid()>0 and os.getegid()>0
assert not os.stat('/data').st_mode & stat.S_IWOTH
stage=os.environ['VERIFY_STAGE']
db='/data/original.sqlite' if stage=='write' else '/data/restored.sqlite'
key,other=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
config=dict(db_path=db,public_url='http://127.0.0.1:8766',host='127.0.0.1',port=8766,
    credentials={key:'synthetic-workspace',other:'other-workspace'})
env={**os.environ,'FPMEASURE_RUNTIME_JSON':json.dumps(config),'PORT':'8766'}
child=subprocess.Popen(['fpmeasure-service'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def request(method,path,body=None,token=key):
    headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'}
    data=None if body is None else json.dumps(body).encode()
    req=urllib.request.Request('http://127.0.0.1:8766'+path,data=data,headers=headers,method=method)
    try:
        with urllib.request.urlopen(req,timeout=2) as response:
            return response.status,json.load(response)
    except urllib.error.HTTPError as error:
        return error.code,None
try:
    deadline=time.monotonic()+15
    while True:
        assert child.poll() is None,'service exited before readiness'
        try:
            if request('GET','/health')[0]==200:break
        except (OSError,urllib.error.URLError):pass
        assert time.monotonic()<deadline,'service readiness timeout'
        time.sleep(.1)
    assert request('GET','/v1/products',token='invalid-fixture-token')[0]==401
    if stage=='write':
        for i,count in enumerate([7,19]):
            status,product=request('POST','/v1/products',dict(slug='nonroot-'+str(i),
                name='Synthetic '+str(i),android_package='com.example.nonroot'+str(i)))
            assert status==201
            assert product['config']['measurement_mode']=='aggregate'
            status,_=request('POST','/v1/products/'+product['id']+'/imports/outcomes',
                dict(source='synthetic',rows=[dict(day='2026-11-01',channel='google',
                campaign='synthetic-'+str(i),country='PL',platform='android',installs=count)]))
            assert status==200
    status,products=request('GET','/v1/products')
    assert status==200 and len(products)==2
    assert request('GET','/v1/products',token=other)==(200,[])
    for product in products:
        status,report=request('GET','/v1/products/'+product['id']+'/report?since=2026-11-01&until=2026-11-01')
        assert status==200 and report['totals']==dict(clicks=None,installs=None)
        expected=7 if product['slug']=='nonroot-0' else 19
        assert report['aggregate_outcomes'][0]['installs']==expected
    if stage=='write':
        with sqlite3.connect(db) as source:
            target=sqlite3.connect('/data/restored.sqlite')
            source.backup(target)
            assert target.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            assert target.execute('PRAGMA foreign_key_check').fetchall()==[]
            target.close()
    print(json.dumps(dict(status='PASS',uid=os.geteuid(),gid=os.getegid(),stage=stage)))
finally:
    child.terminate()
    try:child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill();child.wait(timeout=5)
"""


@pytest.mark.skipif(
    not os.environ.get("FPMEASURE_CONTAINER_IMAGE"),
    reason="NOT RUN: set FPMEASURE_CONTAINER_IMAGE to an already built local candidate",
)
def test_final_image_runs_nonroot_and_recovers_persistent_sqlite():
    image = os.environ["FPMEASURE_CONTAINER_IMAGE"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@-]{0,255}", image):
        pytest.fail("Use a local image name or digest without command options")
    # No mutation until the actual daemon responds and a local image is pinned.
    assert docker("version", "--format", "{{.Server.Version}}", timeout=5)
    pinned = docker("image", "inspect", "--format", "{{.Id}}", image)
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", pinned)
    label = uuid4().hex
    identity = json.loads(
        docker(
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--label",
            "fpmeasure.nonroot-test=" + label,
            "--cap-drop=ALL",
            "--security-opt",
            "no-new-privileges",
            "--entrypoint",
            "python",
            pinned,
            "-c",
            "import os,json; "
            "print(json.dumps(dict(uid=os.geteuid(),gid=os.getegid())))",
        )
    )
    assert identity["uid"] > 0, "Final image's default process runs as root"
    assert identity["gid"] > 0, "Final image's default process retains root group"

    volume = "fpmeasure-nonroot-" + label
    container = "fpmeasure-nonroot-probe-" + label
    try:
        docker("volume", "create", "--label", "fpmeasure.nonroot-test=" + label, volume)
        for stage in ["write", "restore"]:
            result = json.loads(
                docker(
                    "run",
                    "--rm",
                    "--pull=never",
                    "--name",
                    container,
                    "--label",
                    "fpmeasure.nonroot-test=" + label,
                    "--network=none",
                    "--read-only",
                    "--cap-drop=ALL",
                    "--security-opt",
                    "no-new-privileges",
                    "--tmpfs",
                    "/tmp:rw,nosuid,nodev,mode=1777",
                    "--mount",
                    "type=volume,source=" + volume + ",target=/data",
                    "--env",
                    "VERIFY_STAGE=" + stage,
                    "--entrypoint",
                    "python",
                    "-i",
                    pinned,
                    "-",
                    input=PROBE,
                    timeout=45,
                )
            )
            assert result == {"status": "PASS", "stage": stage, **identity}
    finally:
        # Remove only resources carrying this invocation's unique label. A failed
        # cleanup is an explicit test error, never silently a completed gate.
        for kind, name in [("container", container), ("volume", volume)]:
            listing = [kind, "ls"] + (["--all"] if kind == "container" else [])
            matches = docker(
                *listing, "-q", "--filter", "label=fpmeasure.nonroot-test=" + label
            )
            if matches:
                docker(kind, "rm", "-f", name)
