# -*- coding: utf-8 -*-
"""三张主表和筛选区的页面检查，规则见 docs/交接报告.md 第四节铁律 1～4、8。需要本机有 Edge 或 Chrome。"""
import unittest

import sandbox  # noqa: F401

try:
    import page_check
    BROWSER = page_check.find_browser()
except ImportError:          # 没装 websocket-client
    BROWSER = ""


class PageLayout(unittest.TestCase):
    @unittest.skipUnless(BROWSER, "没有找到 Edge 或 Chrome，或没有安装 websocket-client")
    def test_same_columns_nothing_clipped_and_wording_matches(self):
        problems, seen = page_check.run(BROWSER)
        self.assertEqual(len(seen), len(page_check.WIDTHS) * len(page_check.PAGES) * 2)
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
