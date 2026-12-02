# 派单 B → MiniMax：页面重制 + 设备自查模块前端

> 本文件是**自包含实施说明**。你不需要了解任何前置对话，按本文件做完即可。
> 设计依据：`docs/ui-design-2026-12-02.md`（下称"设计文档"，**动手前先通读 §2、§4、§5**）

---

## 0. 你的交付边界（先看这个，避免和另一路撞车）

你负责 **页面模板**。另一路（Kimi）负责**设计系统 CSS、应用外壳、打包**。

| | 你（MiniMax） | 另一路（Kimi） |
|---|---|---|
| 文件 | `templates/*.html`、`static/pages.css`、`web/pages.py` 路由 | `tokens.css`、`components.css`、`style.css` 改造、`desktop.py`、`packaging/*` |
| 禁止 | ❌ 不改 `tokens.css` / `components.css` / `style.css` 的业务色 | ❌ 不改 `templates/` |

**并行策略**：你不需要等 CSS 完成。按 §2 的**类名契约**直接写 HTML，联调时对方的 CSS 一合入就生效。
⚠️ 唯一例外：`base.html` 的 `<link>` 引入由对方改；**你新建 `base_app.html`，不要动 `base.html`**。

---

## 1. 现状事实（已核实，不用重新调查）

```
lightshield/web/templates/   base.html dashboard.html docs.html harden.html harden_verify.html login.html report.html
lightshield/web/pages.py     ← 现有页面视图函数，你要在这里追加路由
lightshield/web/routes.py    ← API 契约，一个字都不许改
```

现有页面职责：
- `dashboard.html` → 改造成「总览」
- `report.html` → 改造成「结果（findings）」
- `harden.html` + `harden_verify.html` → 合并重制为「加固」
- `login.html` / `docs.html` → 保留，只换用新组件类，不改逻辑

后端已有能力（**直接用，不要新写后端**）：
- `POST /scan` 创建扫描；`GET /scan/<id>` 查状态；`GET /scan/<id>/stream` 是 **SSE**，直接 `EventSource`
- `GET /report/<id>` 出报告；`POST /harden/<id>` 生成加固；`POST /harden/<id>/verify` 闭环保验证
- 结果结构见 `adapters/base.py:42` `ScanResult.to_dict()` 与 `:87` `VulnFinding.to_dict()`

---

## 2. 组件类名契约（只能用这些，不许自造）

来自设计文档 §4，对方的 `components.css` 会实现它们：

```
布局    .app-shell .app-sidebar .app-logo .nav-group .nav-item(.is-active) .app-topbar .app-content
容器    .card .card--flush .card-head .stat-tile .empty-state
数据    .data-table .sev-badge(.sev-badge--critical|high|medium|low|info)
        .status-pill(.is-ok|.is-warn|.is-bad|.is-running) .kv-list .code-block .diff-block .stepper
操作    .btn(.btn--primary|.btn--ghost|.btn--danger) .field .field-label .field-hint .input .select .toggle
反馈    .banner(.banner--info|warn|danger) .toast .progress .skeleton
```

**颜色只能通过语义类表达**（如 `.sev-badge--high`），
**禁止**在 HTML 里写 `style="color:#..."`，**禁止**在 `pages.css` 里写任何色值。

---

## 3. 交付物

### 3.1 `templates/base_app.html`（新建，页面骨架）

左侧固定导航（220px）+ 顶部上下文栏（56px）+ 内容区，结构见设计文档 §4.1。

导航项（7 个）：总览 `/`、扫描 `/scan`、结果 `/findings`、加固 `/harden`、设备 `/devices`、历史 `/history`、设置 `/settings`
底部：API 文档入口（指向既有 `pages.api_docs`）、主题切换按钮、版本号。

导航要支持 `{% block active_nav %}` 标记当前页并加 `.is-active`。

### 3.2 七个页面模板

| 文件 | 路由 | 要点（详见设计文档 §5） |
|---|---|---|
| `overview.html` | `/` | 4 个 `.stat-tile`（资产/高危/可加固/设备未达标）+ 风险分布环形图（**用纯 CSS `conic-gradient`，不引 echarts**）+ 最近活动时间线 + 待处理建议表（最多 8 行） |
| `scan.html` | `/scan` | 三段式：目标输入（IP/CIDR/域名/范围，实时校验提示）/ 扫描配置（模式、并发、间隔）/ 实时进度（`.progress` + SSE 追加）。**并发上限与间隔下限必须从后端常量读，不许前端写死**；页面要有 `.banner--info` 显示 R1–R6 当前生效值 |
| `findings.html` | `/findings` | 左列表 60%（按严重度分组可折叠，列：徽标/标题/目标/类型/CVE/时间）+ 右详情 40%（`.kv-list` + `evidence` 用 `.code-block` + `remediation` 正文）。筛选条走前端过滤即可 |
| `harden.html` | `/harden` | `.stepper` 三段：建议 → 脚本 → 验证。脚本区 `.code-block` + `.diff-block`，顶部切 `.sh`/`.ps1`。**`APPLY` 按钮在 DRY_RUN 完成前必须 `disabled`，并用 `.field-hint` 写明原因**；应用前二次确认要求手输目标主机名 |
| `devices.html` | `/devices` | 全新。左侧设备列表 + 右侧安全基线表 + 资源水位条。**三态 `✓ / ✗ / —`**：`true`→✓、`false`→✗、`null`→`—`（不适用）。**绝不把 `null` 渲染成 ✓**。未连接时用 `.empty-state` |
| `history.html` | `/history` | `.data-table`：时间/类型/目标/结果摘要/报告下载。支持按类型与时间筛 |
| `settings.html` | `/settings` | 分组卡片：合规参数（**只读展示后端常量，不可编辑**）/ 通知（Bark 地址）/ 外观（主题、语言）/ 关于（版本、API 文档、日志目录） |

### 3.3 `lightshield/web/static/pages.css`（新建）

只放**页面独有布局**（栅格、宽度、间距），**零颜色、零字号**。

### 3.4 `lightshield/web/pages.py`（追加路由）

为 `/scan`、`/findings`、`/devices`、`/history`、`/settings` 追加视图函数（`/`、`/harden` 复用既有改造）。
**不得修改 `routes.py`**，不得改 `app.py` 的工厂函数签名。

### 3.5 设备页数据

后端暂无设备接口。**你只做前端**，用一份 mock JSON 渲染，字段严格按设计文档「附：与板端自查模块的接口约定」：

```json
{"device":{"model":"ESP32-S3-WROOM-1-N16R8","idf_version":"v6.0.1","fw_version":"0.9.2",
  "security":{"flash_encryption":false,"secure_boot":false,"jtag_disabled":true,
              "nvs_encryption":true,"partition_ok":true,"anti_rollback":null},
  "resources":{"flash_used":3642352,"flash_slot":4194304,"heap_free":46152,"psram_free":8126464}}}
```

mock 放在视图函数里（或 `templates/` 旁的 `_mock_devices.py`），**标注 `# TODO: 后端接入后替换`**。不要实现后端。

---

## 4. 验收（自己先跑一遍再交）

1. 七个页面在 **1280×800** 与 **1920×1080** 下均无横向滚动、无元素重叠
2. 设备页三态正确：`false` 显示 ✗、`null` 显示 —、`true` 显示 ✓（用 mock 覆盖全三态）
3. 加固页：未 DRY_RUN 时 `APPLY` **点不动**，且屏幕上能看到不能点的原因
4. 扫描页 SSE 能实时追加条目（可用假数据或真扫本机回环）
5. `grep -rE "#[0-9a-fA-F]{3,6}" lightshield/web/static/pages.css` → **0 行**
6. `grep -rE "style=\"[^\"]*#" lightshield/web/templates/` → **0 行**
7. 既有 `pytest` 全绿
8. 每个页面在深浅两种主题下各截一张图，附在交付说明里

---

## 5. 明确不做

- ❌ 不改 `tokens.css` / `components.css` / `style.css`（对方文件）
- ❌ 不改 `base.html`（只新建 `base_app.html`）
- ❌ 不改 `routes.py` 的 API 契约、不改任何后端业务逻辑
- ❌ 不实现设备后端接口（只做 mock 前端）
- ❌ 不引入前端框架/图表库/构建链（环形图用纯 CSS）

---

## 6. 交付时请附

1. 新增/修改文件清单
2. 验收 1–8 的实际证据（截图 + `grep` 输出）
3. 与 mock 数据对应的设备页截图（三种状态各一）
4. 你认为设计文档里没写清、需要补的地方
