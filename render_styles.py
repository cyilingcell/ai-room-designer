"""Blender 自带 Python 可直接读取，无第三方依赖。保持与契约样式同步。"""
PALETTES = {
    "warm-contemporary": {"wall": [.83, .80, .73], "wood": [.49, .31, .15], "fabric": [.70, .73, .62], "metal": [.12, .14, .12]},
    "quiet-natural": {"wall": [.76, .75, .70], "wood": [.38, .28, .18], "fabric": [.61, .59, .52], "metal": [.14, .13, .12]},
    "urban-monochrome": {"wall": [.59, .59, .56], "wood": [.20, .10, .055], "fabric": [.20, .23, .25], "metal": [.035, .04, .045]},
}
SETTINGS = {"preview": {"width": 1280, "height": 960, "samples": 64},
            "final": {"width": 1920, "height": 1440, "samples": 256}}
