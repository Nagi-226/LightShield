# 派单 A → Kimi：应用外壳 + 设计系统 + 打包与桌面集成

> 本文件是**自包含实施说明**。你不需要了解任何前置对话，按本文件做完即可。
> 设计依据：`docs/ui-design-2026-12-02.md`（下称"设计文档"，**动手前先通读 §1–§4、§6–§7**）

---

## 0. 你的交付边界（先看这个，避免和另一路撞车）

你负责 **外壳、设计系统、打包**。另一路（MiniMax）负责**页面模板**。

| | 你（Kimi） | 另一路（MiniMax） |
|---|---|---|
| 文件 | `tokens.css`、`components.css`、`style.css` 改造、`desktop.py`、`packaging/*` | `templates/*.html`、`pages.css`、`pages.py` 路由 |
| 禁止 | ❌ 不改 `templates/` 下任何文件 | ❌ 不改你的文件 |

**你产出的 `tokens.css` + `components.css` 是对方写 HTML 的唯一依据**，所以这两个文件要**优先完成并合入**，不要憋到最后一起交。

---

## 1. 现状事实（已核实，不用重新调查）

```
E:/Github Project/LightShield/             ← 你的工作目录
  lightshield/web/
    app.py  auth.py  csrf.py  i18n.py  pages.py  routes.py  ratelimit.py
    templates/   base.html dashboard.html docs.html harden.html harden_verify.html login.html report.html
    static/      style.css (1,287 行)  openapi.json  vendor/swagger-ui/
  pyproject.toml                             ← console_scripts: lightshield = "lightshield.cli:main"
  packaging/icons/app.svg                    ← 图标矢量源，已存在（不要重画）
```

关键事实：
- 前端是 **Flask + Jinja 服务端渲染 + 纯手写 CSS**，**没有** React/Vue/构建链
- `style.css` 已有明暗主题切换（`data-theme` + `[data-theme="dark"]`），**不要推翻重写**，只做令牌化改造
- **没有任何图标资源、没有打包配置、没有 pywebview/pyinstaller 依赖**
- 版本 `lightshield/__init__.py:3` → `__version__ = "0.0.51"`

---

## 2. 交付物清单

### 2.1 `lightshield/web/static/tokens.css`（新建，最高优先级）

按设计文档 **§3 原样**抄入设计令牌：颜色（深色为默认 + `[data-theme="light"]` 覆盖）、字体族、字号阶梯、间距、圆角、阴影。

要求：
- 全部用 CSS 自定义属性，命名与 §3 一字不差
- **不允许出现任何其它颜色定义**（业务色一律从 §3 取）

### 2.2 `lightshield/web/static/components.css`（新建，第二优先级）

按设计文档 **§4 实现全部类名**：`.app-shell` / `.app-sidebar` / `.nav-item` / `.app-topbar` / `.app-content` / `.card` / `.stat-tile` / `.data-table` / `.sev-badge--*` / `.status-pill` / `.kv-list` / `.code-block` / `.diff-block` / `.btn` / `.btn--primary` / `.btn--ghost` / `.btn--danger` / `.field` / `.input` / `.select` / `.toggle` / `.banner` / `.toast` / `.progress` / `.skeleton` / `.empty-state` / `.stepper`

要求：
- 只用 `tokens.css` 的 `var(--*)`，**禁止硬编码 `#hex` 与 `px` 字号**
- 每个组件至少覆盖 default / hover / active / disabled 四态（不适用的可不做）
- 焦点态必须可见（键盘可达性）

### 2.3 `style.css` 改造（令牌化，不重写）

- 把现有硬编码颜色替换为 `var(--*)`，保留既有布局规则
- 在 `base.html` 的 `<head>` 里按顺序引入 `tokens.css` → `components.css` → `style.css`
⚠️ `base.html` 属于对方文件——**只允许你改这一处 `<link>` 引入**，其余不动；改完在交付说明里注明

### 2.4 `lightshield/desktop.py`（新建）

按设计文档 **§1 启动流程**实现：

```
挑空闲端口（bind 127.0.0.1:0 由内核分配，不要写死 5000）
→ 生成一次性 token（secrets.token_urlsafe）
→ 后台线程起 Flask（只绑 127.0.0.1）
→ pywebview 建窗口，加载 http://127.0.0.1:<port>/?t=<token>
→ 服务端校验 token 后写 cookie，之后走既有 auth/csrf 流程
→ 窗口关闭 → 停 Flask → 进程退出
```

硬要求：
- **只监听 `127.0.0.1`，永不允许 `0.0.0.0`**
- 端口必须是内核分配的空闲端口
- token 单次有效
- 保留既有 `--host/--port` CLI，供无 GUI 环境使用
- 新增入口：`pyproject.toml` 加 `lightshield-desktop = "lightshield.desktop:main"` 与 `[project.optional-dependencies] desktop = ["pywebview>=5"]`

### 2.5 `packaging/`（新建目录）

| 文件 | 用途 |
|---|---|
| `lightshield.spec` | PyInstaller 配置，**必须 `--onedir`**（onefile 冷启动 3–8s，不可接受） |
| `build.ps1` | 一键构建：装依赖 → 跑 spec → 输出 `dist/LightShield/` |
| `build_icons.py` | `app.svg` → PNG 多尺寸 → `app.ico`（16/24/32/48/64/128/256 七档） |
| `create-shortcut.ps1` | 建桌面 + 开始菜单快捷方式（见 §2.6） |
| `icons/app.ico` | 由 `build_icons.py` 生成 |

`build_icons.py` 用 `cairosvg` 渲染 + `Pillow` 打包：
```python
# 伪代码，按此实现
sizes = [16, 24, 32, 48, 64, 128, 256]
for s in sizes: cairosvg.svg2png(url="icons/app.svg", write_to=f"tmp/app-{s}.png", output_width=s, output_height=s)
Image.open("tmp/app-256.png").save("icons/app.ico", sizes=[(s, s) for s in sizes])
```
把 `pillow`、`cairosvg` 加进 `[project.optional-dependencies] packaging`，**不要**加进运行时依赖。

### 2.6 `packaging/create-shortcut.ps1`

| 字段 | 值 |
|---|---|
| 名称 | `轻盾 LightShield` |
| 目标 | `<安装目录>\LightShield.exe` |
| 起始位置 | `<安装目录>` |
| 图标 | `<安装目录>\LightShield.exe,0`（从 exe 取，避免 ico 丢失） |
| 备注 | `开源轻量化安全自检 + 防御加固工具` |

用 PowerShell `New-Object -ComObject WScript.Shell` 建 `.lnk`，**不要依赖 `pywin32`**。桌面一份 + 开始菜单 `%APPDATA%\Microsoft\Windows\Start Menu\Programs` 一份。

---

## 3. 验收（自己先跑一遍再交）

1. `python -m lightshield.desktop` 能弹出原生窗口，标题栏/任务栏图标正确
2. `netstat -ano | findstr <pid>` **不得出现 `0.0.0.0`**，只有 `127.0.0.1`
3. 关闭窗口后进程完全退出（任务管理器无残留）
4. `packaging/build.ps1` 跑通，`dist/LightShield/LightShield.exe` 双击可启动，冷启动 < 2s
5. 桌面快捷方式双击能启动，图标正确
6. `grep -rE "#[0-9a-fA-F]{3,6}" lightshield/web/static/components.css` → **0 行**
7. 深浅主题切换后，卡片/表格/徽标对比度达标（正文 ≥ 4.5:1，可用浏览器 DevTools 验）
8. 既有 `pytest` 全绿（不得因为引入 CSS/入口而破坏现有测试）

---

## 4. 明确不做

- ❌ 不改任何 `templates/*.html`（除 `base.html` 的 `<link>` 三行）
- ❌ 不改 `routes.py` 的 API 契约、不改后端业务逻辑
- ❌ 不引入前端框架/构建链（无 npm、无 vite、无 React）
- ❌ 不重写 `style.css`（只做令牌化替换）
- ❌ 不修改 `packaging/icons/app.svg` 的图形（那是设计定稿）

---

## 5. 交付时请附

1. 新增/修改文件清单
2. 验收 1–8 的实际输出（`netstat` 原始行、`grep` 结果、构建耗时）
3. `dist/LightShield/` 的总体积
4. 你做过但本文件没要求的事（如有，说明理由）
