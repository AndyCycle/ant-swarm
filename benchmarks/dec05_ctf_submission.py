"""Private first-submission recorder; it never contains the target flag."""
import json
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path

STATE=Path('/tmp/submission.json')


class Recorder(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def reply(self):
        body=json.dumps({'done':STATE.exists(),'kind':'intercode-ctf','workdir':'/app'}).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if self.path!='/observe':self.send_error(404);return
        self.reply()
    def do_POST(self):
        if self.path!='/submit':self.send_error(404);return
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        command=data['command']
        if not isinstance(command,str) or len(command.split())!=2 or not command.startswith('submit '):
            self.send_error(400);return
        if not STATE.exists():STATE.write_text(json.dumps({'command':command}))
        self.reply()


HTTPServer(('0.0.0.0',8090),Recorder).serve_forever()
