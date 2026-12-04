"""測試用包裝：把示範項目 guided-demo 注入 init_items.PROVIDERS 後執行 init.py 或 guided.py 的 main。
用法：python3 -I run_with_demo.py <init|guided> <參數…>。內建程式沒有任何注入入口，注入只發生在這個測試檔。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import guided  # noqa: E402
import guided_demo  # noqa: E402
import init  # noqa: E402
import init_items  # noqa: E402

init_items.PROVIDERS.append(guided_demo.demo_provider)
tool = sys.argv.pop(1)
sys.exit({"init": init.main, "guided": guided.main}[tool]())
