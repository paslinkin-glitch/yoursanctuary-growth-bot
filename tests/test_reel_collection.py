import unittest
from types import SimpleNamespace as NS
from PIL import Image
from reel_collection import shortlist


def clip(key, title="", author="", length=6):
    return NS(sha256=key, local_path=key, title=title, description="", duration=length,
              author=author, provider="stock", series_id="")


def sample(path, start, length):
    if path.name=="bad":
        raise RuntimeError("broken")
    color = "black" if path.name=="dark" else "white"
    return Image.new("RGB",(540,320),color), 0


class CollectionTests(unittest.TestCase):
    def pick(self, groups):
        self.report = {}
        return shortlist(groups,[dict(seconds_hint=3)]*3,{2},10,NS(sample=sample),self.report)

    def test_rank_real_combinations(self):
        best, spare = self.pick([[clip("a")],[clip("b")],[clip("dark"),clip("c")]])
        self.assertEqual(best[2].sha256, "c")
        self.assertEqual(spare[2][0].sha256,"dark")
        self.assertEqual(self.report["collection"]["combinations"],2)

    def test_material_break(self):
        best,_=self.pick([[clip("a")],[clip("b","white ceramic cup")],
                          [clip("c","black metal mug"),clip("d","white ceramic mug")]])
        self.assertEqual(best[2].sha256,"d")

    def test_author(self):
        best,_=self.pick([[clip("a")],[clip("b",author="one")],
                          [clip("c",author="two"),clip("d",author="one")]])
        self.assertEqual(best[2].sha256,"d")

    def test_broken_or_duplicate(self):
        best,_=self.pick([[clip("bad"),clip("a")],[clip("b")],[clip("a"),clip("c")]])
        self.assertEqual([c.sha256 for c in best],["a","b","c"])

    def test_too_short(self):
        with self.assertRaises(RuntimeError):
            self.pick([[clip(k,length=2)] for k in "abc"])

    def test_keep_pouring(self):
        from reels_private_trial import preserve_action
        self.assertEqual(preserve_action("pouring coffee into cup","coffee cup"),"pouring coffee cup")
        self.assertEqual(preserve_action("steaming coffee cup","coffee cup steam"),"coffee cup steam")
