# -*- coding: utf-8 -*-
"""本地语义记忆服务

接口
  GET  /                                      健康检查
  POST /embed     {"texts":[]}                向量
  POST /recall?limit=5&max_distance=0.5       语义召回，body 直接是查询原文
  POST /index?conv=xxx                        写入一轮，body 是 "用户原文<<<SPLIT>>>我的回答"

环境变量
  WEAVIATE_API_KEY   Weaviate 的 API Key（Dify 的 docker/.env 里 WEAVIATE_API_KEY）
  WEAVIATE_CONTAINER Weaviate 容器名，默认 docker-weaviate-1
  EMBED_CACHE_DIR    向量模型缓存目录，默认 ~/.cache/embed-models
  HF_ENDPOINT        模型下载源，默认 https://hf-mirror.com
"""
import os, json, sys, time, subprocess, threading, urllib.request, urllib.error
from urllib.parse import urlparse, parse_qs
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from fastembed import TextEmbedding

DIM = 512
WKEY = os.environ.get("WEAVIATE_API_KEY", "")
WCONTAINER = os.environ.get("WEAVIATE_CONTAINER", "docker-weaviate-1")
CACHE_DIR = os.environ.get("EMBED_CACHE_DIR") or os.path.expanduser("~/.cache/embed-models")
SPLIT = "<<<SPLIT>>>"
MODEL = TextEmbedding(model_name="BAAI/bge-small-zh-v1.5", cache_dir=CACHE_DIR)
MLOCK = threading.Lock()
_IP = {"v": None, "t": 0}


def weaviate_ip():
    now = time.time()
    if _IP["v"] and now - _IP["t"] < 120:
        return _IP["v"]
    out = subprocess.check_output(
        ["docker", "inspect", WCONTAINER, "--format",
         "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}"], text=True, timeout=10)
    ip = out.split()[0]
    _IP.update(v=ip, t=now)
    return ip


def wcall(method, path, body=None):
    url = "http://%s:8080%s" % (weaviate_ip(), path)
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + WKEY})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def embed(texts):
    with MLOCK:
        return [list(map(float, v)) for v in MODEL.embed(texts)]


def ensure_schema():
    for _ in range(3):
        try:
            s, b = wcall("GET", "/v1/schema")
            if s == 200 and "AgentTurn" not in json.dumps(b):
                wcall("POST", "/v1/schema", {"class": "AgentTurn", "vectorizer": "none", "properties": [
                    {"name": "user_text", "dataType": ["text"]},
                    {"name": "assistant_text", "dataType": ["text"]},
                    {"name": "conv_id", "dataType": ["text"]},
                    {"name": "turn_no", "dataType": ["int"]},
                    {"name": "ts", "dataType": ["text"]}]})
            return True
        except Exception:
            time.sleep(3)
    return False


class S(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class H(BaseHTTPRequestHandler):
    def _send(self, obj):
        out = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def _read(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n) if n else b""
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "json" in ctype:
            try:
                return json.loads(raw or b"{}"), {}
            except Exception:
                return {}, {"_raw": raw.decode("utf-8", "ignore")}
        return {"_raw": raw.decode("utf-8", "ignore")}, {"limit": parse_qs(urlparse(self.path).query).get("limit", [""])[0],
                                                        "max_distance": parse_qs(urlparse(self.path).query).get("max_distance", [""])[0],
                                                        "conv": parse_qs(urlparse(self.path).query).get("conv", [""])[0]}

    def do_GET(self):
        try:
            s, b = wcall("GET", "/v1/schema")
            cur = wcall("POST", "/v1/graphql", {"query": "{ Aggregate { AgentTurn { meta { count } } } }"})
            cnt = 0
            try:
                cnt = cur[1]["data"]["Aggregate"]["AgentTurn"][0]["meta"]["count"]
            except Exception:
                pass
            self._send({"ok": True, "weaviate": s, "count": cnt, "dim": DIM})
        except Exception as e:
            self._send({"ok": False, "error": str(e)})

    def do_POST(self):
        body, qp = self._read()
        path = urlparse(self.path).path

        if path.startswith("/embed"):
            texts = body.get("texts") or ([body["text"]] if body.get("text") else [])
            if not texts:
                return self._send({"vectors": [], "dim": DIM})
            vecs = embed(texts)
            return self._send({"vectors": vecs, "dim": len(vecs[0])})

        if path.startswith("/index"):
            raw = body.get("_raw")
            if raw is not None:
                parts = raw.split(SPLIT)
                u = (parts[0] if parts else "").strip()
                a = (parts[1] if len(parts) > 1 else "").strip()
                conv = qp.get("conv", "")
            else:
                u = (body.get("user") or "").strip()
                a = (body.get("assistant") or "").strip()
                conv = str(body.get("conv") or "")
            if not u and not a:
                return self._send({"ok": False, "error": "empty"})
            vec = embed([u + "\n" + a])[0]
            s, b = wcall("POST", "/v1/objects", {"class": "AgentTurn", "vector": vec, "properties": {
                "user_text": u[:2000], "assistant_text": a[:4000],
                "conv_id": conv[:80], "turn_no": 0,
                "ts": time.strftime("%Y-%m-%d %H:%M:%S")}})
            return self._send({"ok": s in (200, 201), "status": s})

        if path.startswith("/recall"):
            q = (body.get("query") or body.get("_raw") or "").strip()
            if len(q) < 2:
                return self._send({"ok": True, "text": "", "hits": []})
            try:
                limit = int(body.get("limit") or qp.get("limit") or 6)
            except Exception:
                limit = 6
            try:
                maxd = float(body.get("max_distance") or qp.get("max_distance") or 0.5)
            except Exception:
                maxd = 0.5
            qv = embed([q])[0]
            g = '{ Get { AgentTurn(nearVector: {vector: %s}, limit: %d) { user_text assistant_text ts _additional { distance } } } }' % (json.dumps(qv), max(limit * 3, 12))
            s, b = wcall("POST", "/v1/graphql", {"query": g})
            try:
                rows = b["data"]["Get"]["AgentTurn"]
            except Exception:
                return self._send({"ok": False, "error": str(b)[:200]})
            seen = set()
            hits = []
            for r in rows:
                d = r["_additional"]["distance"]
                u = (r.get("user_text") or "").strip()
                if d > maxd or u in seen:
                    continue
                seen.add(u)
                hits.append({"user": u[:300], "assistant": (r.get("assistant_text") or "")[:300],
                             "ts": r.get("ts", ""), "d": round(d, 3)})
            hits = hits[:limit]
            if hits:
                lines = ["%d. (%s) 他说：%s\n   你当时回：%s" % (i, h["ts"][:16], h["user"], h["assistant"])
                         for i, h in enumerate(hits, 1)]
                text = "\n".join(lines)
            else:
                text = ""
            return self._send({"ok": True, "text": text, "hits": hits})

        return self._send({"ok": False, "error": "unknown path " + path})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 11435
    ensure_schema()
    print("memory server on %d" % port, flush=True)
    S(("0.0.0.0", port), H).serve_forever()