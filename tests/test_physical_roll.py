"""Physical film counter regression tests use generated source pixels and no device."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import tifffile

from physical_roll import film_count, register_segment, reindex_merge, restore_indices, set_first_frame


class TestPhysicalRoll(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        y, x = np.indices((180, 256))
        rng = np.random.default_rng(42)
        scene = .44 + .1*np.sin(x/11+y/15) + .13*np.cos(y/9-x/12)
        scene[((x-85)**2/760 + (y-105)**2/480) < 1] = .8
        dust = np.full(x.shape, .87)
        dust[:10] = .1
        dust[:, :8] = .1
        for sx, sy in [(38, 40), (103, 70), (167, 140), (74, 128)]:
            dust[(x-sx)**2+(y-sy)**2 < 9] = .04
        self.sources = {}
        for name, array in {
            "flat": .68 + .015*x/x.max() + .03*y/y.max(),
            "noise": .64 + rng.normal(0, .055, x.shape),
            "banding": .12 + .095*np.sin(y/3),
            "dust": dust, "scene": scene, "negative": 1-scene,
            "dark": .019 + (scene-.4)*.3,
            "faint": .015 + (scene-.35)*.002,
        }.items():
            file = self.directory / (name+".tif")
            pixels = np.rint(np.clip(array,0,1)*65535).astype(np.uint16)
            tifffile.imwrite(file, pixels)
            self.sources[name] = file
        self.counter = 0

    def segment(self, existing, types):
        frames = []
        for kind in types:
            self.counter += 1
            frames.append({"id":str(self.counter), "source":str(self.sources[kind]),
                           "crop":[0,0,256,180], "settings":{"exposure":3,"contrast":-100}})
        register_segment(existing, frames)
        return frames

    def test_lead_in_absent_events_and_five_midroll_blanks(self):
        frames = []
        register_segment(frames, [])  # motor movements without an image deliver no frame.
        frames.extend(self.segment(frames, ["flat","dust","noise","banding","scene"] + ["flat"]*5 + ["negative"]))
        result = film_count({"frames":frames})
        self.assertEqual([f["readable"] for f in frames], [False]*4+[True]+[False]*5+[True])
        self.assertEqual((result["expected"], result["captured"], result["leading"],result["count"]), (36,11,4,7))
        self.assertEqual(result["startFrameId"], frames[4]["id"])
        self.assertFalse(result["manual"])

    def test_appended_segment_counts_even_empty_images_beyond_target_and_preserves_ui_reorder(self):
        frames = self.segment([], ["flat","scene","flat"])
        roll = {"frames":frames, "scanSettings":{"expectedFrames":3}}
        ids = [f["id"] for f in frames]
        frames.reverse()
        later = self.segment(frames,["flat","noise","negative","flat"])
        frames.extend(later[::-1])
        self.assertEqual([f["captureIndex"] for f in later],[4,5,6,7])
        result = film_count(roll)
        self.assertEqual((result["count"],result["expected"],result["startFrameId"]), (6,3,ids[1]))
        roll["scanSettings"]["expectedFrames"] = 0
        self.assertEqual(film_count(roll)["expected"],0)

    def test_all_blank_before_manual_and_very_dark_override(self):
        frames = self.segment([], ["flat","dust","faint","banding","noise"])
        roll = {"frames":frames}
        result = film_count(roll)
        self.assertFalse(result["started"])
        self.assertIsNone(result["startFrameId"])
        self.assertEqual(result["count"],0)
        self.assertEqual(result["captured"],5)
        result = set_first_frame(roll,frames[2]["id"])
        self.assertEqual((result["manual"],result["count"],result["startCaptureIndex"]),(True,3,3))
        self.assertFalse(frames[2]["readable"])
        self.assertEqual(set_first_frame(roll,frames[-1]["id"])["count"],1)
        with self.assertRaises(ValueError):
            set_first_frame(roll,"absent")
        self.assertEqual(film_count(roll)["startFrameId"],frames[-1]["id"])

    def test_dark_scene_is_detected_and_original_crop_excludes_neighbouring_picture(self):
        frames = self.segment([],["dark"])
        self.assertTrue(frames[0]["readable"])
        original = tifffile.imread(self.sources["scene"])
        strip = np.hstack([original,np.full_like(original,42000)])
        path = self.directory / "strip.tif"
        tifffile.imwrite(path,strip)
        split = [{"id":"a","source":path, "crop":[256,0,256,180]},
                 {"id":"b","source":path, "crop":[0,0,256,180]}]
        register_segment([],split)
        self.assertEqual([f["readable"] for f in split],[False,True])

    def test_merge_uses_capture_indices_and_does_not_replace_first_fragment_or_anchor(self):
        first = self.segment([],["flat","scene","flat"])[::-1]
        second = self.segment([],["flat","scene","negative"])[::-1]
        set_first_frame({"frames":second},second[0]["id"])
        first_ids = [f["id"] for f in first]
        second_ids = [f["id"] for f in second]
        combined = reindex_merge(first,second)
        self.assertEqual([f["id"] for f in combined],first_ids+second_ids)
        self.assertEqual([f["captureIndex"] for f in combined],[3,2,1,6,5,4])
        result = film_count({"frames":combined})
        self.assertEqual((result["startFrameId"],result["manual"],result["count"]), (first[1]["id"],False,5))
        with self.assertRaises(ValueError):
            reindex_merge(first,first)
        self.assertEqual([f["id"] for f in first],first_ids)

    def test_merge_retains_manual_anchor_of_source_when_target_has_none(self):
        first = self.segment([],["dust"])
        second = self.segment([],["faint","flat"])
        set_first_frame({"frames":second},second[0]["id"])
        result = film_count({"frames":reindex_merge(first,second)})
        self.assertEqual((result["manual"],result["startCaptureIndex"],result["count"]), (True,2,2))

    def test_old_records_and_unreadable_source_are_manual_overrideable_without_decoding_on_poll(self):
        frames = [{"id":"a"}, {"id":"b"}]
        restore_indices(frames)
        with patch("physical_roll.imaging._load", side_effect=AssertionError("unexpected decoding")):
            self.assertEqual(film_count({"frames":frames})["count"],0)
            anchor = set_first_frame({"frames":frames}, "b")
        self.assertEqual(anchor["count"],1)
        frame = {"id":"c", "source":str(self.directory/"missing.tif")}
        register_segment(frames,[frame])
        self.assertIsNone(frame["readable"])
        self.assertEqual(frame["captureIndex"],3)
        self.assertEqual(film_count({"frames":[frame,*frames[::-1]]})["count"],2)

