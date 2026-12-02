# 派单 C → MiniMax：修复 3 个失败用例（不是"记录为已知失败"，是要真修）

> 自包含实施说明。前任交付把这三条列为"已知失败"并说明与本轮改动无关——**我核实了，结论成立，但仍然要修**：安全工具留 3 个红测试不可交付；而且其中一条的真相比"已知失败"严重。

---

## 0. 我核实过的事实（结论可信，不必重新怀疑）

我独立跑过：

```
py -m pytest -q  →  3 failed, 1019 passed, 1 skipped, 2 warnings in 136.79s
FAILED tests/test_closed_loop.py::TestApplyGates::test_apply_rejected_no_rollback
FAILED tests/test_web_pages.py::test_report_page_loads_marked_and_fetches_markdown
FAILED tests/test_web_pages.py::test_harden_page_renders_recommendations_and_csrf
```

单独跑后两条 → **2 passed**（确认是顺序污染，非逻辑错误）。

---

## 1. 三条的定性（我判的，你按这个修）

### ① `test_apply_rejected_no_rollback` —— **测试设计缺陷，而且掩盖了真实覆盖缺口**

实测日志：
```
APPLY 前置 DRY_RUN 预检: script=/tmp/harden.sh
脚本校验拒绝: 脚本不存在: /tmp/harden.sh
DRY_RUN 烟测: status=rejected
APPLY 拒绝: DRY_RUN-first 预检未通过 (脚本不存在: /tmp/harden.sh)
```

测试意图是「`rollback_path=None` → 拒绝，错误含"回滚"」，但夹具用 `_harden_result(rollback_path=None)` 时 `script_path` 仍是硬编码的 **POSIX 路径 `/tmp/harden.sh`**，在 Windows 上不存在 → DRY_RUN 预检先挡下 → **根本没走到回滚闸门**。

**结论：这条测试从来没验证过它名字声称的东西。回滚闸门等于零覆盖。**

修法（拆成两条，各自隔离一个闸门）：

```
新 A: test_apply_rejected_when_script_missing
      script_path 指向一个**确定不存在**的路径（用 tmp_path 拼，别用 /tmp）
      断言 status == "rejected" 且 error 含"脚本不存在"

新 B: test_apply_rejected_no_rollback
      用 tmp_path 造一个**真实存在**的脚本文件（内容随意，能被 DRY_RUN 读即可）
      rollback_path = None
      断言 status == "rejected" 且 error 含"回滚"
```

⚠️ 若造脚本后 DRY_RUN 仍因其它原因失败（比如需要可执行权限、需要 shebang、需要沙箱可执行），**不要去改生产代码放宽闸门**——改用 `mock` 让 `sandbox_executor` 的 DRY_RUN 返回成功，把被测点收敛到"回滚缺失"这一个变量上。**保证 B 真的能走到回滚判定分支**（用日志或断言证明）。

### ②③ 两个页面用例 —— **模块级全局态污染**

`lightshield/web/auth.py:47` 有 `_login_failures: dict[str, dict] = {}` 模块级字典。全量顺序下前序测试的登录失败累积触发限流，后续 `auth_client` 登录失败 → 页面返回 **302**（重定向到登录页），断言 `200 == 302` 挂掉。

修法（**test-only，不动生产代码**）：在 `tests/conftest.py` 加 autouse fixture：

```python
import pytest
from lightshield.web import auth as _auth

@pytest.fixture(autouse=True)
def _reset_login_rate_limit():
    """登录失败计数是模块级全局态，跨测试文件累积会触发限流，
    导致后续用例拿到 302。每个用例前清空。"""
    with _auth._login_lock:
        _auth._login_failures.clear()
    yield
    with _auth._login_lock:
        _auth._login_failures.clear()
```

若 `_login_lock` 不适用（例如名称变了），按实际实现调整；**不要改 `auth.py` 的生产逻辑**。

---

## 2. 硬性约束

- ❌ 不许用 `@pytest.mark.skip` / `xfail` / 删断言 / 放宽断言来"变绿"——**这三条要真修**
- ❌ 不许改 `lightshield/core.py` 的闸门顺序或放宽任何 APPLY/DRY_RUN 判定
- ❌ 不许改 `routes.py` API 契约
- ✅ 允许改：`tests/test_closed_loop.py`、`tests/test_web_pages.py`、`tests/conftest.py`（可新建）
- 不 commit / push

---

## 3. 验收（要能自己证明，不要只报数字）

1. **全量**：`py -m pytest -q` → **0 failed**。
   **预期 1023 passed / 1 skipped**，算式：`1019（现通过）+ 3（修复）+ 1（拆分新增）`。
   ⚠️ 如果你用了别的拆法导致数字不同（比如拆成 3 条），**在报告里写清算式**，只要 `0 failed` 且失败项都被真实覆盖即可。
2. **反向验证（关键）**：把每条修好的用例**单独跑一遍**，必须也通过：
```
py -m pytest -q tests/test_closed_loop.py::TestApplyGates::test_apply_rejected_no_rollback
py -m pytest -q tests/test_closed_loop.py::TestApplyGates::test_apply_rejected_when_script_missing
py -m pytest -q tests/test_web_pages.py::test_report_page_loads_marked_and_fetches_markdown
py -m pytest -q tests/test_web_pages.py::test_harden_page_renders_recommendations_and_csrf
```
3. **顺序无关性**：随机顺序跑一遍（`pytest -q -p no:randomly` 无插件时可用 `-k` 打散或直接跑两次），确认不再依赖执行顺序
4. **证明 ② 真的覆盖了回滚闸门**：贴出 `test_apply_rejected_no_rollback` 的日志，必须能看到脚本**存在**、DRY_RUN **通过**、随后因**回滚缺失**被拒
5. `git diff --check` 无空白错误；`ruff check tests/` 通过

---

## 4. 交付时请附

1. 三条用例修改前后的对比（关键断言差异）
2. 第 3 节第 4 条的日志片段（证明不是"换个断言糊过去"）
3. 全量与单跑的原始输出
4. 如果你发现我上面的定性有误，直接指出并给证据——**不要照错的判断执行**

---

## 5. 提交（**门槛：全绿才允许 commit**）

### 5.1 规则

> **红测试不进历史。**

满足以下三条**全部**才允许提交，缺一条就停手报我，不许"先提交再修"：

1. `py -m pytest -q` → **0 failed**（预期 1023 passed / 1 skipped，算式见第 3 节第 1 条）
2. 第 3 节四条单跑全部通过
3. `git diff --check` 与 `ruff check` 通过

### 5.2 提交范围

这次要提交的是**整个批次**（Kimi 的外壳/设计系统/打包 + 你的页面 + 你的测试修复），
不是只提交你改的那几个文件——它们是一个不可分割的交付单元。

```
git add -A
# 排除三个既存的临时脚本，它们不属于本次交付：
git restore --staged _temp_drawio_dump.txt _temp_dump_drawio.py _temp_gen_svg.py
git status --short   # 确认暂存清单里没有 _temp_*
```

⚠️ **不要** `git add` 那三个 `_temp_*` 文件，也不要删除它们（不是你的产物，留给所有者处理）。

同时确认 `dist/`、`build/` 里的产物**没有**被暂存：
```
git diff --cached --name-only | grep -E "^dist/|^build/|\.exe$|\.ico$" || echo "OK: 无构建产物入索引"
```
`app.ico` 属于需要入库的源资产（`packaging/icons/app.ico`），`dist/` 下的 exe 不入库——这条 grep 若命中 `packaging/icons/app.ico` 是**允许**的。

### 5.3 提交信息

```
feat(ui): 桌面化外壳 + 设计系统 + 七页重制 + 设备自查模块

外壳与打包
- desktop: pywebview 原生窗口，内核分配空闲端口 + 一次性 token，仅监听 127.0.0.1
- packaging: PyInstaller onedir（onefile 冷启动 3-8s 不可接受）+ 七档 ico + 桌面/开始菜单快捷方式
- 冷启动实测 1.217s（exe）/ 1.322s（快捷方式），关闭后进程零残留

设计系统
- tokens.css: 完整设计令牌（深浅两套）
- components.css: 44 个契约类名，覆盖焦点/禁用/响应式/减少动画
- style.css: 仅令牌化改造，布局未重写

页面
- 新增 base_app.html 外壳 + 总览/扫描/结果/加固/设备/历史/设置 七页
- 设备页三态（✓/✗/—），null 不渲染为通过
- 加固页 APPLY 在 DRY_RUN 前 disabled，JS 三重闸门
- 删除 dashboard.html / harden_verify.html（已合并，无引用）

测试
- 新增 tests/test_desktop.py（5 项外壳专项）
- 修复 test_apply_rejected_no_rollback 从未真正覆盖回滚闸门的问题（夹具 POSIX 路径导致提前被 DRY_RUN 预检挡下），拆为"脚本缺失"与"回滚缺失"两条
- 修复登录失败计数为模块级全局态导致的跨文件测试污染（conftest autouse fixture）
- 全量 1023 passed / 1 skipped

注：本轮不涉及后端业务逻辑与 API 契约变更。
```

### 5.4 提交后报我

1. `git log --oneline -1`
2. `git show --stat --oneline HEAD | tail -5`
3. `git status --short` 是否干净
4. 全量 pytest 的原始末尾行（证明提交时的状态就是全绿）
