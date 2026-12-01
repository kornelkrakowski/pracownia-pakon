"""Offline HTTP workflow for contact-sheet review and physical film assembly."""
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image
import tifffile

from app import LocalServer
from workstation import Workstation


def make_film(folder):
    """Three frames in the first fragment and two in the second, all synthetic."""
    y, x = np.indices((96,144))
    shape = np.sin(x / 5 + y / 12) + .8 * np.cos(x / 11 - y / 5)
    names = ["DX_ERROR", "DX_ERROR (2)", "DX_ERROR-3", "DX_ERROR", "DX_ERROR (2)"]
    tones = [np.full(x.shape,7000), 30000 + 9000*shape, np.full(x.shape,17000),
             42000 - 8500*shape, np.full(x.shape,53000)]
    paths = []
    for index, (name, tone) in enumerate(zip(names, tones)):
        part = folder / ("A" if index < 3 else "B")
        part.mkdir(exist_ok=True)
        path = part / (name+".tif")
        tifffile.imwrite(path, tone.astype(np.uint16), photometric="minisblack")
        paths.append(str(path))
    for part in ["A", "B"]:
        entries = [{"file":p.name,"edge_name":"  DX_ERROR  ","edge_number":-2147483648}
                   for p in (folder / part).glob("*.tif")]
        (folder / part / "roll.json").write_text(json.dumps({"frames":entries}),encoding="utf-8")
    return paths


class TestOperatorWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = make_film(self.root)
        self.output = self.root / "output"
        self.output.mkdir()
        self.station = Workstation(self.root / "storage")
        self.addCleanup(self.station.close)
        self.server = LocalServer(0,self.station,dialog=lambda _kind: [])
        thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, operation, body=None, raw=False):
        req = Request(self.server.url+"/api/"+operation)
        if body is not None:
            req.add_header("Content-Type","application/json")
            req.data = json.dumps(body).encode()
        with urlopen(req, timeout=7) as response:
            return response.read() if raw else json.load(response)

    def prepare(self):
        state = self.call("import", {"paths":self.paths[:3]})["state"]
        self.a = state["activeRollId"]
        self.ids_a = [f["id"] for f in state["frames"]]
        self.assertNotIn("DX_ERROR", state["name"].upper())
        self.assertTrue(all(f["dx"].get("edge_name") is None for f in state["frames"]))
        self.assertTrue(all("DX_ERROR" not in f["name"].upper() for f in state["frames"]))
        self.call("roll-rename",{"id":self.a,"name":"Początek"})
        self.b = self.call("roll-add",{"name":"Dalszy odcinek"})["state"]["activeRollId"]
        state = self.call("import",{"paths":self.paths[3:]})["state"]
        self.ids_b = [f["id"] for f in state["frames"]]
        self.assertEqual(len(state["rolls"]),2)
        return state

    def test_cross_roll_reviews_previews_filenames_and_atomic_invalid_marks(self):
        before = self.prepare()
        ids = [self.ids_a[1], self.ids_b[0]]
        state = self.call("frame-review",{"ids":ids,"review":"pick"})["state"]
        self.assertEqual(state["activeRollId"],self.b)
        self.assertGreater(state["projectRevision"],before["projectRevision"])
        catalog = self.call("project-frames")
        self.assertEqual(catalog["projectRevision"],state["projectRevision"])
        self.assertEqual([f["id"] for roll in catalog["rolls"] for f in roll["frames"] if f["review"]=="pick"],ids)
        for payload in ({"ids":[ids[0],"bad"],"review":"reject"},
                        {"ids":ids,"review":"reject","rollId":self.a}):
            with self.assertRaises(HTTPError) as caught:
                self.call("frame-review",payload)
            self.assertEqual(caught.exception.code,400)
            self.assertEqual(self.call("project-frames"),catalog)
        for frame_id, path in zip(ids, [self.paths[1],self.paths[3]]):
            png = self.call("preview/"+frame_id+"?size=144",raw=True)
            with Image.open(io.BytesIO(png)) as image:
                self.assertEqual((image.format,image.size),("PNG",(144,96)))
                expected = round(float(tifffile.imread(path)[40,65])/257)
                self.assertLessEqual(abs(image.getpixel((65,40))[0]-expected),1)
        result = self.call("export-project",{"ids":ids, "directory":str(self.output), "numbering":"edge","format":"tiff"})
        base = Path(result["folder"])
        self.assertEqual([Path(p).relative_to(base).as_posix() for p in result["paths"]],
                         ["01 - Początek/n01.tif","02 - Dalszy odcinek/n01.tif"])
        for output, source in zip(result["paths"], [self.paths[1],self.paths[3]]):
            pixels = tifffile.imread(output)
            np.testing.assert_array_equal(pixels[...,0],tifffile.imread(source))

    def test_override_merge_save_and_reopen_use_one_physical_sequence(self):
        self.prepare()
        self.call("frame-review",{"ids":[self.ids_b[1]],"review":"reject"})
        self.call("roll-start",{"rollId":self.a,"frameId":self.ids_a[2]})
        self.call("roll-select",{"id":self.a})
        self.call("order",{"ids":self.ids_a[::-1]})
        packet = self.call("roll-merge",{"targetId":self.a,"sourceId":self.b})["state"]
        self.assertEqual([r["id"] for r in packet["rolls"]],[self.a])
        self.assertEqual(packet["activeRollId"],self.a)
        self.assertEqual([f["id"] for f in packet["frames"]],self.ids_a[::-1]+self.ids_b)
        before = packet["rolls"][0]["filmCount"]
        self.assertEqual((before["count"],before["startCaptureIndex"],before["manual"]),(3,3,True))
        self.assertEqual(packet["frames"][-1]["review"],"reject")
        save = self.call("save",{"path":str(self.root/"Klisza.pakon")})
        self.call("new",{})
        after = self.call("open",{"path":save["path"]})["state"]
        self.assertEqual((len(after["rolls"]),after["totalFrames"]),(1,5))
        counter = after["rolls"][0]["filmCount"]
        for key in ("expected","count","startCaptureIndex","captured","leading","manual","started"):
            self.assertEqual(before[key],counter[key])
        self.assertEqual([f["captureIndex"] for f in after["frames"]],[3,2,1,4,5])
        self.assertEqual([f["captureIndex"] for f in after["frames"] if f["id"] == counter["startFrameId"]],[3])
        self.assertEqual(after["frames"][-1]["review"],"reject")
        self.assertTrue(all(Path(path).is_file() for path in self.paths))

