"""Cloudflare R2, where the backups live, with the standard library. The keys stay in the cluster's own secret."""
import base64
import hashlib
import hmac
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from agent import kubectl

def keys():
    data = kubectl("-n", "chesskernel", "get", "secret", "r2-backup-credentials")["data"]
    found = {k: base64.b64decode(v).decode().strip() for k, v in data.items()}
    env = {e["name"]: e.get("value") or found.get(((e.get("valueFrom") or {}).get("secretKeyRef") or {}).get("key"))
           for c in kubectl("-n", "chesskernel", "get", "cronjobs")["items"] for b in c["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"] for e in b.get("env", [])}
    return env["R2_ENDPOINT"], env["R2_BUCKET"], env["AWS_ACCESS_KEY_ID"], env["AWS_SECRET_ACCESS_KEY"]

def signed(method, endpoint, bucket, key_id, secret, path="", query=None, body=b"", now=None):
    """The request of S3, signature version 4."""
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = urllib.parse.urlparse(endpoint).netloc
    where = "/" + bucket + ("/" + urllib.parse.quote(path, safe="/-_.~") if path else "")
    asked = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}" for k, v in sorted((query or {}).items()))
    content = hashlib.sha256(body).hexdigest()
    heads = {"host": host, "x-amz-content-sha256": content, "x-amz-date": stamp}
    names = ";".join(sorted(heads))
    canon = "\n".join([method, where, asked, *(f"{k}:{heads[k]}" for k in sorted(heads)), "", names, content])
    scope = f"{day}/auto/s3/aws4_request"
    key = ("AWS4" + secret).encode()
    for part in (day, "auto", "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    sign = hmac.new(key, f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canon.encode()).hexdigest()}".encode(), hashlib.sha256).hexdigest()
    return urllib.request.Request(f"https://{host}{where}" + (f"?{asked}" if asked else ""), body if method == "PUT" else None,
                                  {**{k: v for k, v in heads.items() if k != "host"}, "Authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={names}, Signature={sign}"}, method=method)

def call(method, path="", query=None, body=b""):
    with urllib.request.urlopen(signed(method, *keys(), path, query, body), timeout=300) as res:
        return res.read()

def put(path, body):
    call("PUT", path, body=body)

def names(folder):
    """The files of a folder, the oldest first. Our file names begin with the date."""
    return sorted(re.findall(r"<Key>([^<]+)</Key>", call("GET", query={"list-type": "2", "prefix": folder + "/"}).decode()))

def delete(path):
    call("DELETE", path)
