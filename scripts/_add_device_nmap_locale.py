"""给 zh-CN / en-US 补本轮新增文案（设备来源 + nmap 降级）。

只**新增**键，不改既有键。运行：py scripts/_add_device_nmap_locale.py
"""

from __future__ import annotations

import json
import pathlib

LOCALES = pathlib.Path(__file__).resolve().parents[1] / "lightshield" / "web" / "locales"

ADDITIONS = {
    "zh-CN": {
        "app": {
            "devices": {
                "source_real": "板端上报",
                "source_mock": "示例数据",
                "source_scan": "来源扫描",
            },
            "scan": {
                "nmap_missing_title": "nmap 不可用",
                "nmap_missing_detail": (
                    "未检测到 nmap（{reason}）。全量扫描与资产扫描依赖 nmap："
                    "请先安装 nmap（https://nmap.org）并加入 PATH；"
                    "或改用「漏洞扫描」模式，它不依赖 nmap，可以立即开始。"
                ),
                "nmap_available": "nmap 可用：{version}",
                "nmap_required": (
                    "当前模式依赖 nmap，但本机未安装（{reason}）。"
                    "请安装 nmap（https://nmap.org）并加入 PATH；"
                    "或改用不依赖 nmap 的扫描类型：{quick_types}。"
                ),
                "mode_without_nmap": (
                    "本机未安装 nmap，但当前模式不依赖 nmap，可以直接开始。（可用的扫描类型：{quick_types}）"
                ),
            },
        }
    },
    "en-US": {
        "app": {
            "devices": {
                "source_real": "Board report",
                "source_mock": "Sample data",
                "source_scan": "Source scan",
            },
            "scan": {
                "nmap_missing_title": "nmap is not available",
                "nmap_missing_detail": (
                    "nmap was not detected ({reason}). Full scan and asset scan depend on nmap: "
                    "install nmap (https://nmap.org) and put it on PATH; "
                    "or switch to Vulnerability scan, which does not need nmap."
                ),
                "nmap_available": "nmap available: {version}",
                "nmap_required": (
                    "This mode needs nmap, which is not installed ({reason}). "
                    "Install nmap (https://nmap.org) and put it on PATH; "
                    "or pick a scan type that does not need nmap: {quick_types}."
                ),
                "mode_without_nmap": (
                    "nmap is not installed, but this mode does not need it — you can start right away. "
                    "(Available scan types: {quick_types})"
                ),
            },
        }
    },
}


def main() -> None:
    for code, payload in ADDITIONS.items():
        path = LOCALES / f"{code}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        added = 0
        for section, entries in payload["app"].items():
            target = data.setdefault("app", {}).setdefault(section, {})
            for key, value in entries.items():
                if key in target:
                    print(f"  {code}: app.{section}.{key} 已存在，跳过")
                    continue
                target[key] = value
                added += 1
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{code}: 新增 {added} 个键")


if __name__ == "__main__":
    main()
