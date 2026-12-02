# 派单 D → MiniMax：收尾 + 补三道闸门，然后一起提交

> 自包含。你上一轮的工作被截断了（回复里带着原始 tool_call 标记，`tests/test_i18n_completeness.py` 根本没落盘），
> 本轮把它收尾，并补上**三道本该拦住这次事故的闸门**。做完一次性提交。

---

## 0. 当前真实状态（我已实测，务必以此为准）

```
py -m pytest -q  →  1023 passed / 1 skipped / 0 failed     ← 现在全绿
七个页面         →  /  /scan  /findings  /harden  /devices  /history  /settings  全部 200
git status       →  19 modified + 8 untracked
```

**在你上一轮之后，我修了 3 处 P0，你必须知道（不要回退、不要重写）：**

| # | 我改了什么 | 为什么 |
|---|---|---|
| 1 | `lightshield/repository/__init__.py`：补上真实的 `from .base import ...` / `from .sqlite_repo import ...` | 该文件历史上**只写了 `__all__` 没有 import**，`from lightshield.repository import get_repository` 一直是坏的 |
| 2 | `lightshield/web/pages.py`：改为 `from lightshield.repository.base import get_repository` | `tests/test_interface_compliance.py` 把 import 按点号当模块路径校验，`lightshield.repository` 是目录不是 `.py`，从包导入名字必然判"模块不存在" |
| 3 | `lightshield/web/app.py`：新增模板全局 `tf`；`scan.html:47` 改用 `tf('...', reason=nmap_reason)` | 模板 `t` 是**单参** `lambda key: translate(key, lang)`，你写的 `t(key, { reason: x })` 让 `/scan` 直接 **500**（本机无 nmap，该分支必然渲染） |

`tf` 的语义：`tf(key, **kwargs)`，逐项 `replace("{name}", value)`，未匹配的占位符原样保留、永不抛错。**前端同名 helper 是 `window.tf`，两边语义已对齐。**

---

## 1. 本轮三个任务（都是"补闸门"，不是新功能）

### T1（最高优先级）七页路由冒烟测试

**这次事故的直接原因就是没有它**：1023 个测试全绿，而主功能页 `/scan` 是 500。

新建 `tests/test_web_routes_smoke.py`：

```python
# 要求
# 1. 用 Flask test_client，登录态靠 session_transaction 注入（看 tests/test_web_pages.py 现有做法）
# 2. 表驱动覆盖 7 条路由：/  /scan  /findings  /harden  /devices  /history  /settings
# 3. 每条断言 status_code == 200，并断言响应体非空且长度 > 1000 字节
#    （防止"返回 200 但其实是空壳/错误页"）
# 4. 关键：/scan 必须在一个"nmap 不可用"的上下文下也渲染成功 ——
#    用 monkeypatch 把 nmap_availability.probe_nmap 打桩成返回不可用，
#    断言 200 且页面里出现 nmap 提示横幅的 id="nmap-banner"
#    （这一条就是本次 500 的回归钉子，缺了它这道闸门等于没修）
# 5. 断言不得依赖具体文案（用元素 id / class 定位，避免 i18n 改动把测试打红）
```

### T2 补完 i18n 完整性测试

`tests/test_i18n_completeness.py` 目前**不存在**。按派单 C 的原始要求重写，要点：

- 扫描 `templates/*.html` + `web/pages.py` 里所有 `t('...')` / `tf('...')` 的字面量键
- 两份 locale（`zh-CN` / `en-US`）的键集必须**完全一致**
- 键在模板里用到但 locale 里缺失 → 红
- **必须做反向验证**：故意删掉一个键 → 校验器必须报缺（证明闸门本身有效，不是摆设）
- 动态键前缀（如 `app.history.type_scan`）在测试里有显式登记表；模板出现未登记的动态前缀 → 红

### T3 给你上轮两个新模块补单测

`lightshield/device/ingest.py`（8.4 KB）与 `lightshield/scanners/nmap_availability.py`（5.6 KB）
目前**全库零引用、零测试**。按你上轮自己写的契约补：

- `ingest`：给定一段板端上报 JSON → 映射成 `ScanResult` → 三态字段 `true/false/null` 原样保留（`null` 不许被吞成 `False` 或 `True`）
- `nmap_availability`：三分支 —— nmap 可用 / 不可用 / 未安装；断言不可用时返回的提示是**可操作的**（含安装指引或替代模式），且**不得**把 `failed` 悄悄改成 `success`

---

## 2. 验收（缺一不可，逐条给原始输出）

1. `py -m pytest -q` → **0 failed**，passed 数必须 **> 1023**（你新增了测试，数字要涨）
2. 单独跑一遍新加的三组测试，全部通过
3. **T1 的 nmap 回归钉子单独验证**：把 `scan.html:47` 临时改回 `t('...', {...})` → 冒烟测试**必须红**；
   改回来 → 必须绿。（这个"先弄坏再看它红"的动作要做，否则不知道闸门有没有用）
4. 七条路由实测 200 且响应体长度 > 1000
5. `ruff check` 与 `git diff --check` 通过

---

## 3. 提交（两个 commit，**不是三个**）

⚠️ 上次你把 `graphify-out/graph.json`（194,831 行变更）混进了 UI 提交，让那条提交无法 review。这次拆开。

### commit 1：代码与测试

用「全加 → 挑出排除项」的方式，比逐个列路径稳（路径不存在时 `git add` 会直接报错中断）：

```bash
git add -A
# 把生成物与临时产物挑出索引（不删除文件）
git restore --staged graphify-out _temp_drawio_dump.txt _temp_dump_drawio.py _temp_gen_svg.py _temp_shot.png dist 2>/dev/null

# 确认污染已清干净（应输出"干净"）
git status --short | grep -E "graphify-out|_temp_|^.. dist/" && echo "有污染，停下" || echo "干净"

git commit -m "fix(web): 补三道闸门 —— 七页路由冒烟 / i18n 完整性 / 设备与 nmap 单测

修复
- repository/__init__.py 只声明 __all__ 却无实际 import，导致从包导入 get_repository 必然 ImportError（打包后 exe 启动即崩）
- web/pages.py 改为从 repository.base 导入，通过 test_interface_compliance 的模块解析门禁
- 新增模板全局 tf(key, **kw) 做占位符插值；scan.html 的 t(key, {...}) 单参误用导致 /scan 500

新增闸门
- tests/test_web_routes_smoke.py：七页 200 + 响应体非空；含 nmap 不可用下 /scan 的回归钉子
- tests/test_i18n_completeness.py：两 locale 键集一致、模板用到的键必须存在、含反向验证
- device.ingest / nmap_availability 单测：三态保留、三分支降级不伪装成功"
```

### commit 2：graphify 生成物

```bash
git add graphify-out/
git commit -m "chore(graphify): 同步图谱生成物（由上一提交的代码变更重新生成）"
```

### 明确不入库

`_temp_drawio_dump.txt`、`_temp_dump_drawio.py`、`_temp_gen_svg.py`、`_temp_shot.png`、`dist/` —— 保持 untracked。

### 不要 push

你的网络环境推不了 GitHub（`github.com` 主站不通，仅 `api.github.com` 可达）。**提交后报我，我来推。**

---

## 4. 边界

- 允许改：`tests/*`、`lightshield/device/*`、`lightshield/scanners/nmap_availability.py`、`lightshield/web/{pages,app}.py`、`lightshield/web/templates/scan.html`、`lightshield/web/locales/*`
- **不许动**：`tokens.css` / `components.css` / `style.css`（Kimi 的文件）、`packaging/*`（除已列的源文件）、`core.py` 的任何闸门、`routes.py` 的 API 契约
- **不许回退我改的那 3 处**（见第 0 节），如果认为我改错了，停下来告诉我并给理由，不要自行改回

---

## 5. 交付时报

1. 全量 pytest 末尾原始行 + 新增 passed 数
2. T1 的"先弄坏再看它红"两次运行输出
3. 两个 commit 的 hash 与 `git show --stat --oneline` 末尾行
4. `git status --short`（应只剩 `_temp_*` 与 `dist/`）
5. 你上轮那两个新模块，现在各自的测试文件路径
