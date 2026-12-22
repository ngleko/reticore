"""python3 -m unittest test_epidissect : capture, relecture, filtre, API locale et refus des autres hôtes."""
import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import epidissect as ed

ADVERT = bytes([4 << 2 | 1, 1, 0x5C]) + bytes(32) + bytes(4) + bytes(64) + bytes([0x82]) + b"Rooftop"
EPI = bytes([15 << 2 | 2, 0, 3]) + b"SESS" + bytes(4) + bytes(40) + bytes(16)


def log(raw, snr=6.5, rssi=-90):
    return {"raw_hex": bytes([round(snr * 4) & 0xFF, rssi & 0xFF]).hex() + raw.hex()}


class TestCapture(unittest.TestCase):
    def test_decode_noms_filtre(self):
        p = ed.packet_from_log(log(ADVERT), 0, 1, {"5c": "Demo Rooftop"})
        self.assertEqual((p["type"], p["path"], p["path_names"], p["snr"], p["rssi"]), ("ADVERT", ["5c"], ["Demo Rooftop"], 6.5, -90))
        self.assertTrue(ed.matches(p, ["advert", "rooftop"]) and ed.matches(p, ["5c"]))
        self.assertFalse(ed.matches(p, ["advert", "txt_msg"]))
        self.assertTrue(ed.matches(ed.packet_from_log(log(EPI), 0, 2), ["epilink"]))
        self.assertIn("Demo Rooftop", ed.text_line(p))

    def test_enregistrement_et_relecture(self):
        path = os.path.join(tempfile.mkdtemp(), "c.jsonl")
        with open(path, "w") as f:
            cap = ed.Capture(write=f)
            cap.add(log(ADVERT), 100.0)
            cap.add({"raw_hex": "zz"}, 101.0)            # illisible : ignorée, pas d'exception
            cap.add(log(EPI, -3.25, -110), 102.0)
        again = ed.Capture()
        again.load(path)
        self.assertEqual([p["type"] for p in again.all()], ["ADVERT", "RAW_CUSTOM"])
        self.assertEqual((again.all()[1]["snr"], again.all()[1]["rssi"]), (-3.25, -110))
        ps, last = again.since(1)
        self.assertEqual((len(ps), last), (1, 2))


class TestHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cap = ed.Capture()
        cls.cap.add(log(ADVERT), 100.0)
        cls.cap.add(log(EPI), 101.0)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), None)
        cls.port = cls.srv.server_address[1]
        cls.srv.RequestHandlerClass = ed.make_handler(cls.cap, None, cls.port)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def get(self, path, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"Host": host or f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        return r.status, r.read(), r.getheader("Content-Type")

    def test_api(self):
        st, body, _ = self.get("/api/frames?since=0")
        d = json.loads(body)
        self.assertEqual((st, d["last"], [p["type"] for p in d["frames"]]), (200, 2, ["ADVERT", "RAW_CUSTOM"]))
        raw = d["frames"][1]["raw"]
        st, body, _ = self.get(f"/api/dissect?raw={raw}&snr=1&rssi=-80&clair=1")
        d = json.loads(body)
        self.assertEqual((st, [l["n"] for l in d["layers"]], d["clear"]), (200, ["Radio LoRa", "MeshCore", "EpiLink"], "off"))
        self.assertEqual(self.get("/api/dissect?raw=abc")[0], 400)
        st, body, ctype = self.get("/api/save")
        lines = [json.loads(l) for l in body.decode().splitlines()]
        self.assertEqual((st, len(lines), ctype), (200, 2, "application/x-ndjson"))
        self.assertTrue(lines[0]["raw_hex"].endswith(ADVERT.hex()))

    def test_pages(self):
        for path, kind in (("/", "text/html"), ("/epidissect.js", "javascript"), ("/dissector.js", "javascript"), ("/style.css", "text/css")):
            st, body, ctype = self.get(path)
            self.assertEqual(st, 200, path)
            self.assertIn(kind, ctype)
        self.assertEqual(self.get("/../epidissect.py")[0], 404)

    def test_autre_hote_refuse(self):
        self.assertEqual(self.get("/api/frames", host="evil.example:80")[0], 403)
        self.assertEqual(self.get("/", host=f"localhost:{self.port}")[0], 200)



class TestPatchReticore(unittest.TestCase):
    def test_mode_dissect(self):
        import pathlib
        import subprocess
        import patch_reticore
        src = pathlib.Path(__file__).resolve().parent.parent / "reticore" / "reticore"
        text = src.read_text(encoding="utf-8")
        once = patch_reticore.patch(text)
        self.assertEqual(patch_reticore.patch(once), once, "idempotent")
        self.assertIn('  dissect)', once)
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write(once)
        self.assertEqual(subprocess.run(["bash", "-n", f.name]).returncode, 0)
        with self.assertRaises(ValueError):
            patch_reticore.patch("#!/bin/sh\necho autre script\n")


if __name__ == "__main__":
    unittest.main()
