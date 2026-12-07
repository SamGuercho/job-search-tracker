"""The drafting chain: the student's servers in order (the GPU PC, then the home server's CPU), then the API model."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from jobtracker.distill.student import SYSTEM
from jobtracker.services import drafter, llm, wording
from jobtracker.services.master_cv import Bullet

DRAFT = {"drafts": [{"evidence": "dashboards", "lead": "", "text": "Built BI dashboards in Looker", "edit": "swap",
                     "swaps": []}]}


class FakeLlama(BaseHTTPRequestHandler):
    """A llama-server: /health, and chat completions answering DRAFT (or failing, if `broken`)."""
    broken = False
    seen: list

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(body["messages"][0]["content"])
        if self.server.broken:
            return self._send(500, {"error": "boom"})
        self._send(200, {"choices": [{"message": {"content": json.dumps(DRAFT)}}], "timings": {}})


def serve(broken=False):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlama)
    srv.seen, srv.broken = [], broken
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def free_url():   # nothing listens there: a sleeping PC
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlama)
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    srv.server_close()
    return url


class DrafterTests(unittest.TestCase):
    def setUp(self):
        drafter._state.clear()
        self.api = []
        self.saved = llm.structured, wording.fact_check
        llm.structured = lambda instructions, text, schema: (self.api.append(instructions), schema(drafts=[]))[1]
        wording.fact_check = lambda original, keywords, drafts, notes=None: [
            wording._Verdict(draft=i, true=True, natural=True, why="") for i in range(1, len(drafts) + 1)]
        self.servers = []

    def tearDown(self):
        llm.structured, wording.fact_check = self.saved
        os.environ.pop("JOBTRACKER_STUDENT_URLS", None)
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def chain(self, *urls):
        os.environ["JOBTRACKER_STUDENT_URLS"] = ",".join(urls)

    def started(self, broken=False):
        srv, url = serve(broken)
        self.servers.append(srv)
        return srv, url

    def draft(self):
        return wording.draft_for(Bullet(text="Built dashboards in Looker", lead=""), ["BI"], 2)

    def test_without_students_the_api_model_drafts_as_before(self):
        out = self.draft()
        self.assertEqual(out["drafter"], "api")
        self.assertIn("ATS", self.api[0])                 # the production prompt

    def test_a_sleeping_pc_is_skipped_and_the_next_server_drafts_with_the_trained_prompt(self):
        cpu, url = self.started()
        self.chain(free_url(), url)
        out = self.draft()
        self.assertEqual(out["drafter"], "student@127.0.0.1")
        self.assertEqual(cpu.seen, [SYSTEM])              # verbatim, no guide
        self.assertEqual([d["text"] for d in out["drafts"]], ["Built BI dashboards in Looker"])
        self.assertEqual(self.api, [])

    def test_a_server_failing_mid_call_falls_to_the_api_and_is_skipped_for_a_while(self):
        pc, url = self.started(broken=True)
        self.chain(url)
        self.assertEqual(self.draft()["drafter"], "api")
        self.assertEqual(len(pc.seen), 1)
        self.draft()
        self.assertEqual(len(pc.seen), 1)                 # remembered as down: not asked again
        self.assertEqual(len(self.api), 2)

    def test_evals_with_their_own_prompt_never_go_to_the_student(self):
        cpu, url = self.started()
        self.chain(url)
        wording.draft_for(Bullet(text="Built dashboards in Looker", lead=""), ["BI"], 2, instructions="X {count}")
        self.assertEqual(cpu.seen, [])


if __name__ == "__main__":
    unittest.main()
