import json
import unittest
from unittest.mock import Mock
from astra_reels import search_terms, stock_round
from stock_media import StockAggregator, portrait_clip


class StockTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.response = self.session.get.return_value
        self.response.status_code = 200
        self.stock = StockAggregator(session=self.session, pexels_key="fixture")

    def test_rounds(self):
        router = Mock()
        exact = ["morning fog lake", "misty lake dawn", "fog lake reflection"]
        route = {"stock_queries": exact}
        prompt = "Утренний туман над озером"
        self.assertEqual(stock_round(router, prompt, route, 0, []), exact)
        router.complete.assert_not_called()
        router.complete.return_value.text = json.dumps(["misty lake", "foggy shore", "morning fog lake"])
        broad = stock_round(router, prompt, route, 1, exact)
        self.assertEqual(broad, ["misty lake", "foggy shore"])
        self.assertFalse(set(stock_round(router, prompt, route, 2, exact + broad)) & set(exact + broad))
        self.assertEqual(router.complete.call_count, 1)
        self.assertEqual(router.complete.call_args.args[0], "stock_tags")
        self.assertFalse(router.complete.call_args.kwargs["response_json"])

    def test_invalid_response(self):
        router = Mock()
        for data in ({"queries":[]}, ["lake"]*3, ["love","fog","water"], ["туман","fog","water"]):
            router.complete.return_value.text = json.dumps(data)
            with self.assertRaises(ValueError):
                search_terms(router, "test", {"stock_queries":[]})

    def test_pexels(self):
        self.response.json.return_value = {"videos":[
            {"duration":d,"video_files":[{"file_type":"video/mp4","link":"https://videos.pexels.com/test",
                                          "width":w,"height":h}]}
            for w,h,d in [(1080,1920,3),(1920,1080,5),(720,1280,2.99),(720,720,9)]]}
        self.assertEqual(len(self.stock._search_pexels("lake","video")), 1)
        self.assertEqual(self.session.get.call_args.kwargs["params"]["orientation"], "portrait")

    def test_coverr(self):
        hits = [dict(slug=str(i), maxWidth=w, maxHeight=h, duration=d, isAiGenerated=False,
                     urls={"mp4":"https://cdn.coverr.co/videos/test/1080p.mp4"})
                for i,(w,h,d) in enumerate([(720,1280,3),(1280,720,5),(720,1280,2)])]
        self.response.text = '<script id="ng-state">'+json.dumps(
            {"search_coverr_videos":{"hits":hits}})+'</script>'
        self.assertEqual(len(self.stock._search_coverr("fog","video")), 1)
        self.assertIn("orientation=vertical", self.session.get.call_args.args[0])

    def test_actual_file(self):
        self.assertTrue(portrait_clip(720,1280,3))
        for meta in [(720,720,4),(0,1080,4),(1280,720,8),(720,1280,2.99),(720,1280,float("nan"))]:
            self.assertFalse(portrait_clip(*meta))
