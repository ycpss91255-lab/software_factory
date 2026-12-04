"""測試用包裝（#290）：把 Enter 預設的示範項目注入 init_items.PROVIDERS 後執行 init.py。用法：python3 -I run_with_enter_demo.py <參數…>。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import enter_demo  # noqa: E402
import init  # noqa: E402
import init_items  # noqa: E402

init_items.PROVIDERS.append(enter_demo.demo_provider)

sys.exit(init.main())
