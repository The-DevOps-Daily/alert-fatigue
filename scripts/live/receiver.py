"""Webhook receiver: append every Alertmanager notification to a JSONL file with its arrival time."""
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer

port, out = int(sys.argv[1]), sys.argv[2]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with open(out, "a") as f:
            f.write(json.dumps(dict(t=time.time(), path=self.path, payload=json.loads(body))) + "\n")
        self.send_response(200)
        self.end_headers()


HTTPServer(("127.0.0.1", port), H).serve_forever()
