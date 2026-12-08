"""Lucern - servicio de embeddings ligero (compatible con la API del vector-embedder de OpenContracts).

Calcula vectores de 384 dimensiones con la tecnica de "hashing" de palabras y bigramas,
sin descargar modelos. Sirve para que la busqueda vectorial (pgvector) de OpenContracts
funcione sin internet ni GPU en la maquina de la demostracion.
Endpoints: POST /embeddings {"text": str} -> {"embeddings": [[...]]}
           POST /embeddings/batch {"texts": [str]} -> {"embeddings": [[...], ...]}
"""
import hashlib, json, math, re, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 384
STOP = set("de la el los las y o a en por para con sin del al que se su sus un una es lo como mas pero".split())

def tokens(text):
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    words = [w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP]
    return words + [a + "_" + b for a, b in zip(words, words[1:])]

def embed(text):
    v = [0.0] * DIM
    for tok in tokens(text or ""):
        h = int.from_bytes(hashlib.md5(tok.encode()).digest()[:8], "big")
        v[h % DIM] += 1.0 if (h >> 63) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    if n == 1.0 and not any(v):
        v[0] = 1.0
    return [x / n for x in v]

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self._send(200, {"status": "ok", "dimension": DIM})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path.rstrip("/") == "/embeddings":
            return self._send(200, {"embeddings": [embed(body.get("text", ""))]})
        if self.path.rstrip("/") == "/embeddings/batch":
            return self._send(200, {"embeddings": [embed(t) for t in body.get("texts", [])]})
        self._send(404, {"error": "no encontrado"})
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
